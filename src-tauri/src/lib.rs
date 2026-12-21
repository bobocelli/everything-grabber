pub mod api;
pub mod config;
pub mod engine;
pub mod engines;
pub mod stats;

use api::{ApiCallbacks, ApiServerState, ApiStatus};
use config::{AppConfig, ConfigStore};
use engine::queue::{QueueJob, QueueManager};
use engine::util::CleanupReport;
use engine::{JobExtras, ProbeResult, AVAILABLE_FORMATS};
use engines::{EngineInstallProgress, EngineManager, EngineStatus, EngineUpdateResult};
use serde::Serialize;
use stats::{StatsSnapshot, StatsStore};
use std::sync::Arc;
use tauri::{Emitter, Manager, State, WindowEvent};
use tauri_plugin_opener::OpenerExt;

#[cfg(desktop)]
use tauri::{
    menu::{Menu, MenuItem},
    tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent},
};

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct AppInfo {
    pub version: String,
    pub os: String,
    pub arch: String,
    pub app_data_dir: String,
    pub bin_dir: String,
}

#[tauri::command]
fn get_app_info(engines: State<'_, Arc<EngineManager>>) -> AppInfo {
    let data_dir = config::app_data_dir();
    AppInfo {
        version: env!("CARGO_PKG_VERSION").to_string(),
        os: std::env::consts::OS.to_string(),
        arch: std::env::consts::ARCH.to_string(),
        app_data_dir: data_dir.to_string_lossy().to_string(),
        bin_dir: engines.bin_dir().to_string_lossy().to_string(),
    }
}

#[tauri::command]
fn get_config(config_store: State<'_, Arc<ConfigStore>>) -> AppConfig {
    config_store.get()
}

#[tauri::command]
fn save_config(
    app: tauri::AppHandle,
    config_store: State<'_, Arc<ConfigStore>>,
    next: AppConfig,
) -> Result<AppConfig, String> {
    let saved = config_store.save(next)?;
    #[cfg(desktop)]
    {
        use tauri_plugin_autostart::ManagerExt;
        let autolaunch = app.autolaunch();
        let _ = if saved.autostart {
            autolaunch.enable()
        } else {
            autolaunch.disable()
        };
    }
    #[cfg(not(desktop))]
    let _ = app;
    Ok(saved)
}

#[tauri::command]
fn get_stats(stats_store: State<'_, Arc<StatsStore>>) -> StatsSnapshot {
    stats_store.snapshot()
}

#[tauri::command]
async fn list_engines(
    engines: State<'_, Arc<EngineManager>>,
    fast: Option<bool>,
    force: Option<bool>,
) -> Result<Vec<EngineStatus>, String> {
    let mgr = Arc::clone(&engines);
    if fast.unwrap_or(false) {
        return Ok(mgr.list_statuses_fast());
    }
    let force_refresh = force.unwrap_or(false);
    tauri::async_runtime::spawn_blocking(move || mgr.list_statuses_parallel(force_refresh))
        .await
        .map_err(|e| format!("Engine probe task failed: {e}"))
}

#[tauri::command]
async fn install_engine(
    app: tauri::AppHandle,
    engines: State<'_, Arc<EngineManager>>,
    engine_id: String,
) -> Result<EngineStatus, String> {
    let mgr = Arc::clone(&engines);
    tauri::async_runtime::spawn_blocking(move || {
        mgr.invalidate_version_cache(&engine_id);
        let res = mgr.install_engine(&engine_id, |progress: EngineInstallProgress| {
            let _ = app.emit("engine-install-progress", progress);
        });
        mgr.invalidate_version_cache(&engine_id);
        res
    })
    .await
    .map_err(|e| format!("Engine install task failed: {e}"))?
}

#[tauri::command]
async fn update_engine_if_needed(
    app: tauri::AppHandle,
    engines: State<'_, Arc<EngineManager>>,
    engine_id: String,
) -> Result<EngineUpdateResult, String> {
    let mgr = Arc::clone(&engines);
    tauri::async_runtime::spawn_blocking(move || {
        mgr.update_if_needed(&engine_id, |progress: EngineInstallProgress| {
            let _ = app.emit("engine-install-progress", progress);
        })
    })
    .await
    .map_err(|e| format!("Engine update task failed: {e}"))?
}

