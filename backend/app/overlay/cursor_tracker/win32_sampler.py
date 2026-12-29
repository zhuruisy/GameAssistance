"""User-mode Win32 cursor query helpers and async PTT cursor sampler."""

from __future__ import annotations

import asyncio
import contextlib
import sys
import time
from collections import deque
from collections.abc import Callable
from typing import Any

from app.overlay.cursor_tracker.trajectory import (
    DEFAULT_FRAME_SNAPSHOT_INTERVAL_SECONDS,
    DEFAULT_MAX_CACHED_KEYFRAMES,
    DEFAULT_SAMPLE_INTERVAL_SECONDS,
    CursorSample,
)

_DWMWA_EXTENDED_FRAME_BOUNDS = 9
_DWMWA_CLOAKED = 14
_GA_ROOT = 2

CursorProviderCallable = Callable[
    [],
    tuple[tuple[float, float] | None, int | None],
]


def _resolve_win32_window_by_title_substring(title_substring: str) -> int | None:
    """Resolve one visible non-cloaked Win32 HWND matching ``title_substring``."""
    cleaned_query = title_substring.strip().lower()
    if not cleaned_query:
        return None

    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    dwmapi = ctypes.windll.dwmapi
    matched_hwnds: list[int] = []

    enum_proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _on_window(window_handle: int, _param: int) -> bool:
        if not user32.IsWindowVisible(window_handle):
            return True
        text_length = user32.GetWindowTextLengthW(window_handle)
        if text_length <= 0:
            return True
        cloaked_value = wintypes.DWORD(0)
        hr = dwmapi.DwmGetWindowAttribute(
            wintypes.HWND(window_handle),
            _DWMWA_CLOAKED,
            ctypes.byref(cloaked_value),
            ctypes.sizeof(cloaked_value),
        )
        if hr == 0 and cloaked_value.value != 0:
            return True
        title_buffer = ctypes.create_unicode_buffer(text_length + 1)
        user32.GetWindowTextW(window_handle, title_buffer, text_length + 1)
        if cleaned_query in title_buffer.value.lower():
            matched_hwnds.append(int(window_handle))
            return False
        return True

    user32.EnumWindows(enum_proc_type(_on_window), 0)
    return matched_hwnds[0] if matched_hwnds else None


def query_game_window_cursor_normalized(
    target_hwnd: int | None,
    *,
    target_window_title: str | None = None,
) -> tuple[tuple[float, float] | None, int | None]:
    """Read normalized ``(x, y)`` cursor coordinates inside the target game window."""
    if sys.platform != "win32":
        return None, target_hwnd

    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    dwmapi = ctypes.windll.dwmapi

    resolved_hwnd: int | None = None
    if target_hwnd is not None and target_hwnd > 0 and user32.IsWindow(wintypes.HWND(target_hwnd)):
        resolved_hwnd = int(target_hwnd)
    elif target_window_title:
        resolved_hwnd = _resolve_win32_window_by_title_substring(target_window_title)

    if resolved_hwnd is None:
        return None, None

    hwnd_handle = wintypes.HWND(resolved_hwnd)
    if user32.IsIconic(hwnd_handle):
        return None, resolved_hwnd

    cursor_point = wintypes.POINT()
    if not user32.GetCursorPos(ctypes.byref(cursor_point)):
        return None, resolved_hwnd

    # Ignore clicks/hovers targeting another foreground app covering the game.
    foreground_hwnd = int(user32.GetForegroundWindow() or 0)
    if foreground_hwnd != resolved_hwnd:
        point_hwnd = user32.WindowFromPoint(cursor_point)
        root_hwnd = int(user32.GetAncestor(point_hwnd, _GA_ROOT) or 0) if point_hwnd else 0
        if root_hwnd != resolved_hwnd:
            return None, resolved_hwnd

    window_bounds = wintypes.RECT()
    dwm_status = dwmapi.DwmGetWindowAttribute(
        hwnd_handle,
        _DWMWA_EXTENDED_FRAME_BOUNDS,
        ctypes.byref(window_bounds),
        ctypes.sizeof(window_bounds),
    )
    if dwm_status != 0:
        if not user32.GetWindowRect(hwnd_handle, ctypes.byref(window_bounds)):
            return None, resolved_hwnd

    window_width = int(window_bounds.right - window_bounds.left)
    window_height = int(window_bounds.bottom - window_bounds.top)
    if window_width <= 0 or window_height <= 0:
        return None, resolved_hwnd

    relative_x = cursor_point.x - window_bounds.left
    relative_y = cursor_point.y - window_bounds.top
    if relative_x < 0 or relative_y < 0 or relative_x > window_width or relative_y > window_height:
        return None, resolved_hwnd

    normalized_x = max(0.0, min(1.0, relative_x / float(window_width)))
    normalized_y = max(0.0, min(1.0, relative_y / float(window_height)))
    return (normalized_x, normalized_y), resolved_hwnd


