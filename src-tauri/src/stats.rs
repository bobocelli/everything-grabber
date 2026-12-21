use chrono::{Duration, Local, NaiveDate, Timelike};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::RwLock;

const VIDEO_EXTS: &[&str] = &[
    "mp4", "mkv", "webm", "mov", "avi", "m4v", "flv", "ts", "mts", "wmv", "ogv", "3gp",
];
const PICTURE_EXTS: &[&str] = &[
    "jpg", "jpeg", "png", "webp", "bmp", "tiff", "tif", "avif", "heic", "heif", "jxl", "svg",
];
const AUDIO_EXTS: &[&str] = &[
    "mp3", "m4a", "opus", "ogg", "flac", "wav", "aac", "wma", "alac", "aiff",
];

pub fn file_kind(path: &str) -> &'static str {
    let ext = Path::new(path)
        .extension()
        .and_then(|e| e.to_str())
        .unwrap_or("")
        .to_ascii_lowercase();
    if ext == "gif" {
        return "gif";
    }
    if VIDEO_EXTS.contains(&ext.as_str()) {
        return "video";
    }
    if PICTURE_EXTS.contains(&ext.as_str()) {
        return "picture";
    }
    if AUDIO_EXTS.contains(&ext.as_str()) {
        return "audio";
    }
    "other"
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
#[serde(default)]
pub struct DayStats {
    pub video: u64,
    pub gif: u64,
    pub picture: u64,
    pub audio: u64,
    pub other: u64,
    pub bytes: u64,
}

