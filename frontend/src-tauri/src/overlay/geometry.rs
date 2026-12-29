use serde::{Deserialize, Serialize};

const MIN_OVERLAY_TARGET_DIMENSION_PIXELS: i32 = 100;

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
