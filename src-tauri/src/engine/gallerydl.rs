use crate::config::AppConfig;
use crate::engine::direct::{download_batch, DirectItem};
use crate::engine::router::{is_instagram_url, RouteKind};
use crate::engine::util::{folder_name_from_url, media_kind_from_ext, sanitize_filename, target_dir_for_job};
use crate::engine::ytdlp::kill_child_tree;
use crate::engine::{DownloadOutcome, JobExtras, ProbeItem, ProbeResult, ProgressUpdate};
use crate::engines::EngineManager;
use std::collections::BTreeMap;
use std::path::Path;
use std::process::Stdio;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use tokio::io::{AsyncBufReadExt, BufReader};
use tokio::process::Command;

#[cfg(target_os = "windows")]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

/// Probe a gallery / social / image album URL via `gallery-dl --dump-json`.
/// For Instagram, adds a polite request delay to avoid rate limits.
pub async fn probe_gallerydl(
    engines: &EngineManager,
    url: &str,
    extras: Option<&JobExtras>,
    cookie_file: Option<&Path>,
    cfg: &AppConfig,
) -> Result<ProbeResult, String> {
    let gdl = engines
        .resolve("gallery-dl")
        .ok_or_else(|| "gallery-dl is not installed".to_string())?;

    let mut cmd = Command::new(&gdl.path);
    cmd.args(["--dump-json", "--no-download"]);
    apply_gallerydl_args(&mut cmd, url, extras, cookie_file, cfg);
    cmd.arg(url);
    cmd.stdout(Stdio::piped()).stderr(Stdio::piped());
    #[cfg(target_os = "windows")]
    cmd.creation_flags(CREATE_NO_WINDOW);

    let out = cmd
        .output()
        .await
        .map_err(|e| format!("Failed launching gallery-dl: {e}"))?;

    if !out.status.success() && out.stdout.is_empty() {
        let stderr = String::from_utf8_lossy(&out.stderr).trim().to_string();
        return Err(if stderr.is_empty() {
            "gallery-dl could not read this link".to_string()
        } else {
            stderr
        });
    }

    let raw = String::from_utf8_lossy(&out.stdout);
    let parsed: serde_json::Value =
        serde_json::from_str(&raw).map_err(|e| format!("Invalid gallery-dl JSON: {e}"))?;

    let mut items = Vec::new();
    let mut folder_title = extras
        .and_then(|e| e.title.clone())
        .filter(|s| !s.trim().is_empty())
        .unwrap_or_else(|| folder_name_from_url(url));
    let mut author: Option<String> = None;

    if let Some(arr) = parsed.as_array() {
        for entry in arr {
            let Some(tuple) = entry.as_array() else {
                continue;
            };
            let code = tuple.first().and_then(|v| v.as_i64()).unwrap_or(0);
            if code == 2 {
                // Directory / metadata tuple: [2, {metadata}]
                if let Some(meta) = tuple.get(1).and_then(|v| v.as_object()) {
                    if let Some(t) = meta
                        .get("title")
                        .or_else(|| meta.get("album_name"))
                        .or_else(|| meta.get("username"))
                        .and_then(|v| v.as_str())
                        .filter(|s| !s.trim().is_empty())
                    {
                        folder_title = t.to_string();
                    }
                    if author.is_none() {
                        author = meta
                            .get("username")
                            .or_else(|| meta.get("author"))
                            .and_then(|v| v.as_str())
                            .map(|s| s.to_string());
                    }
                }
            } else if code == 3 {
                // Media URL tuple: [3, "https://...", {metadata}]
                let Some(media_url) = tuple.get(1).and_then(|v| v.as_str()) else {
                    continue;
                };
                if !media_url.starts_with("http") {
                    continue;
                }
                let meta = tuple.get(2).and_then(|v| v.as_object());
                let ext = meta
                    .and_then(|m| m.get("extension"))
                    .and_then(|v| v.as_str())
                    .map(|s| s.to_ascii_lowercase())
                    .unwrap_or_else(|| {
                        crate::engine::util::split_name(
                            &crate::engine::direct::filename_from_url(media_url),
                            "jpg",
                        )
                        .1
                    });
                let filename = meta
                    .and_then(|m| m.get("filename"))
                    .and_then(|v| v.as_str())
                    .map(|f| {
                        if ext.is_empty() {
                            f.to_string()
                        } else {
                            format!("{f}.{ext}")
                        }
                    })
                    .unwrap_or_else(|| crate::engine::direct::filename_from_url(media_url));
                let kind = media_kind_from_ext(&ext);
                let width = meta
                    .and_then(|m| m.get("width"))
                    .and_then(|v| v.as_u64())
                    .map(|n| n as u32);
                let height = meta
                    .and_then(|m| m.get("height"))
                    .and_then(|v| v.as_u64())
                    .map(|n| n as u32);

                items.push(ProbeItem {
                    id: format!("gdl-{}", items.len() + 1),
                    title: sanitize_filename(&filename, 140),
                    url: media_url.to_string(),
                    thumb: if matches!(kind, crate::engine::MediaKind::Image | crate::engine::MediaKind::Gif) {
                        Some(media_url.to_string())
                    } else {
                        None
                    },
                    ext,
                    kind,
                    size_bytes: None,
                    duration_secs: meta
                        .and_then(|m| m.get("duration"))
                        .and_then(|v| v.as_f64()),
                    width,
                    height,
                    source: "gallery-dl".to_string(),
                    subpath: None,
                    meta: BTreeMap::new(),
                });
            }
        }
    }

    if items.is_empty() {
        return Err("No downloadable media found in gallery".to_string());
    }

    let thumb = items.first().and_then(|i| i.thumb.clone());
    Ok(ProbeResult {
        url: url.to_string(),
        route: RouteKind::Gallery,
        title: folder_title,
        author,
        thumb,
        is_collection: items.len() > 1,
        items,
    })
}

