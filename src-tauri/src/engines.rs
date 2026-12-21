use crate::config::ConfigStore;
use futures_util::StreamExt;
use serde::Serialize;
use std::collections::HashMap;
use std::fs::{self, File};
use std::io::{self, BufWriter, Read, Write};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex, OnceLock};
use std::time::Duration;

#[cfg(target_os = "windows")]
use std::os::windows::process::CommandExt;

#[cfg(target_os = "windows")]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct EngineStatus {
    pub id: String,
    pub name: String,
    pub description: String,
    pub required: bool,
    pub available: bool,
    pub source: String, // "custom" | "managed" | "system" | "missing"
    pub path: Option<String>,
    pub version: Option<String>,
    pub installing: bool,
    pub can_auto_install: bool,
    pub can_uninstall: bool,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct EngineInstallProgress {
    pub engine_id: String,
    pub stage: String, // "starting" | "downloading" | "extracting" | "verifying" | "done" | "error" | "cancelled"
    pub percent: Option<u8>,
    pub message: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct EngineUpdateResult {
    pub status: EngineStatus,
    pub updated: bool,
}

#[derive(Debug, Clone)]
pub struct ResolvedEngine {
    pub path: PathBuf,
    pub source: &'static str,
}

#[derive(Debug, Clone, Copy)]
struct EngineSpec {
    id: &'static str,
    name: &'static str,
    description: &'static str,
    binary: &'static str,
    version_args: &'static [&'static str],
    required: bool,
    brew_pkg: Option<&'static str>,
}

const ENGINE_SPECS: &[EngineSpec] = &[
    EngineSpec {
        id: "yt-dlp",
        name: "yt-dlp",
        description: "Video & audio engine (YouTube + 1,800 sites)",
        binary: "yt-dlp",
        version_args: &["--version"],
        required: true,
        brew_pkg: Some("yt-dlp"),
    },
    EngineSpec {
        id: "gallery-dl",
        name: "gallery-dl",
        description: "Image & gallery engine (X, Instagram, albums)",
        binary: "gallery-dl",
        version_args: &["--version"],
        required: true,
        brew_pkg: Some("gallery-dl"),
    },
    EngineSpec {
        id: "ffmpeg",
        name: "FFmpeg",
        description: "Muxing, audio extraction & media probing (ffmpeg + ffprobe)",
        binary: "ffmpeg",
        version_args: &["-version"],
        required: true,
        brew_pkg: Some("ffmpeg"),
    },
    EngineSpec {
        id: "aria2c",
        name: "aria2c",
        description: "Turbo multi-connection downloader",
        binary: "aria2c",
        version_args: &["--version"],
        required: false,
        brew_pkg: Some("aria2"),
    },
    EngineSpec {
        id: "deno",
        name: "Deno",
        description: "Optional JS runtime for YouTube challenges",
        binary: "deno",
        version_args: &["--version"],
        required: false,
        brew_pkg: Some("deno"),
    },
];

static GLOBAL_MANAGER: OnceLock<Arc<EngineManager>> = OnceLock::new();

pub fn init_global_manager(mgr: Arc<EngineManager>) {
    let _ = GLOBAL_MANAGER.set(mgr);
}

pub fn global_manager() -> Option<Arc<EngineManager>> {
    GLOBAL_MANAGER.get().cloned()
}

fn find_spec(id: &str) -> Option<&'static EngineSpec> {
    ENGINE_SPECS.iter().find(|s| s.id == id)
}

pub fn binary_filename(base: &str) -> String {
    if cfg!(target_os = "windows") && !base.ends_with(".exe") {
        format!("{base}.exe")
    } else {
        base.to_string()
    }
}

struct ActiveInstall {
    cancel: Arc<AtomicBool>,
    child_pid: Arc<Mutex<Option<u32>>>,
}

pub struct EngineManager {
    bin_dir: PathBuf,
    config: Arc<ConfigStore>,
    active: Mutex<HashMap<String, ActiveInstall>>,
    version_cache: Mutex<HashMap<String, (PathBuf, Option<String>)>>,
}

impl EngineManager {
    pub fn new(app_data_dir: PathBuf, config: Arc<ConfigStore>) -> Self {
        let bin_dir = app_data_dir.join("bin");
        let _ = fs::create_dir_all(&bin_dir);
        Self {
            bin_dir,
            config,
            active: Mutex::new(HashMap::new()),
            version_cache: Mutex::new(HashMap::new()),
        }
    }

    pub fn invalidate_version_cache(&self, id: &str) {
        if let Ok(mut cache) = self.version_cache.lock() {
            cache.remove(id);
        }
    }

    fn cached_version(&self, id: &str, path: &Path) -> Option<Option<String>> {
        self.version_cache
            .lock()
            .ok()
            .and_then(|cache| cache.get(id).filter(|(p, _)| p == path).map(|(_, v)| v.clone()))
    }

    fn store_cached_version(&self, id: &str, path: PathBuf, version: Option<String>) {
        if let Ok(mut cache) = self.version_cache.lock() {
            cache.insert(id.to_string(), (path, version));
        }
    }

    pub fn bin_dir(&self) -> &Path {
        &self.bin_dir
    }

    pub fn managed_binary_path(&self, binary_base: &str) -> PathBuf {
        self.bin_dir.join(binary_filename(binary_base))
    }

    fn custom_path_for(&self, id: &str) -> Option<PathBuf> {
        let cfg = self.config.get();
        cfg.engine_paths
            .get(id)
            .map(|s| s.trim())
            .filter(|s| !s.is_empty())
            .map(PathBuf::from)
    }

    pub fn resolve(&self, id: &str) -> Option<ResolvedEngine> {
        let spec = find_spec(id)?;

        if let Some(custom) = self.custom_path_for(id) {
            if custom.is_file() {
                return Some(ResolvedEngine {
                    path: custom,
                    source: "custom",
                });
            }
        }

        let managed = self.managed_binary_path(spec.binary);
        if managed.is_file() {
            return Some(ResolvedEngine {
                path: managed,
                source: "managed",
            });
        }

        if let Some(sys) = resolve_system_binary(spec.binary) {
            return Some(ResolvedEngine {
                path: sys,
                source: "system",
            });
        }

        None
    }

    pub fn resolve_ffprobe(&self) -> Option<PathBuf> {
        if let Some(ffmpeg) = self.resolve("ffmpeg") {
            if let Some(parent) = ffmpeg.path.parent() {
                let sibling = parent.join(binary_filename("ffprobe"));
                if sibling.is_file() {
                    return Some(sibling);
                }
            }
        }
        let managed = self.managed_binary_path("ffprobe");
        if managed.is_file() {
            return Some(managed);
        }
        resolve_system_binary("ffprobe")
    }

