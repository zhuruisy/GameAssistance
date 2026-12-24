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

use serde::Serialize;
use std::io::{Read, Write};
use std::net::{IpAddr, Ipv4Addr, SocketAddr, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

pub const DEFAULT_BACKEND_PORT: u16 = 8000;
pub const BACKEND_DIR_ENV_VAR: &str = "GAME_ASSISTANCE_BACKEND_DIR";
pub const PORTABLE_DIR_ENV_VAR: &str = "GAME_ASSISTANCE_PORTABLE_DIR";
pub const DATA_DIR_ENV_VAR: &str = "GAME_ASSISTANCE_DATA_DIR";

const INITIAL_PROBE_CONNECT_TIMEOUT: Duration = Duration::from_millis(300);
const INITIAL_PROBE_IO_TIMEOUT: Duration = Duration::from_millis(500);
const POLL_PROBE_CONNECT_TIMEOUT: Duration = Duration::from_millis(200);
const POLL_PROBE_IO_TIMEOUT: Duration = Duration::from_millis(350);
const STARTUP_POLL_INTERVAL: Duration = Duration::from_millis(150);
const STARTUP_READY_TIMEOUT: Duration = Duration::from_secs(30);
const GRACEFUL_STOP_CONNECT_TIMEOUT: Duration = Duration::from_millis(200);
const GRACEFUL_STOP_IO_TIMEOUT: Duration = Duration::from_millis(650);
const POST_JOB_CLOSE_WAIT_TIMEOUT: Duration = Duration::from_millis(150);
const MAX_HTTP_RESPONSE_BYTES: usize = 16 * 1024;

#[cfg(windows)]
const CREATE_NO_WINDOW_FLAG: u32 = 0x0800_0000;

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

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum HealthProbeOutcome {
    HealthyGameAssistance,
    Unreachable,
    ForeignServiceOnPort { detail: String },
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PortableRuntimeLayout {
    pub root_directory: PathBuf,
    pub python_executable: PathBuf,
    pub backend_directory: PathBuf,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum LaunchAddressDecision {
    ReuseExisting(SocketAddr),
    SpawnOn {
        address: SocketAddr,
        relocated_from_conflict: bool,
    },
}

#[cfg(windows)]
pub struct WindowsJobObject {
    job_handle: windows_sys::Win32::Foundation::HANDLE,
}

// Win32 job handles are kernel handles safe to transfer across threads.
#[cfg(windows)]
unsafe impl Send for WindowsJobObject {}

#[cfg(windows)]
impl WindowsJobObject {
    pub fn new() -> Result<Self, String> {
        use std::mem::{size_of, zeroed};
        use std::ptr::null;
        use windows_sys::Win32::Foundation::CloseHandle;
        use windows_sys::Win32::System::JobObjects::{
            CreateJobObjectW, JobObjectExtendedLimitInformation, SetInformationJobObject,
            JOBOBJECT_EXTENDED_LIMIT_INFORMATION, JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
        };

        // SAFETY: Passing null security attributes and null name creates an anonymous Job Object.
        let job_handle = unsafe { CreateJobObjectW(null(), null()) };
        if job_handle.is_null() {
            return Err(format!(
                "CreateJobObjectW 失败: {}",
                std::io::Error::last_os_error()
            ));
        }

        // SAFETY: Zero-initializing the POD Win32 struct before setting LimitFlags.
        let mut limit_information: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = unsafe { zeroed() };
        limit_information.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;

        // SAFETY: job_handle is valid and limit_information matches the class & byte length.
        let configured = unsafe {
            SetInformationJobObject(
                job_handle,
                JobObjectExtendedLimitInformation,
                (&limit_information as *const JOBOBJECT_EXTENDED_LIMIT_INFORMATION).cast(),
                size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
            )
        };
        if configured == 0 {
            let os_error = std::io::Error::last_os_error();
            // SAFETY: Closing a valid handle on setup failure.
            unsafe {
                CloseHandle(job_handle);
            }
            return Err(format!("SetInformationJobObject 失败: {os_error}"));
        }

        Ok(Self { job_handle })
    }

    pub fn assign_process(&self, child_process: &Child) -> Result<(), String> {
        use std::os::windows::io::AsRawHandle;
        use windows_sys::Win32::Foundation::HANDLE;
        use windows_sys::Win32::System::JobObjects::AssignProcessToJobObject;

        let process_handle = child_process.as_raw_handle() as HANDLE;
        // SAFETY: Both job_handle and child_process raw handle are valid and open.
        let assigned = unsafe { AssignProcessToJobObject(self.job_handle, process_handle) };
        if assigned == 0 {
            return Err(format!(
                "AssignProcessToJobObject 失败: {}",
                std::io::Error::last_os_error()
            ));
        }
        Ok(())
    }
}

#[cfg(windows)]
impl Drop for WindowsJobObject {
    fn drop(&mut self) {
        use windows_sys::Win32::Foundation::CloseHandle;

        if !self.job_handle.is_null() {
            // SAFETY: job_handle was created by CreateJobObjectW and is closed exactly once.
            unsafe {
                CloseHandle(self.job_handle);
            }
            self.job_handle = std::ptr::null_mut();
        }
    }
}

struct ManagedBackendProcess {
    child_process: Child,
    process_id: u32,
    #[cfg(windows)]
    job_object: Option<WindowsJobObject>,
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

pub fn probe_backend_health(
    address: SocketAddr,
    connect_timeout: Duration,
    io_timeout: Duration,
) -> HealthProbeOutcome {
    let mut tcp_stream = match TcpStream::connect_timeout(&address, connect_timeout) {
        Ok(stream) => stream,
        Err(_) => return HealthProbeOutcome::Unreachable,
    };

    let _ = tcp_stream.set_read_timeout(Some(io_timeout));
    let _ = tcp_stream.set_write_timeout(Some(io_timeout));

    let request = format!(
        "GET /api/health HTTP/1.1\r\nHost: {address}\r\nAccept: application/json\r\nConnection: close\r\n\r\n"
    );
    if tcp_stream.write_all(request.as_bytes()).is_err() {
        return HealthProbeOutcome::Unreachable;
    }

    let response_text = match read_bounded_http_response(&mut tcp_stream) {
        Some(text) if !text.is_empty() => text,
        _ => return HealthProbeOutcome::Unreachable,
    };

    classify_health_http_response(address, &response_text)
}

fn classify_health_http_response(address: SocketAddr, response_text: &str) -> HealthProbeOutcome {
    let Some((header_block, body_block)) = response_text.split_once("\r\n\r\n") else {
        return HealthProbeOutcome::ForeignServiceOnPort {
            detail: format!("端口 {address} 返回了非 HTTP 响应，可能已被其他程序占用"),
        };
    };

    let status_line = header_block.lines().next().unwrap_or_default().trim();
    let is_http_ok =
        status_line.starts_with("HTTP/1.1 200") || status_line.starts_with("HTTP/1.0 200");
    if !is_http_ok {
        return HealthProbeOutcome::ForeignServiceOnPort {
            detail: format!(
                "端口 {address} 已被其他服务占用 (/api/health 返回: {status_line})"
            ),
        };
    }

    let json_slice = extract_json_object_slice(body_block);
    if let Some(candidate_json) = json_slice {
        if let Ok(parsed_value) = serde_json::from_str::<serde_json::Value>(candidate_json) {
            let status_ok = parsed_value
                .get("status")
                .and_then(|field| field.as_str())
                == Some("ok");
            let has_session_status = parsed_value.get("session_status").is_some();
            if status_ok && has_session_status {
                return HealthProbeOutcome::HealthyGameAssistance;
            }
        }
    }

    HealthProbeOutcome::ForeignServiceOnPort {
        detail: format!("端口 {address} 已被其他服务占用（/api/health 响应格式不匹配）"),
    }
}

fn extract_json_object_slice(body_block: &str) -> Option<&str> {
    let start_index = body_block.find('{')?;
    let end_index = body_block.rfind('}')?;
    if end_index < start_index {
        return None;
    }
    Some(&body_block[start_index..=end_index])
}

pub fn send_graceful_session_stop(
    address: SocketAddr,
    connect_timeout: Duration,
    io_timeout: Duration,
) -> bool {
    let mut tcp_stream = match TcpStream::connect_timeout(&address, connect_timeout) {
        Ok(stream) => stream,
        Err(_) => return false,
    };

    let _ = tcp_stream.set_read_timeout(Some(io_timeout));
    let _ = tcp_stream.set_write_timeout(Some(io_timeout));

    let request = format!(
        "POST /api/session/stop HTTP/1.1\r\nHost: {address}\r\nContent-Length: 0\r\nAccept: application/json\r\nConnection: close\r\n\r\n"
    );
    if tcp_stream.write_all(request.as_bytes()).is_err() {
        return false;
    }

    match read_bounded_http_response(&mut tcp_stream) {
        Some(response_text) => {
            let status_line = response_text.lines().next().unwrap_or_default().trim();
            status_line.starts_with("HTTP/1.1 200") || status_line.starts_with("HTTP/1.0 200")
        }
        None => false,
    }
}

fn read_bounded_http_response(tcp_stream: &mut TcpStream) -> Option<String> {
    let mut collected_bytes = Vec::with_capacity(512);
    let mut chunk_buffer = [0u8; 1024];

    loop {
        match tcp_stream.read(&mut chunk_buffer) {
            Ok(0) => break,
            Ok(bytes_read) => {
                let remaining = MAX_HTTP_RESPONSE_BYTES.saturating_sub(collected_bytes.len());
                let slice_len = bytes_read.min(remaining);
                collected_bytes.extend_from_slice(&chunk_buffer[..slice_len]);
                if collected_bytes.len() >= MAX_HTTP_RESPONSE_BYTES {
                    break;
                }
            }
            Err(_) => {
                if collected_bytes.is_empty() {
                    return None;
                }
                break;
            }
        }
    }

    Some(String::from_utf8_lossy(&collected_bytes).into_owned())
}

pub fn allocate_free_localhost_port() -> Result<u16, String> {
    let listener = std::net::TcpListener::bind((Ipv4Addr::LOCALHOST, 0))
        .map_err(|error| format!("无法为本地 Python 后端分配空闲端口: {error}"))?;
    let local_address = listener
        .local_addr()
        .map_err(|error| format!("无法读取已分配的本地端口: {error}"))?;
    Ok(local_address.port())
}

pub fn resolve_launch_address(
    preferred_address: SocketAddr,
) -> Result<LaunchAddressDecision, String> {
    match probe_backend_health(
        preferred_address,
        INITIAL_PROBE_CONNECT_TIMEOUT,
        INITIAL_PROBE_IO_TIMEOUT,
    ) {
        HealthProbeOutcome::HealthyGameAssistance => {
            Ok(LaunchAddressDecision::ReuseExisting(preferred_address))
        }
        HealthProbeOutcome::Unreachable => Ok(LaunchAddressDecision::SpawnOn {
            address: preferred_address,
            relocated_from_conflict: false,
        }),
        HealthProbeOutcome::ForeignServiceOnPort { .. } => {
            let free_port = allocate_free_localhost_port()?;
            let relocated_address = SocketAddr::new(IpAddr::V4(Ipv4Addr::LOCALHOST), free_port);
            Ok(LaunchAddressDecision::SpawnOn {
                address: relocated_address,
                relocated_from_conflict: true,
            })
        }
    }
}

fn try_portable_runtime_at(candidate_root: &Path) -> Option<PortableRuntimeLayout> {
    let runtime_root = candidate_root.join("runtime");
    let python_binary_name = if cfg!(windows) {
        "python.exe"
    } else {
        "python3"
    };
    let python_executable = runtime_root.join("python").join(python_binary_name);
    let backend_directory = runtime_root.join("backend");
    let main_entry_file = backend_directory.join("app").join("main.py");

    if python_executable.is_file() && main_entry_file.is_file() {
        Some(PortableRuntimeLayout {
            root_directory: candidate_root.to_path_buf(),
            python_executable,
            backend_directory,
        })
    } else {
        None
    }
}

pub fn detect_portable_runtime(
    override_root: Option<&Path>,
    candidate_roots: &[PathBuf],
) -> Option<PortableRuntimeLayout> {
    if let Some(explicit_root) = override_root {
        return try_portable_runtime_at(explicit_root);
    }

    for candidate_root in candidate_roots {
        if let Some(layout) = try_portable_runtime_at(candidate_root) {
            return Some(layout);
        }
    }
    None
}

fn collect_portable_search_roots() -> Vec<PathBuf> {
    let mut search_roots = Vec::with_capacity(1);
    if let Ok(executable_path) = std::env::current_exe() {
        if let Some(parent_directory) = executable_path.parent() {
            search_roots.push(parent_directory.to_path_buf());
        }
    }
    search_roots
}

fn resolve_default_portable_data_directory() -> Option<PathBuf> {
    #[cfg(windows)]
    {
        if let Some(local_app_data) = std::env::var_os("LOCALAPPDATA") {
            let candidate = PathBuf::from(local_app_data);
            if !candidate.as_os_str().is_empty() {
                return Some(candidate.join("GameAssistance"));
            }
        }
        if let Some(user_profile) = std::env::var_os("USERPROFILE") {
            let candidate = PathBuf::from(user_profile);
            if !candidate.as_os_str().is_empty() {
                return Some(
                    candidate
                        .join("AppData")
                        .join("Local")
                        .join("GameAssistance"),
                );
            }
        }
        None
    }

    #[cfg(not(windows))]
    {
        if let Some(xdg_data_home) = std::env::var_os("XDG_DATA_HOME") {
            let candidate = PathBuf::from(xdg_data_home);
            if !candidate.as_os_str().is_empty() {
                return Some(candidate.join("game-assistance"));
            }
        }
        std::env::var_os("HOME").map(|home| {
            PathBuf::from(home)
                .join(".local")
                .join("share")
                .join("game-assistance")
        })
    }
}

fn has_non_empty_env_var(variable_name: &str) -> bool {
    std::env::var(variable_name)
        .map(|value| !value.trim().is_empty())
        .unwrap_or(false)
}

fn spawn_portable_backend(
    layout: &PortableRuntimeLayout,
    address: SocketAddr,
) -> Result<ManagedBackendProcess, String> {
    let mut command = Command::new(&layout.python_executable);
    command
        .arg("-m")
        .arg("uvicorn")
        .arg("app.main:app")
        .arg("--host")
        .arg(address.ip().to_string())
        .arg("--port")
        .arg(address.port().to_string())
        .current_dir(&layout.backend_directory)
        .env("PYTHONPATH", &layout.backend_directory)
        .env("PYTHONUTF8", "1")
        .env("PYTHONNOUSERSITE", "1")
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null());

    if !has_non_empty_env_var(DATA_DIR_ENV_VAR) {
        if let Some(default_data_directory) = resolve_default_portable_data_directory() {
            command.env(DATA_DIR_ENV_VAR, default_data_directory);
        }
    }

    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(CREATE_NO_WINDOW_FLAG);
    }

    let child_process = command.spawn().map_err(|error| {
        format!(
            "启动内置便携 Python 后端失败 ({}): {error}",
            layout.python_executable.display()
        )
    })?;
    let process_id = child_process.id();

    #[cfg(windows)]
    let job_object = match WindowsJobObject::new() {
        Ok(job) => match job.assign_process(&child_process) {
            Ok(()) => Some(job),
            Err(_) => None,
        },
        Err(_) => None,
    };

    Ok(ManagedBackendProcess {
        child_process,
        process_id,
        #[cfg(windows)]
        job_object,
    })
}

fn is_valid_backend_directory(candidate_directory: &Path) -> bool {
    candidate_directory.join("pyproject.toml").is_file()
        && candidate_directory.join("app").join("main.py").is_file()
}

pub fn resolve_backend_directory(
    override_directory: Option<&Path>,
    search_roots: &[PathBuf],
) -> Result<PathBuf, String> {
    if let Some(explicit_directory) = override_directory {
        if is_valid_backend_directory(explicit_directory) {
            return Ok(explicit_directory.to_path_buf());
        }
        return Err(format!(
            "环境变量 {BACKEND_DIR_ENV_VAR} 指向的目录无效（缺少 pyproject.toml 或 app/main.py）: {}",
            explicit_directory.display()
        ));
    }

    for root in search_roots {
        for ancestor in root.ancestors() {
            if is_valid_backend_directory(ancestor) {
                return Ok(ancestor.to_path_buf());
            }
            let nested_backend = ancestor.join("backend");
            if is_valid_backend_directory(&nested_backend) {
                return Ok(nested_backend);
            }
        }
    }

    Err(format!(
        "未找到 GameAssistance 的 backend/ 目录，可设置环境变量 {BACKEND_DIR_ENV_VAR} 指定路径"
    ))
}

fn collect_default_search_roots() -> Vec<PathBuf> {
    let mut search_roots = Vec::with_capacity(3);
    if let Ok(executable_path) = std::env::current_exe() {
        if let Some(parent_directory) = executable_path.parent() {
            search_roots.push(parent_directory.to_path_buf());
        }
    }
    if let Ok(current_directory) = std::env::current_dir() {
        search_roots.push(current_directory);
    }
    search_roots.push(PathBuf::from(env!("CARGO_MANIFEST_DIR")));
    search_roots
}

fn resolve_uv_program() -> PathBuf {
    if let Some(path_variable) = std::env::var_os("PATH") {
        let candidate_name = if cfg!(windows) { "uv.exe" } else { "uv" };
        for directory in std::env::split_paths(&path_variable) {
            let candidate_path = directory.join(candidate_name);
            if candidate_path.is_file() {
                return candidate_path;
            }
        }
    }

    #[cfg(windows)]
    if let Some(user_profile) = std::env::var_os("USERPROFILE") {
        let profile_root = PathBuf::from(user_profile);
        for fallback_path in [
            profile_root.join(".local").join("bin").join("uv.exe"),
            profile_root.join(".cargo").join("bin").join("uv.exe"),
        ] {
            if fallback_path.is_file() {
                return fallback_path;
            }
        }
    }

    PathBuf::from("uv")
}

fn spawn_managed_backend(
    uv_program: &Path,
    backend_directory: &Path,
    address: SocketAddr,
) -> Result<ManagedBackendProcess, String> {
    let mut command = Command::new(uv_program);
    command
        .arg("--directory")
        .arg(backend_directory)
        .arg("run")
        .arg("uvicorn")
        .arg("app.main:app")
        .arg("--host")
        .arg(address.ip().to_string())
        .arg("--port")
        .arg(address.port().to_string())
        .current_dir(backend_directory)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null());

    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(CREATE_NO_WINDOW_FLAG);
    }

    let child_process = command.spawn().map_err(|error| {
        if error.kind() == std::io::ErrorKind::NotFound {
            "未找到 uv 可执行文件，请确认已安装 uv 并加入系统 PATH".to_string()
        } else {
            format!("启动 uv/uvicorn 后端进程失败: {error}")
        }
    })?;
    let process_id = child_process.id();

    #[cfg(windows)]
    let job_object = match WindowsJobObject::new() {
        Ok(job) => match job.assign_process(&child_process) {
            Ok(()) => Some(job),
            Err(_) => None,
        },
        Err(_) => None,
    };

    Ok(ManagedBackendProcess {
        child_process,
        process_id,
        #[cfg(windows)]
        job_object,
    })
}

