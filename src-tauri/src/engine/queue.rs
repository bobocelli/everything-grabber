use crate::config::ConfigStore;
use crate::engine::cookies::{cookies_to_header, BrowserCookie, TempCookieFile};
use crate::engine::direct::{download_batch, DirectItem};
use crate::engine::router::{classify_url, RouteKind};
use crate::engine::util::{host_of, humanize_error, organize_single_file_by_type};
use crate::engine::{
    bunkr, bundle, gallerydl, mega, sweep, yt_post, ytdlp, DownloadOutcome, JobExtras, ProbeItem,
    ProgressUpdate,
};
use crate::engines::EngineManager;
use crate::stats::StatsStore;
use chrono::Utc;
use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::fs;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use tokio::sync::Notify;

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
pub enum JobState {
    Queued,
    Running,
    Done,
    Error,
    Cancelled,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct QueueJob {
    pub id: u64,
    pub url: String,
    pub format: String,
    pub playlist: bool,
    pub route: RouteKind,
    pub host: String,
    pub title: String,
    #[serde(default)]
    pub thumb: Option<String>,
    pub state: JobState,
    pub percent: f32,
    pub downloaded_bytes: u64,
    #[serde(default)]
    pub total_bytes: Option<u64>,
    #[serde(default)]
    pub speed_bps: Option<u64>,
    #[serde(default)]
    pub eta_secs: Option<u64>,
    #[serde(default)]
    pub current_file: Option<String>,
    pub completed_files: usize,
    pub total_files: usize,
    pub status: String,
    #[serde(default)]
    pub error: Option<String>,
    #[serde(default)]
    pub destination: Option<String>,
    #[serde(default)]
    pub files_saved: Vec<String>,
    #[serde(default)]
    pub logs: Vec<String>,
    pub created_at: String,
    #[serde(default)]
    pub finished_at: Option<String>,
    #[serde(default)]
    pub user_agent: Option<String>,
    #[serde(default)]
    pub referer: Option<String>,
    #[serde(default)]
    pub kind: Option<String>,
    #[serde(default)]
    pub bundle_items: Option<Vec<String>>,
    #[serde(default)]
    pub selected_items: Option<Vec<ProbeItem>>,
    /// Never persisted to disk: browser cookies stay strictly in RAM until job finishes.
    #[serde(skip)]
    pub cookies: Option<Vec<BrowserCookie>>,
}

#[derive(Debug, Clone, Serialize)]
pub struct ExtensionJobView {
    pub id: u64,
    pub title: String,
    pub state: &'static str,
    pub pct: u8,
    pub status: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub thumb: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
struct PersistedQueue {
    next_id: u64,
    jobs: Vec<QueueJob>,
}

pub type QueueEventHook = Arc<dyn Fn(&[QueueJob]) + Send + Sync>;

pub struct QueueManager {
    queue_path: PathBuf,
    config_store: Arc<ConfigStore>,
    stats_store: Arc<StatsStore>,
    engines: Arc<EngineManager>,
    next_id: AtomicU64,
    jobs: Mutex<Vec<QueueJob>>,
    cancels: Mutex<HashMap<u64, Arc<AtomicBool>>>,
    instagram_lock: Arc<tokio::sync::Mutex<()>>,
    wake: Arc<Notify>,
    on_change: Mutex<Option<QueueEventHook>>,
}

impl QueueManager {
    pub fn new(
        queue_path: PathBuf,
        config_store: Arc<ConfigStore>,
        stats_store: Arc<StatsStore>,
        engines: Arc<EngineManager>,
    ) -> Arc<Self> {
        let (next_id, mut jobs) = Self::load_from_disk(&queue_path);
        // Any job that was running when the app closed is re-queued cleanly.
        for j in &mut jobs {
            if j.state == JobState::Running {
                j.state = JobState::Queued;
                j.status = "Queued (resumed)".to_string();
                j.speed_bps = None;
                j.eta_secs = None;
            }
        }

        Arc::new(Self {
            queue_path,
            config_store,
            stats_store,
            engines,
            next_id: AtomicU64::new(next_id),
            jobs: Mutex::new(jobs),
            cancels: Mutex::new(HashMap::new()),
            instagram_lock: Arc::new(tokio::sync::Mutex::new(())),
            wake: Arc::new(Notify::new()),
            on_change: Mutex::new(None),
        })
    }

