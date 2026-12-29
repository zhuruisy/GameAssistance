#[cfg(windows)]
use super::job_object::{WindowsJobObject, CREATE_NO_WINDOW_FLAG};
use super::{
    detect_portable_runtime, probe_backend_health, resolve_backend_directory,
    resolve_launch_address, BackendLifecycleMode, BackendSupervisor, HealthProbeOutcome,
    LaunchAddressDecision, BACKEND_DIR_ENV_VAR,
};
use std::fs;
use std::io::{Read, Write};
use std::net::{IpAddr, Ipv4Addr, TcpListener};
use std::path::PathBuf;
#[cfg(windows)]
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::thread;
#[cfg(windows)]
use std::time::Instant;
use std::time::{Duration, SystemTime, UNIX_EPOCH};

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