    /// Instant status check (< 1ms) without spawning any subprocesses.
    /// Uses cached version strings when already probed.
    pub fn list_statuses_fast(&self) -> Vec<EngineStatus> {
        ENGINE_SPECS
            .iter()
            .map(|spec| {
                let resolved = self.resolve(spec.id);
                let installing = self.is_installing(spec.id);
                let (available, source, path, version) = match resolved {
                    Some(res) => {
                        let ver = self.cached_version(spec.id, &res.path).flatten();
                        (
                            true,
                            res.source.to_string(),
                            Some(res.path.to_string_lossy().to_string()),
                            ver,
                        )
                    }
                    None => (false, "missing".to_string(), None, None),
                };
                let managed_exists = self.managed_binary_path(spec.binary).is_file();
                EngineStatus {
                    id: spec.id.to_string(),
                    name: spec.name.to_string(),
                    description: spec.description.to_string(),
                    required: spec.required,
                    available,
                    source,
                    path,
                    version,
                    installing,
                    can_auto_install: supports_auto_install(spec),
                    can_uninstall: managed_exists,
                }
            })
            .collect()
    }

    /// Probes engine versions in parallel, reusing cached versions unless `force_refresh` is true.
    pub fn list_statuses_parallel(&self, force_refresh: bool) -> Vec<EngineStatus> {
        std::thread::scope(|scope| {
            let handles: Vec<_> = ENGINE_SPECS
                .iter()
                .map(|spec| {
                    scope.spawn(move || {
                        let resolved = self.resolve(spec.id);
                        let installing = self.is_installing(spec.id);
                        let (available, source, path, version) = match resolved {
                            Some(res) => {
                                let ver = if !force_refresh {
                                    if let Some(cached) = self.cached_version(spec.id, &res.path) {
                                        cached
                                    } else {
                                        let probed = probe_version(spec.id, &res.path, spec.version_args);
                                        self.store_cached_version(
                                            spec.id,
                                            res.path.clone(),
                                            probed.clone(),
                                        );
                                        probed
                                    }
                                } else {
                                    let probed = probe_version(spec.id, &res.path, spec.version_args);
                                    self.store_cached_version(
                                        spec.id,
                                        res.path.clone(),
                                        probed.clone(),
                                    );
                                    probed
                                };
                                (
                                    true,
                                    res.source.to_string(),
                                    Some(res.path.to_string_lossy().to_string()),
                                    ver,
                                )
                            }
                            None => (false, "missing".to_string(), None, None),
                        };
                        let managed_exists = self.managed_binary_path(spec.binary).is_file();
                        EngineStatus {
                            id: spec.id.to_string(),
                            name: spec.name.to_string(),
                            description: spec.description.to_string(),
                            required: spec.required,
                            available,
                            source,
                            path,
                            version,
                            installing,
                            can_auto_install: supports_auto_install(spec),
                            can_uninstall: managed_exists,
                        }
                    })
                })
                .collect();

            handles
                .into_iter()
                .filter_map(|h| h.join().ok())
                .collect()
        })
    }

    pub fn list_statuses(&self) -> Vec<EngineStatus> {
        self.list_statuses_parallel(false)
    }

    pub fn set_custom_path(&self, id: &str, path: Option<String>) -> Result<EngineStatus, String> {
        let spec = find_spec(id).ok_or_else(|| format!("Unknown engine: {id}"))?;
        let trimmed = path.unwrap_or_default().trim().to_string();

        if !trimmed.is_empty() {
            let p = Path::new(&trimmed);
            if !p.is_file() {
                return Err(format!("Executable not found: {trimmed}"));
            }
            if probe_version(spec.id, p, spec.version_args).is_none() {
                return Err(format!(
                    "File exists but failed version check for {}: {trimmed}",
                    spec.name
                ));
            }
        }

        self.config.update(|cfg| {
            if trimmed.is_empty() {
                cfg.engine_paths.remove(id);
            } else {
                cfg.engine_paths.insert(id.to_string(), trimmed.clone());
            }
        })?;

        self.invalidate_version_cache(id);
        self.list_statuses()
            .into_iter()
            .find(|s| s.id == id)
            .ok_or_else(|| format!("Engine not found: {id}"))
    }

    pub fn uninstall_managed(&self, id: &str) -> Result<EngineStatus, String> {
        let spec = find_spec(id).ok_or_else(|| format!("Unknown engine: {id}"))?;
        if self.is_installing(id) {
            return Err(format!("{} is currently installing.", spec.name));
        }

        let main_bin = self.managed_binary_path(spec.binary);
        if main_bin.is_file() {
            fs::remove_file(&main_bin)
                .map_err(|e| format!("Failed to remove {}: {e}", main_bin.display()))?;
        }
        if spec.id == "ffmpeg" {
            let probe_bin = self.managed_binary_path("ffprobe");
            if probe_bin.is_file() {
                let _ = fs::remove_file(probe_bin);
            }
        }

        self.invalidate_version_cache(id);
        self.list_statuses()
            .into_iter()
            .find(|s| s.id == id)
            .ok_or_else(|| format!("Engine not found: {id}"))
    }

    pub fn is_installing(&self, id: &str) -> bool {
        self.active
            .lock()
            .map(|m| m.contains_key(id))
            .unwrap_or(false)
    }

    fn register_install(&self, id: &str) -> Result<(Arc<AtomicBool>, Arc<Mutex<Option<u32>>>), String> {
        let mut map = self
            .active
            .lock()
            .map_err(|_| "Install lock poisoned".to_string())?;
        if map.contains_key(id) {
            return Err(format!("Engine '{id}' is already installing."));
        }
        let cancel = Arc::new(AtomicBool::new(false));
        let child_pid = Arc::new(Mutex::new(None));
        map.insert(
            id.to_string(),
            ActiveInstall {
                cancel: Arc::clone(&cancel),
                child_pid: Arc::clone(&child_pid),
            },
        );
        Ok((cancel, child_pid))
    }

    fn unregister_install(&self, id: &str) {
        if let Ok(mut map) = self.active.lock() {
            map.remove(id);
        }
    }

    pub fn cancel_install(&self, id: &str) -> bool {
        if let Ok(map) = self.active.lock() {
            if let Some(active) = map.get(id) {
                active.cancel.store(true, Ordering::SeqCst);
                if let Ok(pid_guard) = active.child_pid.lock() {
                    if let Some(pid) = *pid_guard {
                        kill_process(pid);
                    }
                }
                return true;
            }
        }
        false
    }

    pub fn cancel_all(&self) {
        if let Ok(map) = self.active.lock() {
            for active in map.values() {
                active.cancel.store(true, Ordering::SeqCst);
                if let Ok(pid_guard) = active.child_pid.lock() {
                    if let Some(pid) = *pid_guard {
                        kill_process(pid);
                    }
                }
            }
        }
    }

