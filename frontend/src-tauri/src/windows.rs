//! Local-only, click-triggered Win32 capturable window enumerator & thumbnailer.
//!
//! Privacy & architecture boundaries:
//! - Runs strictly inside Tauri's native Rust core when invoked explicitly by the
//!   user opening the visual window picker or clicking Refresh.
//! - Never polled in the background, never exposed over FastAPI HTTP endpoints,
//!   and never transmitted to AI models or outer agent tools.
//! - Window thumbnails are captured purely in local memory via Win32
//!   `PrintWindow(PW_RENDERFULLCONTENT)` and encoded as small downscaled JPEGs
//!   for the desktop picker UI only (never written to disk).

use base64::engine::general_purpose::STANDARD as BASE64_STANDARD;
use base64::Engine as _;
use serde::Serialize;

const MIN_VISIBLE_WINDOW_DIMENSION_PIXELS: i32 = 100;
const DEFAULT_THUMBNAIL_MAX_WIDTH: u32 = 360;
const MIN_THUMBNAIL_MAX_WIDTH: u32 = 160;
const MAX_THUMBNAIL_MAX_WIDTH: u32 = 640;
const THUMBNAIL_JPEG_QUALITY: u8 = 78;
const BLANK_PIXEL_CHANNEL_THRESHOLD: u8 = 4;

#[cfg(windows)]
const PW_RENDERFULLCONTENT_FLAG: u32 = 0x0000_0002;

const EXCLUDED_WINDOW_CLASSES: &[&str] = &[
    "progman",
    "workerw",
    "shell_traywnd",
    "shell_secondarytraywnd",
    "windows.ui.core.corewindow",
];

const EXCLUDED_SYSTEM_HOST_PROCESSES: &[&str] = &[
    "textinputhost.exe",
    "shellexperiencehost.exe",
    "startmenuexperiencehost.exe",
    "searchhost.exe",
    "searchapp.exe",
    "lockapp.exe",
];

const LIKELY_UTILITY_PROCESSES: &[&str] = &[
    "explorer.exe",
    "chrome.exe",
    "msedge.exe",
    "firefox.exe",
    "brave.exe",
    "opera.exe",
    "arc.exe",
    "code.exe",
    "cursor.exe",
    "devenv.exe",
    "windowsterminal.exe",
    "powershell.exe",
    "pwsh.exe",
    "cmd.exe",
    "notepad.exe",
    "notepad++.exe",
    "wechat.exe",
    "weixin.exe",
    "qq.exe",
    "discord.exe",
    "slack.exe",
    "teams.exe",
    "ms-teams.exe",
    "steamwebhelper.exe",
    "applicationframehost.exe",
];

/// Public wire payload returned to the desktop React UI by `list_capturable_windows`.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct CapturableWindowInfo {
    pub hwnd: u64,
    pub title: String,
    pub process_name: Option<String>,
    pub process_id: u32,
    pub width: i32,
    pub height: i32,
    pub is_minimized: bool,
    pub is_likely_utility: bool,
}

/// Result status for a local window preview thumbnail capture.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum ThumbnailStatus {
    Ok,
    Minimized,
    Unavailable,
    BlankFrame,
}

/// Public wire payload returned by `capture_window_thumbnail`.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct WindowThumbnailResult {
    pub hwnd: u64,
    pub status: ThumbnailStatus,
    pub data_url: Option<String>,
    pub width: u32,
    pub height: u32,
}

/// Raw metadata collected during one `EnumWindows` pass before filtering and ranking.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RawWindowCandidate {
    pub hwnd: u64,
    pub title: String,
    pub class_name: String,
    pub process_name: Option<String>,
    pub process_id: u32,
    pub width: i32,
    pub height: i32,
    pub is_visible: bool,
    pub is_cloaked: bool,
    pub is_minimized: bool,
    pub is_tool_window: bool,
    pub is_no_activate: bool,
    pub is_app_window: bool,
    pub has_owner: bool,
    pub z_order_index: usize,
}

fn is_excluded_window_class(class_name: &str) -> bool {
    let lowered = class_name.trim().to_ascii_lowercase();
    EXCLUDED_WINDOW_CLASSES.contains(&lowered.as_str())
}

fn is_excluded_system_process(process_name: Option<&str>) -> bool {
    let Some(name) = process_name else {
        return false;
    };
    let lowered = name.trim().to_ascii_lowercase();
    EXCLUDED_SYSTEM_HOST_PROCESSES.contains(&lowered.as_str())
}

pub fn is_likely_utility_process(process_name: Option<&str>) -> bool {
    let Some(name) = process_name else {
        return false;
    };
    let lowered = name.trim().to_ascii_lowercase();
    LIKELY_UTILITY_PROCESSES.contains(&lowered.as_str())
}

