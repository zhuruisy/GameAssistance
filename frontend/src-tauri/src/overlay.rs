//! Zero-injection, anti-cheat-safe click-through overlay window controller.
//!
//! Architecture:
//! - Styles the secondary Tauri v2 `"overlay"` window with native Win32 flags:
//!   `WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW`
//!   (clearing `WS_EX_APPWINDOW`) so mouse clicks pass straight through to the
//!   game and the overlay never steals focus or clutters the taskbar.
//! - Uses a single `Condvar`-parked background thread (`"overlay-geometry-tracker"`)
//!   that sleeps at 0% CPU when idle and polls every 120 ms while watching a game.
//! - Tracks the target window's visible physical bounds via
//!   `DwmGetWindowAttribute(DWMWA_EXTENDED_FRAME_BOUNDS)` (falling back to
//!   `GetWindowRect`) so coordinates match `windows-capture` output 1:1.

use serde::{Deserialize, Serialize};
use std::sync::{Arc, Condvar, Mutex};
use std::thread;
use std::time::Duration;

use crate::windows::resolve_window_hwnd_by_title;

const MIN_OVERLAY_TARGET_DIMENSION_PIXELS: i32 = 100;
const TRACKER_POLL_INTERVAL: Duration = Duration::from_millis(120);

/// Physical screen-space rectangle of the target game window.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub struct WindowRect {
    pub left: i32,
    pub top: i32,
    pub width: i32,
    pub height: i32,
}

/// Sync payload sent from the main React window when watch state changes.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct OverlaySyncRequest {
    pub active: bool,
    pub enabled: bool,
    pub target_hwnd: Option<u64>,
    pub target_title: Option<String>,
}

/// Read-only status snapshot exposed by `get_overlay_status`.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct OverlayRuntimeSnapshot {
    pub active: bool,
    pub enabled: bool,
    pub resolved_target_hwnd: Option<u64>,
    pub overlay_visible: bool,
    pub interactive: bool,
    pub target_rect: Option<WindowRect>,
    pub cursor_normalized: Option<(f32, f32)>,
}

/// Decide whether the overlay should be shown and at what screen rectangle.
///
/// The overlay is visible only when the target window has valid dimensions, is
/// neither minimized nor DWM-cloaked, and either the target game or
/// `GameAssistance` itself owns the foreground window.
pub fn decide_overlay_placement(
    target_rect: Option<WindowRect>,
    is_target_minimized: bool,
    is_target_cloaked: bool,
    foreground_hwnd: Option<u64>,
    target_hwnd: u64,
    foreground_process_id: Option<u32>,
    self_process_id: u32,
) -> Option<WindowRect> {
    if is_target_minimized || is_target_cloaked || target_hwnd == 0 {
        return None;
    }
    let rect = target_rect?;
    if rect.width < MIN_OVERLAY_TARGET_DIMENSION_PIXELS
        || rect.height < MIN_OVERLAY_TARGET_DIMENSION_PIXELS
    {
        return None;
    }
    let game_is_foreground = foreground_hwnd == Some(target_hwnd);
    let self_is_foreground = foreground_process_id == Some(self_process_id);
    if !game_is_foreground && !self_is_foreground {
        return None;
    }
    Some(rect)
}

/// Normalize screen cursor coordinates into `[0.0, 1.0]` relative to `rect`.
pub fn compute_normalized_cursor(
    rect: WindowRect,
    cursor_x: i32,
    cursor_y: i32,
) -> Option<(f32, f32)> {
    if rect.width <= 0 || rect.height <= 0 {
        return None;
    }
    let relative_x = cursor_x - rect.left;
    let relative_y = cursor_y - rect.top;
    if relative_x < 0 || relative_y < 0 || relative_x > rect.width || relative_y > rect.height {
        return None;
    }
    let normalized_x = (relative_x as f32 / rect.width as f32).clamp(0.0, 1.0);
    let normalized_y = (relative_y as f32 / rect.height as f32).clamp(0.0, 1.0);
    Some((normalized_x, normalized_y))
}