    /// Checks whether a newer GitHub release is available before downloading.
    /// Skips re-downloading when the installed version already matches the latest tag.
    pub fn update_if_needed<F>(&self, id: &str, mut on_progress: F) -> Result<EngineUpdateResult, String>
    where
        F: FnMut(EngineInstallProgress),
    {
        let spec = find_spec(id).ok_or_else(|| format!("Unknown engine: {id}"))?;
        if let (Some(resolved), Some(repo)) = (self.resolve(id), github_repo_for_engine(id)) {
            on_progress(EngineInstallProgress {
                engine_id: id.to_string(),
                stage: "starting".to_string(),
                percent: None,
                message: format!("Checking {} updates...", spec.name),
            });

            let local_ver = self
                .cached_version(id, &resolved.path)
                .flatten()
                .or_else(|| {
                    let v = probe_version(spec.id, &resolved.path, spec.version_args);
                    self.store_cached_version(id, resolved.path.clone(), v.clone());
                    v
                });

            if let (Some(local), Ok(remote_tag)) = (local_ver.as_deref(), fetch_latest_github_tag(repo)) {
                if versions_match(local, &remote_tag) {
                    let status = self
                        .list_statuses_fast()
                        .into_iter()
                        .find(|s| s.id == id)
                        .ok_or_else(|| format!("Engine not found: {id}"))?;
                    on_progress(EngineInstallProgress {
                        engine_id: id.to_string(),
                        stage: "done".to_string(),
                        percent: Some(100),
                        message: format!("{} is up to date ({local})", spec.name),
                    });
                    return Ok(EngineUpdateResult {
                        status,
                        updated: false,
                    });
                }
            }
        }

        self.invalidate_version_cache(id);
        let status = self.install_engine(id, on_progress)?;
        self.invalidate_version_cache(id);
        Ok(EngineUpdateResult {
            status,
            updated: true,
        })
    }

    pub fn install_engine<F>(&self, id: &str, mut on_progress: F) -> Result<EngineStatus, String>
    where
        F: FnMut(EngineInstallProgress),
    {
        let spec = find_spec(id).ok_or_else(|| format!("Unknown engine: {id}"))?;
        let (cancel, child_pid) = self.register_install(id)?;

        on_progress(EngineInstallProgress {
            engine_id: id.to_string(),
            stage: "starting".to_string(),
            percent: Some(0),
            message: format!("Preparing {}...", spec.name),
        });

        let result = self.install_engine_inner(spec, &cancel, &child_pid, &mut on_progress);
        self.unregister_install(id);

        match result {
            Ok(()) => {
                on_progress(EngineInstallProgress {
                    engine_id: id.to_string(),
                    stage: "verifying".to_string(),
                    percent: Some(96),
                    message: format!("Verifying {}...", spec.name),
                });
                let status = self
                    .list_statuses()
                    .into_iter()
                    .find(|s| s.id == id)
                    .ok_or_else(|| format!("Engine not found: {id}"))?;
                if !status.available {
                    let err = format!("{} finished installing but could not be found.", spec.name);
                    on_progress(EngineInstallProgress {
                        engine_id: id.to_string(),
                        stage: "error".to_string(),
                        percent: None,
                        message: err.clone(),
                    });
                    return Err(err);
                }
                on_progress(EngineInstallProgress {
                    engine_id: id.to_string(),
                    stage: "done".to_string(),
                    percent: Some(100),
                    message: format!(
                        "{} ready{}",
                        spec.name,
                        status
                            .version
                            .as_deref()
                            .map(|v| format!(" ({v})"))
                            .unwrap_or_default()
                    ),
                });
                Ok(status)
            }
            Err(err) => {
                let stage = if cancel.load(Ordering::SeqCst) {
                    "cancelled"
                } else {
                    "error"
                };
                on_progress(EngineInstallProgress {
                    engine_id: id.to_string(),
                    stage: stage.to_string(),
                    percent: None,
                    message: err.clone(),
                });
                Err(err)
            }
        }
    }

    fn install_engine_inner<F>(
        &self,
        spec: &EngineSpec,
        cancel: &Arc<AtomicBool>,
        child_pid: &Arc<Mutex<Option<u32>>>,
        on_progress: &mut F,
    ) -> Result<(), String>
    where
        F: FnMut(EngineInstallProgress),
    {
        fs::create_dir_all(&self.bin_dir)
            .map_err(|e| format!("Failed to create bin directory: {e}"))?;

        if let Some(plan) = portable_download_plan(spec.id)? {
            return self.execute_download_plan(spec, plan, cancel, child_pid, on_progress);
        }

        #[cfg(target_os = "macos")]
        if let Some(pkg) = spec.brew_pkg {
            return install_via_homebrew(spec.id, pkg, cancel, child_pid, on_progress);
        }

        Err(format!(
            "Automatic install is not available for {} on this platform. Set a custom path in Settings.",
            spec.name
        ))
    }

    fn execute_download_plan<F>(
        &self,
        spec: &EngineSpec,
        plan: DownloadPlan,
        cancel: &Arc<AtomicBool>,
        child_pid: &Arc<Mutex<Option<u32>>>,
        on_progress: &mut F,
    ) -> Result<(), String>
    where
        F: FnMut(EngineInstallProgress),
    {
        match plan {
            DownloadPlan::DirectBinary { url, target_name } => {
                let dest = self.bin_dir.join(&target_name);
                let tmp = self.bin_dir.join(format!("{target_name}.download"));
                let _ = fs::remove_file(&tmp);

                download_file_native(spec.id, &url, &tmp, cancel, child_pid, on_progress)?;
                set_executable_permissions(&tmp)?;
                replace_file(&tmp, &dest)?;
                Ok(())
            }
            DownloadPlan::ZipBinaries { url, binaries } => {
                let archive = self.bin_dir.join(format!("{}.zip.download", spec.id));
                let _ = fs::remove_file(&archive);

                download_file_native(spec.id, &url, &archive, cancel, child_pid, on_progress)?;

                on_progress(EngineInstallProgress {
                    engine_id: spec.id.to_string(),
                    stage: "extracting".to_string(),
                    percent: Some(90),
                    message: format!("Extracting {}...", spec.name),
                });

                let wanted: Vec<&str> = binaries.iter().map(String::as_str).collect();
                let res = extract_binaries_from_zip(&archive, &self.bin_dir, &wanted);
                let _ = fs::remove_file(&archive);
                let extracted = res?;
                for bin_path in extracted {
                    set_executable_permissions(&bin_path)?;
                }
                Ok(())
            }
            DownloadPlan::MultiZipBinaries(items) => {
                let total = items.len().max(1);
                for (idx, (url, bin_name)) in items.into_iter().enumerate() {
                    let archive = self.bin_dir.join(format!("{}-{idx}.zip.download", spec.id));
                    let _ = fs::remove_file(&archive);

                    download_file_native(spec.id, &url, &archive, cancel, child_pid, on_progress)?;
                    on_progress(EngineInstallProgress {
                        engine_id: spec.id.to_string(),
                        stage: "extracting".to_string(),
                        percent: Some(((idx + 1) * 90 / total) as u8),
                        message: format!("Extracting {bin_name}..."),
                    });
                    let extracted = extract_binaries_from_zip(&archive, &self.bin_dir, &[bin_name.as_str()]);
                    let _ = fs::remove_file(&archive);
                    for bin_path in extracted? {
                        set_executable_permissions(&bin_path)?;
                    }
                }
                Ok(())
            }
        }
    }
}

enum DownloadPlan {
    DirectBinary { url: String, target_name: String },
    ZipBinaries { url: String, binaries: Vec<String> },
    MultiZipBinaries(Vec<(String, String)>),
}

