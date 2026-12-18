"""Implementation-agnostic interface and shared types for continuous window capture.

Every capture backend (the default independent multiprocessing worker, or a
future in-process threaded fallback) implements the narrow ``CaptureSource``
protocol defined here:

- **Dual-buffer model:** ``latest_frame()`` returns the newest scaled BGR frame
  for crisp single-image inspection, while ``recent_frames()`` and
  ``recent_mp4()`` pull rolling history from the compressed video ring buffer
  for motion and causality context.
- **Implementation-neutral:** multiprocessing, shared memory, and
  ``windows-capture`` specifics stay hidden behind ``CaptureSource``. Callers
  such as ``session`` depend only on this module.
- **Pull-based:** frames are fetched on demand rather than pushed on every
  captured frame, keeping the main ``asyncio`` event loop free from capture
  overhead.
"""

from dataclasses import dataclass
from typing import Protocol

import numpy as np


class CaptureError(Exception):
    """A capture operation failed (for example, window not found or worker crash).

    The message is safe to show to the user.
    """


@dataclass(frozen=True)
class CaptureConfig:
    """Settings for one continuous capture session.

    Exactly one of ``window_name`` (substring match on the window title) or
    ``window_hwnd`` (Win32 window handle) must be provided.
    """

    window_name: str | None = None
    window_hwnd: int | None = None
    capture_fps: float = 4.0
    frame_max_side: int = 1280
    video_fps: float = 2.0
    video_seconds: float = 15.0
    video_max_side: int = 1280
    jpeg_quality: int = 80
    cursor_capture: bool = False
    draw_border: bool = False

    def __post_init__(self) -> None:
        if self.window_name is not None and not self.window_name.strip():
            raise ValueError("window_name must not be empty or whitespace.")
        if self.window_hwnd is not None and self.window_hwnd <= 0:
            raise ValueError("window_hwnd must be a positive integer.")
        if (self.window_name is None) == (self.window_hwnd is None):
            raise ValueError(
                "Specify exactly one of window_name or window_hwnd."
            )
        if self.capture_fps <= 0:
            raise ValueError("capture_fps must be positive.")
        if self.frame_max_side <= 0:
            raise ValueError("frame_max_side must be positive.")
        if self.video_fps <= 0:
            raise ValueError("video_fps must be positive.")
        if self.video_seconds <= 0:
            raise ValueError("video_seconds must be positive.")
        if self.video_max_side <= 0:
            raise ValueError("video_max_side must be positive.")
        if not (1 <= self.jpeg_quality <= 100):
            raise ValueError("jpeg_quality must be between 1 and 100.")


@dataclass(frozen=True)
class CapturedFrame:
    """One scaled BGR frame copied out of the frame buffer.

    ``image_bgr`` is a caller-owned ``uint8`` array of shape
    ``(height, width, 3)`` in OpenCV's blue-green-red order. It is detached
    from shared memory, so callers can keep or encode it safely while capture
    continues.

    ``sequence`` is a monotonically increasing frame counter (1, 2, 3, ...),
    ``captured_at`` is the ``time.monotonic()`` timestamp in seconds, and
    ``wgc_timespan`` is the raw Windows Graphics Capture timestamp
    (100-nanosecond ticks).
    """

    image_bgr: np.ndarray
    width: int
    height: int
    sequence: int
    captured_at: float
    wgc_timespan: int


@dataclass(frozen=True)
class EncodedFrame:
    """One JPEG-compressed frame stored in the rolling video buffer."""

    jpeg_bytes: bytes
    width: int
    height: int
    captured_at: float
    wgc_timespan: int


@dataclass(frozen=True)
class ClipResult:
    """An in-memory MP4 clip muxed on demand from the rolling video buffer."""

    mp4_bytes: bytes
    duration_seconds: float
    frame_count: int
    width: int
    height: int
    fps: float


class CaptureSource(Protocol):
    """Continuous dual-buffer window capture source."""

    async def start(self) -> None:
        """Start capturing the configured window and wait until ready."""
        ...

    async def stop(self) -> None:
        """Stop capturing and release all background processes and memory."""
        ...

    def latest_frame(self) -> CapturedFrame | None:
        """Return the newest frame from the frame buffer, or ``None`` if none yet."""
        ...

    async def recent_frames(self, seconds: float) -> list[EncodedFrame]:
        """Return compressed frames from the last ``seconds`` of the video buffer."""
        ...

    async def recent_mp4(self, seconds: float) -> ClipResult:
        """Mux the last ``seconds`` of the video buffer into an in-memory MP4 clip."""
        ...

    @property
    def is_alive(self) -> bool:
        """Whether the underlying capture worker is currently running."""
        ...

    @property
    def window_closed(self) -> bool:
        """Whether the target window has closed since capture started."""
        ...
