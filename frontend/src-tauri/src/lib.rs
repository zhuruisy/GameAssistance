pub mod backend;
pub mod overlay;
pub mod shortcuts;
pub mod windows;

use backend::{BackendStatusSnapshot, BackendSupervisor};
use overlay::{OverlayController, OverlayRuntimeSnapshot, OverlaySyncRequest};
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

#[tauri::command]
fn sync_overlay_target(
    controller: tauri::State<'_, OverlayController>,
    request: OverlaySyncRequest,
) -> OverlayRuntimeSnapshot {
    controller.sync_target(request)
}

#[tauri::command]
fn get_overlay_status(
    controller: tauri::State<'_, OverlayController>,
) -> OverlayRuntimeSnapshot {
    controller.status_snapshot()
}

#[tauri::command]
fn set_overlay_interactive(
    app_handle: AppHandle,
    controller: tauri::State<'_, OverlayController>,
    interactive: Option<bool>,
) -> OverlayRuntimeSnapshot {
    let snapshot = controller.set_interactive(interactive);
    #[cfg(windows)]
    if let Some(overlay_window) = app_handle.get_webview_window("overlay") {
        let _ = overlay_window.set_ignore_cursor_events(!snapshot.interactive);
    }
    #[cfg(not(windows))]
    let _ = app_handle;
    snapshot
}

fn shutdown_desktop_services(app_handle: &AppHandle) {
    app_handle.state::<OverlayController>().shutdown();
    if let Some(overlay_window) = app_handle.get_webview_window("overlay") {
        let _ = overlay_window.destroy();
    }
    app_handle
        .state::<GlobalShortcutController>()
        .unregister_all(app_handle);
    app_handle.state::<BackendSupervisor>().shutdown();
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let backend_supervisor = BackendSupervisor::new_default();
    let startup_supervisor = backend_supervisor.clone();
    let overlay_controller = OverlayController::new_default();
    let shortcut_controller =
        GlobalShortcutController::new_for_supervisor(backend_supervisor.clone());

    let application = tauri::Builder::default()
        .manage(backend_supervisor)
        .manage(overlay_controller)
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
            set_global_shortcuts_suspended,
            sync_overlay_target,
            get_overlay_status,
            set_overlay_interactive
        ])
        .setup(move |application| {
            let app_handle_for_hotkey = application.handle().clone();
            application
                .state::<GlobalShortcutController>()
                .set_local_overlay_toggle_handler(move || {
                    let snapshot = app_handle_for_hotkey
                        .state::<OverlayController>()
                        .set_interactive(None);
                    #[cfg(windows)]
                    if let Some(overlay_window) =
                        app_handle_for_hotkey.get_webview_window("overlay")
                    {
                        let _ = overlay_window.set_ignore_cursor_events(!snapshot.interactive);
                    }
                });
            #[cfg(windows)]
            if let Some(overlay_window) = application.get_webview_window("overlay") {
                let _ = overlay_window.set_ignore_cursor_events(true);
                if let Ok(hwnd) = overlay_window.hwnd() {
                    application
                        .state::<OverlayController>()
                        .attach_overlay_hwnd(hwnd.0 as usize as u64);
                }
            }
            #[cfg(not(windows))]
            let _ = application;
            startup_supervisor.start_in_background();
            Ok(())
        })
        .on_window_event(|window, window_event| {
            if window.label() == "main"
                && matches!(
                    window_event,
                    tauri::WindowEvent::CloseRequested { .. } | tauri::WindowEvent::Destroyed
                )
            {
                shutdown_desktop_services(window.app_handle());
            }
        })
        .build(tauri::generate_context!())
        .expect("error while building GameAssistance desktop application");

    application.run(|application_handle, run_event| {
        if matches!(
            run_event,
            tauri::RunEvent::ExitRequested { .. } | tauri::RunEvent::Exit
        ) {
            shutdown_desktop_services(application_handle);
        }
    });
}
