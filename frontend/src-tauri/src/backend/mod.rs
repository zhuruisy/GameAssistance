//! Smart local Python FastAPI backend supervisor for the Tauri v2 desktop shell.
//!
//! Startup behavior:
//! 1. Probe ``http://127.0.0.1:8000/api/health`` with a short timeout.
//! 2. If a healthy GameAssistance FastAPI instance is already listening (for example,
//!    started manually via ``uv --directory backend run uvicorn app.main:app --reload``),
//!    enter **reused** mode (`managed_by_tauri = false`) and never stop or kill it on exit.
//! 3. If port 8000 is free, locate the workspace ``backend/`` directory, spawn
//!    ``uv --directory <backend> run uvicorn app.main:app --host 127.0.0.1 --port 8000``
//!    without flashing a Windows console window (``CREATE_NO_WINDOW``), and bind the
//!    child process tree to a Windows Job Object with ``JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE``.
//! 4. On window close or application exit (when ``managed_by_tauri == true``), send a
//!    short-timeout graceful ``POST /api/session/stop`` so ``SessionRecorder`` and WASAPI
//!    audio flush cleanly, then close the Job Object (with ``taskkill /T /F`` fallback) so
//!    zero ``python.exe`` or capture workers remain orphaned.

mod job_object;
mod launcher;
mod probe;

#[cfg(test)]
mod tests;

#[cfg(windows)]
pub use job_object::WindowsJobObject;
pub use launcher::{detect_portable_runtime, resolve_backend_directory, PortableRuntimeLayout};
pub use probe::{
    allocate_free_localhost_port, probe_backend_health, resolve_launch_address,
    send_graceful_session_stop, HealthProbeOutcome, LaunchAddressDecision,
};

use launcher::{
    collect_default_search_roots, collect_portable_search_roots, resolve_uv_program,
    spawn_managed_backend, spawn_portable_backend, terminate_managed_process,
    ManagedBackendProcess,
};
use probe::{POLL_PROBE_CONNECT_TIMEOUT, POLL_PROBE_IO_TIMEOUT};
use serde::Serialize;
use std::net::{IpAddr, Ipv4Addr, SocketAddr};
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

pub const DEFAULT_BACKEND_PORT: u16 = 8000;
pub const BACKEND_DIR_ENV_VAR: &str = "GAME_ASSISTANCE_BACKEND_DIR";
pub const PORTABLE_DIR_ENV_VAR: &str = "GAME_ASSISTANCE_PORTABLE_DIR";
pub const DATA_DIR_ENV_VAR: &str = "GAME_ASSISTANCE_DATA_DIR";