    pub fn set_event_hook(&self, hook: QueueEventHook) {
        if let Ok(mut guard) = self.on_change.lock() {
            *guard = Some(hook);
        }
    }

    fn load_from_disk(path: &PathBuf) -> (u64, Vec<QueueJob>) {
        let Ok(raw) = fs::read_to_string(path) else {
            return (1, Vec::new());
        };
        match serde_json::from_str::<PersistedQueue>(&raw) {
            Ok(p) => {
                let max_id = p.jobs.iter().map(|j| j.id).max().unwrap_or(0);
                (p.next_id.max(max_id + 1), p.jobs)
            }
            Err(_) => (1, Vec::new()),
        }
    }

    fn persist_locked(&self, jobs: &[QueueJob]) {
        if let Some(parent) = self.queue_path.parent() {
            let _ = fs::create_dir_all(parent);
        }
        // Keep the most recent 200 jobs on disk so queue.json stays fast and compact.
        let trimmed: Vec<QueueJob> = if jobs.len() > 200 {
            jobs[jobs.len() - 200..].to_vec()
        } else {
            jobs.to_vec()
        };
        let payload = PersistedQueue {
            next_id: self.next_id.load(Ordering::Relaxed),
            jobs: trimmed,
        };
        if let Ok(json) = serde_json::to_string_pretty(&payload) {
            let tmp = self.queue_path.with_extension("json.tmp");
            if fs::write(&tmp, json).is_ok() {
                let _ = fs::rename(&tmp, &self.queue_path);
            }
        }
    }

    fn emit_locked(&self, jobs: &[QueueJob]) {
        if let Ok(guard) = self.on_change.lock() {
            if let Some(hook) = guard.as_ref() {
                hook(jobs);
            }
        }
    }

    pub fn list_jobs(&self) -> Vec<QueueJob> {
        self.jobs.lock().map(|g| g.clone()).unwrap_or_default()
    }

    pub fn active_count(&self) -> usize {
        self.jobs
            .lock()
            .map(|g| {
                g.iter()
                    .filter(|j| matches!(j.state, JobState::Queued | JobState::Running))
                    .count()
            })
            .unwrap_or(0)
    }

    pub fn extension_jobs_snapshot(&self) -> Vec<ExtensionJobView> {
        let jobs = self.list_jobs();
        let slice = if jobs.len() > 25 {
            &jobs[jobs.len() - 25..]
        } else {
            &jobs[..]
        };
        slice
            .iter()
            .map(|j| ExtensionJobView {
                id: j.id,
                title: j.title.clone(),
                state: match j.state {
                    JobState::Queued => "queued",
                    JobState::Running => "running",
                    JobState::Done => "done",
                    JobState::Error => "error",
                    JobState::Cancelled => "cancelled",
                },
                pct: j.percent.round().clamp(0.0, 100.0) as u8,
                status: j.status.clone(),
                thumb: j.thumb.clone(),
            })
            .collect()
    }