class PttCursorSampler:
    """Lightweight async sampler capturing cursor trajectory & keyframes during PTT."""

    def __init__(
        self,
        *,
        cursor_provider: CursorProviderCallable,
        frame_provider: Callable[[], Any | None],
        sample_interval_seconds: float = DEFAULT_SAMPLE_INTERVAL_SECONDS,
        frame_snapshot_interval_seconds: float = DEFAULT_FRAME_SNAPSHOT_INTERVAL_SECONDS,
        max_cached_keyframes: int = DEFAULT_MAX_CACHED_KEYFRAMES,
        monotonic_clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._cursor_provider = cursor_provider
        self._frame_provider = frame_provider
        self._sample_interval_seconds = max(0.02, float(sample_interval_seconds))
        self._frame_snapshot_interval_seconds = max(
            0.05, float(frame_snapshot_interval_seconds)
        )
        self._max_cached_keyframes = max(2, int(max_cached_keyframes))
        self._monotonic_clock = monotonic_clock

        self._samples: list[CursorSample] = []
        self._keyframe_order: deque[int] = deque()
        self._keyframes_by_sequence: dict[int, Any] = {}
        self._resolved_hwnd: int | None = None
        self._last_snapshot_monotonic = float("-inf")
        self._task: asyncio.Task[None] | None = None
        self._stopped = False

    def _record_sample_once(self) -> None:
        now_monotonic = self._monotonic_clock()
        try:
            normalized_cursor, resolved_hwnd = self._cursor_provider()
        except Exception:
            normalized_cursor, resolved_hwnd = None, None
        if resolved_hwnd is not None:
            self._resolved_hwnd = resolved_hwnd

        latest_frame: Any | None = None
        if (now_monotonic - self._last_snapshot_monotonic) >= self._frame_snapshot_interval_seconds:
            try:
                latest_frame = self._frame_provider()
            except Exception:
                latest_frame = None
            if latest_frame is not None:
                self._last_snapshot_monotonic = now_monotonic
                frame_sequence = getattr(latest_frame, "sequence", None)
                if isinstance(frame_sequence, int):
                    if frame_sequence not in self._keyframes_by_sequence:
                        self._keyframe_order.append(frame_sequence)
                        while len(self._keyframe_order) > self._max_cached_keyframes:
                            evicted_sequence = self._keyframe_order.popleft()
                            self._keyframes_by_sequence.pop(evicted_sequence, None)
                    self._keyframes_by_sequence[frame_sequence] = latest_frame

        active_sequence: int | None = (
            self._keyframe_order[-1] if self._keyframe_order else None
        )
        if normalized_cursor is not None:
            normalized_x, normalized_y = normalized_cursor
            self._samples.append(
                CursorSample(
                    monotonic_seconds=now_monotonic,
                    normalized_x=normalized_x,
                    normalized_y=normalized_y,
                    frame_sequence=active_sequence,
                )
            )

    async def _run_loop(self) -> None:
        while not self._stopped:
            self._record_sample_once()
            try:
                await asyncio.sleep(self._sample_interval_seconds)
            except asyncio.CancelledError:
                break

    def start(self) -> None:
        """Start background sampling inside the current running event loop."""
        if self._task is not None and not self._task.done():
            return
        self._stopped = False
        self._record_sample_once()
        self._task = asyncio.create_task(
            self._run_loop(),
            name="smart-cursor-ptt-sampler",
        )

    async def stop(self) -> tuple[tuple[CursorSample, ...], dict[int, Any], int | None]:
        """Stop sampling and return frozen ``(samples, keyframes_by_sequence, hwnd)``."""
        self._stopped = True
        task = self._task
        self._task = None
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        # Capture one final release-instant sample if we haven't exited the window yet.
        self._record_sample_once()
        return (
            tuple(self._samples),
            dict(self._keyframes_by_sequence),
            self._resolved_hwnd,
        )
