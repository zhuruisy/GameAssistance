use serde::Serialize;

const MIN_VISIBLE_WINDOW_DIMENSION_PIXELS: i32 = 100;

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
