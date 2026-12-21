use crate::engine::MediaKind;
use reqwest::header::{HeaderMap, HeaderValue, COOKIE, REFERER, USER_AGENT};
use serde::Serialize;
use std::fs;
use std::path::{Path, PathBuf};
use std::time::Duration;
use url::Url;

pub const DEFAULT_USER_AGENT: &str =
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36";

const WINDOWS_RESERVED: &[&str] = &[
    "CON", "PRN", "AUX", "NUL", "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8",
    "COM9", "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9",
];

/// Sanitize a file or folder name safely for both Windows and macOS/Linux.
pub fn sanitize_filename(raw: &str, max_len: usize) -> String {
    let mut cleaned = String::with_capacity(raw.len().min(max_len));
    let mut prev_space = false;

    for ch in raw.chars() {
        let mapped = match ch {
            '<' | '>' | ':' | '"' | '/' | '\\' | '|' | '?' | '*' => '_',
            c if c.is_control() => ' ',
            c => c,
        };
        if mapped.is_whitespace() {
            if !prev_space && !cleaned.is_empty() {
                cleaned.push(' ');
                prev_space = true;
            }
        } else {
            cleaned.push(mapped);
            prev_space = false;
        }
    }

    let mut out = cleaned.trim().trim_matches('.').trim().to_string();
    if out.chars().count() > max_len {
        out = out.chars().take(max_len).collect::<String>();
        out = out.trim().trim_matches('.').trim().to_string();
    }

    if out.is_empty() {
        return "download".to_string();
    }

    let stem_upper = out
        .split('.')
        .next()
        .unwrap_or(&out)
        .to_ascii_uppercase();
    if WINDOWS_RESERVED.contains(&stem_upper.as_str()) {
        out.insert(0, '_');
    }

    out
}

/// Split a filename into `(stem, lowercase_ext_without_dot)`.
pub fn split_name(name: &str, fallback_ext: &str) -> (String, String) {
    let trimmed = name.trim();
    if let Some((stem, ext)) = trimmed.rsplit_once('.') {
        let ext_clean = ext.trim().to_ascii_lowercase();
        if !stem.is_empty()
            && !ext_clean.is_empty()
            && ext_clean.len() <= 8
            && ext_clean.chars().all(|c| c.is_ascii_alphanumeric())
        {
            return (stem.to_string(), ext_clean);
        }
    }
    (
        trimmed.to_string(),
        fallback_ext.trim().trim_start_matches('.').to_ascii_lowercase(),
    )
}

/// Build a sanitized filename preserving extension cleanly.
pub fn build_filename(stem_or_name: &str, fallback_ext: &str) -> String {
    let (stem, ext) = split_name(stem_or_name, fallback_ext);
    let safe_stem = sanitize_filename(&stem, 140);
    if ext.is_empty() {
        safe_stem
    } else {
        let safe_ext = sanitize_filename(&ext, 10);
        format!("{safe_stem}.{safe_ext}")
    }
}

/// Folder rule: single file lands loose in `base_dir`; 2+ files get a dedicated subfolder.
pub fn target_dir_for_job(base_dir: &Path, folder_title: Option<&str>, file_count: usize) -> PathBuf {
    if file_count <= 1 {
        return base_dir.to_path_buf();
    }
    let name = folder_title
        .map(|t| sanitize_filename(t, 120))
        .filter(|s| !s.is_empty() && s != "download")
        .unwrap_or_else(|| "YTGrab Album".to_string());
    base_dir.join(name)
}

/// Extract a readable host without leading `www.`.
pub fn host_of(url_str: &str) -> String {
    Url::parse(url_str)
        .ok()
        .and_then(|u| u.host_str().map(|h| h.to_ascii_lowercase()))
        .map(|h| h.strip_prefix("www.").unwrap_or(&h).to_string())
        .unwrap_or_default()
}

