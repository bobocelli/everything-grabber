use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::RwLock;

pub const APP_NAME: &str = "YTGrab";

/// Returns the YTGrab app data directory, compatible with legacy YTGrab 4.x:
/// - Windows: `%APPDATA%\YTGrab`
/// - macOS: `~/Library/Application Support/YTGrab`
/// - Linux: `$XDG_CONFIG_HOME/YTGrab` or `~/.config/YTGrab`
pub fn app_data_dir() -> PathBuf {
    let base = if cfg!(target_os = "windows") {
        std::env::var_os("APPDATA")
            .map(PathBuf::from)
            .unwrap_or_else(|| home_dir().join("AppData").join("Roaming"))
    } else if cfg!(target_os = "macos") {
        home_dir().join("Library").join("Application Support")
    } else {
        std::env::var_os("XDG_CONFIG_HOME")
            .map(PathBuf::from)
            .unwrap_or_else(|| home_dir().join(".config"))
    };

    let dir = base.join(APP_NAME);
    let _ = fs::create_dir_all(&dir);
    dir
}

pub fn home_dir() -> PathBuf {
    if cfg!(target_os = "windows") {
        std::env::var_os("USERPROFILE")
            .map(PathBuf::from)
            .or_else(|| {
                let drive = std::env::var_os("HOMEDRIVE")?;
                let path = std::env::var_os("HOMEPATH")?;
                let mut combined = PathBuf::from(drive);
                combined.push(path);
                Some(combined)
            })
            .unwrap_or_else(|| PathBuf::from("."))
    } else {
        std::env::var_os("HOME")
            .map(PathBuf::from)
            .unwrap_or_else(|| PathBuf::from("."))
    }
}

pub fn default_download_dir() -> String {
    let home = home_dir();
    for name in ["Downloads", "Download"] {
        let candidate = home.join(name);
        if candidate.is_dir() {
            return candidate.to_string_lossy().to_string();
        }
    }
    home.to_string_lossy().to_string()
}

fn default_format() -> String {
    "Video · Best quality (MP4)".to_string()
}

fn default_cookies() -> String {
    "None".to_string()
}

fn default_yt_client() -> String {
    "Auto".to_string()
}

fn default_language() -> String {
    "auto".to_string()
}

fn default_theme() -> String {
    "auto".to_string()
}

fn default_true() -> bool {
    true
}

fn default_parallel() -> u8 {
    2
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(default)]
pub struct AppConfig {
    pub download_dir: String,
    pub format: String,
    pub playlist: bool,
    pub cookies: String,
    pub geometry: String,
    pub token: String,
    pub tray: bool,
    pub autostart: bool,
    pub turbo: bool,
    pub parallel: u8,
    pub clean_on_stop: bool,
    pub pick_files: bool,
    pub yt_client: String,
    pub impersonate_hosts: Vec<String>,
    pub see_through: bool,
    pub auto_update: bool,
    pub last_update_check: f64,
    pub update_pending: bool,

    // v5.0 additions
    pub language: String,
    pub theme: String,
    pub engine_paths: BTreeMap<String, String>,

    // Preserve unknown/legacy keys without data loss
    #[serde(flatten)]
    pub extra: BTreeMap<String, serde_json::Value>,
}

impl Default for AppConfig {
    fn default() -> Self {
        Self {
            download_dir: default_download_dir(),
            format: default_format(),
            playlist: false,
            cookies: default_cookies(),
            geometry: String::new(),
            token: String::new(),
            tray: default_true(),
            autostart: false,
            turbo: default_true(),
            parallel: default_parallel(),
            clean_on_stop: default_true(),
            pick_files: default_true(),
            yt_client: default_yt_client(),
            impersonate_hosts: Vec::new(),
            see_through: default_true(),
            auto_update: default_true(),
            last_update_check: 0.0,
            update_pending: false,
            language: default_language(),
            theme: default_theme(),
            engine_paths: BTreeMap::new(),
            extra: BTreeMap::new(),
        }
    }
}