fn supports_auto_install(spec: &EngineSpec) -> bool {
    if cfg!(target_os = "windows") {
        matches!(spec.id, "yt-dlp" | "gallery-dl" | "ffmpeg" | "aria2c" | "deno")
    } else if cfg!(target_os = "macos") {
        matches!(spec.id, "yt-dlp" | "gallery-dl" | "ffmpeg" | "deno")
            || (spec.brew_pkg.is_some() && find_brew().is_some())
    } else {
        matches!(spec.id, "yt-dlp" | "gallery-dl" | "deno")
    }
}

fn portable_download_plan(id: &str) -> Result<Option<DownloadPlan>, String> {
    match (id, std::env::consts::OS, std::env::consts::ARCH) {
        // yt-dlp
        ("yt-dlp", "windows", _) => Ok(Some(DownloadPlan::DirectBinary {
            url: "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe".to_string(),
            target_name: "yt-dlp.exe".to_string(),
        })),
        ("yt-dlp", "macos", _) => Ok(Some(DownloadPlan::DirectBinary {
            url: "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp_macos"
                .to_string(),
            target_name: "yt-dlp".to_string(),
        })),
        ("yt-dlp", "linux", _) => Ok(Some(DownloadPlan::DirectBinary {
            url: "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp".to_string(),
            target_name: "yt-dlp".to_string(),
        })),

        // gallery-dl (mikf moved release binaries to Codeberg; gdl-org/builds hosts GitHub builds)
        ("gallery-dl", "windows", _) => {
            let url = resolve_codeberg_asset_url("mikf/gallery-dl", "gallery-dl.exe")
                .unwrap_or_else(|_| {
                    "https://github.com/gdl-org/builds/releases/latest/download/gallery-dl_windows.exe"
                        .to_string()
                });
            Ok(Some(DownloadPlan::DirectBinary {
                url,
                target_name: "gallery-dl.exe".to_string(),
            }))
        }
        ("gallery-dl", "macos", _) => Ok(Some(DownloadPlan::DirectBinary {
            url: "https://github.com/gdl-org/builds/releases/latest/download/gallery-dl_macos"
                .to_string(),
            target_name: "gallery-dl".to_string(),
        })),
        ("gallery-dl", "linux", _) => {
            let url = resolve_codeberg_asset_url("mikf/gallery-dl", "gallery-dl.bin")
                .unwrap_or_else(|_| {
                    "https://github.com/gdl-org/builds/releases/latest/download/gallery-dl_linux"
                        .to_string()
                });
            Ok(Some(DownloadPlan::DirectBinary {
                url,
                target_name: "gallery-dl".to_string(),
            }))
        }

        // ffmpeg + ffprobe
        ("ffmpeg", "windows", _) => Ok(Some(DownloadPlan::ZipBinaries {
            url: "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip".to_string(),
            binaries: vec!["ffmpeg.exe".to_string(), "ffprobe.exe".to_string()],
        })),
        ("ffmpeg", "macos", _) => Ok(Some(DownloadPlan::MultiZipBinaries(vec![
            (
                "https://evermeet.cx/ffmpeg/getrelease/zip".to_string(),
                "ffmpeg".to_string(),
            ),
            (
                "https://evermeet.cx/ffmpeg/getrelease/ffprobe/zip".to_string(),
                "ffprobe".to_string(),
            ),
        ]))),

        // aria2c
        ("aria2c", "windows", _) => {
            let url = resolve_github_asset_url("aria2/aria2", "win-64bit", ".zip")?;
            Ok(Some(DownloadPlan::ZipBinaries {
                url,
                binaries: vec!["aria2c.exe".to_string()],
            }))
        }

        // deno
        ("deno", "windows", _) => Ok(Some(DownloadPlan::ZipBinaries {
            url: "https://github.com/denoland/deno/releases/latest/download/deno-x86_64-pc-windows-msvc.zip".to_string(),
            binaries: vec!["deno.exe".to_string()],
        })),
        ("deno", "macos", "aarch64") => Ok(Some(DownloadPlan::ZipBinaries {
            url: "https://github.com/denoland/deno/releases/latest/download/deno-aarch64-apple-darwin.zip".to_string(),
            binaries: vec!["deno".to_string()],
        })),
        ("deno", "macos", _) => Ok(Some(DownloadPlan::ZipBinaries {
            url: "https://github.com/denoland/deno/releases/latest/download/deno-x86_64-apple-darwin.zip".to_string(),
            binaries: vec!["deno".to_string()],
        })),
        ("deno", "linux", "x86_64") => Ok(Some(DownloadPlan::ZipBinaries {
            url: "https://github.com/denoland/deno/releases/latest/download/deno-x86_64-unknown-linux-gnu.zip".to_string(),
            binaries: vec!["deno".to_string()],
        })),

        _ => Ok(None),
    }
}

fn run_async<F, T>(fut: F) -> Result<T, String>
where
    F: std::future::Future<Output = Result<T, String>>,
{
    if let Ok(handle) = tokio::runtime::Handle::try_current() {
        handle.block_on(fut)
    } else {
        let rt = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .map_err(|e| format!("Failed to initialize async HTTP runtime: {e}"))?;
        rt.block_on(fut)
    }
}

fn build_engine_http_client(
    follow_redirects: bool,
    timeout_secs: u64,
) -> Result<reqwest::Client, String> {
    let policy = if follow_redirects {
        reqwest::redirect::Policy::limited(10)
    } else {
        reqwest::redirect::Policy::none()
    };
    reqwest::Client::builder()
        .user_agent("OmniGrab/5.1")
        .connect_timeout(Duration::from_secs(20))
        .timeout(Duration::from_secs(timeout_secs))
        .redirect(policy)
        .build()
        .map_err(|e| format!("Failed to initialize HTTP client: {e}"))
}

fn fetch_json_native(url: &str, accept: &str, label: &str) -> Result<serde_json::Value, String> {
    run_async(async move {
        let client = build_engine_http_client(true, 15)?;
        let resp = client
            .get(url)
            .header(reqwest::header::ACCEPT, accept)
            .send()
            .await
            .map_err(|e| format!("Failed to query {label}: {e}"))?;
        if !resp.status().is_success() {
            return Err(format!(
                "{label} returned HTTP status {}",
                resp.status().as_u16()
            ));
        }
        resp.json::<serde_json::Value>()
            .await
            .map_err(|e| format!("Invalid {label} response: {e}"))
    })
}

fn resolve_codeberg_asset_url(repo: &str, exact_name: &str) -> Result<String, String> {
    let api_url = format!("https://codeberg.org/api/v1/repos/{repo}/releases/latest");
    let json = fetch_json_native(&api_url, "application/json", &format!("Codeberg ({repo})"))?;
    let assets = json
        .get("assets")
        .and_then(|v| v.as_array())
        .ok_or_else(|| format!("No release assets found for {repo}"))?;

    for asset in assets {
        let name = asset.get("name").and_then(|v| v.as_str()).unwrap_or("");
        let dl = asset
            .get("browser_download_url")
            .and_then(|v| v.as_str())
            .unwrap_or("");
        if name.eq_ignore_ascii_case(exact_name) && !dl.is_empty() {
            return Ok(dl.to_string());
        }
    }

    Err(format!(
        "No matching release asset ({exact_name}) found for {repo}"
    ))
}

