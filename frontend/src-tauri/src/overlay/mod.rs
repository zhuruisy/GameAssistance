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

pub mod geometry;
mod platform;

#[cfg(test)]
mod tests;

pub use geometry::*;

use std::sync::{Arc, Condvar, Mutex};
use std::thread;
use std::time::Duration;

use crate::windows::resolve_window_hwnd_by_title;

const TRACKER_POLL_INTERVAL: Duration = Duration::from_millis(120);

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
        if let Ok(mut state) = state_mutex.lock() {
            if state.overlay_visible {
                if let Some(target_rect) = state.target_rect {
                    state.cursor_normalized = platform::query_cursor_position()
                        .and_then(|(cursor_x, cursor_y)| {
                            compute_normalized_cursor(target_rect, cursor_x, cursor_y)
                        });
                }
            }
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