impl AppConfig {
    pub fn normalize(&mut self) {
        if self.download_dir.trim().is_empty() || !Path::new(&self.download_dir).is_dir() {
            self.download_dir = default_download_dir();
        }
        self.parallel = self.parallel.clamp(1, 8);
        if !matches!(self.language.as_str(), "auto" | "it" | "en") {
            self.language = "auto".to_string();
        }
        if !matches!(self.theme.as_str(), "auto" | "light" | "dark") {
            self.theme = "auto".to_string();
        }
    }
}

pub struct ConfigStore {
    path: PathBuf,
    inner: RwLock<AppConfig>,
}

impl ConfigStore {
    pub fn new(path: PathBuf) -> Self {
        let mut cfg = Self::read_from_disk(&path).unwrap_or_default();
        cfg.normalize();
        Self {
            path,
            inner: RwLock::new(cfg),
        }
    }

    fn read_from_disk(path: &Path) -> Option<AppConfig> {
        let raw = fs::read_to_string(path).ok()?;
        serde_json::from_str::<AppConfig>(&raw).ok()
    }

    pub fn get(&self) -> AppConfig {
        self.inner
            .read()
            .map(|guard| guard.clone())
            .unwrap_or_default()
    }

    pub fn save(&self, mut next: AppConfig) -> Result<AppConfig, String> {
        next.normalize();
        self.write_atomic(&next)?;
        if let Ok(mut guard) = self.inner.write() {
            *guard = next.clone();
        }
        Ok(next)
    }

    pub fn update<F>(&self, f: F) -> Result<AppConfig, String>
    where
        F: FnOnce(&mut AppConfig),
    {
        let mut next = self.get();
        f(&mut next);
        self.save(next)
    }

    fn write_atomic(&self, cfg: &AppConfig) -> Result<(), String> {
        if let Some(parent) = self.path.parent() {
            fs::create_dir_all(parent)
                .map_err(|e| format!("Failed to create config directory: {e}"))?;
        }
        let serialized = serde_json::to_string_pretty(cfg)
            .map_err(|e| format!("Failed to serialize config: {e}"))?;
        let tmp = self.path.with_extension("json.tmp");
        fs::write(&tmp, serialized).map_err(|e| format!("Failed to write temp config: {e}"))?;
        fs::rename(&tmp, &self.path).map_err(|e| {
            let _ = fs::remove_file(&tmp);
            format!("Failed to replace config file: {e}")
        })?;
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::{SystemTime, UNIX_EPOCH};

    fn temp_config_path(label: &str) -> PathBuf {
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        std::env::temp_dir()
            .join(format!("ytgrab-cfg-test-{label}-{nanos}"))
            .join("config.json")
    }

    #[test]
    fn loads_legacy_config_and_preserves_extra_keys() {
        let path = temp_config_path("legacy");
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        let legacy_json = r#"{
            "download_dir": "",
            "token": "abc-123-token",
            "tray": false,
            "parallel": 4,
            "legacy_custom_key": "keep-me"
        }"#;
        fs::write(&path, legacy_json).unwrap();

        let store = ConfigStore::new(path.clone());
        let cfg = store.get();
        assert_eq!(cfg.token, "abc-123-token");
        assert!(!cfg.tray);
        assert_eq!(cfg.parallel, 4);
        assert_eq!(cfg.language, "auto");
        assert_eq!(cfg.theme, "auto");
        assert_eq!(
            cfg.extra.get("legacy_custom_key").and_then(|v| v.as_str()),
            Some("keep-me")
        );

        let updated = store
            .update(|c| {
                c.language = "it".to_string();
                c.parallel = 99; // should clamp to 8
            })
            .unwrap();
        assert_eq!(updated.language, "it");
        assert_eq!(updated.parallel, 8);

        let reloaded = ConfigStore::new(path.clone()).get();
        assert_eq!(reloaded.language, "it");
        assert_eq!(reloaded.token, "abc-123-token");
        assert_eq!(
            reloaded
                .extra
                .get("legacy_custom_key")
                .and_then(|v| v.as_str()),
            Some("keep-me")
        );

        let _ = fs::remove_dir_all(path.parent().unwrap());
    }
}