#[tauri::command]
fn has_updater_configured(app: tauri::AppHandle) -> bool {
    app.config()
        .plugins
        .0
        .get("updater")
        .and_then(|v| v.get("pubkey"))
        .and_then(|v| v.as_str())
        .is_some_and(|s| !s.trim().is_empty())
}

#[tauri::command]
fn cancel_engine_install(engines: State<'_, Arc<EngineManager>>, engine_id: String) -> bool {
    engines.cancel_install(&engine_id)
}

#[tauri::command]
fn uninstall_engine(
    engines: State<'_, Arc<EngineManager>>,
    engine_id: String,
) -> Result<EngineStatus, String> {
    engines.uninstall_managed(&engine_id)
}

#[tauri::command]
fn set_engine_path(
    engines: State<'_, Arc<EngineManager>>,
    engine_id: String,
    path: Option<String>,
) -> Result<EngineStatus, String> {
    engines.set_custom_path(&engine_id, path)
}

#[tauri::command]
fn get_autostart(app: tauri::AppHandle) -> Result<bool, String> {
    #[cfg(desktop)]
    {
        use tauri_plugin_autostart::ManagerExt;
        app.autolaunch()
            .is_enabled()
            .map_err(|e| format!("Failed checking autostart: {e}"))
    }
    #[cfg(not(desktop))]
    {
        let _ = app;
        Ok(false)
    }
}

#[tauri::command]
fn set_autostart(
    app: tauri::AppHandle,
    config_store: State<'_, Arc<ConfigStore>>,
    enabled: bool,
) -> Result<bool, String> {
    #[cfg(desktop)]
    {
        use tauri_plugin_autostart::ManagerExt;
        let autolaunch = app.autolaunch();
        if enabled {
            autolaunch
                .enable()
                .map_err(|e| format!("Failed enabling autostart: {e}"))?;
        } else {
            autolaunch
                .disable()
                .map_err(|e| format!("Failed disabling autostart: {e}"))?;
        }
    }
    #[cfg(not(desktop))]
    let _ = app;

    config_store.update(|c| c.autostart = enabled)?;
    Ok(enabled)
}

#[tauri::command]
fn open_folder(app: tauri::AppHandle, path: String) -> Result<(), String> {
    app.opener()
        .open_path(path, None::<&str>)
        .map_err(|e| format!("Failed to open folder: {e}"))
}

// --- Download Engine & Queue Commands ---

#[tauri::command]
fn get_formats() -> Vec<String> {
    AVAILABLE_FORMATS.iter().map(|s| s.to_string()).collect()
}

#[tauri::command]
async fn probe_url(
    engines: State<'_, Arc<EngineManager>>,
    config_store: State<'_, Arc<ConfigStore>>,
    url: String,
    playlist: Option<bool>,
    extras: Option<JobExtras>,
) -> Result<ProbeResult, String> {
    let cfg = config_store.get();
    engine::prober::probe_url(
        &engines,
        &url,
        playlist.unwrap_or(cfg.playlist),
        extras.as_ref(),
        &cfg,
    )
    .await
}

#[tauri::command]
fn enqueue_download(
    queue: State<'_, Arc<QueueManager>>,
    url: String,
    format: Option<String>,
    playlist: Option<bool>,
    extras: Option<JobExtras>,
) -> Result<QueueJob, String> {
    queue.enqueue(url, format, playlist.unwrap_or(false), extras)
}

#[tauri::command]
fn list_queue(queue: State<'_, Arc<QueueManager>>) -> Vec<QueueJob> {
    queue.list_jobs()
}

#[tauri::command]
fn cancel_job(queue: State<'_, Arc<QueueManager>>, job_id: u64) -> bool {
    queue.cancel_job(job_id)
}

#[tauri::command]
fn stop_all_jobs(queue: State<'_, Arc<QueueManager>>) {
    queue.stop_all();
}

#[tauri::command]
fn retry_job(queue: State<'_, Arc<QueueManager>>, job_id: u64) -> bool {
    queue.retry_job(job_id)
}

#[tauri::command]
fn remove_job(queue: State<'_, Arc<QueueManager>>, job_id: u64) -> bool {
    queue.remove_job(job_id)
}

