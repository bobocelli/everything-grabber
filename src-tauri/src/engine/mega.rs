use crate::engine::router::RouteKind;
use crate::engine::util::{
    build_http_client, media_kind_from_ext, sanitize_filename, split_name, target_dir_for_job,
};
use crate::engine::{DownloadOutcome, ProbeItem, ProbeResult, ProgressUpdate};
use aes::cipher::{BlockDecrypt, BlockDecryptMut, KeyInit, KeyIvInit, StreamCipher};
use aes::Aes128;
use base64::engine::general_purpose::{STANDARD, URL_SAFE_NO_PAD};
use base64::Engine;
use futures_util::StreamExt;
use rand::Rng;
use regex::Regex;
use serde_json::{json, Value};
use std::collections::{BTreeMap, HashMap};
use std::path::Path;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, OnceLock};
use tokio::fs;
use tokio::io::{AsyncSeekExt, AsyncWriteExt};

type Aes128CbcDec = cbc::Decryptor<Aes128>;
type Aes128Ctr = ctr::Ctr128BE<Aes128>;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum MegaKind {
    Folder,
    File,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct MegaLink {
    pub kind: MegaKind,
    pub id: String,
    pub key: String,
    pub sub: String,
    pub file: String,
}

/// Parse modern (`/folder/ID#KEY`, `/file/ID#KEY`, with optional `/folder/SUB` or `/file/X`)
/// and legacy (`#F!ID!KEY`, `#!ID!KEY`) Mega links.
pub fn parse_mega_url(url: &str) -> Option<MegaLink> {
    static NEW_RX: OnceLock<Regex> = OnceLock::new();
    static OLD_RX: OnceLock<Regex> = OnceLock::new();

    let u = url.trim();
    let new_rx = NEW_RX.get_or_init(|| {
        Regex::new(
            r"(?i)^https?://(?:www\.)?mega(?:\.co)?\.nz/(folder|file)/([\w-]+)(?:#([\w-]+))?(?:/folder/([\w-]+))?(?:/file/([\w-]+))?",
        )
        .unwrap()
    });
    if let Some(cap) = new_rx.captures(u) {
        return Some(MegaLink {
            kind: if cap[1].eq_ignore_ascii_case("folder") {
                MegaKind::Folder
            } else {
                MegaKind::File
            },
            id: cap[2].to_string(),
            key: cap.get(3).map(|m| m.as_str().to_string()).unwrap_or_default(),
            sub: cap.get(4).map(|m| m.as_str().to_string()).unwrap_or_default(),
            file: cap.get(5).map(|m| m.as_str().to_string()).unwrap_or_default(),
        });
    }

    let old_rx = OLD_RX.get_or_init(|| {
        Regex::new(r"(?i)^https?://(?:www\.)?mega(?:\.co)?\.nz/#(F)?!([\w-]+)!([\w-]+)").unwrap()
    });
    if let Some(cap) = old_rx.captures(u) {
        return Some(MegaLink {
            kind: if cap.get(1).is_some() {
                MegaKind::Folder
            } else {
                MegaKind::File
            },
            id: cap[2].to_string(),
            key: cap[3].to_string(),
            sub: String::new(),
            file: String::new(),
        });
    }

    None
}

fn mega_b64_decode(s: &str) -> Result<Vec<u8>, String> {
    let mut normalized = s
        .replace('-', "+")
        .replace('_', "/")
        .replace(',', "");
    let rem = normalized.len() % 4;
    if rem != 0 {
        normalized.push_str(&"=".repeat(4 - rem));
    }
    STANDARD
        .decode(&normalized)
        .map_err(|_| "Invalid Mega key encoding".to_string())
}

fn mega_error_message(code: i64) -> String {
    match code {
        -2 => "That Mega link is broken — copy the whole link including the part after #".to_string(),
        -9 => "Nothing at that Mega link — the folder or file was deleted".to_string(),
        -11 => "Mega refused access to that folder".to_string(),
        -16 => "Mega has taken this down".to_string(),
        -17 | -4 => "Mega's free download limit is used up for now (-17) — wait a few hours and retry (saved files are skipped)".to_string(),
        _ => format!("Mega API error ({code})"),
    }
}

async fn mega_api(
    client: &reqwest::Client,
    cmd: Value,
    folder: &str,
) -> Result<Value, String> {
    let req_id: u32 = rand::thread_rng().gen_range(1..1_000_000_000);
    let mut url = format!("https://g.api.mega.co.nz/cs?id={req_id}");
    if !folder.is_empty() {
        url.push_str("&n=");
        url.push_str(folder);
    }

    for attempt in 0..6u32 {
        let resp = client
            .post(&url)
            .json(&json!([cmd]))
            .send()
            .await
            .map_err(|e| format!("Mega network error: {e}"))?;
        let text = resp
            .text()
            .await
            .map_err(|e| format!("Mega response read error: {e}"))?;
        let mut parsed: Value =
            serde_json::from_str(&text).map_err(|e| format!("Invalid Mega JSON: {e}"))?;

        if let Some(arr) = parsed.as_array() {
            if let Some(first) = arr.first() {
                parsed = first.clone();
            }
        }

        if let Some(code) = parsed.as_i64() {
            if (code == -3 || code == -18) && attempt < 5 {
                let wait = 1u64 << attempt.min(4);
                tokio::time::sleep(std::time::Duration::from_secs(wait)).await;
                continue;
            }
            return Err(mega_error_message(code));
        }

        if let Some(err_code) = parsed.get("e").and_then(|v| v.as_i64()) {
            if err_code < 0 {
                return Err(mega_error_message(err_code));
            }
        }
        return Ok(parsed);
    }

    Err(mega_error_message(-3))
}

/// Derive `(16-byte AES key, 64-bit CTR nonce)` from a 32-byte Mega file key.
fn mega_node_key(raw: &[u8]) -> Result<([u8; 16], u64), String> {
    if raw.len() != 32 {
        return Err(mega_error_message(-2));
    }
    let mut k = [0u32; 8];
    for i in 0..8 {
        k[i] = u32::from_be_bytes([raw[i * 4], raw[i * 4 + 1], raw[i * 4 + 2], raw[i * 4 + 3]]);
    }
    let mut aes = [0u8; 16];
    for i in 0..4 {
        let word = (k[i] ^ k[i + 4]).to_be_bytes();
        aes[i * 4..(i + 1) * 4].copy_from_slice(&word);
    }
    let nonce = ((k[4] as u64) << 32) | (k[5] as u64);
    Ok((aes, nonce))
}

fn decrypt_ecb_blocks(key: &[u8; 16], data: &[u8]) -> Option<Vec<u8>> {
    if data.is_empty() || data.len() % 16 != 0 {
        return None;
    }
    let cipher = Aes128::new_from_slice(key).ok()?;
    let mut buf = data.to_vec();
    for chunk in buf.chunks_exact_mut(16) {
        let block = aes::Block::from_mut_slice(chunk);
        cipher.decrypt_block(block);
    }
    Some(buf)
}

fn decrypt_mega_attrs(enc: &str, key: &[u8; 16]) -> Option<Value> {
    let mut data = mega_b64_decode(enc).ok()?;
    if data.is_empty() || data.len() % 16 != 0 {
        return None;
    }
    let iv = [0u8; 16];
    let mut decryptor = Aes128CbcDec::new_from_slices(key, &iv).ok()?;
    // Decrypt raw blocks without PKCS7 unpadding (Mega uses zero padding).
    let mut out = Vec::with_capacity(data.len());
    let mut blocks = Vec::new();
    for chunk in data.chunks_exact_mut(16) {
        blocks.push(*aes::Block::from_slice(chunk));
    }
    decryptor.decrypt_blocks_mut(&mut blocks);
    for b in blocks {
        out.extend_from_slice(&b);
    }
    while out.last() == Some(&0) {
        out.pop();
    }
    if !out.starts_with(b"MEGA{") {
        return None;
    }
    let json_str = String::from_utf8_lossy(&out[4..]);
    serde_json::from_str::<Value>(&json_str).ok()
}

/// Probe a Mega folder or single file link into a `ProbeResult`.
pub async fn probe_mega(url_str: &str) -> Result<ProbeResult, String> {
    let link = parse_mega_url(url_str).ok_or_else(|| "Not a valid Mega URL".to_string())?;
    if link.key.is_empty() {
        return Err(
            "That Mega link has no key — copy the whole link including the part after #".to_string(),
        );
    }

    let lkey = mega_b64_decode(&link.key).map_err(|_| mega_error_message(-2))?;
    let client = build_http_client(None, None, None)?;

    if link.kind == MegaKind::File {
        if lkey.len() != 32 {
            return Err(mega_error_message(-2));
        }
        let info = mega_api(&client, json!({ "a": "g", "p": link.id }), "").await?;
        let (aes_key, _) = mega_node_key(&lkey)?;
        let at = info.get("at").and_then(|v| v.as_str()).unwrap_or("");
        let attrs = decrypt_mega_attrs(at, &aes_key).ok_or_else(|| {
            "The key in that Mega link doesn't fit (the part after #)".to_string()
        })?;
        let name = attrs
            .get("n")
            .and_then(|v| v.as_str())
            .unwrap_or(&link.id)
            .to_string();
        let ext = split_name(&name, "bin").1;
        let size = info.get("s").and_then(|v| v.as_u64());
        let mut meta = BTreeMap::new();
        meta.insert(
            "mega_spec".to_string(),
            format!("!{}!{}", link.id, link.key),
        );

        let item = ProbeItem {
            id: link.id.clone(),
            title: sanitize_filename(&name, 140),
            url: url_str.to_string(),
            thumb: None,
            kind: media_kind_from_ext(&ext),
            ext,
            size_bytes: size,
            duration_secs: None,
            width: None,
            height: None,
            source: "mega".to_string(),
            subpath: None,
            meta,
        };
        return Ok(ProbeResult {
            url: url_str.to_string(),
            route: RouteKind::MegaFile,
            title: item.title.clone(),
            author: None,
            thumb: None,
            is_collection: false,
            items: vec![item],
        });
    }

    // Folder
    if lkey.len() != 16 {
        return Err(mega_error_message(-2));
    }
    let mut folder_key = [0u8; 16];
    folder_key.copy_from_slice(&lkey);

    let res = mega_api(
        &client,
        json!({ "a": "f", "c": 1, "ca": 1, "r": 1 }),
        &link.id,
    )
    .await?;

    let nodes = res
        .get("f")
        .and_then(|v| v.as_array())
        .cloned()
        .unwrap_or_default();

    struct NodeInfo {
        t: i64,
        parent: String,
        name: String,
        size: Option<u64>,
        raw_key: Vec<u8>,
    }

    let mut map: HashMap<String, NodeInfo> = HashMap::new();
    for n in &nodes {
        let Some(handle) = n.get("h").and_then(|v| v.as_str()) else {
            continue;
        };
        let k_field = n.get("k").and_then(|v| v.as_str()).unwrap_or("");
        let mut raw_key: Option<Vec<u8>> = None;
        for pair in k_field.split('/') {
            if let Some((_, enc)) = pair.split_once(':') {
                if let Ok(enc_bytes) = mega_b64_decode(enc) {
                    if let Some(dec) = decrypt_ecb_blocks(&folder_key, &enc_bytes) {
                        raw_key = Some(dec);
                        break;
                    }
                }
            }
        }
        let Some(raw) = raw_key else {
            continue;
        };

        let node_type = n.get("t").and_then(|v| v.as_i64()).unwrap_or(-1);
        let akey = if node_type == 0 && raw.len() == 32 {
            match mega_node_key(&raw) {
                Ok((k, _)) => k,
                Err(_) => continue,
            }
        } else if raw.len() >= 16 {
            let mut k = [0u8; 16];
            k.copy_from_slice(&raw[..16]);
            k
        } else {
            continue;
        };

        let at = n.get("a").and_then(|v| v.as_str()).unwrap_or("");
        let Some(attrs) = decrypt_mega_attrs(at, &akey) else {
            continue;
        };
        let name = attrs
            .get("n")
            .and_then(|v| v.as_str())
            .unwrap_or(handle)
            .to_string();

        map.insert(
            handle.to_string(),
            NodeInfo {
                t: node_type,
                parent: n
                    .get("p")
                    .and_then(|v| v.as_str())
                    .unwrap_or("")
                    .to_string(),
                name,
                size: n.get("s").and_then(|v| v.as_u64()),
                raw_key: raw,
            },
        );
    }

    if !nodes.is_empty() && map.is_empty() {
        return Err("The key in that Mega link doesn't fit (the part after #)".to_string());
    }

    let root_handle = if !link.sub.is_empty() && map.contains_key(&link.sub) {
        link.sub.clone()
    } else {
        map.iter()
            .find(|(_, v)| v.t == 1 && !map.contains_key(&v.parent))
            .map(|(h, _)| h.clone())
            .unwrap_or_default()
    };

    let folder_title = map
        .get(&root_handle)
        .map(|n| n.name.clone())
        .unwrap_or_else(|| link.id.clone());

    let mut items = Vec::new();
    for (h, v) in &map {
        if v.t != 0 || (!link.file.is_empty() && h != &link.file) {
            continue;
        }
        // Compute relative subfolder chain under `root_handle`
        let mut parts = Vec::new();
        let mut cur = v.parent.as_str();
        let mut valid = true;
        while !cur.is_empty() && cur != root_handle {
            match map.get(cur) {
                Some(parent_node) => {
                    parts.push(parent_node.name.clone());
                    cur = parent_node.parent.as_str();
                }
                None => {
                    if !root_handle.is_empty() {
                        valid = false;
                    }
                    break;
                }
            }
        }
        if !valid {
            continue;
        }
        parts.reverse();
        let subpath = if parts.is_empty() {
            None
        } else {
            Some(parts.join(" - "))
        };
        let key_b64 = URL_SAFE_NO_PAD.encode(&v.raw_key);
        let spec = format!("{}!{}!{}", link.id, h, key_b64);
        let ext = split_name(&v.name, "bin").1;
        let mut meta = BTreeMap::new();
        meta.insert("mega_spec".to_string(), spec);

        items.push(ProbeItem {
            id: h.clone(),
            title: sanitize_filename(&v.name, 140),
            url: url_str.to_string(),
            thumb: None,
            kind: media_kind_from_ext(&ext),
            ext,
            size_bytes: v.size,
            duration_secs: None,
            width: None,
            height: None,
            source: "mega".to_string(),
            subpath,
            meta,
        });
    }

    items.sort_by(|a, b| {
        (
            a.subpath.as_deref().unwrap_or(""),
            a.title.to_ascii_lowercase(),
        )
            .cmp(&(
                b.subpath.as_deref().unwrap_or(""),
                b.title.to_ascii_lowercase(),
            ))
    });

    Ok(ProbeResult {
        url: url_str.to_string(),
        route: if items.len() > 1 {
            RouteKind::MegaFolder
        } else {
            RouteKind::MegaFile
        },
        title: folder_title,
        author: None,
        thumb: None,
        is_collection: items.len() > 1,
        items,
    })
}

/// Download one or more Mega files with streaming AES-128-CTR decryption and block-aligned resume.
#[allow(clippy::too_many_arguments)]
pub async fn download_mega<F>(
    url_str: &str,
    selected_items: Option<&[ProbeItem]>,
    base_dir: &Path,
    folder_title: Option<&str>,
    clean_on_stop: bool,
    cancel: Arc<AtomicBool>,
    on_progress: F,
) -> Result<DownloadOutcome, String>
where
    F: Fn(ProgressUpdate) + Send + Sync + 'static,
{
    let (title, items) = match selected_items.filter(|s| !s.is_empty()) {
        Some(sel) => (folder_title.unwrap_or("Mega").to_string(), sel.to_vec()),
        None => {
            let probed = probe_mega(url_str).await?;
            (probed.title, probed.items)
        }
    };

    if items.is_empty() {
        return Err("No downloadable files in Mega link".to_string());
    }

    let total_files = items.len();
    let dest_dir = target_dir_for_job(base_dir, Some(&title), total_files);
    fs::create_dir_all(&dest_dir)
        .await
        .map_err(|e| format!("Failed creating Mega destination folder: {e}"))?;

    let client = build_http_client(None, None, None)?;
    let mut saved_files = Vec::new();
    let mut total_bytes = 0u64;
    let mut skipped_existing = 0usize;

    for (idx, item) in items.iter().enumerate() {
        if cancel.load(Ordering::Relaxed) {
            return Err("Download cancelled".to_string());
        }
        let spec = item
            .meta
            .get("mega_spec")
            .ok_or_else(|| "Missing Mega file spec".to_string())?;

        let parent = match item.subpath.as_deref().filter(|s| !s.trim().is_empty()) {
            Some(sub) => {
                let p = dest_dir.join(sanitize_filename(sub, 80));
                fs::create_dir_all(&p)
                    .await
                    .map_err(|e| format!("Failed creating subfolder: {e}"))?;
                p
            }
            None => dest_dir.clone(),
        };

        let final_path = parent.join(sanitize_filename(&item.title, 140));
        if let Ok(meta) = fs::metadata(&final_path).await {
            if meta.is_file() && meta.len() > 0 {
                if item.size_bytes.map(|s| meta.len() >= s).unwrap_or(true) {
                    skipped_existing += 1;
                    saved_files.push(final_path.to_string_lossy().to_string());
                    on_progress(ProgressUpdate {
                        percent: ((idx + 1) as f32 / total_files as f32) * 100.0,
                        downloaded_bytes: total_bytes,
                        total_bytes: item.size_bytes,
                        speed_bps: None,
                        eta_secs: None,
                        current_file: Some(item.title.clone()),
                        completed_files: idx + 1,
                        total_files,
                        status: format!("{}/{total_files} (skipped)", idx + 1),
                    });
                    continue;
                }
            }
        }

        let part_path = parent.join(format!("{}.part", sanitize_filename(&item.title, 140)));
        let bytes = fetch_one_mega_file(
            &client,
            spec,
            &part_path,
            idx,
            total_files,
            &item.title,
            clean_on_stop,
            &cancel,
            &on_progress,
        )
        .await?;

        fs::rename(&part_path, &final_path)
            .await
            .map_err(|e| format!("Failed finalizing Mega file: {e}"))?;
        total_bytes += bytes;
        saved_files.push(final_path.to_string_lossy().to_string());
    }

    Ok(DownloadOutcome {
        files_saved: saved_files,
        total_bytes,
        destination: dest_dir.to_string_lossy().to_string(),
        skipped_existing,
    })
}

#[allow(clippy::too_many_arguments)]
async fn fetch_one_mega_file<F>(
    client: &reqwest::Client,
    spec: &str,
    part_path: &Path,
    idx: usize,
    total_files: usize,
    display_name: &str,
    clean_on_stop: bool,
    cancel: &AtomicBool,
    on_progress: &F,
) -> Result<u64, String>
where
    F: Fn(ProgressUpdate) + Send + Sync,
{
    let parts: Vec<&str> = spec.splitn(3, '!').collect();
    if parts.len() != 3 {
        return Err(mega_error_message(-2));
    }
    let (folder, node, key_str) = (parts[0], parts[1], parts[2]);
    let raw_key = mega_b64_decode(key_str)?;
    let (aes_key, nonce) = mega_node_key(&raw_key)?;

    let mut cmd = serde_json::Map::new();
    cmd.insert("a".into(), json!("g"));
    cmd.insert("g".into(), json!(1));
    cmd.insert("ssl".into(), json!(1));
    if folder.is_empty() {
        cmd.insert("p".into(), json!(node));
    } else {
        cmd.insert("n".into(), json!(node));
    }

    let info = mega_api(client, Value::Object(cmd), folder).await?;
    let dl_link = match info.get("g").and_then(|v| v.as_str()) {
        Some(l) if !l.is_empty() => l,
        _ => {
            let code = if info.get("tl").is_some() { -17 } else { -9 };
            return Err(mega_error_message(code));
        }
    };
    let size = info.get("s").and_then(|v| v.as_u64()).unwrap_or(0);

    // Block-aligned resume (multiples of 16 bytes)
    let mut have = fs::metadata(part_path).await.map(|m| m.len()).unwrap_or(0);
    have -= have % 16;
    if size > 0 && have >= size {
        return Ok(size);
    }

    let mut file = fs::OpenOptions::new()
        .create(true)
        .write(true)
        .open(part_path)
        .await
        .map_err(|e| format!("Failed opening Mega part file: {e}"))?;
    file.set_len(have)
        .await
        .map_err(|e| format!("Failed truncating part file: {e}"))?;
    file.seek(std::io::SeekFrom::End(0))
        .await
        .map_err(|e| format!("Failed seeking part file: {e}"))?;

    let req_url = if have > 0 {
        format!("{dl_link}/{have}-")
    } else {
        dl_link.to_string()
    };

    let resp = client
        .get(&req_url)
        .send()
        .await
        .map_err(|e| format!("Mega download network error: {e}"))?;
    if resp.status().as_u16() == 509 {
        return Err(mega_error_message(-17));
    }
    if !resp.status().is_success() {
        return Err(format!("Mega returned HTTP {}", resp.status().as_u16()));
    }

    // AES-128-CTR with 128-bit big-endian initial counter = (nonce << 64) + (have / 16)
    let initial_counter: u128 = ((nonce as u128) << 64) + ((have / 16) as u128);
    let iv_bytes = initial_counter.to_be_bytes();
    let mut cipher = Aes128Ctr::new(&aes_key.into(), &iv_bytes.into());

    let mut stream = resp.bytes_stream();
    let mut got = have;
    let started = std::time::Instant::now();
    let mut last_emit = std::time::Instant::now();

    while let Some(chunk_res) = stream.next().await {
        if cancel.load(Ordering::Relaxed) {
            drop(file);
            if clean_on_stop {
                let _ = fs::remove_file(part_path).await;
            }
            return Err("Download cancelled".to_string());
        }
        let chunk = chunk_res.map_err(|e| format!("Mega stream error: {e}"))?;
        let mut buf = chunk.to_vec();
        cipher.apply_keystream(&mut buf);
        file.write_all(&buf)
            .await
            .map_err(|e| format!("Disk write error: {e}"))?;
        got += buf.len() as u64;

        if last_emit.elapsed().as_millis() >= 200 {
            last_emit = std::time::Instant::now();
            let elapsed = started.elapsed().as_secs_f64().max(0.05);
            let session_bytes = got.saturating_sub(have);
            let speed = (session_bytes as f64 / elapsed) as u64;
            let file_frac = if size > 0 {
                (got as f32 / size as f32).min(1.0)
            } else {
                0.0
            };
            let pct = if total_files == 1 {
                file_frac * 100.0
            } else {
                (((idx as f32 + file_frac) / total_files as f32) * 100.0).min(99.5)
            };
            let eta = if size > got && speed > 0 {
                Some((size - got) / speed)
            } else {
                None
            };
            on_progress(ProgressUpdate {
                percent: pct,
                downloaded_bytes: got,
                total_bytes: (size > 0).then_some(size),
                speed_bps: Some(speed),
                eta_secs: eta,
                current_file: Some(display_name.to_string()),
                completed_files: idx,
                total_files,
                status: format!("{pct:.0}%"),
            });
        }
    }

    file.flush()
        .await
        .map_err(|e| format!("Flush error: {e}"))?;

    if size > 0 && got < size {
        return Err(format!(
            "Mega stopped sending after {} of {} bytes — retry to resume",
            got, size
        ));
    }

    Ok(if size > 0 { size } else { got })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_modern_and_legacy_mega_urls() {
        let f = parse_mega_url("https://mega.nz/folder/AbCdEf#MyKey123/folder/Sub1").unwrap();
        assert_eq!(f.kind, MegaKind::Folder);
        assert_eq!(f.id, "AbCdEf");
        assert_eq!(f.key, "MyKey123");
        assert_eq!(f.sub, "Sub1");

        let single = parse_mega_url("https://mega.nz/file/XyZ99#FileKey").unwrap();
        assert_eq!(single.kind, MegaKind::File);
        assert_eq!(single.id, "XyZ99");
        assert_eq!(single.key, "FileKey");

        let legacy = parse_mega_url("https://mega.co.nz/#F!OldId!OldKey").unwrap();
        assert_eq!(legacy.kind, MegaKind::Folder);
        assert_eq!(legacy.id, "OldId");
        assert_eq!(legacy.key, "OldKey");
    }

    #[test]
    fn derives_mega_node_key_and_nonce() {
        let raw = [
            0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07, 0x08, 0x09, 0x0a, 0x0b, 0x0c, 0x0d, 0x0e,
            0x0f, 0x10, 0x11, 0x12, 0x13, 0x14, 0x15, 0x16, 0x17, 0x18, 0x19, 0x1a, 0x1b, 0x1c,
            0x1d, 0x1e, 0x1f, 0x20,
        ];
        let (aes, nonce) = mega_node_key(&raw).unwrap();
        assert_eq!(aes[0], 0x01 ^ 0x11);
        assert_eq!(aes[15], 0x10 ^ 0x20);
        assert_eq!(nonce, 0x1112_1314_1516_1718);
    }
}
