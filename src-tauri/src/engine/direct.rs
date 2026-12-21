use crate::engine::util::{
    build_filename, build_http_client, extension_from_content_type, media_kind_from_ext,
    sanitize_filename, split_name, target_dir_for_job,
};
use crate::engine::{DownloadOutcome, JobExtras, ProbeItem, ProgressUpdate};
use futures_util::StreamExt;
use reqwest::header::{CONTENT_DISPOSITION, CONTENT_LENGTH, CONTENT_TYPE};
use std::collections::BTreeMap;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU64, AtomicUsize, Ordering};
use std::sync::Arc;
use tokio::fs;
use tokio::io::AsyncWriteExt;
use tokio::sync::Semaphore;
use url::Url;

#[derive(Debug, Clone)]
pub struct DirectItem {
    pub url: String,
    pub filename: Option<String>,
    pub subpath: Option<String>,
    pub referer: Option<String>,
    pub size_bytes: Option<u64>,
}

/// Probe a single direct URL via HEAD (falling back to Range: bytes=0-0) to discover filename, extension, and size.
pub async fn probe_direct_url(
    url_str: &str,
    extras: Option<&JobExtras>,
    cookie_header: Option<&str>,
) -> Result<ProbeItem, String> {
    let client = build_http_client(
        extras.and_then(|e| e.user_agent.as_deref()),
        extras.and_then(|e| e.referer.as_deref()),
        cookie_header,
    )?;

    let resp = match client.head(url_str).send().await {
        Ok(r) if r.status().is_success() => Some(r),
        _ => client
            .get(url_str)
            .header("Range", "bytes=0-0")
            .send()
            .await
            .ok(),
    };

    let mut filename = filename_from_url(url_str);
    let mut size_bytes = None;
    let mut ct_ext: Option<&str> = None;

    if let Some(r) = resp {
        if let Some(cd) = r
            .headers()
            .get(CONTENT_DISPOSITION)
            .and_then(|v| v.to_str().ok())
        {
            if let Some(cd_name) = parse_content_disposition_filename(cd) {
                filename = cd_name;
            }
        }
        if let Some(ct) = r.headers().get(CONTENT_TYPE).and_then(|v| v.to_str().ok()) {
            ct_ext = extension_from_content_type(ct);
        }
        size_bytes = r
            .headers()
            .get("content-range")
            .and_then(|v| v.to_str().ok())
            .and_then(|s| s.rsplit('/').next())
            .and_then(|n| n.trim().parse::<u64>().ok())
            .or_else(|| {
                r.headers()
                    .get(CONTENT_LENGTH)
                    .and_then(|v| v.to_str().ok())
                    .and_then(|n| n.trim().parse::<u64>().ok())
            });
    }

    let (stem, existing_ext) = split_name(&filename, ct_ext.unwrap_or(""));
    let ext = if existing_ext.is_empty() {
        ct_ext.unwrap_or("bin").to_string()
    } else {
        existing_ext
    };
    let final_name = build_filename(&stem, &ext);
    let kind = media_kind_from_ext(&ext);

    Ok(ProbeItem {
        id: url_str.to_string(),
        title: final_name,
        url: url_str.to_string(),
        thumb: if matches!(
            kind,
            crate::engine::MediaKind::Image | crate::engine::MediaKind::Gif
        ) {
            Some(url_str.to_string())
        } else {
            extras.and_then(|e| e.thumb.clone())
        },
        ext,
        kind,
        size_bytes,
        duration_secs: None,
        width: None,
        height: None,
        source: "direct".to_string(),
        subpath: None,
        meta: BTreeMap::new(),
    })
}

