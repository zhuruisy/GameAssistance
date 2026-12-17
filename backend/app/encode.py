"""Shrink a frame and compress it to JPEG, ready to send to a model."""

import sys
import time
from pathlib import Path

import cv2
import numpy as np

from app.capture import CAPTURES_DIR

DEFAULT_MAX_SIDE = 1280
DEFAULT_QUALITY = 80

# The sizes compared by the command-line check at the bottom of this file.
COMPARE_MAX_SIDES = (1920, 1280, 1024, 768)


def scaled_size(width: int, height: int, max_side: int) -> tuple[int, int]:
    """Return the size after shrinking so the longer side is at most ``max_side``.

    The proportions are kept, and a small image is never enlarged. Both sides
    are clamped to ``[1, max_side]`` so extreme aspect ratios never round down
    to zero or exceed ``max_side``.
    """
    if width <= 0 or height <= 0 or max_side <= 0:
        raise ValueError(
            "width, height, and max_side must be positive "
            f"(got {width}x{height}, max_side={max_side})."
        )
    scale = max_side / max(width, height)
    if scale >= 1:
        return width, height
    new_width = min(max_side, max(1, round(width * scale)))
    new_height = min(max_side, max(1, round(height * scale)))
    return new_width, new_height


def encode_jpeg(
    image: np.ndarray,
    max_side: int = DEFAULT_MAX_SIDE,
    quality: int = DEFAULT_QUALITY,
) -> bytes:
    """Return ``image`` as JPEG bytes, with its longer side at most ``max_side``.

    ``image`` is a pixel array of shape (height, width, 3) or
    (height, width, 4) in OpenCV's blue-green-red order. That is what both the
    capture library and ``cv2.imread`` produce.
    """
    if image.shape[2] == 4:
        # JPEG has no transparency, so drop the fourth (alpha) channel.
        image = cv2.cvtColor(image, cv2.COLOR_BGRA2BGR)

    height, width = image.shape[:2]
    new_size = scaled_size(width, height, max_side)
    if new_size != (width, height):
        image = cv2.resize(image, new_size, interpolation=cv2.INTER_AREA)

    ok, buffer = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise RuntimeError("OpenCV could not encode the image as JPEG.")
    return buffer.tobytes()


def newest_capture() -> Path | None:
    """Return the most recent PNG in the captures folder, or None."""
    captures = sorted(CAPTURES_DIR.glob("*.png"))
    return captures[-1] if captures else None


def main() -> None:
    if len(sys.argv) > 2:
        print("Usage: uv --directory backend run python -m app.encode [image file]")
        raise SystemExit(1)

    source = Path(sys.argv[1]) if len(sys.argv) == 2 else newest_capture()
    if source is None:
        print(f"No PNG found in {CAPTURES_DIR}. Capture a frame first.")
        raise SystemExit(1)

    image = cv2.imread(str(source), cv2.IMREAD_UNCHANGED)
    if image is None:
        print(f"Could not read an image from {source}")
        raise SystemExit(1)

    height, width = image.shape[:2]
    megabytes = image.nbytes / 1e6
    print(f"Source: {source.name}, {width}x{height}, {megabytes:.1f} MB in memory")
    print(f"{'max side':>8}  {'size':<10} {'JPEG KB':>8} {'ms':>6}")

    for max_side in COMPARE_MAX_SIDES:
        started = time.perf_counter()
        jpeg = encode_jpeg(image, max_side=max_side)
        elapsed_ms = (time.perf_counter() - started) * 1000

        new_width, new_height = scaled_size(width, height, max_side)
        size_text = f"{new_width}x{new_height}"
        print(f"{max_side:>8}  {size_text:<10} {len(jpeg) / 1024:>8.0f} {elapsed_ms:>6.1f}")

        output = source.with_name(f"{source.stem}-{max_side}.jpg")
        output.write_bytes(jpeg)

    print(f"Saved {len(COMPARE_MAX_SIDES)} JPEG files next to {source}")


if __name__ == "__main__":
    main()