#[derive(Debug, Default)]
struct OverlayTrackerState {
    overlay_hwnd_raw: u64,
    active: bool,
    enabled: bool,
    target_hwnd: Option<u64>,
    target_title: Option<String>,
    resolved_target_hwnd: Option<u64>,
    overlay_visible: bool,
    interactive: bool,
    target_rect: Option<WindowRect>,
    cursor_normalized: Option<(f32, f32)>,
    last_applied_rect: Option<WindowRect>,
    last_applied_visible: bool,
    shutting_down: bool,
}

impl OverlayTrackerState {
    fn should_track(&self) -> bool {
        self.active
            && self.enabled
            && (self.target_hwnd.is_some()
                || self
                    .target_title
                    .as_deref()
                    .map(str::trim)
                    .is_some_and(|title| !title.is_empty()))
    }

    fn to_snapshot(&self) -> OverlayRuntimeSnapshot {
        OverlayRuntimeSnapshot {
            active: self.active,
            enabled: self.enabled,
            resolved_target_hwnd: self.resolved_target_hwnd,
            overlay_visible: self.overlay_visible,
            interactive: self.interactive,
            target_rect: self.target_rect,
            cursor_normalized: self.cursor_normalized,
        }
    }
}

#[cfg(windows)]
mod platform {
    use super::WindowRect;
    use std::ffi::c_void;
    use std::mem::{size_of, zeroed};
    use windows_sys::Win32::Foundation::{HWND, POINT, RECT, S_OK};
    use windows_sys::Win32::Graphics::Dwm::{
        DwmGetWindowAttribute, DWMWA_CLOAKED, DWMWA_EXTENDED_FRAME_BOUNDS,
    };
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        GetCursorPos, GetForegroundWindow, GetWindowLongPtrW, GetWindowRect,
        GetWindowThreadProcessId, IsIconic, IsWindow, SetWindowLongPtrW, SetWindowPos,
        GWL_EXSTYLE, HWND_TOPMOST, SWP_ASYNCWINDOWPOS, SWP_FRAMECHANGED, SWP_HIDEWINDOW,
        SWP_NOACTIVATE, SWP_NOMOVE, SWP_NOSIZE, SWP_NOZORDER, SWP_SHOWWINDOW, WS_EX_APPWINDOW,
        WS_EX_LAYERED, WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW, WS_EX_TRANSPARENT,
    };

    fn hwnd_from_raw(hwnd_raw: u64) -> HWND {
        hwnd_raw as usize as HWND
    }

    pub fn is_valid_window(hwnd_raw: u64) -> bool {
        if hwnd_raw == 0 {
            return false;
        }
        // SAFETY: IsWindow safely probes any integer cast to HWND.
        unsafe { IsWindow(hwnd_from_raw(hwnd_raw)) != 0 }
    }

    pub fn apply_click_through_styles(overlay_hwnd_raw: u64) {
        if overlay_hwnd_raw == 0 {
            return;
        }
        let overlay_hwnd = hwnd_from_raw(overlay_hwnd_raw);
        // SAFETY: overlay_hwnd belongs to our Tauri webview window on Windows.
        unsafe {
            let existing_extended_style = GetWindowLongPtrW(overlay_hwnd, GWL_EXSTYLE);
            let required_flags = (WS_EX_LAYERED
                | WS_EX_TRANSPARENT
                | WS_EX_NOACTIVATE
                | WS_EX_TOOLWINDOW) as isize;
            let cleared_flags = WS_EX_APPWINDOW as isize;
            let updated_extended_style = (existing_extended_style | required_flags) & !cleared_flags;
            SetWindowLongPtrW(overlay_hwnd, GWL_EXSTYLE, updated_extended_style);
            SetWindowPos(
                overlay_hwnd,
                std::ptr::null_mut(),
                0,
                0,
                0,
                0,
                SWP_NOMOVE
                    | SWP_NOSIZE
                    | SWP_NOZORDER
                    | SWP_NOACTIVATE
                    | SWP_FRAMECHANGED
                    | SWP_HIDEWINDOW,
            );
        }
    }

    pub fn set_overlay_interactive_styles(overlay_hwnd_raw: u64, interactive: bool) {
        if overlay_hwnd_raw == 0 {
            return;
        }
        let overlay_hwnd = hwnd_from_raw(overlay_hwnd_raw);
        // SAFETY: Toggles WS_EX_TRANSPARENT while preserving layered/noactivate/toolwindow flags.
        unsafe {
            let existing_extended_style = GetWindowLongPtrW(overlay_hwnd, GWL_EXSTYLE);
            let required_flags = (WS_EX_LAYERED | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW) as isize;
            let cleared_flags = WS_EX_APPWINDOW as isize;
            let base_style = (existing_extended_style | required_flags) & !cleared_flags;
            let updated_style = if interactive {
                base_style & !(WS_EX_TRANSPARENT as isize)
            } else {
                base_style | (WS_EX_TRANSPARENT as isize)
            };
            SetWindowLongPtrW(overlay_hwnd, GWL_EXSTYLE, updated_style);
            SetWindowPos(
                overlay_hwnd,
                std::ptr::null_mut(),
                0,
                0,
                0,
                0,
                SWP_NOMOVE
                    | SWP_NOSIZE
                    | SWP_NOZORDER
                    | SWP_NOACTIVATE
                    | SWP_FRAMECHANGED
                    | SWP_ASYNCWINDOWPOS,
            );
        }
    }

    pub fn hide_overlay_window(overlay_hwnd_raw: u64) {
        if overlay_hwnd_raw == 0 {
            return;
        }
        let overlay_hwnd = hwnd_from_raw(overlay_hwnd_raw);
        // SAFETY: SWP_ASYNCWINDOWPOS + SWP_NOACTIVATE avoids blocking or stealing focus.
        unsafe {
            SetWindowPos(
                overlay_hwnd,
                std::ptr::null_mut(),
                0,
                0,
                0,
                0,
                SWP_HIDEWINDOW
                    | SWP_NOMOVE
                    | SWP_NOSIZE
                    | SWP_NOZORDER
                    | SWP_NOACTIVATE
                    | SWP_ASYNCWINDOWPOS,
            );
        }
    }

    pub fn show_overlay_window_at(overlay_hwnd_raw: u64, target_rect: WindowRect) {
        if overlay_hwnd_raw == 0 {
            return;
        }
        let overlay_hwnd = hwnd_from_raw(overlay_hwnd_raw);
        // SAFETY: Places the overlay topmost over the target game's visible DWM bounds
        // without activating it or blocking the calling thread.
        unsafe {
            SetWindowPos(
                overlay_hwnd,
                HWND_TOPMOST,
                target_rect.left,
                target_rect.top,
                target_rect.width,
                target_rect.height,
                SWP_NOACTIVATE | SWP_ASYNCWINDOWPOS | SWP_SHOWWINDOW,
            );
        }
    }

    pub fn query_target_window_rect(target_hwnd_raw: u64) -> Option<WindowRect> {
        if target_hwnd_raw == 0 {
            return None;
        }
        let target_hwnd = hwnd_from_raw(target_hwnd_raw);
        // SAFETY: POD RECT zeroed before passing to DwmGetWindowAttribute / GetWindowRect.
        let mut bounds: RECT = unsafe { zeroed() };
        let dwm_status = unsafe {
            DwmGetWindowAttribute(
                target_hwnd,
                DWMWA_EXTENDED_FRAME_BOUNDS as u32,
                (&mut bounds as *mut RECT).cast::<c_void>(),
                size_of::<RECT>() as u32,
            )
        };
        let rect_ok = if dwm_status == S_OK {
            true
        } else {
            unsafe { GetWindowRect(target_hwnd, &mut bounds) != 0 }
        };
        if !rect_ok {
            return None;
        }
        let width = bounds.right - bounds.left;
        let height = bounds.bottom - bounds.top;
        if width <= 0 || height <= 0 {
            return None;
        }
        Some(WindowRect {
            left: bounds.left,
            top: bounds.top,
            width,
            height,
        })
    }

    pub fn is_window_minimized(target_hwnd_raw: u64) -> bool {
        if target_hwnd_raw == 0 {
            return true;
        }
        unsafe { IsIconic(hwnd_from_raw(target_hwnd_raw)) != 0 }
    }

    pub fn is_window_cloaked(target_hwnd_raw: u64) -> bool {
        if target_hwnd_raw == 0 {
            return true;
        }
        let mut cloaked_flags: u32 = 0;
        let dwm_status = unsafe {
            DwmGetWindowAttribute(
                hwnd_from_raw(target_hwnd_raw),
                DWMWA_CLOAKED as u32,
                (&mut cloaked_flags as *mut u32).cast::<c_void>(),
                size_of::<u32>() as u32,
            )
        };
        dwm_status == S_OK && cloaked_flags != 0
    }

    pub fn query_foreground_window_and_process() -> (Option<u64>, Option<u32>) {
        // SAFETY: Standard Win32 foreground query; zero memory reading or hooks.
        let foreground_hwnd = unsafe { GetForegroundWindow() };
        if foreground_hwnd.is_null() {
            return (None, None);
        }
        let mut foreground_process_id: u32 = 0;
        unsafe {
            GetWindowThreadProcessId(foreground_hwnd, &mut foreground_process_id);
        }
        let process_id = (foreground_process_id != 0).then_some(foreground_process_id);
        (Some(foreground_hwnd as usize as u64), process_id)
    }

    pub fn query_cursor_position() -> Option<(i32, i32)> {
        let mut point: POINT = unsafe { zeroed() };
        if unsafe { GetCursorPos(&mut point) } == 0 {
            return None;
        }
        Some((point.x, point.y))
    }
}