/// Download a gallery either by reusing already-probed direct URLs (preferred — especially for Instagram!)
/// or by invoking `gallery-dl` directly.
#[allow(clippy::too_many_arguments)]
pub async fn download_gallerydl<F>(
    engines: &EngineManager,
    url: &str,
    selected_items: Option<&[ProbeItem]>,
    base_dir: &Path,
    folder_title: Option<&str>,
    extras: Option<&JobExtras>,
    cookie_file: Option<&Path>,
    cookie_header: Option<String>,
    cfg: &AppConfig,
    cancel: Arc<AtomicBool>,
    on_progress: F,
) -> Result<DownloadOutcome, String>
where
    F: Fn(ProgressUpdate) + Send + Sync + 'static,
{
    // If Picker already probed the gallery items, reuse those direct URLs directly!
    // This avoids re-reading Instagram profiles and uses fast parallel Rust fetching.
    if let Some(items) = selected_items.filter(|s| !s.is_empty()) {
        let direct_items: Vec<DirectItem> = items
            .iter()
            .map(|p| DirectItem {
                url: p.url.clone(),
                filename: Some(p.title.clone()),
                subpath: p.subpath.clone(),
                referer: Some(url.to_string()),
                size_bytes: p.size_bytes,
            })
            .collect();
        let concurrency = if is_instagram_url(url) {
            1
        } else {
            cfg.parallel.clamp(1, 6) as usize
        };
        return download_batch(
            direct_items,
            base_dir,
            folder_title,
            extras,
            cookie_header,
            concurrency,
            cfg.clean_on_stop,
            cancel,
            on_progress,
        )
        .await;
    }

    let gdl = engines
        .resolve("gallery-dl")
        .ok_or_else(|| "gallery-dl is not installed".to_string())?;

    let title = folder_title
        .map(|s| s.to_string())
        .unwrap_or_else(|| folder_name_from_url(url));
    let dest_dir = target_dir_for_job(base_dir, Some(&title), 2);
    tokio::fs::create_dir_all(&dest_dir)
        .await
        .map_err(|e| format!("Failed creating gallery folder: {e}"))?;

    let mut cmd = Command::new(&gdl.path);
    cmd.args(["-D", &dest_dir.to_string_lossy()]);
    apply_gallerydl_args(&mut cmd, url, extras, cookie_file, cfg);
    cmd.arg(url);
    cmd.stdout(Stdio::piped()).stderr(Stdio::piped());
    #[cfg(target_os = "windows")]
    cmd.creation_flags(CREATE_NO_WINDOW);

    let mut child = cmd
        .spawn()
        .map_err(|e| format!("Failed to start gallery-dl: {e}"))?;
    let child_pid = child.id();
    let stdout = child.stdout.take();
    let stderr = child.stderr.take();

    let saved_files = Arc::new(tokio::sync::Mutex::new(Vec::<String>::new()));
    let stderr_tail = Arc::new(tokio::sync::Mutex::new(Vec::<String>::new()));

    let saved_clone = Arc::clone(&saved_files);
    let cancel_out = Arc::clone(&cancel);
    let stdout_task = tokio::spawn(async move {
        if let Some(out) = stdout {
            let mut lines = BufReader::new(out).lines();
            let mut count = 0usize;
            while let Ok(Some(line)) = lines.next_line().await {
                if cancel_out.load(Ordering::Relaxed) {
                    break;
                }
                let trimmed = line.trim().trim_start_matches("# ").trim();
                if !trimmed.is_empty() && Path::new(trimmed).exists() {
                    count += 1;
                    saved_clone.lock().await.push(trimmed.to_string());
                    on_progress(ProgressUpdate {
                        percent: 0.0,
                        downloaded_bytes: 0,
                        total_bytes: None,
                        speed_bps: None,
                        eta_secs: None,
                        current_file: Path::new(trimmed)
                            .file_name()
                            .map(|n| n.to_string_lossy().to_string()),
                        completed_files: count,
                        total_files: count,
                        status: format!("{count} files"),
                    });
                }
            }
        }
    });

    let err_clone = Arc::clone(&stderr_tail);
    let stderr_task = tokio::spawn(async move {
        if let Some(err) = stderr {
            let mut lines = BufReader::new(err).lines();
            while let Ok(Some(line)) = lines.next_line().await {
                let mut guard = err_clone.lock().await;
                guard.push(line);
                if guard.len() > 20 {
                    guard.remove(0);
                }
            }
        }
    });

    let status = loop {
        if cancel.load(Ordering::Relaxed) {
            kill_child_tree(&mut child, child_pid).await;
            let _ = stdout_task.await;
            let _ = stderr_task.await;
            if cfg.clean_on_stop {
                let _ = crate::engine::util::cleanup_leftovers(&dest_dir);
            }
            return Err("Download cancelled".to_string());
        }
        match child.try_wait() {
            Ok(Some(st)) => break st,
            Ok(None) => tokio::time::sleep(std::time::Duration::from_millis(120)).await,
            Err(e) => return Err(format!("Failed waiting on gallery-dl: {e}")),
        }
    };

    let _ = stdout_task.await;
    let _ = stderr_task.await;

    let files = saved_files.lock().await.clone();
    if !status.success() && files.is_empty() {
        let errs = stderr_tail.lock().await.join("\n");
        return Err(if errs.trim().is_empty() {
            format!("gallery-dl exited with code {}", status.code().unwrap_or(-1))
        } else {
            errs
        });
    }

    let mut total_bytes: u64 = 0;
    for f in &files {
        if let Ok(meta) = std::fs::metadata(f) {
            total_bytes += meta.len();
        }
    }

    Ok(DownloadOutcome {
        files_saved: files,
        total_bytes,
        destination: dest_dir.to_string_lossy().to_string(),
        skipped_existing: 0,
    })
}

fn apply_gallerydl_args(
    cmd: &mut Command,
    url: &str,
    extras: Option<&JobExtras>,
    cookie_file: Option<&Path>,
    cfg: &AppConfig,
) {
    if let Some(cf) = cookie_file {
        cmd.args(["--cookies", &cf.to_string_lossy()]);
    } else if cfg.cookies != "None" && !cfg.cookies.trim().is_empty() {
        cmd.args(["--cookies-from-browser", &cfg.cookies.to_ascii_lowercase()]);
    }
    if let Some(ua) = extras.and_then(|e| e.user_agent.as_deref()).filter(|s| !s.is_empty()) {
        cmd.args(["--user-agent", ua]);
    }
    // Keep Instagram requests polite & slow
    if is_instagram_url(url) {
        cmd.args(["--sleep-request", "2.0-4.0", "--sleep", "1.5-3.0"]);
    }
}
