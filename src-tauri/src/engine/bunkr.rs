use crate::engine::direct::{download_batch, DirectItem};
use crate::engine::router::RouteKind;
use crate::engine::util::{
    build_http_client, media_kind_from_ext, sanitize_filename, split_name, unescape_html,
};
use crate::engine::{DownloadOutcome, JobExtras, ProbeItem, ProbeResult, ProgressUpdate};
use regex::Regex;
use serde_json::json;
use std::collections::BTreeMap;
use std::path::Path;
use std::sync::atomic::AtomicBool;
use std::sync::{Arc, OnceLock};

pub const BUNKR_ROOT: &str = "https://bunkr.cr";
const BUNKR_API: &str = "https://dl.bunkr.cr/api/_001_v2";
const BUNKR_SIGN: &str = "https://glb-apisign.cdn.cr/sign";
const BUNKR_LEGACY_HOSTS: &[&str] = &[
    "bunkr.ax",
    "bunkr.cat",
    "bunkr.ru",
    "bunkrr.ru",
    "bunkr.su",
    "bunkrr.su",
    "bunkr.la",
    "bunkr.is",
    "bunkr.to",
];

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum BunkrKind {
    Album,
    File,
}

fn album_rx() -> &'static Regex {
    static RX: OnceLock<Regex> = OnceLock::new();
    RX.get_or_init(|| {
        Regex::new(r"(?i)^https?://(?:app\.)?(?P<host>bunkr+\.[a-z]{2,10})/a/(?P<id>[\w-]+)")
            .unwrap()
    })
}

fn file_rx() -> &'static Regex {
    static RX: OnceLock<Regex> = OnceLock::new();
    RX.get_or_init(|| {
        Regex::new(
            r"(?i)^https?://(?:(?:app\.)?(?P<host>bunkr+\.[a-z]{2,10})/[fvid]/(?P<id>[\w.-]+)|(?:dl|get)\.bunkr+\.[a-z]{2,10}/file/(?P<num>\d+))",
        )
        .unwrap()
    })
}

pub fn classify_bunkr(url: &str) -> Option<BunkrKind> {
    let u = url.trim();
    if album_rx().is_match(u) {
        Some(BunkrKind::Album)
    } else if file_rx().is_match(u) {
        Some(BunkrKind::File)
    } else {
        None
    }
}

fn bunkr_root(host: Option<&str>) -> String {
    let h = host.unwrap_or("").to_ascii_lowercase();
    if h.is_empty() || BUNKR_LEGACY_HOSTS.contains(&h.as_str()) {
        BUNKR_ROOT.to_string()
    } else {
        format!("https://{h}")
    }
}