fn resolve_github_asset_url(repo: &str, contains: &str, suffix: &str) -> Result<String, String> {
    let api_url = format!("https://api.github.com/repos/{repo}/releases/latest");
    let json = fetch_json_native(
        &api_url,
        "application/vnd.github+json",
        &format!("GitHub ({repo})"),
    )?;
    let assets = json
        .get("assets")
        .and_then(|v| v.as_array())
        .ok_or_else(|| format!("No release assets found for {repo}"))?;

    for asset in assets {
        let name = asset.get("name").and_then(|v| v.as_str()).unwrap_or("");
        let dl = asset
            .get("browser_download_url")
            .and_then(|v| v.as_str())
            .unwrap_or("");
        if name.contains(contains) && name.ends_with(suffix) && !dl.is_empty() {
            return Ok(dl.to_string());
        }
    }

    Err(format!(
        "No matching release asset (*{contains}*{suffix}) found for {repo}"
    ))
}

/// Downloads an engine binary or archive using native Rust `reqwest` (`rustls-tls`),
/// avoiding Windows `curl.exe` Schannel revocation (`exit code 35`) issues.
/// Automatically retries transient network errors, and falls back to `curl --ssl-no-revoke`
/// only if a corporate/antivirus MITM proxy rejects rustls's bundled WebPKI roots.
fn download_file_native<F>(
    engine_id: &str,
    url: &str,
    dest: &Path,
    cancel: &Arc<AtomicBool>,
    child_pid: &Arc<Mutex<Option<u32>>>,
    on_progress: &mut F,
) -> Result<(), String>
where
    F: FnMut(EngineInstallProgress),
{
    let mut last_err = String::new();
    let mut saw_tls_error = false;

    for attempt in 0..3 {
        if cancel.load(Ordering::SeqCst) {
            let _ = fs::remove_file(dest);
            return Err("Download cancelled.".to_string());
        }
        if attempt > 0 {
            std::thread::sleep(Duration::from_millis(800 * attempt as u64));
        }

        match download_once_reqwest(engine_id, url, dest, cancel, on_progress) {
            Ok(()) => return Ok(()),
            Err(err) => {
                let _ = fs::remove_file(dest);
                if cancel.load(Ordering::SeqCst) {
                    return Err("Download cancelled.".to_string());
                }
                let low = err.to_ascii_lowercase();
                if low.contains("tls")
                    || low.contains("ssl")
                    || low.contains("certificate")
                    || low.contains("handshake")
                {
                    saw_tls_error = true;
                    last_err = err;
                    break;
                }
                // Don't retry permanent 4xx errors or disk write errors
                if low.contains("unavailable on the server") || low.contains("could not write") {
                    return Err(err);
                }
                last_err = err;
            }
        }
    }

    // Fallback to system curl with `--ssl-no-revoke` only for corporate/antivirus MITM CA cases
    if saw_tls_error && find_curl().is_some() {
        if download_with_curl(engine_id, url, dest, cancel, child_pid, on_progress).is_ok() {
            return Ok(());
        }
    }

    Err(last_err)
}

fn download_once_reqwest<F>(
    engine_id: &str,
    url: &str,
    dest: &Path,
    cancel: &Arc<AtomicBool>,
    on_progress: &mut F,
) -> Result<(), String>
where
    F: FnMut(EngineInstallProgress),
{
    run_async(async {
        let client = build_engine_http_client(true, 600)?;
        let resp = client.get(url).send().await.map_err(|e| {
            let msg = e.to_string();
            let low = msg.to_ascii_lowercase();
            if e.is_timeout() {
                format!("Connection timed out while downloading {engine_id}. Check your internet connection and retry.")
            } else if low.contains("certificate") || low.contains("tls") || low.contains("ssl") || low.contains("handshake") {
                format!("Secure connection (TLS/SSL) failed while downloading {engine_id}. Check your system clock or proxy.")
            } else if e.is_connect() {
                format!("Could not connect to the download server for {engine_id}. Check your internet connection or firewall.")
            } else {
                format!("Network error while downloading {engine_id}: {msg}")
            }
        })?;

        let status = resp.status();
        if !status.is_success() {
            return Err(format!(
                "The download file for {engine_id} is currently unavailable on the server (HTTP {}). Try again later.",
                status.as_u16()
            ));
        }

        let total = resp.content_length();
        let file = File::create(dest).map_err(|e| {
            format!("Could not write {engine_id} to disk: {e}. Check free disk space and antivirus.")
        })?;
        let mut writer = BufWriter::with_capacity(64 * 1024, file);

        let mut downloaded: u64 = 0;
        let mut last_pct: Option<u8> = None;
        let mut last_mb: u64 = 0;
        let mut stream = resp.bytes_stream();

        while let Some(chunk_res) = stream.next().await {
            if cancel.load(Ordering::SeqCst) {
                return Err("Download cancelled.".to_string());
            }
            let chunk = chunk_res.map_err(|_| {
                format!("Download of {engine_id} was interrupted before finishing. Please try again.")
            })?;
            writer.write_all(&chunk).map_err(|e| {
                format!("Could not write {engine_id} to disk: {e}. Check free disk space and antivirus.")
            })?;
            downloaded += chunk.len() as u64;

            if let Some(tot) = total.filter(|&t| t > 0) {
                let raw_pct = ((downloaded as f64 / tot as f64) * 100.0).round().clamp(0.0, 100.0) as u8;
                let scaled = (raw_pct as u16 * 88 / 100) as u8;
                if last_pct != Some(scaled) {
                    last_pct = Some(scaled);
                    on_progress(EngineInstallProgress {
                        engine_id: engine_id.to_string(),
                        stage: "downloading".to_string(),
                        percent: Some(scaled),
                        message: format!("Downloading... {raw_pct}%"),
                    });
                }
            } else {
                let mb = downloaded / (1024 * 1024);
                if mb > last_mb {
                    last_mb = mb;
                    on_progress(EngineInstallProgress {
                        engine_id: engine_id.to_string(),
                        stage: "downloading".to_string(),
                        percent: None,
                        message: format!("Downloading... {mb} MB"),
                    });
                }
            }
        }

        writer.flush().map_err(|e| {
            format!("Could not finish writing {engine_id} to disk: {e}")
        })?;
        Ok(())
    })
}