fn terminate_managed_process(mut managed_process: ManagedBackendProcess, address: SocketAddr) {
    // Step 1: Give WatchSession / SessionRecorder / WASAPI a fast chance to flush and close cleanly.
    let _ = send_graceful_session_stop(
        address,
        GRACEFUL_STOP_CONNECT_TIMEOUT,
        GRACEFUL_STOP_IO_TIMEOUT,
    );

    // Step 2: Close the Win32 Job Object handle so the kernel immediately terminates
    // uv.exe -> python.exe -> ProcessCapture worker processes together.
    #[cfg(windows)]
    {
        drop(managed_process.job_object.take());
    }

    // Step 3: Wait briefly for the child handle to reap; if still alive (e.g. if Job assignment
    // was unavailable), fall back to process-tree taskkill without flashing a console.
    let wait_deadline = Instant::now() + POST_JOB_CLOSE_WAIT_TIMEOUT;
    let mut already_exited = false;
    while Instant::now() < wait_deadline {
        match managed_process.child_process.try_wait() {
            Ok(Some(_)) => {
                already_exited = true;
                break;
            }
            Ok(None) => thread::sleep(Duration::from_millis(15)),
            Err(_) => {
                already_exited = true;
                break;
            }
        }
    }

    if !already_exited {
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            let _ = Command::new("taskkill")
                .args(["/PID", &managed_process.process_id.to_string(), "/T", "/F"])
                .stdin(Stdio::null())
                .stdout(Stdio::null())
                .stderr(Stdio::null())
                .creation_flags(CREATE_NO_WINDOW_FLAG)
                .status();
        }
        let _ = managed_process.child_process.kill();
        let _ = managed_process.child_process.wait();
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;
    use std::net::TcpListener;
    use std::sync::atomic::{AtomicBool, Ordering};
    use std::time::{SystemTime, UNIX_EPOCH};

    fn make_unique_temp_directory(prefix: &str) -> PathBuf {
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap_or_default()
            .as_nanos();
        let directory = std::env::temp_dir().join(format!(
            "game_assistance_{prefix}_{}_{nanos}",
            std::process::id()
        ));
        fs::create_dir_all(&directory).expect("create temporary test directory");
        directory
    }

    #[test]
    fn test_resolve_backend_directory_walks_ancestors_and_honors_override() {
        let workspace_root = make_unique_temp_directory("resolve");
        let backend_dir = workspace_root.join("backend");
        let nested_release_dir = workspace_root
            .join("frontend")
            .join("src-tauri")
            .join("target")
            .join("release");

        fs::create_dir_all(backend_dir.join("app")).expect("create backend/app");
        fs::write(backend_dir.join("pyproject.toml"), "[project]\nname='test'\n")
            .expect("write pyproject.toml");
        fs::write(backend_dir.join("app").join("main.py"), "app = None\n")
            .expect("write app/main.py");
        fs::create_dir_all(&nested_release_dir).expect("create nested release dir");

        // Walks upward from frontend/src-tauri/target/release -> finds workspace_root/backend.
        let resolved_from_ancestors = resolve_backend_directory(None, &[nested_release_dir])
            .expect("should locate backend/ via ancestor walk");
        assert_eq!(resolved_from_ancestors, backend_dir);

        // Explicit valid override succeeds immediately.
        let resolved_override = resolve_backend_directory(Some(&backend_dir), &[])
            .expect("should accept valid explicit override");
        assert_eq!(resolved_override, backend_dir);

        // Invalid explicit override returns a clear diagnostic error.
        let invalid_override = workspace_root.join("missing-backend");
        let error_message = resolve_backend_directory(Some(&invalid_override), &[])
            .expect_err("should reject invalid explicit override");
        assert!(error_message.contains(BACKEND_DIR_ENV_VAR));

        let _ = fs::remove_dir_all(&workspace_root);
    }

    #[test]
    fn test_probe_backend_health_classifies_healthy_foreign_and_unreachable() {
        // Case A: Healthy GameAssistance /api/health response.
        let healthy_listener = TcpListener::bind("127.0.0.1:0").expect("bind healthy mock");
        let healthy_address = healthy_listener.local_addr().expect("healthy local addr");
        let healthy_server = thread::spawn(move || {
            if let Ok((mut stream, _)) = healthy_listener.accept() {
                let mut buffer = [0u8; 512];
                let _ = stream.read(&mut buffer);
                let body = r#"{"status":"ok","session_active":false,"session_status":"idle","subscribers_count":0}"#;
                let response = format!(
                    "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
                    body.len()
                );
                let _ = stream.write_all(response.as_bytes());
            }
        });
        assert_eq!(
            probe_backend_health(
                healthy_address,
                Duration::from_millis(300),
                Duration::from_millis(500)
            ),
            HealthProbeOutcome::HealthyGameAssistance
        );
        healthy_server.join().expect("join healthy mock");

        // Case B: Another non-GameAssistance HTTP server occupying the port.
        let foreign_listener = TcpListener::bind("127.0.0.1:0").expect("bind foreign mock");
        let foreign_address = foreign_listener.local_addr().expect("foreign local addr");
        let foreign_server = thread::spawn(move || {
            if let Ok((mut stream, _)) = foreign_listener.accept() {
                let mut buffer = [0u8; 512];
                let _ = stream.read(&mut buffer);
                let response =
                    "HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nConnection: close\r\n\r\n<html>other</html>";
                let _ = stream.write_all(response.as_bytes());
            }
        });
        assert!(matches!(
            probe_backend_health(
                foreign_address,
                Duration::from_millis(300),
                Duration::from_millis(500)
            ),
            HealthProbeOutcome::ForeignServiceOnPort { .. }
        ));
        foreign_server.join().expect("join foreign mock");

        // Case C: Unbound port returns Unreachable.
        let closed_listener = TcpListener::bind("127.0.0.1:0").expect("bind closed probe");
        let closed_address = closed_listener.local_addr().expect("closed local addr");
        drop(closed_listener);
        assert_eq!(
            probe_backend_health(
                closed_address,
                Duration::from_millis(200),
                Duration::from_millis(200)
            ),
            HealthProbeOutcome::Unreachable
        );
    }

    #[test]
    fn test_supervisor_reuses_healthy_server_without_stopping_on_shutdown() {
        let listener = TcpListener::bind("127.0.0.1:0").expect("bind reuse mock");
        let address = listener.local_addr().expect("reuse local addr");
        listener
            .set_nonblocking(true)
            .expect("set mock listener nonblocking");

        let keep_running = Arc::new(AtomicBool::new(true));
        let stop_endpoint_called = Arc::new(AtomicBool::new(false));
        let server_keep_running = Arc::clone(&keep_running);
        let server_stop_called = Arc::clone(&stop_endpoint_called);

        let mock_server = thread::spawn(move || {
            while server_keep_running.load(Ordering::Relaxed) {
                match listener.accept() {
                    Ok((mut stream, _)) => {
                        let _ = stream.set_read_timeout(Some(Duration::from_millis(300)));
                        let mut buffer = [0u8; 512];
                        let bytes_read = stream.read(&mut buffer).unwrap_or(0);
                        let request_text = String::from_utf8_lossy(&buffer[..bytes_read]);
                        if request_text.contains("/api/session/stop") {
                            server_stop_called.store(true, Ordering::SeqCst);
                        }
                        let body = r#"{"status":"ok","session_active":false,"session_status":"idle","subscribers_count":0}"#;
                        let response = format!(
                            "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
                            body.len()
                        );
                        let _ = stream.write_all(response.as_bytes());
                    }
                    Err(error) if error.kind() == std::io::ErrorKind::WouldBlock => {
                        thread::sleep(Duration::from_millis(10));
                    }
                    Err(_) => break,
                }
            }
        });

        let supervisor = BackendSupervisor::new_for_address(address);
        supervisor.run_startup_sequence();

        let status = supervisor.status_snapshot();
        assert_eq!(status.mode, BackendLifecycleMode::Reused);
        assert!(!status.managed_by_tauri);
        assert_eq!(status.base_url, format!("http://{address}"));

        // Shutting down a reused supervisor must NEVER call /api/session/stop.
        supervisor.shutdown();
        thread::sleep(Duration::from_millis(30));
        keep_running.store(false, Ordering::Relaxed);
        mock_server.join().expect("join reuse mock server");

        assert!(
            !stop_endpoint_called.load(Ordering::SeqCst),
            "reused developer backend must not be stopped on Tauri exit"
        );
    }

    #[cfg(windows)]
    #[test]
    fn test_windows_job_object_terminates_child_process_on_drop() {
        use std::os::windows::process::CommandExt;

        let job_object = WindowsJobObject::new().expect("create Win32 Job Object");
        let mut child_process = Command::new("ping")
            .args(["-n", "30", "127.0.0.1"])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .creation_flags(CREATE_NO_WINDOW_FLAG)
            .spawn()
            .expect("spawn dummy ping child process");

        job_object
            .assign_process(&child_process)
            .expect("assign child process to Win32 Job Object");

        // Confirm the child process is still running while the Job Object handle is open.
        assert!(
            child_process
                .try_wait()
                .expect("poll running child")
                .is_none(),
            "dummy child process should be running before Job Object drop"
        );

        let drop_started = Instant::now();
        drop(job_object);

        let _ = child_process
            .wait()
            .expect("wait for job-terminated child process");
        assert!(
            drop_started.elapsed() < Duration::from_secs(2),
            "Job Object close should terminate assigned child process immediately"
        );
    }

    #[test]
    fn test_detect_portable_runtime_finds_valid_layout_and_rejects_incomplete_roots() {
        let portable_root = make_unique_temp_directory("portable");
        let python_binary_name = if cfg!(windows) {
            "python.exe"
        } else {
            "python3"
        };
        let python_dir = portable_root.join("runtime").join("python");
        let backend_app_dir = portable_root.join("runtime").join("backend").join("app");
        fs::create_dir_all(&python_dir).expect("create runtime/python");
        fs::create_dir_all(&backend_app_dir).expect("create runtime/backend/app");

        // Missing both files -> None.
        assert!(detect_portable_runtime(None, &[portable_root.clone()]).is_none());

        // Only python.exe present, missing app/main.py -> None.
        let python_exe = python_dir.join(python_binary_name);
        fs::write(&python_exe, b"stub").expect("write stub python binary");
        assert!(detect_portable_runtime(None, &[portable_root.clone()]).is_none());

        // Both present -> Some(PortableRuntimeLayout).
        fs::write(backend_app_dir.join("main.py"), "app = None\n").expect("write app/main.py");
        let detected = detect_portable_runtime(None, &[portable_root.clone()])
            .expect("should detect valid portable runtime");
        assert_eq!(detected.root_directory, portable_root);
        assert_eq!(detected.python_executable, python_exe);
        assert_eq!(
            detected.backend_directory,
            portable_root.join("runtime").join("backend")
        );

        // Explicit override takes precedence and returns None if pointed at an empty dir.
        let empty_dir = make_unique_temp_directory("portable_empty");
        assert!(detect_portable_runtime(Some(&empty_dir), &[portable_root.clone()]).is_none());
        let detected_override = detect_portable_runtime(Some(&portable_root), &[])
            .expect("should detect explicit override portable root");
        assert_eq!(detected_override.root_directory, portable_root);

        let _ = fs::remove_dir_all(&portable_root);
        let _ = fs::remove_dir_all(&empty_dir);
    }

    #[test]
    fn test_resolve_launch_address_relocates_when_preferred_port_has_foreign_service() {
        let foreign_listener = TcpListener::bind("127.0.0.1:0").expect("bind foreign listener");
        let foreign_address = foreign_listener.local_addr().expect("foreign local addr");
        let foreign_server = thread::spawn(move || {
            if let Ok((mut stream, _)) = foreign_listener.accept() {
                let mut buffer = [0u8; 512];
                let _ = stream.read(&mut buffer);
                let response =
                    "HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nConnection: close\r\n\r\n<html>other</html>";
                let _ = stream.write_all(response.as_bytes());
            }
        });

        let decision = resolve_launch_address(foreign_address)
            .expect("foreign service on preferred port should allocate a free fallback port");
        foreign_server.join().expect("join foreign server");

        match decision {
            LaunchAddressDecision::SpawnOn {
                address,
                relocated_from_conflict,
            } => {
                assert!(relocated_from_conflict);
                assert_ne!(address.port(), foreign_address.port());
                assert_ne!(address.port(), 0);
                assert_eq!(address.ip(), IpAddr::V4(Ipv4Addr::LOCALHOST));
            }
            other => panic!("expected relocated SpawnOn decision, got {other:?}"),
        }
    }
}