#[cfg(not(windows))]
mod platform {
    use super::WindowRect;

    pub fn is_valid_window(_hwnd_raw: u64) -> bool {
        false
    }

    pub fn apply_click_through_styles(_overlay_hwnd_raw: u64) {}

    pub fn set_overlay_interactive_styles(_overlay_hwnd_raw: u64, _interactive: bool) {}

    pub fn hide_overlay_window(_overlay_hwnd_raw: u64) {}

    pub fn show_overlay_window_at(_overlay_hwnd_raw: u64, _target_rect: WindowRect) {}

    pub fn query_target_window_rect(_target_hwnd_raw: u64) -> Option<WindowRect> {
        None
    }

    pub fn is_window_minimized(_target_hwnd_raw: u64) -> bool {
        true
    }

    pub fn is_window_cloaked(_target_hwnd_raw: u64) -> bool {
        true
    }

    pub fn query_foreground_window_and_process() -> (Option<u64>, Option<u32>) {
        (None, None)
    }

    pub fn query_cursor_position() -> Option<(i32, i32)> {
        None
    }
}

/// Thread-safe supervisor controlling the native click-through overlay window.
#[derive(Clone)]
pub struct OverlayController {
    shared: Arc<(Mutex<OverlayTrackerState>, Condvar)>,
}