fn download_with_curl<F>(
    engine_id: &str,
    url: &str,
    dest: &Path,
    cancel: &Arc<AtomicBool>,
    child_pid: &Arc<Mutex<Option<u32>>>,
    on_progress: &mut F,
) -> Result<(), String>
where
    F: FnMut(EngineInstallProgress),
{
    let curl = find_curl().ok_or_else(|| "curl is not available on this system.".to_string())?;
    let mut cmd = Command::new(curl);
    #[cfg(target_os = "windows")]
    cmd.arg("--ssl-no-revoke");
    cmd.args([
        "-fL",
        "--progress-bar",
        "--retry",
        "2",
        "--connect-timeout",
        "20",
        "-o",
    ])
    .arg(dest)
    .arg(url)
    .stdout(Stdio::null())
    .stderr(Stdio::piped());

    #[cfg(target_os = "windows")]
    cmd.creation_flags(CREATE_NO_WINDOW);

    let mut child = cmd
        .spawn()
        .map_err(|e| format!("Failed to start curl: {e}"))?;
    if let Ok(mut guard) = child_pid.lock() {
        *guard = Some(child.id());
    }

    let mut last_pct: Option<u8> = None;
    if let Some(mut stderr) = child.stderr.take() {
        let mut buf = [0u8; 256];
        let mut line = String::new();
        while let Ok(n) = stderr.read(&mut buf) {
            if n == 0 {
                break;
            }
            if cancel.load(Ordering::SeqCst) {
                let _ = child.kill();
                break;
            }
            let chunk = String::from_utf8_lossy(&buf[..n]);
            for ch in chunk.chars() {
                if ch == '\r' || ch == '\n' {
                    if let Some(pct) = parse_percent_from_line(&line) {
                        let scaled = (pct as u16 * 88 / 100) as u8;
                        if last_pct != Some(scaled) {
                            last_pct = Some(scaled);
                            on_progress(EngineInstallProgress {
                                engine_id: engine_id.to_string(),
                                stage: "downloading".to_string(),
                                percent: Some(scaled),
                                message: format!("Downloading... {pct}%"),
                            });
                        }
                    }
                    line.clear();
                } else {
                    line.push(ch);
                }
            }
        }
    }

    let status = child
        .wait()
        .map_err(|e| format!("Failed waiting for curl: {e}"))?;
    if let Ok(mut guard) = child_pid.lock() {
        *guard = None;
    }

    if cancel.load(Ordering::SeqCst) {
        let _ = fs::remove_file(dest);
        return Err("Download cancelled.".to_string());
    }
    if !status.success() {
        let _ = fs::remove_file(dest);
        return Err(describe_curl_failure(status.code(), engine_id));
    }
    Ok(())
}

fn describe_curl_failure(code: Option<i32>, engine_id: &str) -> String {
    match code {
        Some(6) => format!(
            "Could not reach the download server for {engine_id} (DNS lookup failed). Check your internet connection."
        ),
        Some(7) => format!(
            "Could not connect to the download server for {engine_id}. Check your internet connection or firewall."
        ),
        Some(18) | Some(56) => format!(
            "Download of {engine_id} was interrupted before finishing. Please try again."
        ),
        Some(22) => format!(
            "The download file for {engine_id} is currently unavailable on the server (HTTP error). Try again later."
        ),
        Some(23) => format!(
            "Could not write {engine_id} to disk. Check free disk space and make sure your antivirus is not blocking it."
        ),
        Some(28) => format!(
            "Connection timed out while downloading {engine_id}. Check your internet connection and retry."
        ),
        Some(35) | Some(51) | Some(60) => format!(
            "Secure connection (TLS/SSL) failed while downloading {engine_id}. Check your system clock or proxy."
        ),
        _ => format!(
            "Failed to download {engine_id}. Check your internet connection and try again."
        ),
    }
}

#[cfg(target_os = "macos")]
fn install_via_homebrew<F>(
    engine_id: &str,
    pkg: &str,
    cancel: &Arc<AtomicBool>,
    child_pid: &Arc<Mutex<Option<u32>>>,
    on_progress: &mut F,
) -> Result<(), String>
where
    F: FnMut(EngineInstallProgress),
{
    let brew = find_brew().ok_or_else(|| {
        format!("Homebrew not found. Install {pkg} via Homebrew or set a custom path.")
    })?;
    on_progress(EngineInstallProgress {
        engine_id: engine_id.to_string(),
        stage: "downloading".to_string(),
        percent: Some(25),
        message: format!("Installing {pkg} via Homebrew..."),
    });

    let mut child = Command::new(brew)
        .args(["install", pkg])
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|e| format!("Failed to start brew: {e}"))?;
    if let Ok(mut guard) = child_pid.lock() {
        *guard = Some(child.id());
    }
    let status = child
        .wait()
        .map_err(|e| format!("Failed waiting for brew: {e}"))?;
    if let Ok(mut guard) = child_pid.lock() {
        *guard = None;
    }
    if cancel.load(Ordering::SeqCst) {
        return Err("Install cancelled.".to_string());
    }
    if !status.success() {
        return Err(format!("Homebrew failed installing {pkg} ({status})."));
    }
    Ok(())
}

pub fn extract_binaries_from_zip(
    archive_path: &Path,
    dest_dir: &Path,
    wanted_names: &[&str],
) -> Result<Vec<PathBuf>, String> {
    let file = File::open(archive_path)
        .map_err(|e| format!("Failed to open zip archive {}: {e}", archive_path.display()))?;
    let mut zip = zip::ZipArchive::new(file)
        .map_err(|e| format!("Invalid zip archive {}: {e}", archive_path.display()))?;

    fs::create_dir_all(dest_dir)
        .map_err(|e| format!("Failed to create destination dir: {e}"))?;

    let mut extracted = Vec::new();
    for idx in 0..zip.len() {
        let mut entry = zip
            .by_index(idx)
            .map_err(|e| format!("Failed reading zip entry: {e}"))?;
        if entry.is_dir() {
            continue;
        }
        let Some(file_name) = Path::new(entry.name())
            .file_name()
            .and_then(|n| n.to_str())
            .map(str::to_string)
        else {
            continue;
        };
        if !wanted_names
            .iter()
            .any(|wanted| wanted.eq_ignore_ascii_case(&file_name))
        {
            continue;
        }

        let target = dest_dir.join(&file_name);
        let tmp = dest_dir.join(format!("{file_name}.extracting"));
        {
            let mut out = File::create(&tmp)
                .map_err(|e| format!("Failed creating {}: {e}", tmp.display()))?;
            io::copy(&mut entry, &mut out)
                .map_err(|e| format!("Failed extracting {file_name}: {e}"))?;
        }
        replace_file(&tmp, &target)?;
        extracted.push(target);
    }

    if extracted.is_empty() {
        return Err(format!(
            "None of {:?} found inside archive {}",
            wanted_names,
            archive_path.display()
        ));
    }
    Ok(extracted)
}

fn replace_file(tmp: &Path, dest: &Path) -> Result<(), String> {
    #[cfg(target_os = "windows")]
    if dest.exists() {
        let _ = fs::remove_file(dest);
    }
    fs::rename(tmp, dest).map_err(|e| {
        let _ = fs::remove_file(tmp);
        format!("Failed moving {} to {}: {e}", tmp.display(), dest.display())
    })
}

#[cfg(unix)]
fn set_executable_permissions(path: &Path) -> Result<(), String> {
    use std::os::unix::fs::PermissionsExt;
    let mut perms = fs::metadata(path)
        .map_err(|e| format!("Failed to stat {}: {e}", path.display()))?
        .permissions();
    perms.set_mode(0o755);
    fs::set_permissions(path, perms)
        .map_err(|e| format!("Failed to chmod {}: {e}", path.display()))
}

