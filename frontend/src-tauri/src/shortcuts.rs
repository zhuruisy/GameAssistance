//! Anti-cheat-safe OS global shortcut manager & direct localhost dispatcher.
//!
//! Architecture:
//! - Uses Tauri v2's official `tauri-plugin-global-shortcut` (backed on Windows by
//!   native Win32 `RegisterHotKey`, never `WH_KEYBOARD_LL` low-level keyboard hooks).
//! - Shortcut registration, deduplication, auto-repeat filtering, and key-capture
//!   suspension live entirely inside Rust — zero extra npm packages and zero extra
//!   WebView shortcut permissions in `capabilities/default.json`.
//! - Triggered shortcuts never round-trip through background-throttled WebView2
//!   JavaScript: a dedicated single-thread worker sends compact HTTP/1.1 POSTs
//!   directly to `http://127.0.0.1:8000` over `std::net::TcpStream`, and Python
//!   broadcasts resulting state changes back to all UI views over `GET /api/events`.

use serde::{Deserialize, Serialize};
use std::collections::{HashMap, HashSet};
use std::io::{Read, Write};
use std::net::{IpAddr, Ipv4Addr, SocketAddr, TcpStream};
use std::str::FromStr;
use std::sync::{mpsc, Arc, Mutex};
use std::thread;
use std::time::Duration;
use tauri::AppHandle;
use tauri_plugin_global_shortcut::{GlobalShortcutExt, Shortcut, ShortcutState};

use crate::backend::{BackendSupervisor, DEFAULT_BACKEND_PORT};

const DISPATCH_CONNECT_TIMEOUT: Duration = Duration::from_millis(350);
const DISPATCH_IO_TIMEOUT: Duration = Duration::from_millis(1200);
const MAX_DISPATCH_RESPONSE_BYTES: usize = 4096;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ShortcutAction {
    PushToTalk,
    Cancel,
    Mute,
    TogglePause,
    ToggleOverlayInteractive,
}

impl ShortcutAction {
    pub const ALL: [ShortcutAction; 5] = [
        ShortcutAction::PushToTalk,
        ShortcutAction::Cancel,
        ShortcutAction::Mute,
        ShortcutAction::TogglePause,
        ShortcutAction::ToggleOverlayInteractive,
    ];

