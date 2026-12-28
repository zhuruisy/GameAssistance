"""High-resolution crop, thumbnail preview, and cursor-ROI helpers for Smart Overlay.

Heavy dependencies (``cv2``, ``numpy``) are imported lazily inside functions so
``import app.overlay`` stays instant and free of native DLL startup cost.
"""

from __future__ import annotations

import base64
from typing import Any

from app.overlay.schemas import normalize_box_2d


def crop_bgr_box_2d(
    image_bgr: Any,
    box_2d: tuple[int, int, int, int] | list[int],
    *,
    padding_ratio: float = 0.04,
) -> Any | None:
    """Crop a ``[0..1000]`` ``box_2d`` region out of a BGR frame with optional padding."""
    if image_bgr is None or not hasattr(image_bgr, "shape"):
        return None
    if len(image_bgr.shape) < 2:
        return None
    height, width = int(image_bgr.shape[0]), int(image_bgr.shape[1])
    if width <= 0 or height <= 0:
        return None

    ymin, xmin, ymax, xmax = normalize_box_2d(box_2d)
    pad_y = (ymax - ymin) * max(0.0, float(padding_ratio))
    pad_x = (xmax - xmin) * max(0.0, float(padding_ratio))

    pixel_y0 = max(0, int((max(0.0, ymin - pad_y) / 1000.0) * height))
    pixel_x0 = max(0, int((max(0.0, xmin - pad_x) / 1000.0) * width))
    pixel_y1 = min(height, int((min(1000.0, ymax + pad_y) / 1000.0) * height))
    pixel_x1 = min(width, int((min(1000.0, xmax + pad_x) / 1000.0) * width))

    if pixel_y1 <= pixel_y0 or pixel_x1 <= pixel_x0:
        return None
    return image_bgr[pixel_y0:pixel_y1, pixel_x0:pixel_x1]


def _encode_bgr_jpeg_data_url(
    image_bgr: Any,
    *,
    max_side: int,
    quality: int,
) -> str | None:
    import cv2

    if image_bgr is None or not hasattr(image_bgr, "shape"):
        return None
    if len(image_bgr.shape) < 2:
        return None
    working = image_bgr
    if len(working.shape) == 3 and int(working.shape[2]) == 4:
        working = cv2.cvtColor(working, cv2.COLOR_BGRA2BGR)

    height, width = int(working.shape[0]), int(working.shape[1])
    if width <= 0 or height <= 0:
        return None

    longest_side = max(width, height)
    if longest_side > max_side:
        scale = max_side / float(longest_side)
        new_width = max(1, round(width * scale))
        new_height = max(1, round(height * scale))
        working = cv2.resize(working, (new_width, new_height), interpolation=cv2.INTER_AREA)

    ok, encoded = cv2.imencode(
        ".jpg",
        working,
        [cv2.IMWRITE_JPEG_QUALITY, max(30, min(95, int(quality)))],
    )
    if not ok:
        return None
    encoded_base64 = base64.b64encode(encoded.tobytes()).decode("ascii")
    return f"data:image/jpeg;base64,{encoded_base64}"


def encode_crop_data_url(
    image_bgr: Any,
    box_2d: tuple[int, int, int, int] | list[int],
    *,
    max_side: int = 128,
    quality: int = 86,
    padding_ratio: float = 0.04,
) -> str | None:
    """Crop ``box_2d`` from ``image_bgr`` and encode as an inline JPEG data URL."""
    cropped = crop_bgr_box_2d(image_bgr, box_2d, padding_ratio=padding_ratio)
    if cropped is None:
        return None
    return _encode_bgr_jpeg_data_url(cropped, max_side=max_side, quality=quality)


def encode_annotated_preview_data_url(
    image_bgr: Any,
    *,
    max_side: int = 360,
    quality: int = 75,
) -> str | None:
    """Encode a compact inline JPEG thumbnail for chat history annotation previews."""
    return _encode_bgr_jpeg_data_url(image_bgr, max_side=max_side, quality=quality)


def crop_cursor_roi_jpeg(
    image_bgr: Any,
    cursor_normalized: tuple[float, float] | list[float],
    *,
    roi_fraction: float = 0.35,
    max_side: int = 768,
    quality: int = 85,
) -> tuple[bytes, tuple[int, int, int, int]] | None:
    """Crop a cursor-centered high-detail region and return ``(jpeg_bytes, box_2d)``."""
    import cv2

    if image_bgr is None or not hasattr(image_bgr, "shape"):
        return None
    if len(cursor_normalized) != 2:
        return None
    height, width = int(image_bgr.shape[0]), int(image_bgr.shape[1])
    if width <= 0 or height <= 0:
        return None

    cursor_x = max(0.0, min(1.0, float(cursor_normalized[0])))
    cursor_y = max(0.0, min(1.0, float(cursor_normalized[1])))
    half_span = max(0.1, min(0.5, float(roi_fraction) / 2.0))

    norm_x0 = max(0.0, cursor_x - half_span)
    norm_y0 = max(0.0, cursor_y - half_span)
    norm_x1 = min(1.0, cursor_x + half_span)
    norm_y1 = min(1.0, cursor_y + half_span)

    box_2d = normalize_box_2d(
        (
            round(norm_y0 * 1000),
            round(norm_x0 * 1000),
            round(norm_y1 * 1000),
            round(norm_x1 * 1000),
        )
    )
    cropped = crop_bgr_box_2d(image_bgr, box_2d, padding_ratio=0.0)
    if cropped is None:
        return None

    if len(cropped.shape) == 3 and int(cropped.shape[2]) == 4:
        cropped = cv2.cvtColor(cropped, cv2.COLOR_BGRA2BGR)

    crop_height, crop_width = int(cropped.shape[0]), int(cropped.shape[1])
    longest_side = max(crop_width, crop_height)
    if longest_side > max_side:
        scale = max_side / float(longest_side)
        cropped = cv2.resize(
            cropped,
            (max(1, round(crop_width * scale)), max(1, round(crop_height * scale))),
            interpolation=cv2.INTER_AREA,
        )

    ok, encoded = cv2.imencode(
        ".jpg",
        cropped,
        [cv2.IMWRITE_JPEG_QUALITY, max(40, min(95, int(quality)))],
    )
    if not ok:
        return None
    return encoded.tobytes(), box_2d


__all__ = [
    "crop_bgr_box_2d",
    "crop_cursor_roi_jpeg",
    "encode_annotated_preview_data_url",
    "encode_crop_data_url",
]