impl Default for OverlayController {
    fn default() -> Self {
        Self::new_default()
    }
}

impl OverlayController {
    pub fn new_default() -> Self {
        let shared = Arc::new((Mutex::new(OverlayTrackerState::default()), Condvar::new()));
        let worker_shared = Arc::clone(&shared);
        let _ = thread::Builder::new()
            .name("overlay-geometry-tracker".to_string())
            .spawn(move || run_tracker_loop(worker_shared));
        Self { shared }
    }

    pub fn attach_overlay_hwnd(&self, overlay_hwnd_raw: u64) {
        if overlay_hwnd_raw == 0 {
            return;
        }
        platform::apply_click_through_styles(overlay_hwnd_raw);
        let (state_mutex, wake_signal) = &*self.shared;
        if let Ok(mut state) = state_mutex.lock() {
            state.overlay_hwnd_raw = overlay_hwnd_raw;
            state.last_applied_visible = false;
            state.last_applied_rect = None;
            state.overlay_visible = false;
            wake_signal.notify_all();
        }
    }

    pub fn sync_target(&self, request: OverlaySyncRequest) -> OverlayRuntimeSnapshot {
        let (state_mutex, wake_signal) = &*self.shared;
        let normalized_title = request
            .target_title
            .as_deref()
            .map(str::trim)
            .filter(|value| !value.is_empty())
            .map(str::to_string);
        let normalized_hwnd = request.target_hwnd.filter(|hwnd| *hwnd > 0);

        let mut overlay_to_hide: Option<u64> = None;
        let snapshot = if let Ok(mut state) = state_mutex.lock() {
            let target_changed =
                state.target_hwnd != normalized_hwnd || state.target_title != normalized_title;
            state.active = request.active;
            state.enabled = request.enabled;
            state.target_hwnd = normalized_hwnd;
            state.target_title = normalized_title;
            if target_changed {
                state.resolved_target_hwnd = None;
            }
            if !state.should_track() {
                state.resolved_target_hwnd = None;
                state.overlay_visible = false;
                state.interactive = false;
                state.target_rect = None;
                state.cursor_normalized = None;
                if state.last_applied_visible && state.overlay_hwnd_raw != 0 {
                    overlay_to_hide = Some(state.overlay_hwnd_raw);
                }
                state.last_applied_visible = false;
                state.last_applied_rect = None;
            }
            wake_signal.notify_all();
            state.to_snapshot()
        } else {
            OverlayRuntimeSnapshot {
                active: request.active,
                enabled: request.enabled,
                resolved_target_hwnd: None,
                overlay_visible: false,
                interactive: false,
                target_rect: None,
                cursor_normalized: None,
            }
        };

        if let Some(overlay_hwnd_raw) = overlay_to_hide {
            platform::set_overlay_interactive_styles(overlay_hwnd_raw, false);
            platform::hide_overlay_window(overlay_hwnd_raw);
        }
        snapshot
    }

