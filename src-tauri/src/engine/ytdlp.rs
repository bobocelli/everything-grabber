use crate::config::AppConfig;
use crate::engine::router::RouteKind;
use crate::engine::util::{media_kind_from_ext, sanitize_filename, target_dir_for_job};
use crate::engine::{DownloadOutcome, JobExtras, MediaKind, ProbeItem, ProbeResult, ProgressUpdate};
use crate::engines::EngineManager;
use regex::Regex;
use std::collections::BTreeMap;
use std::path::{Path, PathBuf};
use std::process::Stdio;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, OnceLock};
use tokio::io::{AsyncBufReadExt, BufReader};
use tokio::process::Command;

#[cfg(target_os = "windows")]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

/// Probe a video/playlist URL using `yt-dlp --dump-single-json --flat-playlist`.
pub async fn probe_ytdlp(
    engines: &EngineManager,
    url: &str,
    playlist: bool,
    extras: Option<&JobExtras>,
    cookie_file: Option<&Path>,
    cfg: &AppConfig,
) -> Result<ProbeResult, String> {
    let ytdlp = engines
        .resolve("yt-dlp")
        .ok_or_else(|| "yt-dlp is not installed".to_string())?;

    let mut cmd = Command::new(&ytdlp.path);
    cmd.args([
        "--dump-single-json",
        "--flat-playlist",
        "--no-warnings",
        "--ignore-errors",
    ]);
    if !playlist {
        cmd.arg("--no-playlist");
    }
    apply_common_args(&mut cmd, extras, cookie_file, cfg, engines);
    cmd.arg(url);
    cmd.stdout(Stdio::piped()).stderr(Stdio::piped());
    #[cfg(target_os = "windows")]
    cmd.creation_flags(CREATE_NO_WINDOW);

    let out = cmd
        .output()
        .await
        .map_err(|e| format!("Failed launching yt-dlp: {e}"))?;

    if !out.status.success() && out.stdout.is_empty() {
        let stderr = String::from_utf8_lossy(&out.stderr).trim().to_string();
        return Err(if stderr.is_empty() {
            "yt-dlp could not read this link".to_string()
        } else {
            stderr
        });
    }

    let raw = String::from_utf8_lossy(&out.stdout);
    let json_line = raw
        .lines()
        .rev()
        .find(|l| l.trim_start().starts_with('{'))
        .ok_or_else(|| "yt-dlp returned empty metadata".to_string())?;

    let val: serde_json::Value =
        serde_json::from_str(json_line).map_err(|e| format!("Invalid yt-dlp JSON: {e}"))?;

    let title = val
        .get("title")
        .and_then(|v| v.as_str())
        .or_else(|| extras.and_then(|e| e.title.as_deref()))
        .unwrap_or("Video")
        .to_string();
    let author = val
        .get("uploader")
        .or_else(|| val.get("channel"))
        .and_then(|v| v.as_str())
        .map(|s| s.to_string());
    let thumb = val
        .get("thumbnail")
        .and_then(|v| v.as_str())
        .map(|s| s.to_string());

    let mut items = Vec::new();
    if let Some(entries) = val.get("entries").and_then(|v| v.as_array()) {
        for (i, entry) in entries.iter().enumerate() {
            if entry.is_null() {
                continue;
            }
            let entry_url = entry
                .get("webpage_url")
                .or_else(|| entry.get("url"))
                .and_then(|v| v.as_str())
                .map(|u| {
                    if u.starts_with("http") {
                        u.to_string()
                    } else if let Some(id) = entry.get("id").and_then(|v| v.as_str()) {
                        format!("https://www.youtube.com/watch?v={id}")
                    } else {
                        u.to_string()
                    }
                })
                .unwrap_or_else(|| url.to_string());
            let ext = entry
                .get("ext")
                .and_then(|v| v.as_str())
                .unwrap_or("mp4")
                .to_string();
            let entry_thumb = entry
                .get("thumbnail")
                .and_then(|v| v.as_str())
                .map(|s| s.to_string())
                .or_else(|| {
                    entry
                        .get("thumbnails")
                        .and_then(|v| v.as_array())
                        .and_then(|arr| arr.last())
                        .and_then(|t| t.get("url"))
                        .and_then(|v| v.as_str())
                        .map(|s| s.to_string())
                });

            items.push(ProbeItem {
                id: entry
                    .get("id")
                    .and_then(|v| v.as_str())
                    .map(|s| s.to_string())
                    .unwrap_or_else(|| format!("entry-{}", i + 1)),
                title: entry
                    .get("title")
                    .and_then(|v| v.as_str())
                    .unwrap_or("Untitled")
                    .to_string(),
                url: entry_url,
                thumb: entry_thumb,
                kind: media_kind_from_ext(&ext),
                ext,
                size_bytes: entry
                    .get("filesize")
                    .or_else(|| entry.get("filesize_approx"))
                    .and_then(|v| v.as_u64()),
                duration_secs: entry.get("duration").and_then(|v| v.as_f64()),
                width: entry
                    .get("width")
                    .and_then(|v| v.as_u64())
                    .map(|w| w as u32),
                height: entry
                    .get("height")
                    .and_then(|v| v.as_u64())
                    .map(|h| h as u32),
                source: "yt-dlp".to_string(),
                subpath: None,
                meta: BTreeMap::new(),
            });
        }
    } else {
        let ext = val
            .get("ext")
            .and_then(|v| v.as_str())
            .unwrap_or("mp4")
            .to_string();
        items.push(ProbeItem {
            id: val
                .get("id")
                .and_then(|v| v.as_str())
                .unwrap_or("video-1")
                .to_string(),
            title: title.clone(),
            url: val
                .get("webpage_url")
                .and_then(|v| v.as_str())
                .unwrap_or(url)
                .to_string(),
            thumb: thumb.clone(),
            kind: if ext == "mp3" || ext == "m4a" || ext == "opus" {
                MediaKind::Audio
            } else {
                media_kind_from_ext(&ext)
            },
            ext,
            size_bytes: val
                .get("filesize")
                .or_else(|| val.get("filesize_approx"))
                .and_then(|v| v.as_u64()),
            duration_secs: val.get("duration").and_then(|v| v.as_f64()),
            width: val
                .get("width")
                .and_then(|v| v.as_u64())
                .map(|w| w as u32),
            height: val
                .get("height")
                .and_then(|v| v.as_u64())
                .map(|h| h as u32),
            source: "yt-dlp".to_string(),
            subpath: None,
            meta: BTreeMap::new(),
        });
    }

    Ok(ProbeResult {
        url: url.to_string(),
        route: RouteKind::Video,
        title,
        author,
        thumb,
        is_collection: items.len() > 1,
        items,
    })
}