/// Pure, deterministic window filter and OBS-friendly Z-order ranker.
///
/// Ranking order:
/// 0. Active (non-minimized) games / non-utility apps in Win32 front-to-back Z-order;
/// 1. Active (non-minimized) browsers / editors / chat utilities in Z-order;
/// 2. Minimized windows in Z-order.
pub fn filter_and_sort_windows(
    candidates: Vec<RawWindowCandidate>,
    current_process_id: u32,
) -> Vec<CapturableWindowInfo> {
    let mut ranked: Vec<(u8, usize, CapturableWindowInfo)> = Vec::new();

    for candidate in candidates {
        if candidate.hwnd == 0
            || !candidate.is_visible
            || candidate.is_cloaked
            || candidate.process_id == current_process_id
        {
            continue;
        }

        let trimmed_title = candidate.title.trim();
        if trimmed_title.is_empty() {
            continue;
        }

        if candidate.is_tool_window {
            continue;
        }
        if candidate.is_no_activate && !candidate.is_app_window {
            continue;
        }
        if candidate.has_owner && !candidate.is_app_window {
            continue;
        }

        if is_excluded_window_class(&candidate.class_name) {
            continue;
        }

        let normalized_process_name = candidate
            .process_name
            .as_deref()
            .map(str::trim)
            .filter(|name| !name.is_empty())
            .map(str::to_string);

        if is_excluded_system_process(normalized_process_name.as_deref()) {
            continue;
        }

        if !candidate.is_minimized
            && (candidate.width < MIN_VISIBLE_WINDOW_DIMENSION_PIXELS
                || candidate.height < MIN_VISIBLE_WINDOW_DIMENSION_PIXELS)
        {
            continue;
        }

        let is_likely_utility = is_likely_utility_process(normalized_process_name.as_deref());
        let rank_bucket: u8 = if candidate.is_minimized {
            2
        } else if is_likely_utility {
            1
        } else {
            0
        };

        let window_info = CapturableWindowInfo {
            hwnd: candidate.hwnd,
            title: trimmed_title.to_string(),
            process_name: normalized_process_name,
            process_id: candidate.process_id,
            width: candidate.width.max(0),
            height: candidate.height.max(0),
            is_minimized: candidate.is_minimized,
            is_likely_utility,
        };
        ranked.push((rank_bucket, candidate.z_order_index, window_info));
    }

    ranked.sort_by_key(|(rank_bucket, z_order_index, _)| (*rank_bucket, *z_order_index));
    ranked
        .into_iter()
        .map(|(_, _, window_info)| window_info)
        .collect()
}

/// Pick the best matching window handle for a title query while preserving Z-order.
///
/// Priority order:
/// 1. Non-minimized exact case-insensitive title match;
/// 2. Non-minimized case-insensitive substring match;
/// 3. Minimized exact or substring match.
pub fn find_best_matching_window_hwnd(
    candidates: &[CapturableWindowInfo],
    title_query: &str,
) -> Option<u64> {
    let trimmed_query = title_query.trim();
    if trimmed_query.is_empty() {
        return None;
    }
    let lowered_query = trimmed_query.to_lowercase();

    if let Some(window) = candidates
        .iter()
        .find(|candidate| !candidate.is_minimized && candidate.title.trim().to_lowercase() == lowered_query)
    {
        return Some(window.hwnd);
    }
    if let Some(window) = candidates.iter().find(|candidate| {
        !candidate.is_minimized && candidate.title.to_lowercase().contains(&lowered_query)
    }) {
        return Some(window.hwnd);
    }
    if let Some(window) = candidates
        .iter()
        .find(|candidate| candidate.title.trim().to_lowercase() == lowered_query)
    {
        return Some(window.hwnd);
    }
    candidates
        .iter()
        .find(|candidate| candidate.title.to_lowercase().contains(&lowered_query))
        .map(|candidate| candidate.hwnd)
}

/// Resolve a live top-level window handle matching `title_query`.
pub fn resolve_window_hwnd_by_title(title_query: &str) -> Option<u64> {
    let candidates = enumerate_capturable_windows().ok()?;
    find_best_matching_window_hwnd(&candidates, title_query)
}

/// Enumerate currently open capturable top-level windows on Windows.
#[cfg(windows)]
pub fn enumerate_capturable_windows() -> Result<Vec<CapturableWindowInfo>, String> {
    let raw_candidates = collect_raw_windows_win32()?;
    Ok(filter_and_sort_windows(raw_candidates, std::process::id()))
}

#[cfg(not(windows))]
pub fn enumerate_capturable_windows() -> Result<Vec<CapturableWindowInfo>, String> {
    Ok(Vec::new())
}