/// Download one or many direct URLs concurrently with atomic `.ytgrab.tmp` writes,
/// existing-file skip, folder rule (1 file loose, 2+ in subfolder), and cancellation.
pub async fn download_batch<F>(
    items: Vec<DirectItem>,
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
    if items.is_empty() {
        return Err("No downloadable files found".to_string());
    }

    let total_files = items.len();
    let dest_dir = target_dir_for_job(base_dir, folder_title, total_files);
    fs::create_dir_all(&dest_dir)
        .await
        .map_err(|e| format!("Failed to create destination folder: {e}"))?;

    let client = build_http_client(
        extras.and_then(|e| e.user_agent.as_deref()),
        extras.and_then(|e| e.referer.as_deref()),
        cookie_header.as_deref(),
    )?;

    let sem = Arc::new(Semaphore::new(concurrency.clamp(1, 8)));
    let on_progress = Arc::new(on_progress);
    let completed = Arc::new(AtomicUsize::new(0));
    let skipped = Arc::new(AtomicUsize::new(0));
    let total_downloaded = Arc::new(AtomicU64::new(0));
    let saved_files = Arc::new(tokio::sync::Mutex::new(Vec::<String>::new()));

    let mut handles = Vec::with_capacity(total_files);

    for (idx, item) in items.into_iter().enumerate() {
        let permit = sem
            .clone()
            .acquire_owned()
            .await
            .map_err(|_| "Download semaphore closed".to_string())?;

        if cancel.load(Ordering::Relaxed) {
            return Err("Download cancelled".to_string());
        }

        let client = client.clone();
        let dest_dir = dest_dir.clone();
        let cancel = Arc::clone(&cancel);
        let on_progress = Arc::clone(&on_progress);
        let completed = Arc::clone(&completed);
        let skipped = Arc::clone(&skipped);
        let total_downloaded = Arc::clone(&total_downloaded);
        let saved_files = Arc::clone(&saved_files);

        handles.push(tokio::spawn(async move {
            let _permit = permit;
            if cancel.load(Ordering::Relaxed) {
                return Err("Download cancelled".to_string());
            }

            let res = download_single_item(
                &client,
                &item,
                idx,
                total_files,
                &dest_dir,
                clean_on_stop,
                &cancel,
                &total_downloaded,
                &completed,
                &on_progress,
            )
            .await?;

            match res {
                SingleResult::Downloaded { path, bytes } => {
                    let done = completed.fetch_add(1, Ordering::Relaxed) + 1;
                    saved_files
                        .lock()
                        .await
                        .push(path.to_string_lossy().to_string());
                    on_progress(ProgressUpdate {
                        percent: (done as f32 / total_files as f32) * 100.0,
                        downloaded_bytes: total_downloaded.load(Ordering::Relaxed),
                        total_bytes: None,
                        speed_bps: None,
                        eta_secs: None,
                        current_file: path.file_name().map(|n| n.to_string_lossy().to_string()),
                        completed_files: done,
                        total_files,
                        status: format!("{done}/{total_files}"),
                    });
                    let _ = bytes;
                }
                SingleResult::Skipped { path } => {
                    skipped.fetch_add(1, Ordering::Relaxed);
                    let done = completed.fetch_add(1, Ordering::Relaxed) + 1;
                    saved_files
                        .lock()
                        .await
                        .push(path.to_string_lossy().to_string());
                    on_progress(ProgressUpdate {
                        percent: (done as f32 / total_files as f32) * 100.0,
                        downloaded_bytes: total_downloaded.load(Ordering::Relaxed),
                        total_bytes: None,
                        speed_bps: None,
                        eta_secs: None,
                        current_file: path.file_name().map(|n| n.to_string_lossy().to_string()),
                        completed_files: done,
                        total_files,
                        status: format!("{done}/{total_files} (skipped)"),
                    });
                }
            }
            Ok::<(), String>(())
        }));
    }

    let mut first_err: Option<String> = None;
    for handle in handles {
        match handle.await {
            Ok(Ok(())) => {}
            Ok(Err(e)) => {
                if first_err.is_none() {
                    first_err = Some(e);
                }
            }
            Err(e) => {
                if first_err.is_none() {
                    first_err = Some(format!("Worker panicked: {e}"));
                }
            }
        }
    }

    if cancel.load(Ordering::Relaxed) {
        return Err("Download cancelled".to_string());
    }

    let files = saved_files.lock().await.clone();
    if files.is_empty() {
        return Err(first_err.unwrap_or_else(|| "All downloads failed".to_string()));
    }

    Ok(DownloadOutcome {
        files_saved: files,
        total_bytes: total_downloaded.load(Ordering::Relaxed),
        destination: dest_dir.to_string_lossy().to_string(),
        skipped_existing: skipped.load(Ordering::Relaxed),
    })
}

enum SingleResult {
    Downloaded { path: PathBuf, bytes: u64 },
    Skipped { path: PathBuf },
}