impl DayStats {
    pub fn total_files(&self) -> u64 {
        self.video + self.gif + self.picture + self.audio + self.other
    }
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(default)]
pub struct StatsData {
    pub days: BTreeMap<String, DayStats>,
    pub hosts: BTreeMap<String, u64>,
    pub albums: u64,
    pub night: bool,
    pub first: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct TotalsView {
    pub video: u64,
    pub gif: u64,
    pub picture: u64,
    pub audio: u64,
    pub other: u64,
    pub bytes: u64,
    pub files: u64,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct WeekDayView {
    pub date: String,
    pub label: String,
    pub files: u64,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct HostCountView {
    pub host: String,
    pub files: u64,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct GemView {
    pub id: &'static str,
    pub name: &'static str,
    pub palette: &'static str,
    pub owned: bool,
    pub how: &'static str,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct StatsSnapshot {
    pub totals: TotalsView,
    pub today: DayStats,
    pub streak: u64,
    pub week: Vec<WeekDayView>,
    pub top_hosts: Vec<HostCountView>,
    pub gems: Vec<GemView>,
    pub albums: u64,
    pub night: bool,
    pub first: String,
    pub best_day_files: u64,
    pub best_day_bytes: u64,
}

pub struct StatsStore {
    path: PathBuf,
    inner: RwLock<StatsData>,
}

impl StatsStore {
    pub fn new(path: PathBuf) -> Self {
        let data = fs::read_to_string(&path)
            .ok()
            .and_then(|raw| serde_json::from_str::<StatsData>(&raw).ok())
            .unwrap_or_default();
        Self {
            path,
            inner: RwLock::new(data),
        }
    }

    pub fn record(&self, files: &[String], host: &str, album: bool) -> Result<(), String> {
        if files.is_empty() {
            return Ok(());
        }
        let now = Local::now();
        let today = now.format("%Y-%m-%d").to_string();
        let is_night = now.hour() < 5;

        let mut data = self
            .inner
            .write()
            .map_err(|_| "Stats lock poisoned".to_string())?;

        let entry = data.days.entry(today.clone()).or_default();
        for f in files {
            match file_kind(f) {
                "video" => entry.video += 1,
                "gif" => entry.gif += 1,
                "picture" => entry.picture += 1,
                "audio" => entry.audio += 1,
                _ => entry.other += 1,
            }
            if let Ok(meta) = fs::metadata(f) {
                entry.bytes += meta.len();
            }
        }

        if !host.trim().is_empty() {
            *data.hosts.entry(host.to_string()).or_insert(0) += files.len() as u64;
        }
        if album {
            data.albums += 1;
        }
        if is_night {
            data.night = true;
        }
        if data.first.is_empty() {
            data.first = today;
        }

        self.write_atomic(&data)
    }

    pub fn snapshot(&self) -> StatsSnapshot {
        let today = Local::now().date_naive();
        let data = self
            .inner
            .read()
            .map(|g| g.clone())
            .unwrap_or_default();
        Self::build_snapshot(&data, today)
    }

    fn build_snapshot(data: &StatsData, today: NaiveDate) -> StatsSnapshot {
        let mut totals = TotalsView {
            video: 0,
            gif: 0,
            picture: 0,
            audio: 0,
            other: 0,
            bytes: 0,
            files: 0,
        };
        let mut best_day_files = 0u64;
        let mut best_day_bytes = 0u64;

        for day in data.days.values() {
            totals.video += day.video;
            totals.gif += day.gif;
            totals.picture += day.picture;
            totals.audio += day.audio;
            totals.other += day.other;
            totals.bytes += day.bytes;
            let day_files = day.total_files();
            if day_files > best_day_files {
                best_day_files = day_files;
            }
            if day.bytes > best_day_bytes {
                best_day_bytes = day.bytes;
            }
        }
        totals.files = totals.video + totals.gif + totals.picture + totals.audio + totals.other;

        let today_key = today.format("%Y-%m-%d").to_string();
        let today_stats = data.days.get(&today_key).cloned().unwrap_or_default();

        // Streak: count consecutive days ending today (or yesterday if today has 0 so far)
        let mut cursor = today;
        if Self::files_on(data, cursor) == 0 {
            cursor -= Duration::days(1);
        }
        let mut streak = 0u64;
        while Self::files_on(data, cursor) > 0 {
            streak += 1;
            cursor -= Duration::days(1);
        }

        // Last 7 days
        let week = (0..=6)
            .rev()
            .map(|offset| {
                let d = today - Duration::days(offset);
                let key = d.format("%Y-%m-%d").to_string();
                let label = d.format("%a").to_string();
                let files = data
                    .days
                    .get(&key)
                    .map(DayStats::total_files)
                    .unwrap_or(0);
                WeekDayView {
                    date: key,
                    label,
                    files,
                }
            })
            .collect();

        // Top hosts (sorted descending by count)
        let mut top_hosts: Vec<HostCountView> = data
            .hosts
            .iter()
            .map(|(host, &files)| HostCountView {
                host: host.clone(),
                files,
            })
            .collect();
        top_hosts.sort_by(|a, b| b.files.cmp(&a.files).then_with(|| a.host.cmp(&b.host)));
        top_hosts.truncate(10);

        let sites = data.hosts.len();
        let ten_gb: u64 = 10u64 << 30;
        let gems = vec![
            GemView {
                id: "first_light",
                name: "First Light",
                palette: "opal",
                owned: totals.files >= 1,
                how: "your first download",
            },
            GemView {
                id: "collector",
                name: "Collector",
                palette: "emerald",
                owned: totals.files >= 100,
                how: "100 files",
            },
            GemView {
                id: "hoarder",
                name: "Hoarder",
                palette: "sapphire",
                owned: totals.bytes >= ten_gb,
                how: "10 GB saved",
            },
            GemView {
                id: "explorer",
                name: "Explorer",
                palette: "amethyst",
                owned: sites >= 5,
                how: "5 different sites",
            },
            GemView {
                id: "on_fire",
                name: "On Fire",
                palette: "fire",
                owned: streak >= 7,
                how: "a 7-day streak",
            },
            GemView {
                id: "night_owl",
                name: "Night Owl",
                palette: "night",
                owned: data.night,
                how: "a download after midnight",
            },
            GemView {
                id: "album_hunter",
                name: "Album Hunter",
                palette: "rose",
                owned: data.albums >= 10,
                how: "10 albums",
            },
            GemView {
                id: "archivist",
                name: "Archivist",
                palette: "citrine",
                owned: totals.files >= 1000,
                how: "1,000 files",
            },
        ];

        StatsSnapshot {
            totals,
            today: today_stats,
            streak,
            week,
            top_hosts,
            gems,
            albums: data.albums,
            night: data.night,
            first: data.first.clone(),
            best_day_files,
            best_day_bytes,
        }
    }

    fn files_on(data: &StatsData, date: NaiveDate) -> u64 {
        let key = date.format("%Y-%m-%d").to_string();
        data.days.get(&key).map(DayStats::total_files).unwrap_or(0)
    }

    fn write_atomic(&self, data: &StatsData) -> Result<(), String> {
        if let Some(parent) = self.path.parent() {
            fs::create_dir_all(parent)
                .map_err(|e| format!("Failed to create stats directory: {e}"))?;
        }
        let serialized = serde_json::to_string(data)
            .map_err(|e| format!("Failed to serialize stats: {e}"))?;
        let tmp = self.path.with_extension("json.tmp");
        fs::write(&tmp, serialized).map_err(|e| format!("Failed to write temp stats: {e}"))?;
        fs::rename(&tmp, &self.path).map_err(|e| {
            let _ = fs::remove_file(&tmp);
            format!("Failed to replace stats file: {e}")
        })?;
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::{SystemTime, UNIX_EPOCH};

    #[test]
    fn parses_legacy_stats_and_computes_streak_and_gems() {
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let dir = std::env::temp_dir().join(format!("ytgrab-stats-test-{nanos}"));
        fs::create_dir_all(&dir).unwrap();
        let stats_path = dir.join("stats.json");

        let legacy = r#"{
            "days": {
                "2026-12-19": {"video": 2, "gif": 1, "picture": 5, "audio": 0, "other": 0, "bytes": 5000},
                "2026-12-20": {"video": 1, "gif": 0, "picture": 2, "audio": 1, "other": 0, "bytes": 3000}
            },
            "hosts": {"youtube.com": 3, "x.com": 9},
            "albums": 12,
            "night": true,
            "first": "2026-12-19"
        }"#;
        fs::write(&stats_path, legacy).unwrap();

        let store = StatsStore::new(stats_path);
        let data = store.inner.read().unwrap().clone();
        let snap = StatsStore::build_snapshot(&data, NaiveDate::from_ymd_opt(2026, 12, 21).unwrap());

        assert_eq!(snap.totals.files, 12);
        assert_eq!(snap.totals.video, 3);
        assert_eq!(snap.totals.picture, 7);
        assert_eq!(snap.totals.bytes, 8000);
        assert_eq!(snap.streak, 2);
        assert_eq!(snap.week.len(), 7);
        assert_eq!(snap.top_hosts[0].host, "x.com");
        assert!(snap.gems.iter().find(|g| g.id == "first_light").unwrap().owned);
        assert!(snap.gems.iter().find(|g| g.id == "night_owl").unwrap().owned);
        assert!(snap.gems.iter().find(|g| g.id == "album_hunter").unwrap().owned);
        assert!(!snap.gems.iter().find(|g| g.id == "collector").unwrap().owned);

        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn classifies_file_kinds() {
        assert_eq!(file_kind("clip.mp4"), "video");
        assert_eq!(file_kind("anim.GIF"), "gif");
        assert_eq!(file_kind("photo.webp"), "picture");
        assert_eq!(file_kind("song.opus"), "audio");
        assert_eq!(file_kind("archive.zip"), "other");
    }
}