#[cfg(windows)]
fn collect_raw_windows_win32() -> Result<Vec<RawWindowCandidate>, String> {
    use std::ffi::c_void;
    use std::mem::{size_of, zeroed};
    use std::path::Path;
    use windows_sys::core::BOOL;
    use windows_sys::Win32::Foundation::{CloseHandle, HWND, LPARAM, RECT, S_OK};
    use windows_sys::Win32::Graphics::Dwm::{DwmGetWindowAttribute, DWMWA_CLOAKED};
    use windows_sys::Win32::System::Threading::{
        OpenProcess, QueryFullProcessImageNameW, PROCESS_QUERY_LIMITED_INFORMATION,
    };
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        EnumWindows, GetClassNameW, GetClientRect, GetWindow, GetWindowLongW, GetWindowPlacement,
        GetWindowRect, GetWindowTextLengthW, GetWindowTextW, GetWindowThreadProcessId, IsIconic,
        IsWindowVisible, GWL_EXSTYLE, GW_OWNER, WINDOWPLACEMENT, WS_EX_APPWINDOW,
        WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW,
    };

    struct EnumerationState {
        candidates: Vec<RawWindowCandidate>,
        next_z_order_index: usize,
    }

    fn query_process_basename(process_id: u32) -> Option<String> {
        if process_id == 0 {
            return None;
        }
        // SAFETY: PROCESS_QUERY_LIMITED_INFORMATION requests only basic metadata
        // (anti-cheat safe; never opens VM_READ or injects anything).
        let process_handle =
            unsafe { OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, process_id) };
        if process_handle.is_null() {
            return None;
        }

        let mut buffer_size: usize = 512;
        let mut resolved_name: Option<String> = None;

        for _ in 0..2 {
            let mut buffer: Vec<u16> = vec![0u16; buffer_size];
            let mut written_length = buffer.len() as u32;
            // SAFETY: process_handle is valid and buffer holds written_length u16 slots.
            let succeeded = unsafe {
                QueryFullProcessImageNameW(
                    process_handle,
                    0,
                    buffer.as_mut_ptr(),
                    &mut written_length,
                )
            };
            if succeeded != 0 && written_length > 0 {
                let full_path = String::from_utf16_lossy(&buffer[..written_length as usize]);
                resolved_name = Path::new(&full_path)
                    .file_name()
                    .and_then(|value| value.to_str())
                    .map(str::to_string);
                break;
            }
            buffer_size = 4096;
        }

        // SAFETY: process_handle was returned non-null by OpenProcess.
        unsafe {
            CloseHandle(process_handle);
        }
        resolved_name
    }

    fn query_window_dimensions(hwnd: HWND, is_minimized: bool) -> (i32, i32) {
        if is_minimized {
            // SAFETY: POD Win32 struct initialized with required cbSize (`length`).
            let mut placement: WINDOWPLACEMENT = unsafe { zeroed() };
            placement.length = size_of::<WINDOWPLACEMENT>() as u32;
            // SAFETY: hwnd is a valid window handle and placement.length is set.
            if unsafe { GetWindowPlacement(hwnd, &mut placement) } != 0 {
                let normal_rect = placement.rcNormalPosition;
                let width = normal_rect.right - normal_rect.left;
                let height = normal_rect.bottom - normal_rect.top;
                if width > 0 && height > 0 {
                    return (width, height);
                }
            }
            return (0, 0);
        }

        // Prefer client area (actual capturable surface) and fall back to window bounds.
        let mut client_rect: RECT = unsafe { zeroed() };
        if unsafe { GetClientRect(hwnd, &mut client_rect) } != 0 {
            let width = client_rect.right - client_rect.left;
            let height = client_rect.bottom - client_rect.top;
            if width > 0 && height > 0 {
                return (width, height);
            }
        }

        let mut window_rect: RECT = unsafe { zeroed() };
        if unsafe { GetWindowRect(hwnd, &mut window_rect) } != 0 {
            let width = window_rect.right - window_rect.left;
            let height = window_rect.bottom - window_rect.top;
            if width > 0 && height > 0 {
                return (width, height);
            }
        }

        (0, 0)
    }

    unsafe extern "system" fn enum_window_callback(hwnd: HWND, lparam: LPARAM) -> BOOL {
        let state = &mut *(lparam as *mut EnumerationState);
        let z_order_index = state.next_z_order_index;
        state.next_z_order_index += 1;

        if hwnd.is_null() {
            return 1;
        }

        // Cheap early checks avoid touching processes or DWM for invisible windows.
        if IsWindowVisible(hwnd) == 0 {
            return 1;
        }
        let text_length = GetWindowTextLengthW(hwnd);
        if text_length <= 0 {
            return 1;
        }

        let mut title_buffer: Vec<u16> = vec![0u16; (text_length as usize) + 1];
        let copied_title_length =
            GetWindowTextW(hwnd, title_buffer.as_mut_ptr(), title_buffer.len() as i32);
        if copied_title_length <= 0 {
            return 1;
        }
        let title = String::from_utf16_lossy(&title_buffer[..copied_title_length as usize]);

        let mut class_buffer = [0u16; 256];
        let copied_class_length =
            GetClassNameW(hwnd, class_buffer.as_mut_ptr(), class_buffer.len() as i32);
        let class_name = if copied_class_length > 0 {
            String::from_utf16_lossy(&class_buffer[..copied_class_length as usize])
        } else {
            String::new()
        };

        let mut cloaked_flags: u32 = 0;
        let dwm_result = DwmGetWindowAttribute(
            hwnd,
            DWMWA_CLOAKED as u32,
            (&mut cloaked_flags as *mut u32).cast::<c_void>(),
            size_of::<u32>() as u32,
        );
        let is_cloaked = dwm_result == S_OK && cloaked_flags != 0;

        let extended_style = GetWindowLongW(hwnd, GWL_EXSTYLE) as u32;
        let is_tool_window = (extended_style & WS_EX_TOOLWINDOW) != 0;
        let is_no_activate = (extended_style & WS_EX_NOACTIVATE) != 0;
        let is_app_window = (extended_style & WS_EX_APPWINDOW) != 0;
        let has_owner = !GetWindow(hwnd, GW_OWNER).is_null();
        let is_minimized = IsIconic(hwnd) != 0;

        let mut process_id: u32 = 0;
        GetWindowThreadProcessId(hwnd, &mut process_id);
        let process_name = query_process_basename(process_id);
        let (width, height) = query_window_dimensions(hwnd, is_minimized);

        state.candidates.push(RawWindowCandidate {
            hwnd: hwnd as usize as u64,
            title,
            class_name,
            process_name,
            process_id,
            width,
            height,
            is_visible: true,
            is_cloaked,
            is_minimized,
            is_tool_window,
            is_no_activate,
            is_app_window,
            has_owner,
            z_order_index,
        });

        1
    }

    let mut state = EnumerationState {
        candidates: Vec::new(),
        next_z_order_index: 0,
    };

    // SAFETY: state lives on the current stack frame for the entire synchronous
    // EnumWindows call and is mutated exclusively by enum_window_callback.
    let succeeded = unsafe {
        EnumWindows(
            Some(enum_window_callback),
            (&mut state as *mut EnumerationState) as LPARAM,
        )
    };
    if succeeded == 0 {
        return Err(format!(
            "无法枚举系统窗口：{}",
            std::io::Error::last_os_error()
        ));
    }

    Ok(state.candidates)
}

