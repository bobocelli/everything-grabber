pub mod config;
pub mod engines;
pub mod stats;

use config::{AppConfig, ConfigStore};
use engines::{EngineInstallProgress, EngineManager, EngineStatus};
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
fn list_engines(engines: State<'_, Arc<EngineManager>>) -> Vec<EngineStatus> {
    engines.list_statuses()
}

#[tauri::command]
async fn install_engine(
    app: tauri::AppHandle,
    engines: State<'_, Arc<EngineManager>>,
    engine_id: String,
) -> Result<EngineStatus, String> {
    let mgr = Arc::clone(&engines);
    tauri::async_runtime::spawn_blocking(move || {
        mgr.install_engine(&engine_id, |progress: EngineInstallProgress| {
            let _ = app.emit("engine-install-progress", progress);
        })
    })
    .await
    .map_err(|e| format!("Engine install task failed: {e}"))?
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

#[cfg(desktop)]
fn setup_tray(app: &tauri::App) -> tauri::Result<()> {
    let show_item = MenuItem::with_id(app, "show", "Open YTGrab", true, None::<&str>)?;
    let quit_item = MenuItem::with_id(app, "quit", "Quit YTGrab", true, None::<&str>)?;
    let menu = Menu::with_items(app, &[&show_item, &quit_item])?;

    let mut builder = TrayIconBuilder::with_id("main-tray")
        .menu(&menu)
        .tooltip("YTGrab")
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
    let data_dir = config::app_data_dir();
    let config_store = Arc::new(ConfigStore::new(data_dir.join("config.json")));
    let stats_store = Arc::new(StatsStore::new(data_dir.join("stats.json")));
    let engine_manager = Arc::new(EngineManager::new(
        data_dir.clone(),
        Arc::clone(&config_store),
    ));
    engines::init_global_manager(Arc::clone(&engine_manager));

    let tray_config = Arc::clone(&config_store);

    let builder = tauri::Builder::default()
        .manage(config_store)
        .manage(stats_store)
        .manage(engine_manager)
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
        .setup(|app| {
            #[cfg(desktop)]
            {
                app.handle()
                    .plugin(tauri_plugin_updater::Builder::new().build())?;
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
            cancel_engine_install,
            uninstall_engine,
            set_engine_path,
            get_autostart,
            set_autostart,
            open_folder,
        ])
        .build(tauri::generate_context!())
        .expect("error while building YTGrab application")
        .run(|_app, event| {
            if let tauri::RunEvent::Exit = event {
                if let Some(mgr) = engines::global_manager() {
                    mgr.cancel_all();
                }
            }
        });
}