    /// Enqueue a new download job and wake the background dispatcher.
    pub fn enqueue(
        &self,
        url: String,
        format: Option<String>,
        playlist: bool,
        extras: Option<JobExtras>,
    ) -> Result<QueueJob, String> {
        let trimmed = url.trim().to_string();
        if !trimmed.starts_with("http://") && !trimmed.starts_with("https://") {
            return Err("Invalid URL: must start with http:// or https://".to_string());
        }

        let cfg = self.config_store.get();
        let fmt = format
            .filter(|s| !s.trim().is_empty())
            .unwrap_or(cfg.format);
        let decision = classify_url(&trimmed, extras.as_ref());
        let id = self.next_id.fetch_add(1, Ordering::Relaxed);

        let ex = extras.unwrap_or_default();
        let title = ex
            .title
            .clone()
            .filter(|s| !s.trim().is_empty())
            .unwrap_or_else(|| {
                if decision.host.is_empty() {
                    trimmed.clone()
                } else {
                    format!("{} — {}", decision.host, &trimmed[..trimmed.len().min(60)])
                }
            });

        let total_files = ex
            .selected_items
            .as_ref()
            .map(|v| v.len())
            .or_else(|| ex.items.as_ref().map(|v| v.len()))
            .unwrap_or(1)
            .max(1);

        let job = QueueJob {
            id,
            url: trimmed,
            format: fmt,
            playlist,
            route: decision.kind,
            host: decision.host,
            title,
            thumb: ex.thumb,
            state: JobState::Queued,
            percent: 0.0,
            downloaded_bytes: 0,
            total_bytes: None,
            speed_bps: None,
            eta_secs: None,
            current_file: None,
            completed_files: 0,
            total_files,
            status: "Queued".to_string(),
            error: None,
            destination: None,
            files_saved: Vec::new(),
            logs: Vec::new(),
            created_at: Utc::now().to_rfc3339(),
            finished_at: None,
            user_agent: ex.user_agent,
            referer: ex.referer,
            kind: ex.kind,
            bundle_items: ex.items,
            selected_items: ex.selected_items,
            cookies: ex.cookies,
        };

        if let Ok(mut guard) = self.jobs.lock() {
            guard.push(job.clone());
            self.persist_locked(&guard);
            self.emit_locked(&guard);
        }
        self.wake.notify_one();
        Ok(job)
    }

    pub fn cancel_job(&self, job_id: u64) -> bool {
        if let Ok(cancels) = self.cancels.lock() {
            if let Some(flag) = cancels.get(&job_id) {
                flag.store(true, Ordering::Relaxed);
            }
        }
        let mut changed = false;
        if let Ok(mut guard) = self.jobs.lock() {
            if let Some(j) = guard.iter_mut().find(|j| j.id == job_id) {
                match j.state {
                    JobState::Queued => {
                        j.state = JobState::Cancelled;
                        j.status = "Cancelled".to_string();
                        j.finished_at = Some(Utc::now().to_rfc3339());
                        j.cookies = None;
                        changed = true;
                    }
                    JobState::Running => {
                        j.status = "Stopping…".to_string();
                        changed = true;
                    }
                    _ => {}
                }
            }
            if changed {
                self.persist_locked(&guard);
                self.emit_locked(&guard);
            }
        }
        changed
    }

    pub fn stop_all(&self) {
        if let Ok(cancels) = self.cancels.lock() {
            for flag in cancels.values() {
                flag.store(true, Ordering::Relaxed);
            }
        }
        if let Ok(mut guard) = self.jobs.lock() {
            let mut changed = false;
            for j in guard.iter_mut() {
                match j.state {
                    JobState::Queued => {
                        j.state = JobState::Cancelled;
                        j.status = "Cancelled".to_string();
                        j.finished_at = Some(Utc::now().to_rfc3339());
                        j.cookies = None;
                        changed = true;
                    }
                    JobState::Running => {
                        j.status = "Stopping…".to_string();
                        changed = true;
                    }
                    _ => {}
                }
            }
            if changed {
                self.persist_locked(&guard);
                self.emit_locked(&guard);
            }
        }
    }

    pub fn retry_job(&self, job_id: u64) -> bool {
        let mut changed = false;
        if let Ok(mut guard) = self.jobs.lock() {
            if let Some(j) = guard.iter_mut().find(|j| j.id == job_id) {
                if matches!(j.state, JobState::Error | JobState::Cancelled) {
                    j.state = JobState::Queued;
                    j.percent = 0.0;
                    j.speed_bps = None;
                    j.eta_secs = None;
                    j.error = None;
                    j.finished_at = None;
                    j.status = "Queued".to_string();
                    changed = true;
                }
            }
            if changed {
                self.persist_locked(&guard);
                self.emit_locked(&guard);
            }
        }
        if changed {
            self.wake.notify_one();
        }
        changed
    }

