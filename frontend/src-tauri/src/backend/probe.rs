use std::io::{Read, Write};
use std::net::{IpAddr, Ipv4Addr, SocketAddr, TcpStream};
use std::time::Duration;

const INITIAL_PROBE_CONNECT_TIMEOUT: Duration = Duration::from_millis(300);
const INITIAL_PROBE_IO_TIMEOUT: Duration = Duration::from_millis(500);
pub(super) const POLL_PROBE_CONNECT_TIMEOUT: Duration = Duration::from_millis(200);
pub(super) const POLL_PROBE_IO_TIMEOUT: Duration = Duration::from_millis(350);
pub(super) const GRACEFUL_STOP_CONNECT_TIMEOUT: Duration = Duration::from_millis(200);
pub(super) const GRACEFUL_STOP_IO_TIMEOUT: Duration = Duration::from_millis(650);
const MAX_HTTP_RESPONSE_BYTES: usize = 16 * 1024;

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum HealthProbeOutcome {
    HealthyGameAssistance,
    Unreachable,
    ForeignServiceOnPort { detail: String },
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum LaunchAddressDecision {
    ReuseExisting(SocketAddr),
    SpawnOn {
        address: SocketAddr,
        relocated_from_conflict: bool,
    },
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