    pub fn display_label(self) -> &'static str {
        match self {
            ShortcutAction::PushToTalk => "按键说话",
            ShortcutAction::Cancel => "立即闭嘴",
            ShortcutAction::Mute => "静音切换",
            ShortcutAction::TogglePause => "暂停/恢复观战",
            ShortcutAction::ToggleOverlayInteractive => "解锁/锁定 Overlay",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum VoiceTriggerMode {
    Hold,
    Toggle,
}

impl Default for VoiceTriggerMode {
    fn default() -> Self {
        VoiceTriggerMode::Hold
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ShortcutSyncRequest {
    pub shortcut_ptt: Option<String>,
    pub shortcut_cancel: Option<String>,
    pub shortcut_mute: Option<String>,
    pub shortcut_pause: Option<String>,
    #[serde(default)]
    pub shortcut_overlay_toggle: Option<String>,
    #[serde(default)]
    pub voice_trigger_mode: VoiceTriggerMode,
}

impl ShortcutSyncRequest {
    pub fn binding_for(&self, action: ShortcutAction) -> Option<&str> {
        let raw = match action {
            ShortcutAction::PushToTalk => self.shortcut_ptt.as_deref(),
            ShortcutAction::Cancel => self.shortcut_cancel.as_deref(),
            ShortcutAction::Mute => self.shortcut_mute.as_deref(),
            ShortcutAction::TogglePause => self.shortcut_pause.as_deref(),
            ShortcutAction::ToggleOverlayInteractive => self.shortcut_overlay_toggle.as_deref(),
        };
        raw.map(str::trim).filter(|value| !value.is_empty())
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ShortcutRegistrationState {
    Registered,
    Disabled,
    Conflict,
    Invalid,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ShortcutRegistrationStatus {
    pub action: ShortcutAction,
    pub shortcut: Option<String>,
    pub state: ShortcutRegistrationState,
    pub detail: Option<String>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ShortcutDispatchJob {
    PttStart,
    PttStop,
    PttToggle,
    PttCancel,
    Cancel,
    Mute,
    TogglePause,
    ToggleOverlayInteractive,
}

impl ShortcutDispatchJob {
    pub fn endpoint_and_body(self) -> (&'static str, &'static str) {
        match self {
            ShortcutDispatchJob::PttStart => ("/api/voice/ptt/start", r#"{"source":"hotkey"}"#),
            ShortcutDispatchJob::PttStop => ("/api/voice/ptt/stop", "{}"),
            ShortcutDispatchJob::PttToggle => ("/api/voice/ptt/toggle", r#"{"source":"hotkey"}"#),
            ShortcutDispatchJob::PttCancel => ("/api/voice/ptt/cancel", "{}"),
            ShortcutDispatchJob::Cancel => ("/api/session/cancel", r#"{"from_hotkey":true}"#),
            ShortcutDispatchJob::Mute => ("/api/session/mute", r#"{"from_hotkey":true}"#),
            ShortcutDispatchJob::TogglePause => {
                ("/api/session/toggle-pause", r#"{"from_hotkey":true}"#)
            }
            ShortcutDispatchJob::ToggleOverlayInteractive => ("", ""),
        }
    }
}

#[derive(Debug, Clone)]
pub struct ParsedBindingPlan {
    pub valid_entries: Vec<(ShortcutAction, String, Shortcut)>,
    pub initial_statuses: Vec<ShortcutRegistrationStatus>,
}

/// Parse and deduplicate user shortcut strings before touching OS registration.
pub fn parse_and_validate_bindings(request: &ShortcutSyncRequest) -> ParsedBindingPlan {
    let mut valid_entries: Vec<(ShortcutAction, String, Shortcut)> = Vec::new();
    let mut initial_statuses: Vec<ShortcutRegistrationStatus> = Vec::with_capacity(4);
    let mut claimed_shortcuts: HashMap<Shortcut, ShortcutAction> = HashMap::new();

    for action in ShortcutAction::ALL {
        let Some(trimmed) = request.binding_for(action) else {
            initial_statuses.push(ShortcutRegistrationStatus {
                action,
                shortcut: None,
                state: ShortcutRegistrationState::Disabled,
                detail: Some("未绑定（已禁用）".to_string()),
            });
            continue;
        };

        let parsed_shortcut = match Shortcut::from_str(trimmed) {
            Ok(shortcut) => shortcut,
            Err(parse_error) => {
                initial_statuses.push(ShortcutRegistrationStatus {
                    action,
                    shortcut: Some(trimmed.to_string()),
                    state: ShortcutRegistrationState::Invalid,
                    detail: Some(format!("快捷键格式无效：{parse_error}")),
                });
                continue;
            }
        };

        if let Some(existing_action) = claimed_shortcuts.get(&parsed_shortcut) {
            initial_statuses.push(ShortcutRegistrationStatus {
                action,
                shortcut: Some(trimmed.to_string()),
                state: ShortcutRegistrationState::Conflict,
                detail: Some(format!(
                    "与「{}」重复，请更换其他按键",
                    existing_action.display_label()
                )),
            });
            continue;
        }

        claimed_shortcuts.insert(parsed_shortcut, action);
        valid_entries.push((action, trimmed.to_string(), parsed_shortcut));
        initial_statuses.push(ShortcutRegistrationStatus {
            action,
            shortcut: Some(trimmed.to_string()),
            state: ShortcutRegistrationState::Registered,
            detail: None,
        });
    }

    ParsedBindingPlan {
        valid_entries,
        initial_statuses,
    }
}

#[derive(Debug, Default)]
pub struct ShortcutRuntimeCore {
    pub active_bindings: HashMap<Shortcut, ShortcutAction>,
    pub desired_request: Option<ShortcutSyncRequest>,
    pub statuses: Vec<ShortcutRegistrationStatus>,
    pub trigger_mode: VoiceTriggerMode,
    pub held_actions: HashSet<ShortcutAction>,
    pub is_suspended: bool,
}

impl ShortcutRuntimeCore {
    pub fn process_shortcut_event(
        &mut self,
        shortcut: &Shortcut,
        state: ShortcutState,
    ) -> Option<ShortcutDispatchJob> {
        if self.is_suspended {
            return None;
        }
        let action = self.active_bindings.get(shortcut).copied()?;
        match state {
            ShortcutState::Pressed => {
                // Ignore Windows OS auto-repeat Pressed notifications while key is held down.
                if !self.held_actions.insert(action) {
                    return None;
                }
                match (action, self.trigger_mode) {
                    (ShortcutAction::PushToTalk, VoiceTriggerMode::Hold) => {
                        Some(ShortcutDispatchJob::PttStart)
                    }
                    (ShortcutAction::PushToTalk, VoiceTriggerMode::Toggle) => {
                        Some(ShortcutDispatchJob::PttToggle)
                    }
                    (ShortcutAction::Cancel, _) => Some(ShortcutDispatchJob::Cancel),
                    (ShortcutAction::Mute, _) => Some(ShortcutDispatchJob::Mute),
                    (ShortcutAction::TogglePause, _) => Some(ShortcutDispatchJob::TogglePause),
                    (ShortcutAction::ToggleOverlayInteractive, _) => {
                        Some(ShortcutDispatchJob::ToggleOverlayInteractive)
                    }
                }
            }
            ShortcutState::Released => {
                let was_held = self.held_actions.remove(&action);
                if was_held
                    && action == ShortcutAction::PushToTalk
                    && self.trigger_mode == VoiceTriggerMode::Hold
                {
                    return Some(ShortcutDispatchJob::PttStop);
                }
                None
            }
        }
    }

    pub fn clear_held_and_check_active_ptt_hold(&mut self) -> bool {
        let was_holding_ptt = self.held_actions.contains(&ShortcutAction::PushToTalk)
            && self.trigger_mode == VoiceTriggerMode::Hold;
        self.held_actions.clear();
        was_holding_ptt
    }
}

pub fn send_localhost_post(
    address: SocketAddr,
    path: &str,
    json_body: &str,
    connect_timeout: Duration,
    io_timeout: Duration,
) -> bool {
    let mut tcp_stream = match TcpStream::connect_timeout(&address, connect_timeout) {
        Ok(stream) => stream,
        Err(_) => return false,
    };
    let _ = tcp_stream.set_read_timeout(Some(io_timeout));
    let _ = tcp_stream.set_write_timeout(Some(io_timeout));

    let body_bytes = json_body.as_bytes();
    let request = format!(
        "POST {path} HTTP/1.1\r\nHost: {address}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nAccept: application/json\r\nConnection: close\r\n\r\n{json_body}",
        body_bytes.len()
    );
    if tcp_stream.write_all(request.as_bytes()).is_err() {
        return false;
    }

    let mut response_bytes = Vec::with_capacity(256);
    let mut chunk_buffer = [0u8; 512];
    loop {
        match tcp_stream.read(&mut chunk_buffer) {
            Ok(0) => break,
            Ok(bytes_read) => {
                let remaining = MAX_DISPATCH_RESPONSE_BYTES.saturating_sub(response_bytes.len());
                let slice_len = bytes_read.min(remaining);
                response_bytes.extend_from_slice(&chunk_buffer[..slice_len]);
                if response_bytes.len() >= MAX_DISPATCH_RESPONSE_BYTES {
                    break;
                }
            }
            Err(_) => break,
        }
    }
    let response_text = String::from_utf8_lossy(&response_bytes);
    let status_line = response_text.lines().next().unwrap_or_default().trim();
    status_line.starts_with("HTTP/1.1 2") || status_line.starts_with("HTTP/1.0 2")
}

type LocalOverlayToggleHandler = Arc<dyn Fn() + Send + Sync + 'static>;

#[derive(Clone)]
pub struct GlobalShortcutController {
    core: Arc<Mutex<ShortcutRuntimeCore>>,
    dispatch_sender: mpsc::Sender<ShortcutDispatchJob>,
    local_overlay_toggle: Arc<Mutex<Option<LocalOverlayToggleHandler>>>,
}

impl GlobalShortcutController {
    pub fn new_default() -> Self {
        let address = SocketAddr::new(IpAddr::V4(Ipv4Addr::LOCALHOST), DEFAULT_BACKEND_PORT);
        Self::new_for_address(address)
    }

    pub fn new_for_supervisor(supervisor: BackendSupervisor) -> Self {
        Self::new_with_address_resolver(move || supervisor.current_address())
    }

    pub fn new_for_address(address: SocketAddr) -> Self {
        Self::new_with_address_resolver(move || address)
    }

    pub fn new_with_address_resolver<F>(address_resolver: F) -> Self
    where
        F: Fn() -> SocketAddr + Send + Sync + 'static,
    {
        let resolver = Arc::new(address_resolver);
        let (sender, receiver) = mpsc::channel::<ShortcutDispatchJob>();
        let _ = thread::Builder::new()
            .name("shortcut-dispatcher".to_string())
            .spawn(move || {
                while let Ok(job) = receiver.recv() {
                    let target_address = resolver();
                    let (endpoint_path, json_body) = job.endpoint_and_body();
                    let _ = send_localhost_post(
                        target_address,
                        endpoint_path,
                        json_body,
                        DISPATCH_CONNECT_TIMEOUT,
                        DISPATCH_IO_TIMEOUT,
                    );
                }
            });

        Self {
            core: Arc::new(Mutex::new(ShortcutRuntimeCore::default())),
            dispatch_sender: sender,
            local_overlay_toggle: Arc::new(Mutex::new(None)),
        }
    }

    pub fn set_local_overlay_toggle_handler<F>(&self, handler: F)
    where
        F: Fn() + Send + Sync + 'static,
    {
        if let Ok(mut guard) = self.local_overlay_toggle.lock() {
            *guard = Some(Arc::new(handler));
        }
    }

    pub fn statuses(&self) -> Vec<ShortcutRegistrationStatus> {
        self.lock_core().statuses.clone()
    }

    pub fn handle_plugin_event(&self, shortcut: &Shortcut, state: ShortcutState) {
        let maybe_job = {
            let mut core = self.lock_core();
            core.process_shortcut_event(shortcut, state)
        };
        if let Some(job) = maybe_job {
            if job == ShortcutDispatchJob::ToggleOverlayInteractive {
                if let Ok(guard) = self.local_overlay_toggle.lock() {
                    if let Some(handler) = guard.as_ref() {
                        handler();
                    }
                }
                return;
            }
            let _ = self.dispatch_sender.send(job);
        }
    }

    pub fn sync_shortcuts(
        &self,
        app_handle: &AppHandle,
        request: ShortcutSyncRequest,
    ) -> Vec<ShortcutRegistrationStatus> {
        let should_cancel_held_ptt = {
            let mut core = self.lock_core();
            core.desired_request = Some(request.clone());
            core.trigger_mode = request.voice_trigger_mode;
            core.clear_held_and_check_active_ptt_hold()
        };
        if should_cancel_held_ptt {
            let _ = self.dispatch_sender.send(ShortcutDispatchJob::PttCancel);
        }

        let is_currently_suspended = self.lock_core().is_suspended;
        if is_currently_suspended {
            let plan = parse_and_validate_bindings(&request);
            let mut core = self.lock_core();
            core.statuses = plan.initial_statuses.clone();
            return plan.initial_statuses;
        }

        self.apply_registration_to_os(app_handle, &request)
    }

    pub fn set_suspended(&self, app_handle: &AppHandle, suspended: bool) -> Result<(), String> {
        let (should_cancel_held_ptt, desired_to_restore) = {
            let mut core = self.lock_core();
            core.is_suspended = suspended;
            let was_holding_ptt = core.clear_held_and_check_active_ptt_hold();
            let desired = if suspended {
                None
            } else {
                core.desired_request.clone()
            };
            (was_holding_ptt, desired)
        };

        if should_cancel_held_ptt {
            let _ = self.dispatch_sender.send(ShortcutDispatchJob::PttCancel);
        }

        if suspended {
            let _ = app_handle.global_shortcut().unregister_all();
            self.lock_core().active_bindings.clear();
            return Ok(());
        }

        if let Some(desired_request) = desired_to_restore {
            let _ = self.apply_registration_to_os(app_handle, &desired_request);
        }
        Ok(())
    }

    pub fn unregister_all(&self, app_handle: &AppHandle) {
        let _ = app_handle.global_shortcut().unregister_all();
        let mut core = self.lock_core();
        core.active_bindings.clear();
        core.held_actions.clear();
    }

    fn apply_registration_to_os(
        &self,
        app_handle: &AppHandle,
        request: &ShortcutSyncRequest,
    ) -> Vec<ShortcutRegistrationStatus> {
        let plan = parse_and_validate_bindings(request);
        let shortcut_manager = app_handle.global_shortcut();
        let _ = shortcut_manager.unregister_all();

        let mut new_active_bindings: HashMap<Shortcut, ShortcutAction> = HashMap::new();
        let mut final_statuses = plan.initial_statuses;

        for (action, raw_text, parsed_shortcut) in plan.valid_entries {
            match shortcut_manager.register(parsed_shortcut) {
                Ok(()) => {
                    new_active_bindings.insert(parsed_shortcut, action);
                    if let Some(status_entry) =
                        final_statuses.iter_mut().find(|entry| entry.action == action)
                    {
                        status_entry.state = ShortcutRegistrationState::Registered;
                        status_entry.detail = Some(format!("已注册全局热键 {raw_text}"));
                    }
                }
                Err(os_error) => {
                    if let Some(status_entry) =
                        final_statuses.iter_mut().find(|entry| entry.action == action)
                    {
                        status_entry.state = ShortcutRegistrationState::Conflict;
                        status_entry.detail = Some(format!(
                            "系统注册失败（可能已被其他程序占用）：{os_error}"
                        ));
                    }
                }
            }
        }

        let mut core = self.lock_core();
        core.active_bindings = new_active_bindings;
        core.statuses = final_statuses.clone();
        final_statuses
    }

    fn lock_core(&self) -> std::sync::MutexGuard<'_, ShortcutRuntimeCore> {
        match self.core.lock() {
            Ok(guard) => guard,
            Err(poisoned) => poisoned.into_inner(),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::net::TcpListener;

    #[test]
    fn test_parse_and_validate_bindings_detects_duplicates_disabled_and_invalid() {
        let request = ShortcutSyncRequest {
            shortcut_ptt: Some("F8".to_string()),
            shortcut_cancel: Some("F8".to_string()),
            shortcut_mute: Some("   ".to_string()),
            shortcut_pause: Some("NotARealKey+ZZZ".to_string()),
            shortcut_overlay_toggle: Some("Alt+Shift+O".to_string()),
            voice_trigger_mode: VoiceTriggerMode::Hold,
        };

        let plan = parse_and_validate_bindings(&request);
        assert_eq!(plan.valid_entries.len(), 2);
        assert_eq!(plan.valid_entries[0].0, ShortcutAction::PushToTalk);
        assert_eq!(
            plan.valid_entries[1].0,
            ShortcutAction::ToggleOverlayInteractive
        );

        let status_by_action: HashMap<ShortcutAction, &ShortcutRegistrationStatus> = plan
            .initial_statuses
            .iter()
            .map(|entry| (entry.action, entry))
            .collect();

        assert_eq!(
            status_by_action[&ShortcutAction::PushToTalk].state,
            ShortcutRegistrationState::Registered
        );
        assert_eq!(
            status_by_action[&ShortcutAction::Cancel].state,
            ShortcutRegistrationState::Conflict
        );
        assert_eq!(
            status_by_action[&ShortcutAction::Mute].state,
            ShortcutRegistrationState::Disabled
        );
        assert_eq!(
            status_by_action[&ShortcutAction::TogglePause].state,
            ShortcutRegistrationState::Invalid
        );
    }

    #[test]
    fn test_hold_and_toggle_ptt_auto_repeat_and_suspension() {
        let f8 = Shortcut::from_str("F8").expect("parse F8");
        let cancel_key = Shortcut::from_str("Alt+Shift+X").expect("parse Alt+Shift+X");

        let mut core = ShortcutRuntimeCore::default();
        core.active_bindings.insert(f8, ShortcutAction::PushToTalk);
        core.active_bindings.insert(cancel_key, ShortcutAction::Cancel);
        core.trigger_mode = VoiceTriggerMode::Hold;

        // Hold mode: first Pressed starts PTT; OS auto-repeat Pressed is ignored; Released stops.
        assert_eq!(
            core.process_shortcut_event(&f8, ShortcutState::Pressed),
            Some(ShortcutDispatchJob::PttStart)
        );
        assert_eq!(
            core.process_shortcut_event(&f8, ShortcutState::Pressed),
            None
        );
        assert_eq!(
            core.process_shortcut_event(&f8, ShortcutState::Released),
            Some(ShortcutDispatchJob::PttStop)
        );
        // Duplicate Released is ignored.
        assert_eq!(
            core.process_shortcut_event(&f8, ShortcutState::Released),
            None
        );

        // Toggle mode: Pressed triggers PttToggle once; auto-repeat & Released do not fire.
        core.trigger_mode = VoiceTriggerMode::Toggle;
        assert_eq!(
            core.process_shortcut_event(&f8, ShortcutState::Pressed),
            Some(ShortcutDispatchJob::PttToggle)
        );
        assert_eq!(
            core.process_shortcut_event(&f8, ShortcutState::Pressed),
            None
        );
        assert_eq!(
            core.process_shortcut_event(&f8, ShortcutState::Released),
            None
        );

        // Utility Cancel hotkey fires only on initial Pressed, not on Released.
        assert_eq!(
            core.process_shortcut_event(&cancel_key, ShortcutState::Pressed),
            Some(ShortcutDispatchJob::Cancel)
        );
        assert_eq!(
            core.process_shortcut_event(&cancel_key, ShortcutState::Released),
            None
        );

        // Suspended state suppresses all shortcut dispatches cleanly.
        core.is_suspended = true;
        assert_eq!(
            core.process_shortcut_event(&f8, ShortcutState::Pressed),
            None
        );
        assert_eq!(
            core.process_shortcut_event(&cancel_key, ShortcutState::Pressed),
            None
        );
    }

    #[test]
    fn test_send_localhost_post_delivers_expected_path_and_json_body() {
        let listener = TcpListener::bind("127.0.0.1:0").expect("bind mock listener");
        let address = listener.local_addr().expect("mock local addr");

        let server_thread = thread::spawn(move || {
            let (mut stream, _) = listener.accept().expect("accept request");
            let mut buffer = [0u8; 1024];
            let bytes_read = stream.read(&mut buffer).expect("read request");
            let raw_request = String::from_utf8_lossy(&buffer[..bytes_read]).into_owned();
            let response = "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 11\r\nConnection: close\r\n\r\n{\"ok\":true}";
            let _ = stream.write_all(response.as_bytes());
            raw_request
        });

        let (path, body) = ShortcutDispatchJob::PttStart.endpoint_and_body();
        let succeeded = send_localhost_post(
            address,
            path,
            body,
            Duration::from_millis(300),
            Duration::from_millis(500),
        );
        assert!(succeeded);

        let received = server_thread.join().expect("join mock server");
        assert!(received.starts_with("POST /api/voice/ptt/start HTTP/1.1\r\n"));
        assert!(received.ends_with(r#"{"source":"hotkey"}"#));
    }

    #[test]
    fn test_dynamic_address_resolver_routes_dispatches_to_updated_port() {
        let relocated_listener = TcpListener::bind("127.0.0.1:0").expect("bind relocated listener");
        let relocated_address = relocated_listener
            .local_addr()
            .expect("relocated local addr");

        let server_thread = thread::spawn(move || {
            let (mut stream, _) = relocated_listener.accept().expect("accept relocated request");
            let mut buffer = [0u8; 1024];
            let bytes_read = stream.read(&mut buffer).expect("read relocated request");
            let raw_request = String::from_utf8_lossy(&buffer[..bytes_read]).into_owned();
            let response = "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 11\r\nConnection: close\r\n\r\n{\"ok\":true}";
            let _ = stream.write_all(response.as_bytes());
            raw_request
        });

        // Start pointing at an initial placeholder port, then switch to relocated_address before dispatching.
        let shared_address = Arc::new(Mutex::new(SocketAddr::new(
            IpAddr::V4(Ipv4Addr::LOCALHOST),
            DEFAULT_BACKEND_PORT,
        )));
        let reader_address = Arc::clone(&shared_address);
        let controller = GlobalShortcutController::new_with_address_resolver(move || {
            *reader_address.lock().expect("lock target address")
        });

        let mute_shortcut = Shortcut::from_str("Alt+Shift+M").expect("parse Alt+Shift+M");
        {
            let mut core = controller.lock_core();
            core.active_bindings
                .insert(mute_shortcut, ShortcutAction::Mute);
        }

        // Relocate backend target before triggering hotkey.
        *shared_address.lock().expect("update target address") = relocated_address;
        controller.handle_plugin_event(&mute_shortcut, ShortcutState::Pressed);

        let received = server_thread.join().expect("join relocated server");
        assert!(received.starts_with("POST /api/session/mute HTTP/1.1\r\n"));
        assert!(received.ends_with(r#"{"from_hotkey":true}"#));
    }
}