    pub fn remove_job(&self, job_id: u64) -> bool {
        self.cancel_job(job_id);
        let mut removed = false;
        if let Ok(mut guard) = self.jobs.lock() {
            let before = guard.len();
            guard.retain(|j| j.id != job_id);
            removed = guard.len() != before;
            if removed {
                self.persist_locked(&guard);
                self.emit_locked(&guard);
            }
        }
        removed
    }

    pub fn clear_finished(&self) -> usize {
        let mut removed = 0usize;
        if let Ok(mut guard) = self.jobs.lock() {
            let before = guard.len();
            guard.retain(|j| matches!(j.state, JobState::Queued | JobState::Running));
            removed = before.saturating_sub(guard.len());
            if removed > 0 {
                self.persist_locked(&guard);
                self.emit_locked(&guard);
            }
        }
        removed
    }

    /// Start the background queue dispatcher loop on the Tokio runtime.
    pub fn start_dispatcher(self: &Arc<Self>) {
        let mgr = Arc::clone(self);
        tauri::async_runtime::spawn(async move {
            loop {
                mgr.dispatch_ready_jobs();
                mgr.wake.notified().await;
            }
        });
    }

    fn dispatch_ready_jobs(self: &Arc<Self>) {
        let max_parallel = self.config_store.get().parallel.clamp(1, 8) as usize;
        let to_start: Vec<QueueJob> = {
            let Ok(mut guard) = self.jobs.lock() else {
                return;
            };
            let running_count = guard
                .iter()
                .filter(|j| j.state == JobState::Running)
                .count();
            if running_count >= max_parallel {
                return;
            }
            let slots = max_parallel - running_count;
            let mut picked = Vec::new();
            for j in guard.iter_mut() {
                if picked.len() >= slots {
                    break;
                }
                if j.state == JobState::Queued {
                    j.state = JobState::Running;
                    j.status = "Starting…".to_string();
                    picked.push(j.clone());
                }
            }
            if !picked.is_empty() {
                self.persist_locked(&guard);
                self.emit_locked(&guard);
            }
            picked
        };

        for job in to_start {
            let mgr = Arc::clone(self);
            tauri::async_runtime::spawn(async move {
                mgr.run_job(job).await;
                mgr.wake.notify_one();
            });
        }
    }

    async fn run_job(self: &Arc<Self>, job: QueueJob) {
        let cancel = Arc::new(AtomicBool::new(false));
        if let Ok(mut cancels) = self.cancels.lock() {
            cancels.insert(job.id, Arc::clone(&cancel));
        }

        // Respect Instagram serialization rule: only 1 Instagram job runs at a time.
        let _ig_guard = if crate::engine::router::is_instagram_url(&job.url) {
            Some(self.instagram_lock.lock().await)
        } else {
            None
        };

        let cfg = self.config_store.get();
        let base_dir = PathBuf::from(&cfg.download_dir);
        let extras = JobExtras {
            cookies: job.cookies.clone(),
            user_agent: job.user_agent.clone(),
            referer: job.referer.clone(),
            title: Some(job.title.clone()),
            kind: job.kind.clone(),
            items: job.bundle_items.clone(),
            thumb: job.thumb.clone(),
            selected_items: job.selected_items.clone(),
        };

        // Write temporary cookie file for CLI tools; Drop guarantees immediate cleanup when job ends.
        let temp_cookie_file = job
            .cookies
            .as_deref()
            .and_then(|c| TempCookieFile::create(job.id, c));
        let cookie_header = job
            .cookies
            .as_deref()
            .and_then(|c| cookies_to_header(c, &job.url));

        let mgr_prog = Arc::clone(self);
        let job_id = job.id;
        let on_progress = move |update: ProgressUpdate| {
            mgr_prog.update_progress(job_id, update);
        };

        let result = self
            .execute_route(
                &job,
                &extras,
                &base_dir,
                temp_cookie_file.as_ref().map(|f| f.path()),
                cookie_header,
                &cfg,
                Arc::clone(&cancel),
                on_progress,
            )
            .await;

        // Explicitly drop temp cookie file right away
        drop(temp_cookie_file);

        if let Ok(mut cancels) = self.cancels.lock() {
            cancels.remove(&job.id);
        }

        let lang = resolve_error_lang(&cfg.language);
        match result {
            Ok(mut outcome) => {
                if cfg.type_subfolders && outcome.files_saved.len() == 1 {
                    let saved = std::path::PathBuf::from(&outcome.files_saved[0]);
                    if let Some((new_dir, new_file)) =
                        organize_single_file_by_type(&base_dir, &saved)
                    {
                        outcome.destination = new_dir.to_string_lossy().to_string();
                        outcome.files_saved[0] = new_file.to_string_lossy().to_string();
                    }
                }
                let host = if job.host.is_empty() {
                    host_of(&job.url)
                } else {
                    job.host.clone()
                };
                let _ = self.stats_store.record(
                    &outcome.files_saved,
                    &host,
                    outcome.files_saved.len() > 1,
                );
                self.finish_job_ok(job.id, outcome);
            }
            Err(raw_err) => {
                let was_cancelled = cancel.load(Ordering::Relaxed)
                    || raw_err.to_ascii_lowercase().contains("cancelled");
                let friendly = humanize_error(&raw_err, lang);
                self.finish_job_err(job.id, was_cancelled, friendly, raw_err);
            }
        }
    }