#[cfg(not(unix))]
fn set_executable_permissions(_path: &Path) -> Result<(), String> {
    Ok(())
}

fn probe_version(engine_id: &str, path: &Path, args: &[&str]) -> Option<String> {
    let mut cmd = Command::new(path);
    cmd.args(args).stdout(Stdio::piped()).stderr(Stdio::piped());
    #[cfg(target_os = "windows")]
    cmd.creation_flags(CREATE_NO_WINDOW);

    let out = cmd.output().ok()?;
    if !out.status.success() {
        return None;
    }
    let text = if !out.stdout.is_empty() {
        String::from_utf8_lossy(&out.stdout).into_owned()
    } else {
        String::from_utf8_lossy(&out.stderr).into_owned()
    };
    text.lines()
        .map(str::trim)
        .find(|l| !l.is_empty())
        .map(|l| format_engine_version(engine_id, l))
}

/// Shortens verbose CLI `--version` banners into compact, readable version strings.
pub fn format_engine_version(engine_id: &str, raw_line: &str) -> String {
    let trimmed = raw_line.trim();
    match engine_id {
        "ffmpeg" => {
            // e.g. "ffmpeg version 7.1.1-essentials_build-www.gyan.dev Copyright (c) ..."
            // or   "ffmpeg version N-118214-g2b7e8a9c12-20261220 Copyright (c) ..."
            // or   "ffmpeg version n7.1-12-gabc123 Copyright (c) ..."
            let rest = trimmed
                .strip_prefix("ffmpeg version ")
                .or_else(|| trimmed.strip_prefix("FFmpeg version "))
                .unwrap_or(trimmed);
            let token = rest.split_whitespace().next().unwrap_or(rest);

            // Standard semver like "7.1.1" or "7.1.1-essentials_build..."
            if token.chars().next().is_some_and(|c| c.is_ascii_digit()) {
                let ver: String = token
                    .chars()
                    .take_while(|c| c.is_ascii_digit() || *c == '.')
                    .collect();
                if !ver.is_empty() {
                    return ver;
                }
            }
            // Tagged release like "n7.1.1-12-g..."
            if let Some(after_n) = token.strip_prefix('n') {
                if after_n.chars().next().is_some_and(|c| c.is_ascii_digit()) {
                    let ver: String = after_n
                        .chars()
                        .take_while(|c| c.is_ascii_digit() || *c == '.')
                        .collect();
                    if !ver.is_empty() {
                        return ver;
                    }
                }
            }
            // BtbN master build like "N-118214-g2b7e8a9c12-20261220"
            if token.starts_with("N-") {
                let parts: Vec<&str> = token.split('-').collect();
                let build_num = parts.get(1).copied().unwrap_or("");
                let date_part = parts
                    .last()
                    .copied()
                    .filter(|s| s.len() == 8 && s.chars().all(|c| c.is_ascii_digit()));
                if let Some(d) = date_part {
                    return format!("{}-{}-{}", &d[0..4], &d[4..6], &d[6..8]);
                }
                if !build_num.is_empty() {
                    return format!("N-{build_num}");
                }
            }
            token.chars().take(24).collect()
        }
        "aria2c" => {
            // e.g. "aria2 version 1.37.0"
            trimmed
                .split_whitespace()
                .last()
                .unwrap_or(trimmed)
                .chars()
                .take(24)
                .collect()
        }
        "deno" => {
            // e.g. "deno 2.1.4 (stable, release, x86_64-pc-windows-msvc)"
            let mut parts = trimmed.split_whitespace();
            let first = parts.next().unwrap_or("");
            if first.eq_ignore_ascii_case("deno") {
                if let Some(ver) = parts.next() {
                    return ver.chars().take(24).collect();
                }
            }
            trimmed.chars().take(24).collect()
        }
        _ => trimmed.chars().take(32).collect(),
    }
}

fn resolve_system_binary(base: &str) -> Option<PathBuf> {
    let filename = binary_filename(base);
    if let Some(path_var) = std::env::var_os("PATH") {
        for dir in std::env::split_paths(&path_var) {
            let candidate = dir.join(&filename);
            if candidate.is_file() {
                return Some(candidate);
            }
        }
    }

    #[cfg(target_os = "macos")]
    for dir in ["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin"] {
        let candidate = Path::new(dir).join(&filename);
        if candidate.is_file() {
            return Some(candidate);
        }
    }

    None
}

fn find_curl() -> Option<PathBuf> {
    resolve_system_binary("curl")
}

fn find_brew() -> Option<PathBuf> {
    #[cfg(target_os = "macos")]
    {
        for p in ["/opt/homebrew/bin/brew", "/usr/local/bin/brew"] {
            let pb = PathBuf::from(p);
            if pb.is_file() {
                return Some(pb);
            }
        }
        resolve_system_binary("brew")
    }
    #[cfg(not(target_os = "macos"))]
    {
        None
    }
}

fn kill_process(pid: u32) {
    #[cfg(target_os = "windows")]
    {
        let mut cmd = Command::new("taskkill");
        cmd.args(["/PID", &pid.to_string(), "/T", "/F"])
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .creation_flags(CREATE_NO_WINDOW);
        let _ = cmd.status();
    }
    #[cfg(not(target_os = "windows"))]
    {
        let _ = Command::new("kill")
            .args(["-TERM", &pid.to_string()])
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status();
    }
}

fn github_repo_for_engine(id: &str) -> Option<&'static str> {
    match id {
        "yt-dlp" => Some("yt-dlp/yt-dlp"),
        "gallery-dl" => Some("mikf/gallery-dl"),
        "deno" => Some("denoland/deno"),
        "aria2c" => Some("aria2/aria2"),
        _ => None,
    }
}

/// Fetches the latest GitHub release tag via a lightweight native HEAD redirect check
/// (no GitHub API rate limit, no external curl dependency).
pub fn fetch_latest_github_tag(repo: &str) -> Result<String, String> {
    let url = format!("https://github.com/{repo}/releases/latest");
    run_async(async move {
        let client = build_engine_http_client(false, 10)?;
        let resp = client
            .head(&url)
            .send()
            .await
            .map_err(|e| format!("Failed checking latest release for {repo}: {e}"))?;
        let loc = resp
            .headers()
            .get(reqwest::header::LOCATION)
            .and_then(|v| v.to_str().ok())
            .unwrap_or("");
        let header_line = format!("location: {loc}\r\n");
        parse_github_tag_from_headers(&header_line)
            .ok_or_else(|| format!("Could not resolve latest tag for {repo}"))
    })
}

pub fn parse_github_tag_from_headers(headers: &str) -> Option<String> {
    for line in headers.lines() {
        let lower = line.to_ascii_lowercase();
        if let Some(rest) = lower.strip_prefix("location:") {
            let trimmed = rest.trim();
            if let Some(idx) = trimmed.rfind("/releases/tag/") {
                let raw_start = line.len().saturating_sub(line.trim_end().len());
                let _ = raw_start;
                let orig_val = line.split_once(':')?.1.trim();
                let tag = orig_val
                    .rsplit_once("/releases/tag/")
                    .map(|(_, t)| t.trim_end_matches('/'))?;
                if !tag.is_empty() {
                    return Some(tag.to_string());
                }
                let _ = idx;
            }
        }
    }
    None
}