/// Derive a fallback folder name from URL path segments.
pub fn folder_name_from_url(url_str: &str) -> String {
    const SKIP: &[&str] = &[
        "media",
        "status",
        "stories",
        "highlights",
        "threads",
        "posts",
        "a",
        "album",
        "albums",
        "gallery",
        "folder",
        "file",
        "f",
        "v",
        "i",
        "d",
        "watch",
        "post",
    ];
    let Ok(parsed) = Url::parse(url_str) else {
        return "YTGrab Album".to_string();
    };
    if let Some(segs) = parsed.path_segments() {
        let parts: Vec<String> = segs
            .filter(|s| !s.is_empty())
            .filter(|s| !SKIP.contains(&s.to_ascii_lowercase().as_str()))
            .map(|s| s.to_string())
            .collect();
        if let Some(last) = parts.last() {
            let cleaned = sanitize_filename(last, 80);
            if !cleaned.is_empty() && cleaned != "download" {
                return cleaned;
            }
        }
    }
    let host = host_of(url_str);
    if !host.is_empty() {
        sanitize_filename(&host, 80)
    } else {
        "YTGrab Album".to_string()
    }
}

/// Map a file extension to a MediaKind.
pub fn media_kind_from_ext(ext: &str) -> MediaKind {
    match ext.trim().trim_start_matches('.').to_ascii_lowercase().as_str() {
        "mp4" | "mkv" | "webm" | "mov" | "avi" | "m4v" | "flv" | "wmv" | "ts" | "m3u8" | "mpd" => {
            MediaKind::Video
        }
        "mp3" | "m4a" | "flac" | "wav" | "ogg" | "opus" | "aac" | "wma" => MediaKind::Audio,
        "gif" => MediaKind::Gif,
        "jpg" | "jpeg" | "png" | "webp" | "avif" | "bmp" | "tiff" | "tif" | "heic" | "heif"
        | "svg" => MediaKind::Image,
        "zip" | "rar" | "7z" | "tar" | "gz" | "tgz" | "bz2" | "xz" | "pdf" | "epub" | "cbz"
        | "cbr" | "exe" | "msi" | "apk" | "dmg" | "iso" | "psd" | "txt" | "doc" | "docx"
        | "xls" | "xlsx" | "ppt" | "pptx" => MediaKind::File,
        _ => MediaKind::Other,
    }
}

/// Map an HTTP Content-Type header value to a canonical file extension.
pub fn extension_from_content_type(content_type: &str) -> Option<&'static str> {
    let mime = content_type
        .split(';')
        .next()
        .unwrap_or("")
        .trim()
        .to_ascii_lowercase();
    match mime.as_str() {
        "image/jpeg" | "image/jpg" => Some("jpg"),
        "image/png" => Some("png"),
        "image/webp" => Some("webp"),
        "image/gif" => Some("gif"),
        "image/avif" => Some("avif"),
        "image/bmp" => Some("bmp"),
        "image/svg+xml" => Some("svg"),
        "video/mp4" => Some("mp4"),
        "video/webm" => Some("webm"),
        "video/quicktime" => Some("mov"),
        "video/x-matroska" => Some("mkv"),
        "audio/mpeg" => Some("mp3"),
        "audio/mp4" | "audio/x-m4a" => Some("m4a"),
        "audio/ogg" => Some("ogg"),
        "audio/flac" => Some("flac"),
        "audio/wav" => Some("wav"),
        "application/pdf" => Some("pdf"),
        "application/zip" => Some("zip"),
        "application/x-7z-compressed" => Some("7z"),
        "application/vnd.rar" | "application/x-rar-compressed" => Some("rar"),
        _ => None,
    }
}

/// Decode common HTML entities (basic + numeric).
pub fn unescape_html(input: &str) -> String {
    let mut s = input
        .replace("&amp;", "&")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&quot;", "\"")
        .replace("&#39;", "'")
        .replace("&#x27;", "'")
        .replace("&apos;", "'")
        .replace("&nbsp;", " ");
    // Second pass for double-escaped titles (common on Bunkr)
    if s.contains("&amp;") || s.contains("&#") {
        s = s
            .replace("&amp;", "&")
            .replace("&quot;", "\"")
            .replace("&#39;", "'")
            .replace("&#x27;", "'");
    }
    s
}