/// Compute aspect-ratio-preserving thumbnail dimensions clamped to `[160, 640]`.
pub fn compute_thumbnail_dimensions(
    source_width: i32,
    source_height: i32,
    requested_max_width: u32,
) -> Option<(u32, u32)> {
    if source_width <= 0 || source_height <= 0 {
        return None;
    }
    let max_side = requested_max_width.clamp(MIN_THUMBNAIL_MAX_WIDTH, MAX_THUMBNAIL_MAX_WIDTH);
    let width = source_width as u32;
    let height = source_height as u32;
    let longest_side = width.max(height);
    if longest_side <= max_side {
        return Some((width, height));
    }
    let scale = (max_side as f64) / (longest_side as f64);
    let scaled_width = ((width as f64) * scale).round().max(1.0) as u32;
    let scaled_height = ((height as f64) * scale).round().max(1.0) as u32;
    Some((scaled_width, scaled_height))
}

/// Return true when sampled BGRA pixels are effectively all solid black.
///
/// Used to detect DX12/Vulkan/protected windows where `PrintWindow` returns a
/// blank zero-filled buffer so the UI can show a helpful placeholder instead of
/// a misleading black rectangle.
pub fn is_effectively_blank_bgra(bgra_pixels: &[u8]) -> bool {
    let pixel_count = bgra_pixels.len() / 4;
    if pixel_count == 0 {
        return true;
    }
    let sample_step = (pixel_count / 256).max(1);
    let mut index = 0usize;
    while index < pixel_count {
        let offset = index * 4;
        let blue = bgra_pixels[offset];
        let green = bgra_pixels[offset + 1];
        let red = bgra_pixels[offset + 2];
        if red > BLANK_PIXEL_CHANNEL_THRESHOLD
            || green > BLANK_PIXEL_CHANNEL_THRESHOLD
            || blue > BLANK_PIXEL_CHANNEL_THRESHOLD
        {
            return false;
        }
        index += sample_step;
    }
    true
}

/// Encode top-down 32-bit BGRA pixels into a compact `data:image/jpeg;base64,...` URL.
pub fn encode_bgra_to_jpeg_data_url(
    bgra_pixels: &[u8],
    width: u32,
    height: u32,
    quality: u8,
) -> Result<String, String> {
    let expected_bytes = (width as usize)
        .checked_mul(height as usize)
        .and_then(|pixels| pixels.checked_mul(4))
        .ok_or_else(|| "缩略图尺寸溢出".to_string())?;
    if bgra_pixels.len() < expected_bytes || width == 0 || height == 0 {
        return Err("缩略图像素缓冲区无效".to_string());
    }
    if width > u16::MAX as u32 || height > u16::MAX as u32 {
        return Err("缩略图尺寸超出 JPEG 范围".to_string());
    }

    let mut rgb_pixels = Vec::with_capacity((width as usize) * (height as usize) * 3);
    for pixel in bgra_pixels[..expected_bytes].chunks_exact(4) {
        rgb_pixels.push(pixel[2]);
        rgb_pixels.push(pixel[1]);
        rgb_pixels.push(pixel[0]);
    }

    let mut jpeg_bytes = Vec::new();
    let encoder = jpeg_encoder::Encoder::new(&mut jpeg_bytes, quality.clamp(40, 95));
    encoder
        .encode(
            &rgb_pixels,
            width as u16,
            height as u16,
            jpeg_encoder::ColorType::Rgb,
        )
        .map_err(|encode_error| format!("缩略图 JPEG 编码失败：{encode_error}"))?;

    let encoded_base64 = BASE64_STANDARD.encode(&jpeg_bytes);
    Ok(format!("data:image/jpeg;base64,{encoded_base64}"))
}

