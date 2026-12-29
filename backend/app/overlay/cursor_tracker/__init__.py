"""Temporal Smart Cursor sampling, gesture clustering, and ROI frame bundling.

Captures cursor trajectories strictly inside the user-selected target game window
using standard user-mode Win32 APIs (``GetCursorPos``, ``DwmGetWindowAttribute``,
``GetForegroundWindow``, ``WindowFromPoint`` — zero injection, zero hooks).

Heavy native modules (``cv2``, ``ctypes``) are imported lazily inside functions
so importing ``app.overlay.cursor_tracker`` stays lightweight and cross-platform.
"""

from __future__ import annotations

from app.overlay.cursor_tracker.bundle import build_smart_cursor_bundle
from app.overlay.cursor_tracker.trajectory import (
    DEFAULT_CENTER_LOCK_TOLERANCE,
    DEFAULT_CURSOR_ROI_FRACTION,
    DEFAULT_DWELL_CLUSTER_RADIUS,
    DEFAULT_DWELL_MERGE_DISTANCE,
    DEFAULT_DWELL_MIN_DURATION_SECONDS,
    DEFAULT_FRAME_SNAPSHOT_INTERVAL_SECONDS,
    DEFAULT_MAX_CACHED_KEYFRAMES,
    DEFAULT_SAMPLE_INTERVAL_SECONDS,
    CursorDwellTarget,
    CursorGestureKind,
    CursorGestureSummary,
    CursorSample,
    SmartCursorCaptureBundle,
    analyze_cursor_trajectory,
    is_center_locked_camera_cursor,
)
from app.overlay.cursor_tracker.win32_sampler import (
    CursorProviderCallable,
    PttCursorSampler,
    query_game_window_cursor_normalized,
)

__all__ = [
    "CursorDwellTarget",
    "CursorGestureKind",
    "CursorGestureSummary",
    "CursorProviderCallable",
    "CursorSample",
    "DEFAULT_CENTER_LOCK_TOLERANCE",
    "DEFAULT_CURSOR_ROI_FRACTION",
    "DEFAULT_DWELL_CLUSTER_RADIUS",
    "DEFAULT_DWELL_MERGE_DISTANCE",
    "DEFAULT_DWELL_MIN_DURATION_SECONDS",
    "DEFAULT_FRAME_SNAPSHOT_INTERVAL_SECONDS",
    "DEFAULT_MAX_CACHED_KEYFRAMES",
    "DEFAULT_SAMPLE_INTERVAL_SECONDS",
    "PttCursorSampler",
    "SmartCursorCaptureBundle",
    "analyze_cursor_trajectory",
    "build_smart_cursor_bundle",
    "is_center_locked_camera_cursor",
    "query_game_window_cursor_normalized",
]