fn normalize_version_token(raw: &str) -> String {
    let s = raw.trim().to_ascii_lowercase();
    let s = s
        .strip_prefix("release-")
        .or_else(|| s.strip_prefix('v'))
        .unwrap_or(&s);
    let s = s.strip_suffix("-dev").unwrap_or(s);
    s.trim().to_string()
}

/// Compares a local engine `--version` output against a GitHub release tag.
pub fn versions_match(installed: &str, remote_tag: &str) -> bool {
    let remote = normalize_version_token(remote_tag);
    if remote.is_empty() {
        return false;
    }
    let local_norm = normalize_version_token(installed);
    if local_norm == remote {
        return true;
    }
    installed
        .split_whitespace()
        .any(|tok| normalize_version_token(tok.trim_matches(|c: char| !c.is_ascii_alphanumeric() && c != '.' && c != '-')) == remote)
}

pub fn parse_percent_from_line(line: &str) -> Option<u8> {
    let idx = line.find('%')?;
    let prefix = &line[..idx];
    let num_str: String = prefix
        .chars()
        .rev()
        .take_while(|c| c.is_ascii_digit() || *c == '.')
        .collect::<String>()
        .chars()
        .rev()
        .collect();
    let val: f32 = num_str.parse().ok()?;
    Some(val.round().clamp(0.0, 100.0) as u8)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Write;
    use std::time::{SystemTime, UNIX_EPOCH};

    #[test]
    fn parses_curl_percent() {
        assert_eq!(parse_percent_from_line("####     42.6%"), Some(43));
        assert_eq!(parse_percent_from_line("100.0%"), Some(100));
        assert_eq!(parse_percent_from_line("no percent"), None);
    }

    #[test]
    fn extracts_requested_binaries_from_zip() {
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let dir = std::env::temp_dir().join(format!("ytgrab-zip-test-{nanos}"));
        fs::create_dir_all(&dir).unwrap();
        let zip_path = dir.join("sample.zip");
        let out_dir = dir.join("bin");

        {
            let file = File::create(&zip_path).unwrap();
            let mut writer = zip::ZipWriter::new(file);
            let opts = zip::write::SimpleFileOptions::default();
            writer.start_file("nested/bin/ffmpeg.exe", opts).unwrap();
            writer.write_all(b"fake-ffmpeg").unwrap();
            writer.start_file("nested/bin/ffprobe.exe", opts).unwrap();
            writer.write_all(b"fake-ffprobe").unwrap();
            writer.start_file("nested/README.txt", opts).unwrap();
            writer.write_all(b"ignore-me").unwrap();
            writer.finish().unwrap();
        }

        let extracted =
            extract_binaries_from_zip(&zip_path, &out_dir, &["ffmpeg.exe", "ffprobe.exe"])
                .unwrap();
        assert_eq!(extracted.len(), 2);
        assert!(out_dir.join("ffmpeg.exe").is_file());
        assert!(out_dir.join("ffprobe.exe").is_file());
        assert!(!out_dir.join("README.txt").exists());

        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn rejects_invalid_custom_engine_path() {
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let dir = std::env::temp_dir().join(format!("ytgrab-eng-test-{nanos}"));
        let cfg = Arc::new(ConfigStore::new(dir.join("config.json")));
        let mgr = EngineManager::new(dir.clone(), cfg);

        let err = mgr
            .set_custom_path("yt-dlp", Some("/definitely/nonexistent/yt-dlp".to_string()))
            .unwrap_err();
        assert!(err.contains("Executable not found"));

        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn parses_github_redirect_tag_and_matches_versions() {
        let headers = "HTTP/2 302 \r\nlocation: https://github.com/mikf/gallery-dl/releases/tag/v1.29.2\r\n";
        assert_eq!(
            parse_github_tag_from_headers(headers),
            Some("v1.29.2".to_string())
        );
        assert!(versions_match("2026.12.14", "2026.12.14"));
        assert!(versions_match("1.29.2", "v1.29.2"));
        assert!(versions_match("deno 2.1.4 (release, x86_64)", "v2.1.4"));
        assert!(versions_match("aria2 version 1.37.0", "release-1.37.0"));
        assert!(versions_match("1.32.22-dev", "v1.32.22"));
        assert!(!versions_match("2025.11.01", "2026.12.14"));
    }

    #[test]
    fn formats_engine_versions_concisely() {
        assert_eq!(
            format_engine_version(
                "ffmpeg",
                "ffmpeg version 7.1.1-essentials_build-www.gyan.dev Copyright (c) 2000-2024 the FFmpeg developers"
            ),
            "7.1.1"
        );
        assert_eq!(
            format_engine_version(
                "ffmpeg",
                "ffmpeg version N-118214-g2b7e8a9c12-20261220 Copyright (c) 2000-2026 the FFmpeg developers"
            ),
            "2026-12-20"
        );
        assert_eq!(
            format_engine_version(
                "ffmpeg",
                "ffmpeg version n7.1-12-gabc123 Copyright (c) 2000-2024"
            ),
            "7.1"
        );
        assert_eq!(format_engine_version("aria2c", "aria2 version 1.37.0"), "1.37.0");
        assert_eq!(
            format_engine_version("deno", "deno 2.1.4 (stable, release, x86_64-pc-windows-msvc)"),
            "2.1.4"
        );
        assert_eq!(format_engine_version("yt-dlp", "2026.12.14"), "2026.12.14");
    }

    #[test]
    fn downloads_file_via_native_reqwest_and_reports_progress() {
        let rt = tokio::runtime::Builder::new_multi_thread()
            .enable_all()
            .build()
            .unwrap();
        let payload = vec![b'A'; 128 * 1024];
        let payload_clone = payload.clone();

        let (addr, server_handle) = rt.block_on(async move {
            let app = axum::Router::new().route(
                "/bin.exe",
                axum::routing::get(move || {
                    let body = payload_clone.clone();
                    async move { body }
                }),
            );
            let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
            let addr = listener.local_addr().unwrap();
            let handle = tokio::spawn(async move {
                let _ = axum::serve(listener, app).await;
            });
            (addr, handle)
        });

        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let dest = std::env::temp_dir().join(format!("omnigrab-reqwest-test-{nanos}.bin"));
        let cancel = Arc::new(AtomicBool::new(false));
        let pid = Arc::new(Mutex::new(None));
        let mut stages = Vec::new();

        let url = format!("http://{addr}/bin.exe");
        download_file_native("yt-dlp", &url, &dest, &cancel, &pid, &mut |p| {
            stages.push(p.percent);
        })
        .unwrap();

        let saved = fs::read(&dest).unwrap();
        assert_eq!(saved.len(), payload.len());
        assert!(!stages.is_empty());

        let _ = fs::remove_file(&dest);
        server_handle.abort();
    }
}