fn extract_og_title(page: &str) -> String {
    static OG_RX: OnceLock<Regex> = OnceLock::new();
    static H1_RX: OnceLock<Regex> = OnceLock::new();
    let og = OG_RX.get_or_init(|| Regex::new(r#"property="og:title"\s+content="([^"]*)""#).unwrap());
    let h1 = H1_RX.get_or_init(|| Regex::new(r"(?i)<h1[^>]*>([^<]+)</h1>").unwrap());

    let raw = og
        .captures(page)
        .and_then(|c| c.get(1))
        .or_else(|| h1.captures(page).and_then(|c| c.get(1)))
        .map(|m| m.as_str())
        .unwrap_or("");
    unescape_html(raw)
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
}

#[derive(Debug, Clone)]
struct BunkrRawItem {
    id: Option<u64>,
    slug: String,
    name: String,
    ext: String,
    size: Option<u64>,
    thumb: String,
}

fn parse_album_items(page: &str) -> Vec<BunkrRawItem> {
    let Some((_, rest)) = page.split_once("window.albumFiles = [") else {
        return Vec::new();
    };
    let body = rest.split("</script>").next().unwrap_or(rest);

    static BLOCK_RX: OnceLock<Regex> = OnceLock::new();
    let block_rx = BLOCK_RX.get_or_init(|| Regex::new(r"(?s)\{(.*?)\n\s*\}").unwrap());

    let mut out = Vec::new();
    for cap in block_rx.captures_iter(body) {
        let block = cap.get(1).map(|m| m.as_str()).unwrap_or("");
        let id = extract_js_num(block, "id");
        let slug = extract_js_str(block, "slug");
        if id.is_none() && slug.is_empty() {
            continue;
        }
        let original = extract_js_str(block, "original");
        let stored_name = extract_js_str(block, "name");
        let name = if !original.is_empty() {
            original
        } else {
            stored_name.clone()
        };
        let ext = split_name(&stored_name, "").1;
        let size = extract_js_num(block, "size");
        let thumb = extract_js_str(block, "thumbnail");
        out.push(BunkrRawItem {
            id,
            slug,
            name,
            ext,
            size,
            thumb,
        });
    }
    out
}

fn extract_js_num(block: &str, key: &str) -> Option<u64> {
    let pat = format!(r"\b{key}:\s*(\d+)");
    let rx = Regex::new(&pat).ok()?;
    rx.captures(block)?
        .get(1)?
        .as_str()
        .parse::<u64>()
        .ok()
}

fn extract_js_str(block: &str, key: &str) -> String {
    let pat = format!(r#"\b{key}:\s*("(?:[^"\\]|\\.)*")"#);
    let Ok(rx) = Regex::new(&pat) else {
        return String::new();
    };
    let Some(raw) = rx.captures(block).and_then(|c| c.get(1)).map(|m| m.as_str()) else {
        return String::new();
    };
    let fixed = raw.replace("\\'", "'");
    serde_json::from_str::<String>(&fixed)
        .unwrap_or_else(|_| raw.trim_matches('"').to_string())
}

fn parse_file_page(page: &str) -> (String, String, String) {
    static ID1: OnceLock<Regex> = OnceLock::new();
    static ID2: OnceLock<Regex> = OnceLock::new();
    static IMG: OnceLock<Regex> = OnceLock::new();

    let id = ID1
        .get_or_init(|| Regex::new(r#"data-file-id="(\d+)""#).unwrap())
        .captures(page)
        .and_then(|c| c.get(1))
        .or_else(|| {
            ID2.get_or_init(|| Regex::new(r"/file/(\d+)").unwrap())
                .captures(page)
                .and_then(|c| c.get(1))
        })
        .map(|m| m.as_str().to_string())
        .unwrap_or_default();

    let name = extract_og_title(page);
    let thumb = IMG
        .get_or_init(|| Regex::new(r#"property="og:image"\s+content="([^"]*)""#).unwrap())
        .captures(page)
        .and_then(|c| c.get(1))
        .map(|m| unescape_html(m.as_str()))
        .unwrap_or_default();

    (id, name, thumb)
}

/// Request a signed Bunkr CDN download URL for a numeric `file_id`.
pub async fn sign_bunkr_file(
    client: &reqwest::Client,
    file_id: &str,
    preferred_name: &str,
) -> Result<(String, String), String> {
    let meta: serde_json::Value = client
        .post(BUNKR_API)
        .header("Referer", "https://dl.bunkr.cr/")
        .header("Origin", "https://dl.bunkr.cr")
        .json(&json!({ "id": file_id }))
        .send()
        .await
        .map_err(|e| format!("Bunkr API error: {e}"))?
        .json()
        .await
        .map_err(|e| format!("Invalid Bunkr API JSON: {e}"))?;

    let base = meta
        .get("mediafiles")
        .and_then(|v| v.as_str())
        .unwrap_or("");
    let path = meta.get("path").and_then(|v| v.as_str()).unwrap_or("");
    if !base.starts_with("http") || !path.starts_with('/') {
        return Err("Bunkr doesn't know where this file is — it was probably deleted".to_string());
    }

    let sign_url = format!("{BUNKR_SIGN}?path={}", urlencoding_path(path, false));
    let sign: serde_json::Value = client
        .get(&sign_url)
        .header("Referer", "https://dl.bunkr.cr/")
        .send()
        .await
        .map_err(|e| format!("Bunkr sign error: {e}"))?
        .json()
        .await
        .map_err(|e| format!("Invalid Bunkr sign JSON: {e}"))?;

    let token = sign.get("token").and_then(|v| v.as_str()).unwrap_or("");
    if token.is_empty() {
        return Err("Bunkr wouldn't sign the download link".to_string());
    }
    let ex = sign
        .get("ex")
        .and_then(|v| v.as_str())
        .map(|s| s.to_string())
        .or_else(|| sign.get("ex").and_then(|v| v.as_i64()).map(|n| n.to_string()))
        .unwrap_or_default();

    let original = meta
        .get("original")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .to_string();

    let mut url = format!(
        "{}{}?token={}&ex={}",
        base.trim_end_matches('/'),
        urlencoding_path(path, true),
        urlencoding_path(token, false),
        urlencoding_path(&ex, false),
    );
    let dl_name = if !preferred_name.is_empty() {
        preferred_name
    } else {
        &original
    };
    if !dl_name.is_empty() {
        url.push_str("&n=");
        url.push_str(&urlencoding_path(dl_name, false));
    }

    // Verify Bunkr storage isn't redirecting to a maintenance placeholder video.
    check_not_maintenance(client, &url).await?;

    Ok((url, original))
}

async fn check_not_maintenance(client: &reqwest::Client, url: &str) -> Result<(), String> {
    static MAINT_RX: OnceLock<Regex> = OnceLock::new();
    let rx = MAINT_RX
        .get_or_init(|| Regex::new(r"(?i)/maint(?:enance)?[\w-]*\.mp4$").unwrap());

    if let Ok(resp) = client
        .get(url)
        .header("Range", "bytes=0-0")
        .header("Referer", format!("{BUNKR_ROOT}/"))
        .send()
        .await
    {
        let final_path = resp.url().path();
        if rx.is_match(final_path) {
            return Err("Bunkr's file server is in maintenance — try again later".to_string());
        }
    }
    Ok(())
}

fn urlencoding_path(input: &str, keep_slash: bool) -> String {
    let mut out = String::with_capacity(input.len());
    for b in input.bytes() {
        let safe = b.is_ascii_alphanumeric()
            || matches!(b, b'-' | b'_' | b'.' | b'~')
            || (keep_slash && b == b'/');
        if safe {
            out.push(b as char);
        } else {
            out.push_str(&format!("%{:02X}", b));
        }
    }
    out
}

/// Probe a Bunkr album or file URL into a `ProbeResult`.
pub async fn probe_bunkr(
    url_str: &str,
    extras: Option<&JobExtras>,
    cookie_header: Option<&str>,
) -> Result<ProbeResult, String> {
    let client = build_http_client(
        extras.and_then(|e| e.user_agent.as_deref()),
        Some(&format!("{BUNKR_ROOT}/")),
        cookie_header,
    )?;

    if let Some(cap) = album_rx().captures(url_str.trim()) {
        let root = bunkr_root(cap.name("host").map(|m| m.as_str()));
        let album_id = cap.name("id").map(|m| m.as_str()).unwrap_or("");
        let fetch_url = format!("{root}/a/{album_id}?advanced=1");
        let page = client
            .get(&fetch_url)
            .send()
            .await
            .map_err(|e| format!("Failed fetching Bunkr album: {e}"))?
            .text()
            .await
            .map_err(|e| format!("Failed reading Bunkr album page: {e}"))?;

        let title = {
            let t = extract_og_title(&page);
            if t.is_empty() {
                format!("Bunkr {album_id}")
            } else {
                t
            }
        };
        let raw_items = parse_album_items(&page);
        if raw_items.is_empty() {
            return Err("No files found in Bunkr album".to_string());
        }

        let items: Vec<ProbeItem> = raw_items
            .into_iter()
            .enumerate()
            .map(|(i, it)| {
                let mut meta = BTreeMap::new();
                if let Some(fid) = it.id {
                    meta.insert("bunkr_id".to_string(), fid.to_string());
                }
                if !it.slug.is_empty() {
                    meta.insert("bunkr_slug".to_string(), it.slug.clone());
                }
                let ext = if it.ext.is_empty() {
                    split_name(&it.name, "bin").1
                } else {
                    it.ext.clone()
                };
                let page_url = if !it.slug.is_empty() {
                    format!("{root}/f/{}", it.slug)
                } else if let Some(fid) = it.id {
                    format!("https://dl.bunkr.cr/file/{fid}")
                } else {
                    url_str.to_string()
                };
                ProbeItem {
                    id: it
                        .id
                        .map(|n| n.to_string())
                        .unwrap_or_else(|| format!("bunkr-{}", i + 1)),
                    title: sanitize_filename(&it.name, 140),
                    url: page_url,
                    thumb: (!it.thumb.is_empty()).then_some(it.thumb),
                    kind: media_kind_from_ext(&ext),
                    ext,
                    size_bytes: it.size,
                    duration_secs: None,
                    width: None,
                    height: None,
                    source: "bunkr".to_string(),
                    subpath: None,
                    meta,
                }
            })
            .collect();

        let thumb = items.first().and_then(|i| i.thumb.clone());
        return Ok(ProbeResult {
            url: url_str.to_string(),
            route: RouteKind::BunkrAlbum,
            title,
            author: None,
            thumb,
            is_collection: items.len() > 1,
            items,
        });
    }

    if let Some(cap) = file_rx().captures(url_str.trim()) {
        let mut file_id = cap
            .name("num")
            .map(|m| m.as_str().to_string())
            .unwrap_or_default();
        let mut name = String::new();
        let mut thumb = String::new();

        if file_id.is_empty() {
            let root = bunkr_root(cap.name("host").map(|m| m.as_str()));
            let slug = cap.name("id").map(|m| m.as_str()).unwrap_or("");
            let page_url = format!("{root}/f/{slug}");
            let page = client
                .get(&page_url)
                .send()
                .await
                .map_err(|e| format!("Failed fetching Bunkr file page: {e}"))?
                .text()
                .await
                .map_err(|e| format!("Failed reading Bunkr file page: {e}"))?;
            let (fid, fname, fthumb) = parse_file_page(&page);
            file_id = fid;
            name = fname;
            thumb = fthumb;
        }

        if file_id.is_empty() {
            return Err("Could not find Bunkr file ID on page".to_string());
        }

        let mut meta = BTreeMap::new();
        meta.insert("bunkr_id".to_string(), file_id.clone());
        let title = if name.is_empty() {
            format!("bunkr_{file_id}")
        } else {
            sanitize_filename(&name, 140)
        };
        let ext = split_name(&title, "bin").1;

        return Ok(ProbeResult {
            url: url_str.to_string(),
            route: RouteKind::BunkrFile,
            title: title.clone(),
            author: None,
            thumb: (!thumb.is_empty()).then_some(thumb.clone()),
            is_collection: false,
            items: vec![ProbeItem {
                id: file_id,
                title,
                url: url_str.to_string(),
                thumb: (!thumb.is_empty()).then_some(thumb),
                kind: media_kind_from_ext(&ext),
                ext,
                size_bytes: None,
                duration_secs: None,
                width: None,
                height: None,
                source: "bunkr".to_string(),
                subpath: None,
                meta,
            }],
        });
    }

    Err("Not a valid Bunkr URL".to_string())
}

/// Download a Bunkr album or file (reusing Picker `selected_items` when provided).
#[allow(clippy::too_many_arguments)]
pub async fn download_bunkr<F>(
    url_str: &str,
    selected_items: Option<&[ProbeItem]>,
    base_dir: &Path,
    folder_title: Option<&str>,
    extras: Option<&JobExtras>,
    cookie_header: Option<String>,
    concurrency: usize,
    clean_on_stop: bool,
    cancel: Arc<AtomicBool>,
    on_progress: F,
) -> Result<DownloadOutcome, String>
where
    F: Fn(ProgressUpdate) + Send + Sync + 'static,
{
    let (title, items) = match selected_items.filter(|s| !s.is_empty()) {
        Some(sel) => (
            folder_title.unwrap_or("Bunkr Album").to_string(),
            sel.to_vec(),
        ),
        None => {
            let probed = probe_bunkr(url_str, extras, cookie_header.as_deref()).await?;
            (probed.title, probed.items)
        }
    };

    let client = build_http_client(
        extras.and_then(|e| e.user_agent.as_deref()),
        Some(&format!("{BUNKR_ROOT}/")),
        cookie_header.as_deref(),
    )?;

    let mut direct_items = Vec::with_capacity(items.len());
    for item in &items {
        let mut fid = item.meta.get("bunkr_id").cloned().unwrap_or_default();
        if fid.is_empty() {
            if let Ok(page) = client.get(&item.url).send().await {
                if let Ok(text) = page.text().await {
                    fid = parse_file_page(&text).0;
                }
            }
        }
        if fid.is_empty() {
            continue;
        }
        if let Ok((signed_url, orig_name)) = sign_bunkr_file(&client, &fid, &item.title).await {
            let final_name = if !item.title.is_empty() {
                item.title.clone()
            } else if !orig_name.is_empty() {
                orig_name
            } else {
                format!("bunkr_{fid}")
            };
            direct_items.push(DirectItem {
                url: signed_url,
                filename: Some(final_name),
                subpath: item.subpath.clone(),
                referer: Some(format!("{BUNKR_ROOT}/")),
                size_bytes: item.size_bytes,
            });
        }
    }

    if direct_items.is_empty() {
        return Err("Bunkr returned no downloadable signed links".to_string());
    }

    download_batch(
        direct_items,
        base_dir,
        Some(&title),
        extras,
        cookie_header,
        concurrency.min(3),
        clean_on_stop,
        cancel,
        on_progress,
    )
    .await
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_bunkr_urls_and_legacy_hosts() {
        assert_eq!(classify_bunkr("https://bunkr.cr/a/abc-123"), Some(BunkrKind::Album));
        assert_eq!(classify_bunkr("https://bunkr.si/f/test.mp4"), Some(BunkrKind::File));
        assert_eq!(classify_bunkr("https://dl.bunkr.cr/file/998123"), Some(BunkrKind::File));
        assert_eq!(classify_bunkr("https://example.com/a/123"), None);
        assert_eq!(bunkr_root(Some("bunkr.ax")), BUNKR_ROOT);
        assert_eq!(bunkr_root(Some("bunkr.si")), "https://bunkr.si");
    }
}
