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