/// Capture a single local preview thumbnail for `hwnd` (never saved to disk).
#[cfg(windows)]
pub fn capture_window_thumbnail(
    hwnd: u64,
    max_width: Option<u32>,
) -> Result<WindowThumbnailResult, String> {
    capture_window_thumbnail_win32(hwnd, max_width.unwrap_or(DEFAULT_THUMBNAIL_MAX_WIDTH))
}

#[cfg(not(windows))]
pub fn capture_window_thumbnail(
    hwnd: u64,
    _max_width: Option<u32>,
) -> Result<WindowThumbnailResult, String> {
    Ok(WindowThumbnailResult {
        hwnd,
        status: ThumbnailStatus::Unavailable,
        data_url: None,
        width: 0,
        height: 0,
    })
}

#[cfg(windows)]
fn capture_window_thumbnail_win32(
    hwnd_value: u64,
    requested_max_width: u32,
) -> Result<WindowThumbnailResult, String> {
    use std::ffi::c_void;
    use std::mem::{size_of, zeroed};
    use std::ptr::null_mut;
    use windows_sys::Win32::Foundation::{HWND, RECT};
    use windows_sys::Win32::Graphics::Gdi::{
        CreateCompatibleBitmap, CreateCompatibleDC, DeleteDC, DeleteObject, GetDC, GetDIBits,
        ReleaseDC, SelectObject, SetBrushOrgEx, SetStretchBltMode, StretchBlt, BITMAPINFO,
        BITMAPINFOHEADER, BI_RGB, DIB_RGB_COLORS, HALFTONE, HBITMAP, HDC, HGDIOBJ, SRCCOPY,
    };
    use windows_sys::Win32::Storage::Xps::PrintWindow;
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        GetWindowRect, IsIconic, IsWindow, IsWindowVisible,
    };

    struct OwnedScreenDc {
        handle: HDC,
    }
    impl Drop for OwnedScreenDc {
        fn drop(&mut self) {
            if !self.handle.is_null() {
                // SAFETY: handle came from GetDC(null_mut()) and is released once.
                unsafe {
                    ReleaseDC(null_mut(), self.handle);
                }
            }
        }
    }

    struct OwnedMemoryDc {
        handle: HDC,
    }
    impl Drop for OwnedMemoryDc {
        fn drop(&mut self) {
            if !self.handle.is_null() {
                // SAFETY: handle came from CreateCompatibleDC and is deleted once.
                unsafe {
                    DeleteDC(self.handle);
                }
            }
        }
    }

    struct OwnedBitmap {
        handle: HBITMAP,
    }
    impl Drop for OwnedBitmap {
        fn drop(&mut self) {
            if !self.handle.is_null() {
                // SAFETY: handle came from CreateCompatibleBitmap and is deleted once.
                unsafe {
                    DeleteObject(self.handle.cast::<c_void>());
                }
            }
        }
    }

    struct SelectedObject {
        dc_handle: HDC,
        previous_object: HGDIOBJ,
    }
    impl Drop for SelectedObject {
        fn drop(&mut self) {
            if !self.dc_handle.is_null() && !self.previous_object.is_null() {
                // SAFETY: restores the original GDI object before deleting our bitmap/DC.
                unsafe {
                    SelectObject(self.dc_handle, self.previous_object);
                }
            }
        }
    }

    let unavailable = || WindowThumbnailResult {
        hwnd: hwnd_value,
        status: ThumbnailStatus::Unavailable,
        data_url: None,
        width: 0,
        height: 0,
    };

    if hwnd_value == 0 {
        return Ok(unavailable());
    }
    let hwnd = (hwnd_value as usize) as HWND;

    // SAFETY: Win32 window state queries safely validate arbitrary HWND handles.
    if unsafe { IsWindow(hwnd) } == 0 || unsafe { IsWindowVisible(hwnd) } == 0 {
        return Ok(unavailable());
    }
    if unsafe { IsIconic(hwnd) } != 0 {
        return Ok(WindowThumbnailResult {
            hwnd: hwnd_value,
            status: ThumbnailStatus::Minimized,
            data_url: None,
            width: 0,
            height: 0,
        });
    }

    let mut window_rect: RECT = unsafe { zeroed() };
    if unsafe { GetWindowRect(hwnd, &mut window_rect) } == 0 {
        return Ok(unavailable());
    }
    let source_width = window_rect.right - window_rect.left;
    let source_height = window_rect.bottom - window_rect.top;
    let Some((thumb_width, thumb_height)) =
        compute_thumbnail_dimensions(source_width, source_height, requested_max_width)
    else {
        return Ok(unavailable());
    };

    // SAFETY: GetDC(null_mut()) retrieves the desktop screen DC for compatible bitmaps.
    let screen_dc_raw = unsafe { GetDC(null_mut()) };
    if screen_dc_raw.is_null() {
        return Ok(unavailable());
    }
    let screen_dc = OwnedScreenDc {
        handle: screen_dc_raw,
    };

    let source_dc_raw = unsafe { CreateCompatibleDC(screen_dc.handle) };
    if source_dc_raw.is_null() {
        return Ok(unavailable());
    }
    let source_dc = OwnedMemoryDc {
        handle: source_dc_raw,
    };

    let source_bitmap_raw =
        unsafe { CreateCompatibleBitmap(screen_dc.handle, source_width, source_height) };
    if source_bitmap_raw.is_null() {
        return Ok(unavailable());
    }
    let source_bitmap = OwnedBitmap {
        handle: source_bitmap_raw,
    };

    let previous_source_object =
        unsafe { SelectObject(source_dc.handle, source_bitmap.handle.cast::<c_void>()) };
    if previous_source_object.is_null() {
        return Ok(unavailable());
    }
    let _source_selection = SelectedObject {
        dc_handle: source_dc.handle,
        previous_object: previous_source_object,
    };

    // Capture full DWM/DirectComposition content without triggering WGC borders.
    let mut printed = unsafe { PrintWindow(hwnd, source_dc.handle, PW_RENDERFULLCONTENT_FLAG) };
    if printed == 0 {
        printed = unsafe { PrintWindow(hwnd, source_dc.handle, 0) };
    }
    if printed == 0 {
        return Ok(unavailable());
    }

    let thumb_dc_raw = unsafe { CreateCompatibleDC(screen_dc.handle) };
    if thumb_dc_raw.is_null() {
        return Ok(unavailable());
    }
    let thumb_dc = OwnedMemoryDc {
        handle: thumb_dc_raw,
    };

    let thumb_bitmap_raw = unsafe {
        CreateCompatibleBitmap(screen_dc.handle, thumb_width as i32, thumb_height as i32)
    };
    if thumb_bitmap_raw.is_null() {
        return Ok(unavailable());
    }
    let thumb_bitmap = OwnedBitmap {
        handle: thumb_bitmap_raw,
    };

    // Downscale into thumb_bitmap in its own block so the bitmap is unselected
    // before GetDIBits reads its scanlines (required by Win32 GDI contract).
    let stretch_succeeded = {
        let previous_thumb_object =
            unsafe { SelectObject(thumb_dc.handle, thumb_bitmap.handle.cast::<c_void>()) };
        if previous_thumb_object.is_null() {
            return Ok(unavailable());
        }
        let _thumb_selection = SelectedObject {
            dc_handle: thumb_dc.handle,
            previous_object: previous_thumb_object,
        };
        unsafe {
            SetStretchBltMode(thumb_dc.handle, HALFTONE as i32);
            SetBrushOrgEx(thumb_dc.handle, 0, 0, null_mut());
            StretchBlt(
                thumb_dc.handle,
                0,
                0,
                thumb_width as i32,
                thumb_height as i32,
                source_dc.handle,
                0,
                0,
                source_width,
                source_height,
                SRCCOPY,
            ) != 0
        }
    };

    if !stretch_succeeded {
        return Ok(unavailable());
    }

    let mut bitmap_info: BITMAPINFO = unsafe { zeroed() };
    bitmap_info.bmiHeader = BITMAPINFOHEADER {
        biSize: size_of::<BITMAPINFOHEADER>() as u32,
        biWidth: thumb_width as i32,
        biHeight: -(thumb_height as i32), // top-down DIB
        biPlanes: 1,
        biBitCount: 32,
        biCompression: BI_RGB,
        biSizeImage: 0,
        biXPelsPerMeter: 0,
        biYPelsPerMeter: 0,
        biClrUsed: 0,
        biClrImportant: 0,
    };

    let mut bgra_pixels: Vec<u8> = vec![0u8; (thumb_width as usize) * (thumb_height as usize) * 4];
    let copied_scanlines = unsafe {
        GetDIBits(
            thumb_dc.handle,
            thumb_bitmap.handle,
            0,
            thumb_height,
            bgra_pixels.as_mut_ptr().cast::<c_void>(),
            &mut bitmap_info,
            DIB_RGB_COLORS,
        )
    };
    if copied_scanlines == 0 {
        return Ok(unavailable());
    }

    if is_effectively_blank_bgra(&bgra_pixels) {
        return Ok(WindowThumbnailResult {
            hwnd: hwnd_value,
            status: ThumbnailStatus::BlankFrame,
            data_url: None,
            width: thumb_width,
            height: thumb_height,
        });
    }

    let data_url =
        encode_bgra_to_jpeg_data_url(&bgra_pixels, thumb_width, thumb_height, THUMBNAIL_JPEG_QUALITY)?;
    Ok(WindowThumbnailResult {
        hwnd: hwnd_value,
        status: ThumbnailStatus::Ok,
        data_url: Some(data_url),
        width: thumb_width,
        height: thumb_height,
    })
}