/// Execute a download via `yt-dlp`, streaming structured progress and supporting hard process kill on cancel.
#[allow(clippy::too_many_arguments)]
pub async fn download_ytdlp<F>(
    engines: &EngineManager,
    urls: &[String],
    format: &str,
    playlist: bool,
    base_dir: &Path,
    folder_title: Option<&str>,
    extras: Option<&JobExtras>,
    cookie_file: Option<&Path>,
    cfg: &AppConfig,
    cancel: Arc<AtomicBool>,
    on_progress: F,
) -> Result<DownloadOutcome, String>
where
    F: Fn(ProgressUpdate) + Send + Sync + 'static,
{
    let ytdlp = engines
        .resolve("yt-dlp")
        .ok_or_else(|| "yt-dlp is not installed".to_string())?;

    let is_multi = urls.len() > 1 || playlist;
    let dest_dir = if is_multi {
        target_dir_for_job(base_dir, folder_title, 2)
    } else {
        base_dir.to_path_buf()
    };
    tokio::fs::create_dir_all(&dest_dir)
        .await
        .map_err(|e| format!("Failed creating download folder: {e}"))?;

    let mut cmd = Command::new(&ytdlp.path);
    cmd.args([
        "--newline",
        "--no-warnings",
        "--no-overwrites",
        "--continue",
        "--print",
        "after_move:YTGRAB_FILE:%(filepath)s",
        "--progress-template",
        "download:YTGRAB_PROG:%(progress._percent_str)s|%(progress.downloaded_bytes)s|%(progress.total_bytes)s|%(progress.speed)s|%(progress.eta)s|%(info.title)s",
    ]);

    if !playlist && urls.len() == 1 {
        cmd.arg("--no-playlist");
    }

    // Output template
    let template = dest_dir.join("%(title).140B [%(id)s].%(ext)s");
    cmd.args(["-o", &template.to_string_lossy()]);

    // Format preset
    apply_format_args(&mut cmd, format);

    // ffmpeg location (required for merging streams / audio extraction)
    if let Some(ffmpeg) = engines.resolve("ffmpeg") {
        if let Some(parent) = ffmpeg.path.parent() {
            cmd.args(["--ffmpeg-location", &parent.to_string_lossy()]);
        }
    }

    // Turbo mode via aria2c if enabled and installed
    if cfg.turbo {
        if let Some(aria2) = engines.resolve("aria2c") {
            cmd.args([
                "--downloader",
                &aria2.path.to_string_lossy(),
                "--downloader-args",
                "aria2c:-x 8 -s 8 -k 1M --file-allocation=none",
            ]);
        }
    }

    apply_common_args(&mut cmd, extras, cookie_file, cfg, engines);
    for u in urls {
        cmd.arg(u);
    }

    cmd.stdout(Stdio::piped()).stderr(Stdio::piped());
    #[cfg(target_os = "windows")]
    cmd.creation_flags(CREATE_NO_WINDOW);

    let mut child = cmd
        .spawn()
        .map_err(|e| format!("Failed to start yt-dlp: {e}"))?;

    let child_pid = child.id();
    let stdout = child.stdout.take();
    let stderr = child.stderr.take();

    let saved_files = Arc::new(tokio::sync::Mutex::new(Vec::<String>::new()));
    let stderr_tail = Arc::new(tokio::sync::Mutex::new(Vec::<String>::new()));
    let total_files = urls.len().max(1);

    let saved_clone = Arc::clone(&saved_files);
    let cancel_out = Arc::clone(&cancel);
    let stdout_task = tokio::spawn(async move {
        if let Some(out) = stdout {
            let mut lines = BufReader::new(out).lines();
            while let Ok(Some(line)) = lines.next_line().await {
                if cancel_out.load(Ordering::Relaxed) {
                    break;
                }
                if let Some(path) = line.strip_prefix("YTGRAB_FILE:") {
                    let clean = path.trim();
                    if !clean.is_empty() {
                        saved_clone.lock().await.push(clean.to_string());
                    }
                } else if let Some(prog) = line.strip_prefix("YTGRAB_PROG:") {
                    if let Some(update) = parse_progress_line(prog, total_files) {
                        on_progress(update);
                    }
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

    // Wait while polling cancel flag so Stop kills the exact process tree immediately.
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
            Err(e) => return Err(format!("Failed waiting on yt-dlp: {e}")),
        }
    };

    let _ = stdout_task.await;
    let _ = stderr_task.await;

    let files = saved_files.lock().await.clone();
    if !status.success() && files.is_empty() {
        let errs = stderr_tail.lock().await.join("\n");
        return Err(if errs.trim().is_empty() {
            format!("yt-dlp exited with code {}", status.code().unwrap_or(-1))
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

    // If a single file was downloaded into a subfolder unexpectedly, keep reported destination accurate
    let destination = if files.len() == 1 {
        PathBuf::from(&files[0])
            .parent()
            .map(|p| p.to_string_lossy().to_string())
            .unwrap_or_else(|| dest_dir.to_string_lossy().to_string())
    } else {
        dest_dir.to_string_lossy().to_string()
    };

    Ok(DownloadOutcome {
        files_saved: files,
        total_bytes,
        destination,
        skipped_existing: 0,
    })
}

fn apply_format_args(cmd: &mut Command, format: &str) {
    let low = format.to_ascii_lowercase();
    if low.contains("mp3") {
        cmd.args([
            "-f",
            "bestaudio/best",
            "-x",
            "--audio-format",
            "mp3",
            "--audio-quality",
            "320K",
            "--embed-thumbnail",
            "--add-metadata",
        ]);
    } else if low.contains("audio") || low.contains("m4a") {
        cmd.args([
            "-f",
            "bestaudio[ext=m4a]/bestaudio/best",
            "-x",
            "--audio-format",
            "m4a",
            "--embed-thumbnail",
            "--add-metadata",
        ]);
    } else if low.contains("1080") {
        cmd.args([
            "-f",
            "bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/bestvideo[height<=1080]+bestaudio/best[height<=1080]/best",
            "--merge-output-format",
            "mp4",
        ]);
    } else if low.contains("720") {
        cmd.args([
            "-f",
            "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/bestvideo[height<=720]+bestaudio/best[height<=720]/best",
            "--merge-output-format",
            "mp4",
        ]);
    } else if low.contains("original") {
        cmd.args(["-f", "bestvideo+bestaudio/best"]);
    } else {
        // Default: Best quality MP4
        cmd.args([
            "-f",
            "bestvideo[ext=mp4]+bestaudio[ext=m4a]/bestvideo+bestaudio/best",
            "--merge-output-format",
            "mp4",
        ]);
    }
}

fn apply_common_args(
    cmd: &mut Command,
    extras: Option<&JobExtras>,
    cookie_file: Option<&Path>,
    cfg: &AppConfig,
    engines: &EngineManager,
) {
    if let Some(cf) = cookie_file {
        cmd.args(["--cookies", &cf.to_string_lossy()]);
    } else if cfg.cookies != "None" && !cfg.cookies.trim().is_empty() {
        cmd.args(["--cookies-from-browser", &cfg.cookies.to_ascii_lowercase()]);
    }

    if let Some(ex) = extras {
        if let Some(ua) = ex.user_agent.as_deref().filter(|s| !s.is_empty()) {
            cmd.args(["--user-agent", ua]);
        }
        if let Some(ref_val) = ex.referer.as_deref().filter(|s| !s.is_empty()) {
            cmd.args(["--referer", ref_val]);
        }
    }

    // Optional deno runtime for YouTube JS challenges
    if let Some(deno) = engines.resolve("deno") {
        cmd.args(["--js-runtimes", &format!("deno:{}", deno.path.to_string_lossy())]);
    }

    // Optional YouTube player client override
    if cfg.yt_client != "Auto" && !cfg.yt_client.trim().is_empty() {
        cmd.args([
            "--extractor-args",
            &format!("youtube:player_client={}", cfg.yt_client.to_ascii_lowercase()),
        ]);
    }
}

fn parse_progress_line(line: &str, total_files: usize) -> Option<ProgressUpdate> {
    let parts: Vec<&str> = line.splitn(6, '|').collect();
    if parts.len() < 5 {
        return None;
    }
    let pct_str = parts[0].trim().trim_end_matches('%').trim();
    let percent = pct_str.parse::<f32>().unwrap_or(0.0).clamp(0.0, 100.0);
    let downloaded_bytes = parts[1].trim().parse::<u64>().unwrap_or(0);
    let total_bytes = parts[2].trim().parse::<u64>().ok().filter(|&v| v > 0);
    let speed_bps = parts[3]
        .trim()
        .parse::<f64>()
        .ok()
        .filter(|&v| v > 0.0)
        .map(|v| v as u64);
    let eta_secs = parts[4].trim().parse::<u64>().ok();
    let current_file = parts
        .get(5)
        .map(|s| sanitize_filename(s.trim(), 120))
        .filter(|s| !s.is_empty() && s != "NA" && s != "download");

    Some(ProgressUpdate {
        percent,
        downloaded_bytes,
        total_bytes,
        speed_bps,
        eta_secs,
        current_file,
        completed_files: 0,
        total_files,
        status: format!("{percent:.0}%"),
    })
}

pub async fn kill_child_tree(child: &mut tokio::process::Child, pid: Option<u32>) {
    #[cfg(target_os = "windows")]
    if let Some(pid) = pid {
        let mut kill_cmd = Command::new("taskkill");
        kill_cmd
            .args(["/F", "/T", "/PID", &pid.to_string()])
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .creation_flags(CREATE_NO_WINDOW);
        let _ = kill_cmd.status().await;
    }
    #[cfg(not(target_os = "windows"))]
    let _ = pid;

    let _ = child.kill().await;
    let _ = child.wait().await;
}

/// Helper to detect if a yt-dlp error means "unsupported URL" so we can fall back to gallery-dl / HTML sweep.
pub fn is_unsupported_error(err: &str) -> bool {
    static RX: OnceLock<Regex> = OnceLock::new();
    let rx = RX.get_or_init(|| {
        Regex::new(r"(?i)unsupported url|no video formats found|unable to extract").unwrap()
    });
    rx.is_match(err)
}