#[allow(clippy::too_many_arguments)]
async fn download_single_item<F>(
    client: &reqwest::Client,
    item: &DirectItem,
    idx: usize,
    total_files: usize,
    dest_dir: &Path,
    clean_on_stop: bool,
    cancel: &AtomicBool,
    total_downloaded: &AtomicU64,
    completed: &AtomicUsize,
    on_progress: &Arc<F>,
) -> Result<SingleResult, String>
where
    F: Fn(ProgressUpdate) + Send + Sync + 'static,
{
    let mut req = client.get(&item.url);
    if let Some(ref_val) = item.referer.as_deref().filter(|s| !s.is_empty()) {
        req = req.header("Referer", ref_val);
    }

    let resp = req
        .send()
        .await
        .map_err(|e| format!("Network error fetching {}: {e}", item.url))?;

    if !resp.status().is_success() {
        return Err(format!(
            "HTTP {} while fetching {}",
            resp.status().as_u16(),
            item.url
        ));
    }

    let ct_ext = resp
        .headers()
        .get(CONTENT_TYPE)
        .and_then(|v| v.to_str().ok())
        .and_then(extension_from_content_type);
    let cd_name = resp
        .headers()
        .get(CONTENT_DISPOSITION)
        .and_then(|v| v.to_str().ok())
        .and_then(parse_content_disposition_filename);
    let content_len = resp.content_length().or(item.size_bytes);

    let raw_name = item
        .filename
        .clone()
        .or(cd_name)
        .unwrap_or_else(|| filename_from_url(&item.url));
    let (stem, existing_ext) = split_name(&raw_name, ct_ext.unwrap_or(""));
    let ext = if existing_ext.is_empty() {
        ct_ext.unwrap_or("bin").to_string()
    } else {
        existing_ext
    };
    let safe_name = if total_files > 1 && stem == "download" {
        build_filename(&format!("file_{:03}", idx + 1), &ext)
    } else {
        build_filename(&stem, &ext)
    };

    let target_parent = match item.subpath.as_deref().filter(|s| !s.trim().is_empty()) {
        Some(sub) => {
            let p = dest_dir.join(sanitize_filename(sub, 80));
            fs::create_dir_all(&p)
                .await
                .map_err(|e| format!("Failed creating subfolder: {e}"))?;
            p
        }
        None => dest_dir.to_path_buf(),
    };

    let final_path = target_parent.join(&safe_name);
    if let Ok(meta) = fs::metadata(&final_path).await {
        if meta.is_file() && meta.len() > 0 {
            if content_len.map(|cl| meta.len() >= cl).unwrap_or(true) {
                return Ok(SingleResult::Skipped { path: final_path });
            }
        }
    }

    let tmp_path = target_parent.join(format!("{safe_name}.ytgrab.tmp"));
    let mut file = fs::File::create(&tmp_path)
        .await
        .map_err(|e| format!("Failed to create temp file: {e}"))?;

    let mut stream = resp.bytes_stream();
    let mut file_bytes: u64 = 0;
    let started = std::time::Instant::now();
    let mut last_emit = std::time::Instant::now();

    while let Some(chunk_res) = stream.next().await {
        if cancel.load(Ordering::Relaxed) {
            drop(file);
            if clean_on_stop {
                let _ = fs::remove_file(&tmp_path).await;
            }
            return Err("Download cancelled".to_string());
        }
        let chunk = chunk_res.map_err(|e| format!("Stream read error: {e}"))?;
        file.write_all(&chunk)
            .await
            .map_err(|e| format!("Disk write error: {e}"))?;
        let n = chunk.len() as u64;
        file_bytes += n;
        let global_bytes = total_downloaded.fetch_add(n, Ordering::Relaxed) + n;

        if last_emit.elapsed().as_millis() >= 200 {
            last_emit = std::time::Instant::now();
            let elapsed = started.elapsed().as_secs_f64().max(0.05);
            let speed = (file_bytes as f64 / elapsed) as u64;
            let done_files = completed.load(Ordering::Relaxed);
            let pct = if total_files == 1 {
                content_len
                    .filter(|&t| t > 0)
                    .map(|t| ((file_bytes as f32 / t as f32) * 100.0).min(100.0))
                    .unwrap_or(0.0)
            } else {
                let file_frac = content_len
                    .filter(|&t| t > 0)
                    .map(|t| (file_bytes as f32 / t as f32).min(1.0))
                    .unwrap_or(0.5);
                (((done_files as f32 + file_frac) / total_files as f32) * 100.0).min(99.5)
            };
            let eta = content_len
                .and_then(|t| t.checked_sub(file_bytes))
                .and_then(|rem| (speed > 0).then_some(rem / speed));
            on_progress(ProgressUpdate {
                percent: pct,
                downloaded_bytes: global_bytes,
                total_bytes: content_len,
                speed_bps: Some(speed),
                eta_secs: eta,
                current_file: Some(safe_name.clone()),
                completed_files: done_files,
                total_files,
                status: if total_files == 1 {
                    format!("{:.0}%", pct)
                } else {
                    format!("{}/{total_files}", done_files + 1)
                },
            });
        }
    }

    file.flush()
        .await
        .map_err(|e| format!("Flush error: {e}"))?;
    drop(file);

    fs::rename(&tmp_path, &final_path).await.map_err(|e| {
        let _ = std::fs::remove_file(&tmp_path);
        format!("Failed finalizing file: {e}")
    })?;

    Ok(SingleResult::Downloaded {
        path: final_path,
        bytes: file_bytes,
    })
}