const STARTUP_POLL_INTERVAL: Duration = Duration::from_millis(150);
const STARTUP_READY_TIMEOUT: Duration = Duration::from_secs(30);

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum BackendLifecycleMode {
    Starting,
    Reused,
    Managed,
    Failed,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct BackendStatusSnapshot {
    pub mode: BackendLifecycleMode,
    pub base_url: String,
    pub managed_by_tauri: bool,
    pub detail: Option<String>,
}

struct SupervisorState {
    address: SocketAddr,
    status: BackendStatusSnapshot,
    managed_process: Option<ManagedBackendProcess>,
    is_shutting_down: bool,
}

impl Drop for SupervisorState {
    fn drop(&mut self) {
        self.is_shutting_down = true;
        if let Some(managed_process) = self.managed_process.take() {
            terminate_managed_process(managed_process, self.address);
        }
    }
}

#[derive(Clone)]
pub struct BackendSupervisor {
    inner: Arc<Mutex<SupervisorState>>,
}

impl BackendSupervisor {
    pub fn new_default() -> Self {
        let address = SocketAddr::new(IpAddr::V4(Ipv4Addr::LOCALHOST), DEFAULT_BACKEND_PORT);
        Self::new_for_address(address)
    }

    pub fn new_for_address(address: SocketAddr) -> Self {
        let base_url = format!("http://{address}");
        let initial_status = BackendStatusSnapshot {
            mode: BackendLifecycleMode::Starting,
            base_url,
            managed_by_tauri: false,
            detail: Some("正在检查本地 Python 后端状态...".to_string()),
        };
        Self {
            inner: Arc::new(Mutex::new(SupervisorState {
                address,
                status: initial_status,
                managed_process: None,
                is_shutting_down: false,
            })),
        }
    }

    pub fn status_snapshot(&self) -> BackendStatusSnapshot {
        match self.inner.lock() {
            Ok(state) => state.status.clone(),
            Err(poisoned) => poisoned.into_inner().status.clone(),
        }
    }

    pub fn current_address(&self) -> SocketAddr {
        self.lock_state().address
    }

    pub fn start_in_background(&self) {
        let supervisor_handle = self.clone();
        let spawn_result = thread::Builder::new()
            .name("backend-supervisor".to_string())
            .spawn(move || {
                supervisor_handle.run_startup_sequence();
            });
        if let Err(error) = spawn_result {
            self.set_status(
                BackendLifecycleMode::Failed,
                false,
                Some(format!("无法启动后台后端守护线程: {error}")),
            );
        }
    }

    pub(crate) fn run_startup_sequence(&self) {
        let preferred_address = self.current_address();
        if self.is_shutting_down() {
            return;
        }

        let (address, relocated_from_conflict) = match resolve_launch_address(preferred_address) {
            Ok(LaunchAddressDecision::ReuseExisting(reused_address)) => {
                self.set_status(
                    BackendLifecycleMode::Reused,
                    false,
                    Some(format!("已复用运行中的本地 Python 后端 ({reused_address})")),
                );
                return;
            }
            Ok(LaunchAddressDecision::SpawnOn {
                address,
                relocated_from_conflict,
            }) => {
                if relocated_from_conflict {
                    self.update_address(address);
                }
                (address, relocated_from_conflict)
            }
            Err(error_message) => {
                self.set_status(BackendLifecycleMode::Failed, false, Some(error_message));
                return;
            }
        };

        if self.is_shutting_down() {
            return;
        }

        let portable_override = std::env::var_os(PORTABLE_DIR_ENV_VAR).map(PathBuf::from);
        let portable_candidates = collect_portable_search_roots();
        let managed_process = if let Some(portable_layout) =
            detect_portable_runtime(portable_override.as_deref(), &portable_candidates)
        {
            let startup_detail = if relocated_from_conflict {
                format!(
                    "默认端口已被占用，正在使用便携 Python 切换至空闲端口 ({address}) 启动后端..."
                )
            } else {
                "正在启动内置便携 Python 后端...".to_string()
            };
            self.set_status(BackendLifecycleMode::Starting, true, Some(startup_detail));

            match spawn_portable_backend(&portable_layout, address) {
                Ok(process) => process,
                Err(error_message) => {
                    self.set_status(BackendLifecycleMode::Failed, false, Some(error_message));
                    return;
                }
            }
        } else {
            let override_directory = std::env::var_os(BACKEND_DIR_ENV_VAR).map(PathBuf::from);
            let search_roots = collect_default_search_roots();
            let backend_directory =
                match resolve_backend_directory(override_directory.as_deref(), &search_roots) {
                    Ok(directory) => directory,
                    Err(error_message) => {
                        self.set_status(BackendLifecycleMode::Failed, false, Some(error_message));
                        return;
                    }
                };

            let uv_program = resolve_uv_program();
            let startup_detail = if relocated_from_conflict {
                format!(
                    "默认端口已被占用，正在自动切换至空闲端口 ({address}) 启动本地 Python 后端..."
                )
            } else {
                "正在自动启动本地 Python 后端...".to_string()
            };
            self.set_status(BackendLifecycleMode::Starting, true, Some(startup_detail));

            match spawn_managed_backend(&uv_program, &backend_directory, address) {
                Ok(process) => process,
                Err(error_message) => {
                    self.set_status(BackendLifecycleMode::Failed, false, Some(error_message));
                    return;
                }
            }
        };

        // Store the spawned child under the mutex, guarding against a window close that raced
        // with process creation.
        {
            let mut state = self.lock_state();
            if state.is_shutting_down {
                drop(state);
                terminate_managed_process(managed_process, address);
                return;
            }
            state.managed_process = Some(managed_process);
        }

        let deadline = Instant::now() + STARTUP_READY_TIMEOUT;
        while Instant::now() < deadline {
            if self.is_shutting_down() {
                return;
            }

            if let Some(early_exit_detail) = self.check_managed_process_exited() {
                self.clear_managed_process();
                self.set_status(BackendLifecycleMode::Failed, false, Some(early_exit_detail));
                return;
            }

            match probe_backend_health(address, POLL_PROBE_CONNECT_TIMEOUT, POLL_PROBE_IO_TIMEOUT) {
                HealthProbeOutcome::HealthyGameAssistance => {
                    self.set_status(
                        BackendLifecycleMode::Managed,
                        true,
                        Some(format!("已自动启动本地 Python 后端 ({address})")),
                    );
                    return;
                }
                HealthProbeOutcome::ForeignServiceOnPort { detail } => {
                    self.terminate_and_mark_failed(detail);
                    return;
                }
                HealthProbeOutcome::Unreachable => {
                    thread::sleep(STARTUP_POLL_INTERVAL);
                }
            }
        }

        self.terminate_and_mark_failed(format!(
            "本地 Python 后端在 {} 秒内未就绪 ({address}/api/health)，已停止拉起",
            STARTUP_READY_TIMEOUT.as_secs()
        ));
    }

    /// Idempotent teardown safe to invoke from window close, exit hooks, and Drop.
    pub fn shutdown(&self) {
        let (address, managed_process) = {
            let mut state = self.lock_state();
            state.is_shutting_down = true;
            (state.address, state.managed_process.take())
        };

        if let Some(process) = managed_process {
            terminate_managed_process(process, address);
        }
    }

    fn update_address(&self, new_address: SocketAddr) {
        let mut state = self.lock_state();
        state.address = new_address;
        state.status.base_url = format!("http://{new_address}");
    }

    fn is_shutting_down(&self) -> bool {
        self.lock_state().is_shutting_down
    }

    fn set_status(
        &self,
        mode: BackendLifecycleMode,
        managed_by_tauri: bool,
        detail: Option<String>,
    ) {
        let mut state = self.lock_state();
        state.status.mode = mode;
        state.status.managed_by_tauri = managed_by_tauri;
        state.status.detail = detail;
    }

    fn check_managed_process_exited(&self) -> Option<String> {
        let mut state = self.lock_state();
        let managed_process = state.managed_process.as_mut()?;
        match managed_process.child_process.try_wait() {
            Ok(Some(exit_status)) => Some(format!(
                "本地 Python 后端启动后提前退出 ({exit_status})，请检查 uv 与 backend 依赖环境"
            )),
            Ok(None) => None,
            Err(error) => Some(format!("检查 Python 后端进程状态失败: {error}")),
        }
    }

    fn clear_managed_process(&self) {
        let mut state = self.lock_state();
        state.managed_process = None;
    }

    fn terminate_and_mark_failed(&self, detail: String) {
        let (address, managed_process) = {
            let mut state = self.lock_state();
            state.status.mode = BackendLifecycleMode::Failed;
            state.status.managed_by_tauri = false;
            state.status.detail = Some(detail);
            (state.address, state.managed_process.take())
        };
        if let Some(process) = managed_process {
            terminate_managed_process(process, address);
        }
    }

    fn lock_state(&self) -> std::sync::MutexGuard<'_, SupervisorState> {
        match self.inner.lock() {
            Ok(guard) => guard,
            Err(poisoned) => poisoned.into_inner(),
        }
    }
}