    pub fn set_interactive(&self, interactive: Option<bool>) -> OverlayRuntimeSnapshot {
        let (state_mutex, wake_signal) = &*self.shared;
        let mut style_update: Option<(u64, bool)> = None;
        let snapshot = if let Ok(mut state) = state_mutex.lock() {
            let next_interactive = if state.should_track() {
                interactive.unwrap_or(!state.interactive)
            } else {
                false
            };
            state.interactive = next_interactive;
            if state.overlay_hwnd_raw != 0 {
                style_update = Some((state.overlay_hwnd_raw, next_interactive));
            }
            wake_signal.notify_all();
            state.to_snapshot()
        } else {
            OverlayRuntimeSnapshot {
                active: false,
                enabled: false,
                resolved_target_hwnd: None,
                overlay_visible: false,
                interactive: false,
                target_rect: None,
                cursor_normalized: None,
            }
        };

        if let Some((overlay_hwnd_raw, next_interactive)) = style_update {
            platform::set_overlay_interactive_styles(overlay_hwnd_raw, next_interactive);
        }
        snapshot
    }

    /// Re-apply native Win32 extended styles (`WS_EX_LAYERED | WS_EX_NOACTIVATE |
    /// WS_EX_TOOLWINDOW`, plus `WS_EX_TRANSPARENT` when locked) on the UI thread
    /// after Tauri's `set_ignore_cursor_events` so flags never race or lose
    /// non-activating click-through protection.
    pub fn reapply_interactive_window_styles(&self) {
        let (state_mutex, _) = &*self.shared;
        let style_update = if let Ok(state) = state_mutex.lock() {
            (state.overlay_hwnd_raw != 0).then_some((state.overlay_hwnd_raw, state.interactive))
        } else {
            None
        };
        if let Some((overlay_hwnd_raw, interactive)) = style_update {
            platform::set_overlay_interactive_styles(overlay_hwnd_raw, interactive);
        }
    }

    pub fn status_snapshot(&self) -> OverlayRuntimeSnapshot {
        let (state_mutex, _) = &*self.shared;
        if let Ok(state) = state_mutex.lock() {
            return state.to_snapshot();
        }
        OverlayRuntimeSnapshot {
            active: false,
            enabled: false,
            resolved_target_hwnd: None,
            overlay_visible: false,
            interactive: false,
            target_rect: None,
            cursor_normalized: None,
        }
    }