    #[allow(clippy::too_many_arguments)]
    async fn execute_route<F>(
        &self,
        job: &QueueJob,
        extras: &JobExtras,
        base_dir: &PathBuf,
        cookie_file: Option<&std::path::Path>,
        cookie_header: Option<String>,
        cfg: &crate::config::AppConfig,
        cancel: Arc<AtomicBool>,
        on_progress: F,
    ) -> Result<DownloadOutcome, String>
    where
        F: Fn(ProgressUpdate) + Send + Sync + Clone + 'static,
    {
        let selected = job.selected_items.as_deref();
        let concurrency = cfg.parallel.clamp(1, 6) as usize;

        match job.route {
            RouteKind::Bundle => {
                bundle::download_bundle(
                    &job.url,
                    selected,
                    base_dir,
                    Some(&job.title),
                    Some(extras),
                    cookie_header,
                    concurrency,
                    cfg.clean_on_stop,
                    cancel,
                    on_progress,
                )
                .await
            }
            RouteKind::BunkrAlbum | RouteKind::BunkrFile => {
                match bunkr::download_bunkr(
                    &job.url,
                    selected,
                    base_dir,
                    Some(&job.title),
                    Some(extras),
                    cookie_header.clone(),
                    concurrency,
                    cfg.clean_on_stop,
                    Arc::clone(&cancel),
                    on_progress.clone(),
                )
                .await
                {
                    Ok(out) => Ok(out),
                    Err(e) if !cancel.load(Ordering::Relaxed) => {
                        // Fallback to gallery-dl if native Bunkr signing failed
                        gallerydl::download_gallerydl(
                            &self.engines,
                            &job.url,
                            selected,
                            base_dir,
                            Some(&job.title),
                            Some(extras),
                            cookie_file,
                            cookie_header,
                            cfg,
                            cancel,
                            on_progress,
                        )
                        .await
                        .map_err(|_| e)
                    }
                    Err(e) => Err(e),
                }
            }
            RouteKind::MegaFolder | RouteKind::MegaFile => {
                mega::download_mega(
                    &job.url,
                    selected,
                    base_dir,
                    Some(&job.title),
                    cfg.clean_on_stop,
                    cancel,
                    on_progress,
                )
                .await
            }
            RouteKind::YoutubePost => {
                yt_post::download_youtube_post(
                    &job.url,
                    selected,
                    base_dir,
                    Some(&job.title),
                    Some(extras),
                    cookie_header,
                    concurrency,
                    cfg.clean_on_stop,
                    cancel,
                    on_progress,
                )
                .await
            }
            RouteKind::DirectImage | RouteKind::DirectFile => {
                let items = match selected.filter(|s| !s.is_empty()) {
                    Some(sel) => sel
                        .iter()
                        .map(|p| DirectItem {
                            url: p.url.clone(),
                            filename: Some(p.title.clone()),
                            subpath: p.subpath.clone(),
                            referer: extras.referer.clone(),
                            size_bytes: p.size_bytes,
                        })
                        .collect(),
                    None => vec![DirectItem {
                        url: job.url.clone(),
                        filename: None,
                        subpath: None,
                        referer: extras.referer.clone(),
                        size_bytes: None,
                    }],
                };
                download_batch(
                    items,
                    base_dir,
                    Some(&job.title),
                    Some(extras),
                    cookie_header,
                    concurrency,
                    cfg.clean_on_stop,
                    cancel,
                    on_progress,
                )
                .await
            }
            RouteKind::Gallery => {
                gallerydl::download_gallerydl(
                    &self.engines,
                    &job.url,
                    selected,
                    base_dir,
                    Some(&job.title),
                    Some(extras),
                    cookie_file,
                    cookie_header,
                    cfg,
                    cancel,
                    on_progress,
                )
                .await
            }
            RouteKind::Video => {
                let urls: Vec<String> = match selected.filter(|s| !s.is_empty()) {
                    Some(sel) => sel.iter().map(|p| p.url.clone()).collect(),
                    None => vec![job.url.clone()],
                };
                match ytdlp::download_ytdlp(
                    &self.engines,
                    &urls,
                    &job.format,
                    job.playlist,
                    base_dir,
                    Some(&job.title),
                    Some(extras),
                    cookie_file,
                    cfg,
                    Arc::clone(&cancel),
                    on_progress.clone(),
                )
                .await
                {
                    Ok(out) => Ok(out),
                    Err(yt_err)
                        if !cancel.load(Ordering::Relaxed)
                            && ytdlp::is_unsupported_error(&yt_err) =>
                    {
                        // Clean fallback chain: gallery-dl -> HTML sweep
                        if let Ok(out) = gallerydl::download_gallerydl(
                            &self.engines,
                            &job.url,
                            selected,
                            base_dir,
                            Some(&job.title),
                            Some(extras),
                            cookie_file,
                            cookie_header.clone(),
                            cfg,
                            Arc::clone(&cancel),
                            on_progress.clone(),
                        )
                        .await
                        {
                            return Ok(out);
                        }
                        sweep::download_sweep(
                            &job.url,
                            selected,
                            base_dir,
                            Some(&job.title),
                            Some(extras),
                            cookie_header,
                            concurrency,
                            cfg.clean_on_stop,
                            cancel,
                            on_progress,
                        )
                        .await
                        .map_err(|_| yt_err)
                    }
                    Err(e) => Err(e),
                }
            }
            RouteKind::Fallback => {
                sweep::download_sweep(
                    &job.url,
                    selected,
                    base_dir,
                    Some(&job.title),
                    Some(extras),
                    cookie_header,
                    concurrency,
                    cfg.clean_on_stop,
                    cancel,
                    on_progress,
                )
                .await
            }
        }
    }

