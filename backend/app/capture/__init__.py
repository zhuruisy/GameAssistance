"""Window capture package: public contract, dual buffers, and one-shot helper.

``capture_one_frame`` lazily imports ``windows_capture`` inside the function so
importing ``app.capture`` (for example, to read ``CAPTURES_DIR`` or use
``SharedFrameBuffer`` / ``VideoRingBuffer``) stays lightweight and keeps the
main process decoupled from the native capture backend.
"""

from pathlib import Path

from app.capture.base import (
    CaptureConfig,
    CapturedFrame,
    CaptureError,
    CaptureSource,
    ClipResult,
    EncodedFrame,
)
from app.capture.buffers import SharedFrameBuffer, VideoRingBuffer
from app.capture.process import ProcessCapture
from app.config import resolve_default_captures_directory

# Local captures root (backend/captures/ in dev; redirected under GAME_ASSISTANCE_DATA_DIR in portable mode).
CAPTURES_DIR = resolve_default_captures_directory()


def capture_one_frame(window_name: str, output_path: Path) -> tuple[int, int]:
    """Save one frame of the window whose title contains ``window_name``.

    Returns the width and height of the frame in pixels.
    """
    from windows_capture import Frame, InternalCaptureControl, WindowsCapture

    capture = WindowsCapture(
        cursor_capture=False,
        draw_border=False,
        window_name=window_name,
    )
    result: dict[str, int] = {}

    @capture.event
    def on_frame_arrived(
        frame: Frame, capture_control: InternalCaptureControl
    ) -> None:
        frame.save_as_image(str(output_path))
        result["width"] = frame.width
        result["height"] = frame.height
        capture_control.stop()

    @capture.event
    def on_closed() -> None:
        pass

    capture.start()  # blocks here until capture_control.stop() is called

    if not result:
        raise RuntimeError("The window closed before a frame arrived.")
    return result["width"], result["height"]


__all__ = [
    "CAPTURES_DIR",
    "CaptureConfig",
    "CapturedFrame",
    "CaptureError",
    "CaptureSource",
    "ClipResult",
    "EncodedFrame",
    "ProcessCapture",
    "SharedFrameBuffer",
    "VideoRingBuffer",
    "capture_one_frame",
]
