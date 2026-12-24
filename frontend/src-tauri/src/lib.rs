pub mod backend;
pub mod shortcuts;
pub mod windows;

use backend::{BackendStatusSnapshot, BackendSupervisor};
use shortcuts::{
    GlobalShortcutController, ShortcutRegistrationStatus, ShortcutSyncRequest,
};
use tauri::{AppHandle, Manager};
use windows::{CapturableWindowInfo, WindowThumbnailResult};

#[tauri::command]
fn get_backend_status(supervisor: tauri::State<'_, BackendSupervisor>) -> BackendStatusSnapshot {
    supervisor.status_snapshot()
}

#[tauri::command]
fn list_capturable_windows() -> Result<Vec<CapturableWindowInfo>, String> {
    windows::enumerate_capturable_windows()
}

#[tauri::command]
async fn capture_window_thumbnail(
    hwnd: u64,
    max_width: Option<u32>,
) -> Result<WindowThumbnailResult, String> {
    tauri::async_runtime::spawn_blocking(move || {
        windows::capture_window_thumbnail(hwnd, max_width)
    })
    .await
    .map_err(|join_error| format!("窗口预览线程异常：{join_error}"))?
}

#[tauri::command]
fn sync_global_shortcuts(
    app_handle: AppHandle,
    controller: tauri::State<'_, GlobalShortcutController>,
    request: ShortcutSyncRequest,
) -> Vec<ShortcutRegistrationStatus> {
    controller.sync_shortcuts(&app_handle, request)
}

#[tauri::command]
fn get_global_shortcut_statuses(
    controller: tauri::State<'_, GlobalShortcutController>,
) -> Vec<ShortcutRegistrationStatus> {
    controller.statuses()
}

#[tauri::command]
fn set_global_shortcuts_suspended(
    app_handle: AppHandle,
    controller: tauri::State<'_, GlobalShortcutController>,
    suspended: bool,
) -> Result<(), String> {
    controller.set_suspended(&app_handle, suspended)
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let backend_supervisor = BackendSupervisor::new_default();
    let startup_supervisor = backend_supervisor.clone();
    let shortcut_controller =
        GlobalShortcutController::new_for_supervisor(backend_supervisor.clone());

    let application = tauri::Builder::default()
        .manage(backend_supervisor)
        .manage(shortcut_controller)
        .plugin(
            tauri_plugin_global_shortcut::Builder::new()
                .with_handler(|app_handle, shortcut, event| {
                    app_handle
                        .state::<GlobalShortcutController>()
                        .handle_plugin_event(shortcut, event.state());
                })
                .build(),
        )
        .invoke_handler(tauri::generate_handler![
            get_backend_status,
            list_capturable_windows,
            capture_window_thumbnail,
            sync_global_shortcuts,
            get_global_shortcut_statuses,
            set_global_shortcuts_suspended
        ])
        .setup(move |_application| {
            startup_supervisor.start_in_background();
            Ok(())
        })
        .on_window_event(|window, window_event| {
            if matches!(window_event, tauri::WindowEvent::Destroyed) && window.label() == "main" {
                window
                    .state::<GlobalShortcutController>()
                    .unregister_all(window.app_handle());
                window.state::<BackendSupervisor>().shutdown();
            }
        })
        .build(tauri::generate_context!())
        .expect("error while building GameAssistance desktop application");

    application.run(|application_handle, run_event| {
        if matches!(
            run_event,
            tauri::RunEvent::ExitRequested { .. } | tauri::RunEvent::Exit
        ) {
            application_handle
                .state::<GlobalShortcutController>()
                .unregister_all(application_handle);
            application_handle.state::<BackendSupervisor>().shutdown();
        }
    });
}