    fn update_progress(&self, job_id: u64, update: ProgressUpdate) {
        if let Ok(mut guard) = self.jobs.lock() {
            if let Some(j) = guard.iter_mut().find(|j| j.id == job_id) {
                if j.state != JobState::Running {
                    return;
                }
                j.percent = update.percent;
                j.downloaded_bytes = update.downloaded_bytes;
                j.total_bytes = update.total_bytes;
                j.speed_bps = update.speed_bps;
                j.eta_secs = update.eta_secs;
                if let Some(cf) = update.current_file {
                    j.current_file = Some(cf);
                }
                j.completed_files = update.completed_files;
                j.total_files = update.total_files.max(1);
                j.status = update.status;
                self.emit_locked(&guard);
            }
        }
    }

    fn finish_job_ok(&self, job_id: u64, outcome: DownloadOutcome) {
        if let Ok(mut guard) = self.jobs.lock() {
            if let Some(j) = guard.iter_mut().find(|j| j.id == job_id) {
                j.state = JobState::Done;
                j.percent = 100.0;
                j.speed_bps = None;
                j.eta_secs = None;
                j.downloaded_bytes = outcome.total_bytes;
                j.completed_files = outcome.files_saved.len();
                j.total_files = outcome.files_saved.len().max(1);
                j.destination = Some(outcome.destination);
                j.files_saved = outcome.files_saved;
                j.status = if outcome.skipped_existing > 0 {
                    format!("Done ({} skipped)", outcome.skipped_existing)
                } else {
                    "Done".to_string()
                };
                j.finished_at = Some(Utc::now().to_rfc3339());
                j.cookies = None;
                self.persist_locked(&guard);
                self.emit_locked(&guard);
            }
        }
    }

