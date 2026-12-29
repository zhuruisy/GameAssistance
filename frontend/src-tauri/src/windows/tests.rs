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
