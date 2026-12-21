pub mod bunkr;
pub mod bundle;
pub mod cookies;
pub mod direct;
pub mod gallerydl;
pub mod mega;
pub mod prober;
pub mod queue;
pub mod router;
pub mod sweep;
pub mod util;
pub mod yt_post;
pub mod ytdlp;

use cookies::BrowserCookie;
use router::RouteKind;
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

/// Format presets exposed to both the desktop UI and the browser extension.
pub const AVAILABLE_FORMATS: &[&str] = &[
    "Video · Best quality (MP4)",
    "Video · 1080p (MP4)",
    "Video · 720p (MP4)",
    "Video · Original",
    "Audio · MP3 320 kbps",
    "Audio · Best (M4A)",
    "Images · Original",
];

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
pub enum MediaKind {
    Video,
    Audio,
    Image,
    Gif,
    File,
    Other,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(rename_all = "camelCase")]
pub struct JobExtras {
    #[serde(default)]
    pub cookies: Option<Vec<BrowserCookie>>,
    #[serde(default)]
    pub user_agent: Option<String>,
    #[serde(default)]
    pub referer: Option<String>,
    #[serde(default)]
    pub title: Option<String>,
    #[serde(default)]
    pub kind: Option<String>,
    #[serde(default)]
    pub items: Option<Vec<String>>,
    #[serde(default)]
    pub thumb: Option<String>,
    #[serde(default)]
    pub selected_items: Option<Vec<ProbeItem>>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ProbeItem {
    pub id: String,
    pub title: String,
    pub url: String,
    #[serde(default)]
    pub thumb: Option<String>,
    #[serde(default)]
    pub ext: String,
    pub kind: MediaKind,
    #[serde(default)]
    pub size_bytes: Option<u64>,
    #[serde(default)]
    pub duration_secs: Option<f64>,
    #[serde(default)]
    pub width: Option<u32>,
    #[serde(default)]
    pub height: Option<u32>,
    #[serde(default)]
    pub source: String,
    #[serde(default)]
    pub subpath: Option<String>,
    #[serde(default)]
    pub meta: BTreeMap<String, String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ProbeResult {
    pub url: String,
    pub route: RouteKind,
    pub title: String,
    #[serde(default)]
    pub author: Option<String>,
    #[serde(default)]
    pub thumb: Option<String>,
    pub is_collection: bool,
    pub items: Vec<ProbeItem>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct DownloadOutcome {
    pub files_saved: Vec<String>,
    pub total_bytes: u64,
    pub destination: String,
    pub skipped_existing: usize,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ProgressUpdate {
    pub percent: f32,
    pub downloaded_bytes: u64,
    pub total_bytes: Option<u64>,
    pub speed_bps: Option<u64>,
    pub eta_secs: Option<u64>,
    pub current_file: Option<String>,
    pub completed_files: usize,
    pub total_files: usize,
    pub status: String,
}

impl Default for ProgressUpdate {
    fn default() -> Self {
        Self {
            percent: 0.0,
            downloaded_bytes: 0,
            total_bytes: None,
            speed_bps: None,
            eta_secs: None,
            current_file: None,
            completed_files: 0,
            total_files: 1,
            status: String::new(),
        }
    }
}