    fn finish_job_err(
        &self,
        job_id: u64,
        cancelled: bool,
        friendly: String,
        raw_log: String,
    ) {
        if let Ok(mut guard) = self.jobs.lock() {
            if let Some(j) = guard.iter_mut().find(|j| j.id == job_id) {
                j.state = if cancelled {
                    JobState::Cancelled
                } else {
                    JobState::Error
                };
                j.speed_bps = None;
                j.eta_secs = None;
                j.status = friendly.clone();
                if !cancelled {
                    j.error = Some(friendly);
                    j.logs.push(raw_log);
                }
                j.finished_at = Some(Utc::now().to_rfc3339());
                j.cookies = None;
                self.persist_locked(&guard);
                self.emit_locked(&guard);
            }
        }
    }
}

fn resolve_error_lang(cfg_lang: &str) -> &'static str {
    if cfg_lang.eq_ignore_ascii_case("it") {
        "it"
    } else {
        "en"
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::{SystemTime, UNIX_EPOCH};

    fn temp_dir(label: &str) -> PathBuf {
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        std::env::temp_dir().join(format!("ytgrab-queue-test-{label}-{nanos}"))
    }

    #[test]
    fn persists_queue_and_strips_cookies_and_recovers_running_jobs() {
        let dir = temp_dir("persist");
        fs::create_dir_all(&dir).unwrap();
        let cfg = Arc::new(ConfigStore::new(dir.join("config.json")));
        let stats = Arc::new(StatsStore::new(dir.join("stats.json")));
        let engines = Arc::new(EngineManager::new(dir.clone(), Arc::clone(&cfg)));
        let qpath = dir.join("queue.json");

        let q1 = QueueManager::new(qpath.clone(), Arc::clone(&cfg), Arc::clone(&stats), Arc::clone(&engines));
        let job = q1
            .enqueue(
                "https://www.youtube.com/watch?v=dQw4w9WgXcQ".into(),
                None,
                false,
                Some(JobExtras {
                    title: Some("Demo Video".into()),
                    cookies: Some(vec![BrowserCookie {
                        name: "secret".into(),
                        value: "topsecret".into(),
                        domain: ".youtube.com".into(),
                        path: "/".into(),
                        secure: true,
                        http_only: true,
                        host_only: false,
                        expiration_date: None,
                    }]),
                    ..Default::default()
                }),
            )
            .unwrap();
        assert_eq!(job.id, 1);

        // Simulate app crash while job was running
        {
            let mut g = q1.jobs.lock().unwrap();
            g[0].state = JobState::Running;
            q1.persist_locked(&g);
        }

        // Verify cookies were NOT written to queue.json
        let raw = fs::read_to_string(&qpath).unwrap();
        assert!(!raw.contains("topsecret"));

        // Reload queue: running job should recover as Queued
        let q2 = QueueManager::new(qpath, cfg, stats, engines);
        let jobs = q2.list_jobs();
        assert_eq!(jobs.len(), 1);
        assert_eq!(jobs[0].state, JobState::Queued);
        assert_eq!(jobs[0].title, "Demo Video");

        let _ = fs::remove_dir_all(&dir);
    }
}