#[cfg(test)]
mod tests {
    use super::{
        compute_thumbnail_dimensions, encode_bgra_to_jpeg_data_url, filter_and_sort_windows,
        find_best_matching_window_hwnd, is_effectively_blank_bgra, CapturableWindowInfo,
        RawWindowCandidate, ThumbnailStatus,
    };

    fn make_candidate(
        hwnd: u64,
        title: &str,
        process_name: Option<&str>,
        z_order_index: usize,
    ) -> RawWindowCandidate {
        RawWindowCandidate {
            hwnd,
            title: title.to_string(),
            class_name: "SDL_app".to_string(),
            process_name: process_name.map(str::to_string),
            process_id: 4000 + (hwnd as u32),
            width: 1920,
            height: 1080,
            is_visible: true,
            is_cloaked: false,
            is_minimized: false,
            is_tool_window: false,
            is_no_activate: false,
            is_app_window: false,
            has_owner: false,
            z_order_index,
        }
    }

    #[test]
    fn filters_out_self_cloaked_shell_tool_owned_and_tiny_windows() {
        let current_process_id = 9999;

        let mut self_window = make_candidate(1, "GameAssistance", Some("game-assistance-desktop.exe"), 0);
        self_window.process_id = current_process_id;

        let mut invisible = make_candidate(2, "Hidden App", Some("hidden.exe"), 1);
        invisible.is_visible = false;

        let mut cloaked_uwp = make_candidate(3, "Settings", Some("ApplicationFrameHost.exe"), 2);
        cloaked_uwp.is_cloaked = true;

        let empty_title = make_candidate(4, "   ", Some("game.exe"), 3);

        let mut tool_window = make_candidate(5, "Floating Palette", Some("tool.exe"), 4);
        tool_window.is_tool_window = true;

        let mut owned_dialog = make_candidate(6, "Save As", Some("app.exe"), 5);
        owned_dialog.has_owner = true;

        let mut promoted_owned_app = make_candidate(7, "Launcher Game", Some("launcher_game.exe"), 6);
        promoted_owned_app.has_owner = true;
        promoted_owned_app.is_app_window = true;

        let mut no_activate_overlay = make_candidate(8, "FPS Counter", Some("overlay.exe"), 7);
        no_activate_overlay.is_no_activate = true;

        let mut progman = make_candidate(9, "Program Manager", Some("explorer.exe"), 8);
        progman.class_name = "Progman".to_string();

        let mut text_input_host = make_candidate(10, "Windows Input Experience", Some("TextInputHost.exe"), 9);
        text_input_host.class_name = "Windows.UI.Core.CoreWindow".to_string();

        let mut tiny_helper = make_candidate(11, "Steam Helper", Some("steam.exe"), 10);
        tiny_helper.width = 1;
        tiny_helper.height = 1;

        let valid_game = make_candidate(12, "  Dota 2  ", Some("dota2.exe"), 11);

        let filtered = filter_and_sort_windows(
            vec![
                self_window,
                invisible,
                cloaked_uwp,
                empty_title,
                tool_window,
                owned_dialog,
                promoted_owned_app,
                no_activate_overlay,
                progman,
                text_input_host,
                tiny_helper,
                valid_game,
            ],
            current_process_id,
        );

        assert_eq!(filtered.len(), 2);
        assert_eq!(filtered[0].hwnd, 7);
        assert_eq!(filtered[0].title, "Launcher Game");
        assert_eq!(filtered[1].hwnd, 12);
        assert_eq!(filtered[1].title, "Dota 2");
        assert_eq!(filtered[1].process_name.as_deref(), Some("dota2.exe"));
    }

