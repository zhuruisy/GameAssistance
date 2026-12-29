#[cfg(windows)]
use super::job_object::{WindowsJobObject, CREATE_NO_WINDOW_FLAG};
use super::probe::{
    send_graceful_session_stop, GRACEFUL_STOP_CONNECT_TIMEOUT, GRACEFUL_STOP_IO_TIMEOUT,
};
use super::{BACKEND_DIR_ENV_VAR, DATA_DIR_ENV_VAR};
use std::net::SocketAddr;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::thread;
use std::time::{Duration, Instant};

const POST_JOB_CLOSE_WAIT_TIMEOUT: Duration = Duration::from_millis(150);

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PortableRuntimeLayout {
    pub root_directory: PathBuf,
    pub python_executable: PathBuf,
    pub backend_directory: PathBuf,
}

pub(super) struct ManagedBackendProcess {
    pub(super) child_process: Child,
    pub(super) process_id: u32,
    #[cfg(windows)]
    pub(super) job_object: Option<WindowsJobObject>,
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

pub(super) fn collect_portable_search_roots() -> Vec<PathBuf> {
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

pub(super) fn spawn_portable_backend(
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

pub(super) fn collect_default_search_roots() -> Vec<PathBuf> {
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

pub(super) fn resolve_uv_program() -> PathBuf {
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

pub(super) fn spawn_managed_backend(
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

pub(super) fn terminate_managed_process(
    mut managed_process: ManagedBackendProcess,
    address: SocketAddr,
) {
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