/// Build a configured `reqwest::Client` with standard headers and timeouts.
pub fn build_http_client(
    user_agent: Option<&str>,
    referer: Option<&str>,
    cookie_header: Option<&str>,
) -> Result<reqwest::Client, String> {
    let mut headers = HeaderMap::new();
    let ua = user_agent
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .unwrap_or(DEFAULT_USER_AGENT);
    if let Ok(val) = HeaderValue::from_str(ua) {
        headers.insert(USER_AGENT, val);
    }
    if let Some(ref_val) = referer.map(str::trim).filter(|s| !s.is_empty()) {
        if let Ok(val) = HeaderValue::from_str(ref_val) {
            headers.insert(REFERER, val);
        }
    }
    if let Some(ck) = cookie_header.map(str::trim).filter(|s| !s.is_empty()) {
        if let Ok(val) = HeaderValue::from_str(ck) {
            headers.insert(COOKIE, val);
        }
    }

    reqwest::Client::builder()
        .default_headers(headers)
        .connect_timeout(Duration::from_secs(20))
        .timeout(Duration::from_secs(600))
        .redirect(reqwest::redirect::Policy::limited(10))
        .build()
        .map_err(|e| format!("Failed to build HTTP client: {e}"))
}

/// Humanize technical backend/tool errors into clear, short bilingual messages (`it` or `en`).
pub fn humanize_error(raw: &str, lang: &str) -> String {
    let low = raw.to_ascii_lowercase();
    let is_it = lang.eq_ignore_ascii_case("it");

    if low.contains("cancelled") || low.contains("canceled") || low.contains("stopped by user") {
        return if is_it {
            "Download annullato."
        } else {
            "Download cancelled."
        }
        .to_string();
    }

    if low.contains("cloudflare")
        || low.contains("just a moment")
        || low.contains("cf-chl")
        || low.contains("bot check")
        || low.contains("turnstile")
    {
        return if is_it {
            "Il sito richiede una verifica anti-bot. Usa «Salva con Chrome» dall'estensione."
        } else {
            "This site requires a browser check. Use “Save with Chrome” from the extension."
        }
        .to_string();
    }

    if low.contains("mega") && (low.contains("509") || low.contains("limit") || low.contains("-17") || low.contains("-4")) {
        return if is_it {
            "Limite gratuito di Mega raggiunto: attendi qualche ora e riprova (i file già salvati verranno saltati)."
        } else {
            "Mega's free download limit is reached — wait a few hours and retry (saved files are skipped)."
        }
        .to_string();
    }

    if low.contains("maintenance") && low.contains("bunkr") {
        return if is_it {
            "Il server di Bunkr è in manutenzione — riprova più tardi."
        } else {
            "Bunkr's file server is in maintenance — try again later."
        }
        .to_string();
    }

    if low.contains("429") || low.contains("too many requests") || low.contains("rate limit") {
        return if is_it {
            "Troppe richieste verso questo sito — attendi qualche minuto e riprova."
        } else {
            "Rate limited by this site — wait a few minutes and try again."
        }
        .to_string();
    }

    if low.contains("401")
        || low.contains("403")
        || low.contains("login required")
        || low.contains("sign in to confirm")
        || low.contains("members-only")
        || low.contains("private video")
        || low.contains("age-restricted")
    {
        return if is_it {
            "Accesso richiesto: invia il link dall'estensione con il login attivo per questo sito."
        } else {
            "Login required: send the link from the browser extension with site login enabled."
        }
        .to_string();
    }

    if low.contains("404") || low.contains("not found") || low.contains("video unavailable") || low.contains("deleted") {
        return if is_it {
            "Contenuto non trovato o rimosso."
        } else {
            "Content not found or has been removed."
        }
        .to_string();
    }

    if low.contains("yt-dlp") && (low.contains("not installed") || low.contains("missing")) {
        return if is_it {
            "Motore yt-dlp mancante: installalo dalle Impostazioni."
        } else {
            "yt-dlp engine is missing: install it in Settings."
        }
        .to_string();
    }

    if low.contains("gallery-dl") && (low.contains("not installed") || low.contains("missing")) {
        return if is_it {
            "Motore gallery-dl mancante: installalo dalle Impostazioni."
        } else {
            "gallery-dl engine is missing: install it in Settings."
        }
        .to_string();
    }

    if low.contains("ffmpeg") && (low.contains("not installed") || low.contains("missing")) {
        return if is_it {
            "ffmpeg mancante: installalo dalle Impostazioni per unire video/audio o convertire in MP3."
        } else {
            "ffmpeg is missing: install it in Settings to merge streams or convert to MP3."
        }
        .to_string();
    }

    if low.contains("no space left") || low.contains("disk full") || low.contains("not enough space") {
        return if is_it {
            "Spazio su disco insufficiente nella cartella di download."
        } else {
            "Not enough disk space in the download folder."
        }
        .to_string();
    }

    if low.contains("dns")
        || low.contains("timed out")
        || low.contains("timeout")
        || low.contains("connection refused")
        || low.contains("connection reset")
        || low.contains("failed to connect")
    {
        return if is_it {
            "Errore di rete o connessione scaduta — controlla internet e riprova."
        } else {
            "Network error or connection timed out — check your connection and retry."
        }
        .to_string();
    }

    // Fallback: return trimmed first meaningful line
    let first = raw
        .lines()
        .map(str::trim)
        .find(|l| !l.is_empty())
        .unwrap_or(raw)
        .trim_start_matches("ERROR:")
        .trim();
    if first.len() > 220 {
        format!("{}…", first.chars().take(219).collect::<String>())
    } else {
        first.to_string()
    }
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct CleanupReport {
    pub removed_files: usize,
    pub freed_bytes: u64,
}

/// Remove leftover partial files (`.part`, `.aria2`, `.ytdl`, `.ytgrab.part`) in `dir` (1 level + immediate subfolders).
pub fn cleanup_leftovers(dir: &Path) -> Result<CleanupReport, String> {
    if !dir.is_dir() {
        return Ok(CleanupReport {
            removed_files: 0,
            freed_bytes: 0,
        });
    }

    let mut report = CleanupReport {
        removed_files: 0,
        freed_bytes: 0,
    };

    fn sweep_dir(target: &Path, depth: usize, report: &mut CleanupReport) {
        let Ok(entries) = fs::read_dir(target) else {
            return;
        };
        for entry in entries.flatten() {
            let path = entry.path();
            if path.is_dir() {
                if depth < 2 {
                    sweep_dir(&path, depth + 1, report);
                }
                continue;
            }
            let name = path
                .file_name()
                .map(|n| n.to_string_lossy().to_ascii_lowercase())
                .unwrap_or_default();
            if name.ends_with(".part")
                || name.ends_with(".aria2")
                || name.ends_with(".ytdl")
                || name.ends_with(".ytgrab.tmp")
            {
                let size = fs::metadata(&path).map(|m| m.len()).unwrap_or(0);
                if fs::remove_file(&path).is_ok() {
                    report.removed_files += 1;
                    report.freed_bytes += size;
                }
            }
        }
    }

    sweep_dir(dir, 0, &mut report);
    Ok(report)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sanitizes_filenames_and_reserved_windows_names() {
        assert_eq!(sanitize_filename("Hello: <World> / Test?*", 100), "Hello_ _World_ _ Test__");
        assert_eq!(sanitize_filename("   ...   ", 100), "download");
        assert_eq!(sanitize_filename("CON.txt", 100), "_CON.txt");
        assert_eq!(sanitize_filename("nul", 100), "_nul");
        assert_eq!(build_filename("photo.PNG", "jpg"), "photo.png");
        assert_eq!(build_filename("no_ext", "webp"), "no_ext.webp");
    }

    #[test]
    fn enforces_single_vs_multi_file_folder_rule() {
        let base = Path::new("/tmp/downloads");
        assert_eq!(target_dir_for_job(base, Some("My Album"), 1), base);
        assert_eq!(
            target_dir_for_job(base, Some("My: Album"), 3),
            base.join("My_ Album")
        );
    }

    #[test]
    fn humanizes_errors_in_italian_and_english() {
        let it_403 = humanize_error("HTTP Error 403: Forbidden", "it");
        assert!(it_403.contains("Accesso richiesto"));
        let en_403 = humanize_error("HTTP Error 403: Forbidden", "en");
        assert!(en_403.contains("Login required"));

        let it_mega = humanize_error("Mega error -17 quota", "it");
        assert!(it_mega.contains("Limite gratuito di Mega"));
        let en_cf = humanize_error("Cloudflare Turnstile challenge", "en");
        assert!(en_cf.contains("Save with Chrome"));
    }
}
