"""Capture frames from a window with the Windows Graphics Capture API."""

import sys
from datetime import datetime
from pathlib import Path

from windows_capture import Frame, InternalCaptureControl, WindowsCapture

# backend/captures/ : where captured images are saved. Ignored by git.
CAPTURES_DIR = Path(__file__).resolve().parent.parent / "captures"


def capture_one_frame(window_name: str, output_path: Path) -> tuple[int, int]:
    """Save one frame of the window whose title contains ``window_name``.

    Returns the width and height of the frame in pixels.
    """
    capture = WindowsCapture(
        cursor_capture=False,
        draw_border=False,
        window_name=window_name,
    )
    result: dict[str, int] = {}

    @capture.event
    def on_frame_arrived(frame: Frame, capture_control: InternalCaptureControl) -> None:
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


def main() -> None:
    if len(sys.argv) != 2:
        print(
            "Usage: uv --directory backend run python -m app.capture "
            '"<part of the window title>"'
        )
        raise SystemExit(1)

    CAPTURES_DIR.mkdir(exist_ok=True)
    output_path = CAPTURES_DIR / f"{datetime.now():%Y%m%d-%H%M%S}.png"
    width, height = capture_one_frame(sys.argv[1], output_path)
    print(f"Saved a {width}x{height} frame to {output_path}")


if __name__ == "__main__":
    main()