#[tauri::command]
fn clear_finished_jobs(queue: State<'_, Arc<QueueManager>>) -> usize {
    queue.clear_finished()
}

#[tauri::command]
fn cleanup_leftover_files(
    config_store: State<'_, Arc<ConfigStore>>,
) -> Result<CleanupReport, String> {
    let dir = std::path::PathBuf::from(config_store.get().download_dir);
    engine::util::cleanup_leftovers(&dir)
}

// --- Local Extension API Commands ---

#[tauri::command]
fn get_api_status(api_state: State<'_, Arc<ApiServerState>>) -> ApiStatus {
    api_state.status()
}

#[tauri::command]
fn open_extension_pairing(
    api_state: State<'_, Arc<ApiServerState>>,
    seconds: Option<u64>,
) -> u64 {
    api_state.open_pairing(seconds.unwrap_or(90))
}

#[tauri::command]
fn reset_extension_token(api_state: State<'_, Arc<ApiServerState>>) -> Result<String, String> {
    api_state.reset_token()
}

#[cfg(desktop)]
fn setup_tray(app: &tauri::App) -> tauri::Result<()> {
    let show_item = MenuItem::with_id(app, "show", "Open OmniGrab", true, None::<&str>)?;
    let quit_item = MenuItem::with_id(app, "quit", "Quit OmniGrab", true, None::<&str>)?;
    let menu = Menu::with_items(app, &[&show_item, &quit_item])?;

    let mut builder = TrayIconBuilder::with_id("main-tray")
        .menu(&menu)
        .tooltip("OmniGrab")
        .show_menu_on_left_click(false)
        .on_menu_event(|app, event| match event.id.as_ref() {
            "show" => show_main_window(app),
            "quit" => {
                app.exit(0);
            }
            _ => {}
        })
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click {
                button: MouseButton::Left,
                button_state: MouseButtonState::Up,
                ..
            } = event
            {
                show_main_window(tray.app_handle());
            }
        });

    if let Some(icon) = app.default_window_icon().cloned() {
        builder = builder.icon(icon);
    }

    builder.build(app)?;
    Ok(())
}

