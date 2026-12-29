use base64::engine::general_purpose::STANDARD as BASE64_STANDARD;
use base64::Engine as _;
use serde::Serialize;

const DEFAULT_THUMBNAIL_MAX_WIDTH: u32 = 360;
const MIN_THUMBNAIL_MAX_WIDTH: u32 = 160;
const MAX_THUMBNAIL_MAX_WIDTH: u32 = 640;
const THUMBNAIL_JPEG_QUALITY: u8 = 78;
const BLANK_PIXEL_CHANNEL_THRESHOLD: u8 = 4;

#[cfg(windows)]
const PW_RENDERFULLCONTENT_FLAG: u32 = 0x0000_0002;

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
