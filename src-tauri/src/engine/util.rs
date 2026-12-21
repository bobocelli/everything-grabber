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
        .unwrap_or_else(|| "OmniGrab Album".to_string());
    base_dir.join(name)
}

/// Fixed subfolder name for optional per-type organization of single files.
/// Uses fixed English names so switching app language never creates duplicate folders.
pub fn type_subfolder_name(kind: MediaKind) -> Option<&'static str> {
    match kind {
        MediaKind::Video => Some("Video"),
        MediaKind::Image | MediaKind::Gif => Some("Images"),
        MediaKind::Audio => Some("Audio"),
        MediaKind::File | MediaKind::Other => None,
    }
}

/// Move a loose single file in `base_dir` into `base_dir/<Video|Images|Audio>/`.
/// Leaves multi-file album folders and non-media files untouched.
pub fn organize_single_file_by_type(base_dir: &Path, saved_path: &Path) -> Option<(PathBuf, PathBuf)> {
    if !saved_path.is_file() {
        return None;
    }
    // Only organize files that landed directly in `base_dir` (never move files out of album folders).
    if saved_path.parent() != Some(base_dir) {
        return None;
    }
    let ext = saved_path
        .extension()
        .and_then(|e| e.to_str())
        .unwrap_or("");
    let sub = type_subfolder_name(media_kind_from_ext(ext))?;
    let dest_dir = base_dir.join(sub);
    fs::create_dir_all(&dest_dir).ok()?;

    let file_name = saved_path.file_name()?.to_string_lossy().to_string();
    let mut target = dest_dir.join(&file_name);

    if target.exists() {
        let src_len = fs::metadata(saved_path).map(|m| m.len()).ok();
        let dst_len = fs::metadata(&target).map(|m| m.len()).ok();
        if src_len.is_some() && src_len == dst_len {
            let _ = fs::remove_file(saved_path);
            return Some((dest_dir, target));
        }
        let (stem, ext_clean) = split_name(&file_name, "");
        let mut idx = 2usize;
        loop {
            let candidate_name = if ext_clean.is_empty() {
                format!("{stem} ({idx})")
            } else {
                format!("{stem} ({idx}).{ext_clean}")
            };
            let candidate = dest_dir.join(candidate_name);
            if !candidate.exists() {
                target = candidate;
                break;
            }
            idx += 1;
        }
    }

    if fs::rename(saved_path, &target).is_err() {
        fs::copy(saved_path, &target).ok()?;
        let _ = fs::remove_file(saved_path);
    }
    Some((dest_dir, target))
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
        return "OmniGrab Album".to_string();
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
        "OmniGrab Album".to_string()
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

    if low.contains("exit code: 22") || low.contains("exit status: 22") || low.contains("unavailable on the server (http error)") {
        return if is_it {
            "Il file richiesto non è al momento disponibile sul server remoto. Riprova tra qualche minuto."
        } else {
            "The requested file is currently unavailable on the remote server. Please try again shortly."
        }
        .to_string();
    }

    if low.contains("exit code: 23")
        || low.contains("access is denied")
        || low.contains("permission denied")
        || low.contains("os error 5")
        || low.contains("os error 32")
        || low.contains("being used by another process")
    {
        return if is_it {
            "Impossibile salvare il file: controlla i permessi della cartella, chiudi eventuali programmi che lo usano o verifica che l'antivirus non lo stia bloccando."
        } else {
            "Could not write the file: check folder permissions, close any program using it, or verify your antivirus is not blocking it."
        }
        .to_string();
    }

    if low.contains("certificate")
        || low.contains("schannel")
        || low.contains("ssl")
        || low.contains("tls")
        || low.contains("exit code: 35")
        || low.contains("exit code: 60")
    {
        return if is_it {
            "Connessione sicura (HTTPS/SSL) non riuscita: controlla data/ora di sistema, proxy o antivirus."
        } else {
            "Secure connection (HTTPS/SSL) failed: check your system clock, proxy, or antivirus."
        }
        .to_string();
    }

    if low.contains("geo-restricted")
        || low.contains("not available in your country")
        || low.contains("uploader has not made this video available")
    {
        return if is_it {
            "Questo contenuto non è disponibile nel tuo Paese."
        } else {
            "This content is not available in your country."
        }
        .to_string();
    }

    if low.contains("drm") || low.contains("widevine") || low.contains("fairplay") {
        return if is_it {
            "Questo contenuto è protetto da DRM e non può essere scaricato."
        } else {
            "This content is DRM-protected and cannot be downloaded."
        }
        .to_string();
    }

    if low.contains("unsupported url") || low.contains("no video formats found") {
        return if is_it {
            "Link non supportato o nessun media scaricabile trovato su questa pagina."
        } else {
            "Unsupported link or no downloadable media found on this page."
        }
        .to_string();
    }

    if low.contains("invalid zip archive") || low.contains("failed extracting") {
        return if is_it {
            "L'archivio scaricato sembra danneggiato o incompleto — riprova il download."
        } else {
            "The downloaded archive appears corrupted or incomplete — please retry."
        }
        .to_string();
    }

    if low.contains("dns")
        || low.contains("timed out")
        || low.contains("timeout")
        || low.contains("connection refused")
        || low.contains("connection reset")
        || low.contains("failed to connect")
        || low.contains("exit code: 6")
        || low.contains("exit code: 7")
        || low.contains("exit code: 28")
        || low.contains("exit code: 18")
        || low.contains("exit code: 56")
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

        let it_curl22 = humanize_error("Download failed (curl exit status: exit code: 22).", "it");
        assert!(it_curl22.contains("server remoto"));
        assert!(!it_curl22.contains("curl"));
        let en_perm = humanize_error("Access is denied. (os error 5)", "en");
        assert!(en_perm.contains("antivirus"));
    }

    #[test]
    fn organizes_loose_single_files_into_type_subfolders() {
        let nanos = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let base = std::env::temp_dir().join(format!("ytgrab-type-sub-{nanos}"));
        fs::create_dir_all(&base).unwrap();

        let vid = base.join("clip.mp4");
        let img = base.join("photo.jpg");
        let aud = base.join("track.mp3");
        let doc = base.join("archive.zip");
        fs::write(&vid, b"video-bytes").unwrap();
        fs::write(&img, b"image-bytes").unwrap();
        fs::write(&aud, b"audio-bytes").unwrap();
        fs::write(&doc, b"zip-bytes").unwrap();

        let (v_dir, v_file) = organize_single_file_by_type(&base, &vid).unwrap();
        assert_eq!(v_dir, base.join("Video"));
        assert_eq!(v_file, base.join("Video").join("clip.mp4"));
        assert!(v_file.is_file());
        assert!(!vid.exists());

        let (i_dir, i_file) = organize_single_file_by_type(&base, &img).unwrap();
        assert_eq!(i_dir, base.join("Images"));
        assert!(i_file.is_file());

        let (a_dir, a_file) = organize_single_file_by_type(&base, &aud).unwrap();
        assert_eq!(a_dir, base.join("Audio"));
        assert!(a_file.is_file());

        // Non-media files remain in base_dir
        assert!(organize_single_file_by_type(&base, &doc).is_none());
        assert!(doc.is_file());

        // Album files already in a subfolder remain untouched
        let album_dir = base.join("My Album");
        fs::create_dir_all(&album_dir).unwrap();
        let album_img = album_dir.join("01.png");
        fs::write(&album_img, b"album-img").unwrap();
        assert!(organize_single_file_by_type(&base, &album_img).is_none());
        assert!(album_img.is_file());

        let _ = fs::remove_dir_all(&base);
    }
}
