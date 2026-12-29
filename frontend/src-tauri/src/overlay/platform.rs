#[cfg(windows)]
mod imp {
    use super::super::geometry::WindowRect;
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

#[cfg(windows)]
pub(super) use imp::*;

#[cfg(not(windows))]
mod imp {
    use super::super::geometry::WindowRect;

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

#[cfg(not(windows))]
pub(super) use imp::*;