fn show_main_window(app: &tauri::AppHandle) {
    if let Some(win) = app.get_webview_window("main") {
        let _ = win.unminimize();
        let _ = win.show();
        let _ = win.set_focus();
    }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    // Always purge any stale temporary cookie files from prior sessions on startup.
    engine::cookies::purge_all_cookie_files();

    let data_dir = config::app_data_dir();
    let config_store = Arc::new(ConfigStore::new(data_dir.join("config.json")));
    let stats_store = Arc::new(StatsStore::new(data_dir.join("stats.json")));
    let engine_manager = Arc::new(EngineManager::new(
        data_dir.clone(),
        Arc::clone(&config_store),
    ));
    engines::init_global_manager(Arc::clone(&engine_manager));

    let queue_manager = QueueManager::new(
        data_dir.join("queue.json"),
        Arc::clone(&config_store),
        Arc::clone(&stats_store),
        Arc::clone(&engine_manager),
    );

    let tray_config = Arc::clone(&config_store);
    let exit_queue = Arc::clone(&queue_manager);
    let setup_queue = Arc::clone(&queue_manager);
    let setup_config = Arc::clone(&config_store);
    let bg_engines = Arc::clone(&engine_manager);
    let bg_queue = Arc::clone(&queue_manager);
    let bg_config = Arc::clone(&config_store);

    let builder = tauri::Builder::default()
        .manage(config_store)
        .manage(stats_store)
        .manage(engine_manager)
        .manage(queue_manager)
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_process::init());

    #[cfg(desktop)]
    let builder = builder
        .plugin(tauri_plugin_single_instance::init(|app, argv, _cwd| {
            show_main_window(app);
            let _ = app.emit("second-instance-args", argv);
        }))
        .plugin(tauri_plugin_autostart::init(
            tauri_plugin_autostart::MacosLauncher::LaunchAgent,
            None,
        ));

    builder
        .setup(move |app| {
            let handle = app.handle().clone();
            setup_queue.set_event_hook(Arc::new(move |jobs| {
                let _ = handle.emit("queue-updated", jobs);
            }));
            setup_queue.start_dispatcher();

            let h_show = app.handle().clone();
            let h_folder = app.handle().clone();
            let h_paired = app.handle().clone();
            let h_pick = app.handle().clone();

            let api_state = ApiServerState::new(
                Arc::clone(&setup_config),
                Arc::clone(&setup_queue),
                ApiCallbacks {
                    show_window: Arc::new(move || show_main_window(&h_show)),
                    open_folder: Arc::new(move |dir| {
                        let _ = h_folder.opener().open_path(dir, None::<&str>);
                    }),
                    on_paired: Arc::new(move || {
                        let _ = h_paired.emit("extension-paired", true);
                    }),
                    on_pick_request: Arc::new(move |evt| {
                        let _ = h_pick.emit("extension-pick-request", evt);
                    }),
                },
            );
            api::spawn_api_server(Arc::clone(&api_state));
            app.manage(api_state);

            // Daily background engine auto-updater (yt-dlp & gallery-dl) when idle.
            let bg_handle = app.handle().clone();
            tauri::async_runtime::spawn(async move {
                const DAY_SECS: f64 = 86_400.0;
                tokio::time::sleep(std::time::Duration::from_secs(20)).await;
                loop {
                    let cfg = bg_config.get();
                    let now = std::time::SystemTime::now()
                        .duration_since(std::time::UNIX_EPOCH)
                        .map(|d| d.as_secs_f64())
                        .unwrap_or(0.0);

                    if cfg.auto_update
                        && now - cfg.last_update_check >= DAY_SECS
                        && bg_queue.active_count() == 0
                    {
                        let _ = bg_config.update(|c| c.last_update_check = now);
                        let mgr = Arc::clone(&bg_engines);
                        let handle_clone = bg_handle.clone();
                        let updated: Vec<String> = tauri::async_runtime::spawn_blocking(move || {
                            let mut changed = Vec::new();
                            for id in ["yt-dlp", "gallery-dl"] {
                                let is_managed = mgr
                                    .resolve(id)
                                    .is_some_and(|r| r.source == "managed");
                                if !is_managed {
                                    continue;
                                }
                                let h = handle_clone.clone();
                                if let Ok(res) = mgr.update_if_needed(id, move |progress| {
                                    let _ = h.emit("engine-install-progress", progress);
                                }) {
                                    if res.updated {
                                        changed.push(res.status.name);
                                    }
                                }
                            }
                            changed
                        })
                        .await
                        .unwrap_or_default();

                        if !updated.is_empty() {
                            let _ = bg_handle.emit("engines-auto-updated", updated);
                        }
                    }

                    tokio::time::sleep(std::time::Duration::from_secs(6 * 3600)).await;
                }
            });

            #[cfg(desktop)]
            {
                let has_updater_pubkey = app
                    .config()
                    .plugins
                    .0
                    .get("updater")
                    .and_then(|v| v.get("pubkey"))
                    .and_then(|v| v.as_str())
                    .is_some_and(|s| !s.trim().is_empty());
                if has_updater_pubkey {
                    app.handle()
                        .plugin(tauri_plugin_updater::Builder::new().build())?;
                }
                setup_tray(app)?;
            }
            Ok(())
        })
        .on_window_event(move |window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                if tray_config.get().tray {
                    api.prevent_close();
                    let _ = window.hide();
                }
            }
        })
        .invoke_handler(tauri::generate_handler![
            get_app_info,
            get_config,
            save_config,
            get_stats,
            list_engines,
            install_engine,
            update_engine_if_needed,
            has_updater_configured,
            cancel_engine_install,
            uninstall_engine,
            set_engine_path,
            get_autostart,
            set_autostart,
            open_folder,
            get_formats,
            probe_url,
            enqueue_download,
            list_queue,
            cancel_job,
            stop_all_jobs,
            retry_job,
            remove_job,
            clear_finished_jobs,
            cleanup_leftover_files,
            get_api_status,
            open_extension_pairing,
            reset_extension_token,
        ])
        .build(tauri::generate_context!())
        .expect("error while building OmniGrab application")
        .run(move |_app, event| {
            if let tauri::RunEvent::Exit = event {
                exit_queue.stop_all();
                engine::cookies::purge_all_cookie_files();
                if let Some(mgr) = engines::global_manager() {
                    mgr.cancel_all();
                }
            }
        });
}
