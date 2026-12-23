pub mod backend;

use backend::{BackendStatusSnapshot, BackendSupervisor};
use tauri::Manager;

#[tauri::command]
fn get_backend_status(supervisor: tauri::State<'_, BackendSupervisor>) -> BackendStatusSnapshot {
    supervisor.status_snapshot()
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let backend_supervisor = BackendSupervisor::new_default();
    let startup_supervisor = backend_supervisor.clone();

    let application = tauri::Builder::default()
        .manage(backend_supervisor)
        .invoke_handler(tauri::generate_handler![get_backend_status])
        .setup(move |_application| {
            startup_supervisor.start_in_background();
            Ok(())
        })
        .on_window_event(|window, window_event| {
            if matches!(window_event, tauri::WindowEvent::Destroyed) && window.label() == "main" {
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
            application_handle.state::<BackendSupervisor>().shutdown();
        }
    });
}