    #[test]
    fn keeps_protected_process_windows_and_minimized_windows() {
        let protected_anticheat_game = make_candidate(101, "VALORANT  ", None, 0);

        let mut minimized_game = make_candidate(102, "The Bazaar", Some("TheBazaar.exe"), 1);
        minimized_game.is_minimized = true;
        minimized_game.width = 0;
        minimized_game.height = 0;

        let results = filter_and_sort_windows(vec![minimized_game, protected_anticheat_game], 1);

        assert_eq!(
            results,
            vec![
                CapturableWindowInfo {
                    hwnd: 101,
                    title: "VALORANT".to_string(),
                    process_name: None,
                    process_id: 4101,
                    width: 1920,
                    height: 1080,
                    is_minimized: false,
                    is_likely_utility: false,
                },
                CapturableWindowInfo {
                    hwnd: 102,
                    title: "The Bazaar".to_string(),
                    process_name: Some("TheBazaar.exe".to_string()),
                    process_id: 4102,
                    width: 0,
                    height: 0,
                    is_minimized: true,
                    is_likely_utility: false,
                },
            ]
        );
    }

    #[test]
    fn sorts_active_games_before_utilities_and_minimized_preserving_z_order() {
        let chrome_front = make_candidate(201, "Dota 2 Wiki - Google Chrome", Some("chrome.exe"), 0);
        let dota_recent = make_candidate(202, "Dota 2", Some("dota2.exe"), 1);
        let mut minimized_bazaar = make_candidate(203, "The Bazaar", Some("TheBazaar.exe"), 2);
        minimized_bazaar.is_minimized = true;
        minimized_bazaar.width = 2560;
        minimized_bazaar.height = 1440;
        let vscode = make_candidate(204, "GameAssistance - Visual Studio Code", Some("Code.exe"), 3);
        let cs2_older = make_candidate(205, "Counter-Strike 2", Some("cs2.exe"), 4);

        let sorted = filter_and_sort_windows(
            vec![chrome_front, dota_recent, minimized_bazaar, vscode, cs2_older],
            1,
        );

        let ordered_hwnds: Vec<u64> = sorted.iter().map(|window| window.hwnd).collect();
        assert_eq!(ordered_hwnds, vec![202, 205, 201, 204, 203]);
        assert!(!sorted[0].is_likely_utility);
        assert!(!sorted[1].is_likely_utility);
        assert!(sorted[2].is_likely_utility);
        assert!(sorted[3].is_likely_utility);
        assert!(sorted[4].is_minimized);
        assert_eq!((sorted[4].width, sorted[4].height), (2560, 1440));
    }

