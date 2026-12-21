use crate::engine::{bunkr, mega, yt_post, JobExtras};
use regex::Regex;
use serde::{Deserialize, Serialize};
use std::sync::OnceLock;
use url::Url;

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum RouteKind {
    BunkrAlbum,
    BunkrFile,
    MegaFolder,
    MegaFile,
    YoutubePost,
    Bundle,
    DirectImage,
    DirectFile,
    Gallery,
    Video,
    Fallback,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct RouteDecision {
    pub kind: RouteKind,
    pub host: String,
    pub is_instagram: bool,
    pub likely_multi: bool,
}

const DIRECT_IMAGE_EXTS: &[&str] = &[
    "jpg", "jpeg", "png", "webp", "gif", "avif", "bmp", "tiff", "tif", "heic", "heif", "svg",
];

const DIRECT_FILE_EXTS: &[&str] = &[
    "zip", "rar", "7z", "tar", "gz", "tgz", "bz2", "xz", "pdf", "epub", "cbz", "cbr", "exe",
    "msi", "apk", "ipa", "dmg", "iso", "img", "bin", "jar", "mp4", "mkv", "webm", "mov", "avi",
    "wmv", "flv", "m4v", "mp3", "m4a", "flac", "wav", "ogg", "opus", "psd", "txt", "doc", "docx",
    "xls", "xlsx", "ppt", "pptx",
];

const STREAM_EXTS: &[&str] = &["m3u8", "mpd"];

const GALLERY_HOSTS: &[&str] = &[
    "erome.com",
    "kemono.su",
    "kemono.party",
    "kemono.cr",
    "coomer.su",
    "coomer.party",
    "coomer.st",
    "cyberdrop.me",
    "cyberdrop.cr",
    "cyberfile.me",
    "gofile.io",
    "pixeldrain.com",
    "imgbox.com",
    "pixhost.to",
    "postimg.cc",
    "ibb.co",
    "jpg5.su",
    "jpg4.su",
    "jpg3.su",
    "jpg2.su",
    "jpg.fish",
    "jpg.church",
    "imgur.com",
    "flickr.com",
    "deviantart.com",
    "pixiv.net",
    "danbooru.donmai.us",
    "gelbooru.com",
    "rule34.xxx",
    "pinterest.com",
    "artstation.com",
    "behance.net",
    "saint.to",
    "saint2.su",
    "saint2.pk",
    "catbox.moe",
    "litterbox.catbox.moe",
    "goonbox.io",
];

const VIDEO_HOSTS: &[&str] = &[
    "youtube.com",
    "youtu.be",
    "music.youtube.com",
    "vimeo.com",
    "twitch.tv",
    "clips.twitch.tv",
    "tiktok.com",
    "vm.tiktok.com",
    "dailymotion.com",
    "soundcloud.com",
    "bandcamp.com",
    "rumble.com",
    "bilibili.com",
    "nicovideo.jp",
    "kick.com",
    "streamable.com",
    "loom.com",
    "odysee.com",
];

fn x_host(host: &str) -> bool {
    host == "x.com"
        || host.ends_with(".x.com")
        || host == "twitter.com"
        || host.ends_with(".twitter.com")
}

pub fn is_instagram_url(url_str: &str) -> bool {
    let host = crate::engine::util::host_of(url_str);
    host == "instagram.com" || host.ends_with(".instagram.com")
}

fn is_youtube_playlist_url(url_str: &str) -> bool {
    static RX: OnceLock<Regex> = OnceLock::new();
    let rx = RX.get_or_init(|| Regex::new(r"(?i)(?:[?&]list=|/playlist\b|/@[^/]+/(?:videos|shorts|streams))").unwrap());
    let host = crate::engine::util::host_of(url_str);
    (host.contains("youtube.com") || host == "youtu.be") && rx.is_match(url_str)
}

fn path_extension(url_str: &str) -> Option<String> {
    let parsed = Url::parse(url_str).ok()?;
    let seg = parsed.path_segments()?.last()?;
    let (_, ext) = seg.rsplit_once('.')?;
    let clean = ext.to_ascii_lowercase();
    if !clean.is_empty() && clean.len() <= 6 && clean.chars().all(|c| c.is_ascii_alphanumeric()) {
        Some(clean)
    } else {
        None
    }
}

fn host_matches(host: &str, list: &[&str]) -> bool {
    list.iter()
        .any(|h| host == *h || host.ends_with(&format!(".{h}")))
}

/// Classify any incoming URL (and optional extension extras) to the cleanest download engine.
pub fn classify_url(url_str: &str, extras: Option<&JobExtras>) -> RouteDecision {
    let trimmed = url_str.trim();
    let host = crate::engine::util::host_of(trimmed);
    let is_ig = is_instagram_url(trimmed);

    // 1. Extension bundle (SimpCity / XenForo / scanned page media list)
    if let Some(ex) = extras {
        let has_items = ex.items.as_ref().map(|v| !v.is_empty()).unwrap_or(false);
        if ex.kind.as_deref() == Some("bundle") || has_items {
            let count = ex.items.as_ref().map(|v| v.len()).unwrap_or(0);
            return RouteDecision {
                kind: RouteKind::Bundle,
                host,
                is_instagram: is_ig,
                likely_multi: count > 1,
            };
        }
    }

    // 2. Bunkr (albums & individual files)
    match bunkr::classify_bunkr(trimmed) {
        Some(bunkr::BunkrKind::Album) => {
            return RouteDecision {
                kind: RouteKind::BunkrAlbum,
                host,
                is_instagram: false,
                likely_multi: true,
            };
        }
        Some(bunkr::BunkrKind::File) => {
            return RouteDecision {
                kind: RouteKind::BunkrFile,
                host,
                is_instagram: false,
                likely_multi: false,
            };
        }
        None => {}
    }

    // 3. Mega (folders & files)
    if let Some(link) = mega::parse_mega_url(trimmed) {
        let is_folder = link.kind == mega::MegaKind::Folder && link.file.is_empty();
        return RouteDecision {
            kind: if is_folder {
                RouteKind::MegaFolder
            } else {
                RouteKind::MegaFile
            },
            host,
            is_instagram: false,
            likely_multi: is_folder,
        };
    }

    // 4. YouTube Community Posts
    if yt_post::extract_post_id(trimmed).is_some() {
        return RouteDecision {
            kind: RouteKind::YoutubePost,
            host,
            is_instagram: false,
            likely_multi: true,
        };
    }

    // 5. Direct stream / image / file by URL extension
    if let Some(ext) = path_extension(trimmed) {
        if STREAM_EXTS.contains(&ext.as_str()) {
            return RouteDecision {
                kind: RouteKind::Video,
                host,
                is_instagram: is_ig,
                likely_multi: false,
            };
        }
        if DIRECT_IMAGE_EXTS.contains(&ext.as_str()) {
            return RouteDecision {
                kind: RouteKind::DirectImage,
                host,
                is_instagram: is_ig,
                likely_multi: false,
            };
        }
        if DIRECT_FILE_EXTS.contains(&ext.as_str())
            && !host_matches(&host, VIDEO_HOSTS)
        {
            return RouteDecision {
                kind: RouteKind::DirectFile,
                host,
                is_instagram: is_ig,
                likely_multi: false,
            };
        }
    }

    // 6. X (Twitter) & Instagram → gallery-dl handles photos, carousels, profiles, stories, and videos cleanly
    if x_host(&host) {
        let is_status = trimmed.to_ascii_lowercase().contains("/status/");
        return RouteDecision {
            kind: RouteKind::Gallery,
            host,
            is_instagram: false,
            likely_multi: !is_status,
        };
    }
    if is_ig {
        let low = trimmed.to_ascii_lowercase();
        let is_single_reel = low.contains("/reel/") || low.contains("/tv/");
        return RouteDecision {
            kind: if is_single_reel {
                RouteKind::Video
            } else {
                RouteKind::Gallery
            },
            host,
            is_instagram: true,
            likely_multi: !is_single_reel,
        };
    }

    // 7. Known gallery / imageboard / album hosts
    if host_matches(&host, GALLERY_HOSTS)
        || trimmed.to_ascii_lowercase().contains("/gallery/")
        || trimmed.to_ascii_lowercase().contains("/album/")
    {
        return RouteDecision {
            kind: RouteKind::Gallery,
            host,
            is_instagram: false,
            likely_multi: true,
        };
    }

    // 8. Known video platforms (or extension stream)
    if host_matches(&host, VIDEO_HOSTS)
        || extras.and_then(|e| e.kind.as_deref()) == Some("stream")
    {
        return RouteDecision {
            kind: RouteKind::Video,
            host,
            is_instagram: false,
            likely_multi: is_youtube_playlist_url(trimmed),
        };
    }

    // 9. Default: try yt-dlp first (which supports 1,800+ sites); runner falls back to gallery-dl / HTML sweep if unsupported.
    RouteDecision {
        kind: RouteKind::Video,
        host,
        is_instagram: false,
        likely_multi: false,
    }
}

/// Predict whether submitting this URL should open the Picker modal.
pub fn will_likely_pick(
    url_str: &str,
    playlist: bool,
    pick_files: bool,
    extras: Option<&JobExtras>,
) -> bool {
    if !pick_files {
        return false;
    }
    let decision = classify_url(url_str, extras);
    match decision.kind {
        RouteKind::BunkrAlbum | RouteKind::MegaFolder | RouteKind::Bundle => decision.likely_multi,
        RouteKind::Gallery => decision.likely_multi || playlist,
        RouteKind::YoutubePost => true,
        RouteKind::Video => playlist || is_youtube_playlist_url(url_str),
        _ => false,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn routes_all_special_and_standard_urls() {
        assert_eq!(
            classify_url("https://bunkr.cr/a/abc123", None).kind,
            RouteKind::BunkrAlbum
        );
        assert_eq!(
            classify_url("https://bunkr.si/f/video-123", None).kind,
            RouteKind::BunkrFile
        );
        assert_eq!(
            classify_url("https://mega.nz/folder/AbCdEf#1234567890", None).kind,
            RouteKind::MegaFolder
        );
        assert_eq!(
            classify_url("https://mega.nz/file/AbCdEf#1234567890", None).kind,
            RouteKind::MegaFile
        );
        assert_eq!(
            classify_url("https://www.youtube.com/post/UgkxAbCdEf12345", None).kind,
            RouteKind::YoutubePost
        );
        assert_eq!(
            classify_url("https://cdn.example.com/photo/full_res.png?v=2", None).kind,
            RouteKind::DirectImage
        );
        assert_eq!(
            classify_url("https://files.example.com/archive.zip", None).kind,
            RouteKind::DirectFile
        );
        assert_eq!(
            classify_url("https://cdn.example.com/live/master.m3u8", None).kind,
            RouteKind::Video
        );
        assert_eq!(
            classify_url("https://x.com/nasa/media", None).kind,
            RouteKind::Gallery
        );
        assert_eq!(
            classify_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ", None).kind,
            RouteKind::Video
        );

        let bundle_extras = JobExtras {
            kind: Some("bundle".into()),
            items: Some(vec![
                "https://img.example.com/1.jpg".into(),
                "https://img.example.com/2.jpg".into(),
            ]),
            ..Default::default()
        };
        assert_eq!(
            classify_url("https://simpcity.su/threads/example.123/", Some(&bundle_extras)).kind,
            RouteKind::Bundle
        );
    }

    #[test]
    fn detects_instagram_for_serialization() {
        assert!(is_instagram_url("https://www.instagram.com/nasa/"));
        assert!(is_instagram_url("https://instagram.com/p/ABC123/"));
        assert!(!is_instagram_url("https://example.com/instagram.com"));
    }
}