pub fn filename_from_url(url_str: &str) -> String {
    Url::parse(url_str)
        .ok()
        .and_then(|u| {
            u.path_segments()
                .and_then(|segs| segs.filter(|s| !s.is_empty()).last())
                .map(|s| percent_decode_basic(s))
        })
        .filter(|s| !s.is_empty())
        .unwrap_or_else(|| "download".to_string())
}

fn percent_decode_basic(s: &str) -> String {
    let bytes = s.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == b'%' && i + 2 < bytes.len() {
            if let Ok(hex) = std::str::from_utf8(&bytes[i + 1..i + 3]) {
                if let Ok(val) = u8::from_str_radix(hex, 16) {
                    out.push(val);
                    i += 3;
                    continue;
                }
            }
        }
        out.push(bytes[i]);
        i += 1;
    }
    String::from_utf8_lossy(&out).to_string()
}

fn parse_content_disposition_filename(header: &str) -> Option<String> {
    for part in header.split(';') {
        let trimmed = part.trim();
        if let Some(rest) = trimmed.strip_prefix("filename*=") {
            let clean = rest
                .split("''")
                .last()
                .unwrap_or(rest)
                .trim_matches('"');
            if !clean.is_empty() {
                return Some(percent_decode_basic(clean));
            }
        } else if let Some(rest) = trimmed.strip_prefix("filename=") {
            let clean = rest.trim_matches('"').trim();
            if !clean.is_empty() {
                return Some(clean.to_string());
            }
        }
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;
    use axum::routing::get;
    use axum::Router;
    use tokio::net::TcpListener;

    #[tokio::test]
    async fn e2e_direct_batch_downloads_into_subfolder_and_skips_existing() {
        let app = Router::new()
            .route("/a.jpg", get(|| async { ([(CONTENT_TYPE, "image/jpeg")], b"IMG-A-BYTES".to_vec()) }))
            .route("/b.png", get(|| async { ([(CONTENT_TYPE, "image/png")], b"IMG-B-BYTES".to_vec()) }));

        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        let server = tokio::spawn(async move {
            let _ = axum::serve(listener, app).await;
        });

        let nanos = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let base_dir = std::env::temp_dir().join(format!("ytgrab-direct-e2e-{nanos}"));
        std::fs::create_dir_all(&base_dir).unwrap();

        let items = vec![
            DirectItem {
                url: format!("http://{addr}/a.jpg"),
                filename: None,
                subpath: None,
                referer: None,
                size_bytes: None,
            },
            DirectItem {
                url: format!("http://{addr}/b.png"),
                filename: None,
                subpath: None,
                referer: None,
                size_bytes: None,
            },
        ];

        // First run: downloads both into subfolder "My Gallery"
        let out1 = download_batch(
            items.clone(),
            &base_dir,
            Some("My Gallery"),
            None,
            None,
            2,
            true,
            Arc::new(AtomicBool::new(false)),
            |_| {},
        )
        .await
        .unwrap();
        assert_eq!(out1.files_saved.len(), 2);
        assert_eq!(out1.skipped_existing, 0);
        let sub = base_dir.join("My Gallery");
        assert_eq!(std::fs::read(sub.join("a.jpg")).unwrap(), b"IMG-A-BYTES");
        assert_eq!(std::fs::read(sub.join("b.png")).unwrap(), b"IMG-B-BYTES");

        // Second run: skips both already-saved files cleanly
        let out2 = download_batch(
            items,
            &base_dir,
            Some("My Gallery"),
            None,
            None,
            2,
            true,
            Arc::new(AtomicBool::new(false)),
            |_| {},
        )
        .await
        .unwrap();
        assert_eq!(out2.skipped_existing, 2);

        server.abort();
        let _ = std::fs::remove_dir_all(&base_dir);
    }
}