    #[test]
    fn computes_thumbnail_dimensions_preserving_aspect_ratio_and_clamping() {
        assert_eq!(compute_thumbnail_dimensions(2560, 1440, 360), Some((360, 203)));
        assert_eq!(compute_thumbnail_dimensions(1920, 1080, 320), Some((320, 180)));
        assert_eq!(compute_thumbnail_dimensions(600, 1200, 360), Some((180, 360)));
        assert_eq!(compute_thumbnail_dimensions(200, 120, 360), Some((200, 120)));
        assert_eq!(compute_thumbnail_dimensions(2560, 1440, 50), Some((160, 90)));
        assert_eq!(compute_thumbnail_dimensions(0, 1080, 360), None);
    }

    #[test]
    fn detects_blank_black_frames_and_encodes_valid_jpeg_data_url() {
        let blank_bgra = vec![0u8; 16 * 16 * 4];
        assert!(is_effectively_blank_bgra(&blank_bgra));

        let mut visible_bgra = vec![0u8; 16 * 16 * 4];
        for pixel in visible_bgra.chunks_exact_mut(4) {
            pixel[0] = 42; // B
            pixel[1] = 36; // G
            pixel[2] = 30; // R (typical dark theme UI)
            pixel[3] = 255;
        }
        assert!(!is_effectively_blank_bgra(&visible_bgra));

        let data_url = encode_bgra_to_jpeg_data_url(&visible_bgra, 16, 16, 78)
            .expect("JPEG encoding should succeed");
        assert!(data_url.starts_with("data:image/jpeg;base64,"));
        assert!(data_url.len() > 64);
    }

    #[test]
    fn finds_best_matching_window_hwnd_preferring_active_exact_then_substring() {
        let candidates = vec![
            CapturableWindowInfo {
                hwnd: 101,
                title: "Dota 2".to_string(),
                process_name: Some("dota2.exe".to_string()),
                process_id: 10,
                width: 1920,
                height: 1080,
                is_minimized: true,
                is_likely_utility: false,
            },
            CapturableWindowInfo {
                hwnd: 202,
                title: "Dota 2 Wiki - Browser".to_string(),
                process_name: Some("chrome.exe".to_string()),
                process_id: 20,
                width: 1280,
                height: 720,
                is_minimized: false,
                is_likely_utility: true,
            },
            CapturableWindowInfo {
                hwnd: 303,
                title: "Dota 2".to_string(),
                process_name: Some("dota2.exe".to_string()),
                process_id: 30,
                width: 2560,
                height: 1440,
                is_minimized: false,
                is_likely_utility: false,
            },
        ];

        assert_eq!(find_best_matching_window_hwnd(&candidates, ""), None);
        assert_eq!(find_best_matching_window_hwnd(&candidates, "   "), None);
        assert_eq!(find_best_matching_window_hwnd(&candidates, "dota 2"), Some(303));
        assert_eq!(find_best_matching_window_hwnd(&candidates, "wiki"), Some(202));
        assert_eq!(find_best_matching_window_hwnd(&candidates, "unknown"), None);

        let only_minimized = vec![candidates[0].clone()];
        assert_eq!(
            find_best_matching_window_hwnd(&only_minimized, "dota 2"),
            Some(101)
        );
    }

    #[cfg(windows)]
    #[test]
    fn live_win32_enumeration_executes_cleanly_without_self_or_empty_titles() {
        let windows = super::enumerate_capturable_windows()
            .expect("Win32 EnumWindows should succeed cleanly");
        let current_pid = std::process::id();
        for window in &windows {
            assert!(window.hwnd > 0);
            assert!(!window.title.trim().is_empty());
            assert_ne!(window.process_id, current_pid);
            assert_ne!(window.title, "Program Manager");
            assert!(window.width >= 0 && window.height >= 0);
        }

        // Invalid HWND 0 should return Unavailable cleanly without failing.
        let invalid_thumb = super::capture_window_thumbnail(0, Some(320))
            .expect("Invalid HWND thumbnail should return structured Unavailable");
        assert_eq!(invalid_thumb.status, ThumbnailStatus::Unavailable);
        assert!(invalid_thumb.data_url.is_none());

        // Exercise real PrintWindow -> StretchBlt -> GetDIBits -> JPEG pipeline on one
        // visible non-minimized window without printing or inspecting any title.
        if let Some(first_visible) = windows.iter().find(|window| !window.is_minimized) {
            let live_thumb = super::capture_window_thumbnail(first_visible.hwnd, Some(320))
                .expect("Live Win32 thumbnail capture should return structured result");
            if live_thumb.status == ThumbnailStatus::Ok {
                let data_url = live_thumb
                    .data_url
                    .as_deref()
                    .expect("Ok thumbnail should include JPEG data URL");
                assert!(data_url.starts_with("data:image/jpeg;base64,"));
                assert!(live_thumb.width > 0 && live_thumb.height > 0);
            }
        }
    }
}