    pub fn shutdown(&self) {
        let (state_mutex, wake_signal) = &*self.shared;
        let overlay_hwnd_raw = if let Ok(mut state) = state_mutex.lock() {
            state.shutting_down = true;
            state.active = false;
            state.overlay_visible = false;
            state.interactive = false;
            state.last_applied_visible = false;
            state.last_applied_rect = None;
            wake_signal.notify_all();
            state.overlay_hwnd_raw
        } else {
            0
        };
        if overlay_hwnd_raw != 0 {
            platform::set_overlay_interactive_styles(overlay_hwnd_raw, false);
            platform::hide_overlay_window(overlay_hwnd_raw);
        }
    }
}

fn run_tracker_loop(shared: Arc<(Mutex<OverlayTrackerState>, Condvar)>) {
    let self_process_id = std::process::id();
    let (state_mutex, wake_signal) = &*shared;

    loop {
        let (overlay_hwnd_raw, explicit_hwnd, target_title, cached_hwnd, was_visible, last_rect) = {
            let mut state = match state_mutex.lock() {
                Ok(guard) => guard,
                Err(_) => return,
            };
            while !state.shutting_down && (!state.should_track() || state.overlay_hwnd_raw == 0) {
                state = match wake_signal.wait(state) {
                    Ok(guard) => guard,
                    Err(_) => return,
                };
            }
            if state.shutting_down {
                return;
            }
            (
                state.overlay_hwnd_raw,
                state.target_hwnd,
                state.target_title.clone(),
                state.resolved_target_hwnd,
                state.last_applied_visible,
                state.last_applied_rect,
            )
        };

        let resolved_hwnd = if let Some(hwnd) = explicit_hwnd {
            platform::is_valid_window(hwnd).then_some(hwnd)
        } else if let Some(hwnd) = cached_hwnd {
            if platform::is_valid_window(hwnd) {
                Some(hwnd)
            } else {
                target_title
                    .as_deref()
                    .and_then(resolve_window_hwnd_by_title)
            }
        } else {
            target_title
                .as_deref()
                .and_then(resolve_window_hwnd_by_title)
        };

        let (desired_rect, cursor_normalized) = if let Some(target_hwnd) = resolved_hwnd {
            let raw_rect = platform::query_target_window_rect(target_hwnd);
            let is_minimized = platform::is_window_minimized(target_hwnd);
            let is_cloaked = platform::is_window_cloaked(target_hwnd);
            let (foreground_hwnd, foreground_process_id) =
                platform::query_foreground_window_and_process();
            let placement = decide_overlay_placement(
                raw_rect,
                is_minimized,
                is_cloaked,
                foreground_hwnd,
                target_hwnd,
                foreground_process_id,
                self_process_id,
            );
            let normalized_cursor = placement.and_then(|rect| {
                let (cursor_x, cursor_y) = platform::query_cursor_position()?;
                compute_normalized_cursor(rect, cursor_x, cursor_y)
            });
            (placement, normalized_cursor)
        } else {
            (None, None)
        };

        let mut pending_show: Option<WindowRect> = None;
        let mut pending_hide = false;
        {
            let mut state = match state_mutex.lock() {
                Ok(guard) => guard,
                Err(_) => return,
            };
            if state.shutting_down {
                return;
            }
            if !state.should_track() {
                if state.last_applied_visible {
                    state.last_applied_visible = false;
                    state.last_applied_rect = None;
                    state.overlay_visible = false;
                    pending_hide = true;
                }
            } else {
                state.resolved_target_hwnd = resolved_hwnd;
                state.target_rect = desired_rect;
                state.cursor_normalized = cursor_normalized;
                match desired_rect {
                    Some(rect) => {
                        state.overlay_visible = true;
                        if !was_visible || last_rect != Some(rect) {
                            state.last_applied_visible = true;
                            state.last_applied_rect = Some(rect);
                            pending_show = Some(rect);
                        }
                    }
                    None => {
                        state.overlay_visible = false;
                        if was_visible {
                            state.last_applied_visible = false;
                            state.last_applied_rect = None;
                            pending_hide = true;
                        }
                    }
                }
            }
        }

        if let Some(rect) = pending_show {
            platform::show_overlay_window_at(overlay_hwnd_raw, rect);
        } else if pending_hide {
            platform::hide_overlay_window(overlay_hwnd_raw);
        }

        let state = match state_mutex.lock() {
            Ok(guard) => guard,
            Err(_) => return,
        };
        if state.shutting_down {
            return;
        }
        let _ = wake_signal.wait_timeout(state, TRACKER_POLL_INTERVAL);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sample_rect() -> WindowRect {
        WindowRect {
            left: 100,
            top: 50,
            width: 1920,
            height: 1080,
        }
    }

    #[test]
    fn decide_overlay_placement_honors_focus_minimized_cloaked_and_size() {
        let rect = sample_rect();

        // Visible when the target game itself is foreground.
        assert_eq!(
            decide_overlay_placement(Some(rect), false, false, Some(42), 42, Some(1000), 9999),
            Some(rect)
        );

        // Visible when GameAssistance itself owns the foreground window.
        assert_eq!(
            decide_overlay_placement(Some(rect), false, false, Some(77), 42, Some(9999), 9999),
            Some(rect)
        );

        // Hidden when another app (browser/chat) is focused.
        assert_eq!(
            decide_overlay_placement(Some(rect), false, false, Some(88), 42, Some(2000), 9999),
            None
        );

        // Hidden when minimized, cloaked, invalid HWND, or tiny bounds.
        assert_eq!(
            decide_overlay_placement(Some(rect), true, false, Some(42), 42, Some(1000), 9999),
            None
        );
        assert_eq!(
            decide_overlay_placement(Some(rect), false, true, Some(42), 42, Some(1000), 9999),
            None
        );
        assert_eq!(
            decide_overlay_placement(Some(rect), false, false, Some(0), 0, Some(1000), 9999),
            None
        );
        let tiny_rect = WindowRect {
            left: 0,
            top: 0,
            width: 80,
            height: 80,
        };
        assert_eq!(
            decide_overlay_placement(
                Some(tiny_rect),
                false,
                false,
                Some(42),
                42,
                Some(1000),
                9999
            ),
            None
        );
    }

    #[test]
    fn compute_normalized_cursor_maps_interior_and_rejects_exterior_points() {
        let rect = sample_rect();
        assert_eq!(compute_normalized_cursor(rect, 100, 50), Some((0.0, 0.0)));
        assert_eq!(compute_normalized_cursor(rect, 1060, 590), Some((0.5, 0.5)));
        assert_eq!(compute_normalized_cursor(rect, 2020, 1130), Some((1.0, 1.0)));
        assert_eq!(compute_normalized_cursor(rect, 99, 50), None);
        assert_eq!(compute_normalized_cursor(rect, 1060, 1131), None);

        let degenerate_rect = WindowRect {
            left: 0,
            top: 0,
            width: 0,
            height: 100,
        };
        assert_eq!(compute_normalized_cursor(degenerate_rect, 0, 10), None);
    }

    #[test]
    fn set_interactive_requires_active_tracking_and_resets_on_stop() {
        let controller = OverlayController::new_default();
        // Cannot unlock interactive mode while inactive.
        let inactive_snapshot = controller.set_interactive(Some(true));
        assert!(!inactive_snapshot.interactive);

        let _ = controller.sync_target(OverlaySyncRequest {
            active: true,
            enabled: true,
            target_hwnd: Some(12345),
            target_title: Some("Dota 2".to_string()),
        });
        let unlocked = controller.set_interactive(None);
        assert!(unlocked.interactive);
        let relocked = controller.set_interactive(None);
        assert!(!relocked.interactive);

        let _ = controller.set_interactive(Some(true));
        let stopped = controller.sync_target(OverlaySyncRequest {
            active: false,
            enabled: true,
            target_hwnd: None,
            target_title: None,
        });
        assert!(!stopped.interactive);
        controller.shutdown();
    }
}
