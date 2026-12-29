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


def render_overlay_reference_jpeg(
    image_bgr: Any,
    scene_payload: dict[str, Any] | Any,
    *,
    max_side: int = 1280,
    quality: int = 84,
) -> bytes | None:
    """Draw the previous turn's overlay marks onto a copy of ``image_bgr`` for correction turns."""
    from collections.abc import Mapping

    if image_bgr is None or not hasattr(image_bgr, "shape"):
        return None
    if not isinstance(scene_payload, Mapping) or len(image_bgr.shape) < 2:
        return None

    import cv2

    from app.encode import encode_jpeg
    from app.overlay.schemas import normalize_point_2d

    canvas_bgr = image_bgr.copy()
    if len(canvas_bgr.shape) == 3 and int(canvas_bgr.shape[2]) == 4:
        canvas_bgr = cv2.cvtColor(canvas_bgr, cv2.COLOR_BGRA2BGR)
    height, width = int(canvas_bgr.shape[0]), int(canvas_bgr.shape[1])
    if width <= 0 or height <= 0:
        return None

    highlight_color = (235, 65, 255)  # High-contrast magenta (BGR).
    outline_color = (12, 12, 16)
    zone_color = (60, 210, 255)
    drew_anything = False

    raw_zones = scene_payload.get("zones")
    if isinstance(raw_zones, list):
        for zone in raw_zones[:4]:
            if not isinstance(zone, Mapping):
                continue
            try:
                ymin, xmin, ymax, xmax = normalize_box_2d(zone.get("box_2d"))
            except ValueError:
                continue
            x0 = round((xmin / 1000.0) * width)
            y0 = round((ymin / 1000.0) * height)
            x1 = round((xmax / 1000.0) * width)
            y1 = round((ymax / 1000.0) * height)
            if str(zone.get("shape") or "") == "ellipse":
                center = ((x0 + x1) // 2, (y0 + y1) // 2)
                axes = (max(2, (x1 - x0) // 2), max(2, (y1 - y0) // 2))
                cv2.ellipse(canvas_bgr, center, axes, 0, 0, 360, outline_color, 5, cv2.LINE_AA)
                cv2.ellipse(canvas_bgr, center, axes, 0, 0, 360, zone_color, 2, cv2.LINE_AA)
            else:
                cv2.rectangle(canvas_bgr, (x0, y0), (x1, y1), outline_color, 5, cv2.LINE_AA)
                cv2.rectangle(canvas_bgr, (x0, y0), (x1, y1), zone_color, 2, cv2.LINE_AA)
            drew_anything = True

    raw_annotations = scene_payload.get("annotations")
    if isinstance(raw_annotations, list):
        for index, annotation in enumerate(raw_annotations[:6], start=1):
            if not isinstance(annotation, Mapping):
                continue
            try:
                ymin, xmin, ymax, xmax = normalize_box_2d(annotation.get("box_2d"))
            except ValueError:
                continue
            x0 = round((xmin / 1000.0) * width)
            y0 = round((ymin / 1000.0) * height)
            x1 = round((xmax / 1000.0) * width)
            y1 = round((ymax / 1000.0) * height)
            cv2.rectangle(canvas_bgr, (x0, y0), (x1, y1), outline_color, 5, cv2.LINE_AA)
            cv2.rectangle(canvas_bgr, (x0, y0), (x1, y1), highlight_color, 2, cv2.LINE_AA)
            tag_position = (max(8, x0), max(18, y0 - 6))
            cv2.putText(
                canvas_bgr,
                f"#{index}",
                tag_position,
                cv2.FONT_HERSHEY_SIMPLEX,
                0.55,
                outline_color,
                4,
                cv2.LINE_AA,
            )
            cv2.putText(
                canvas_bgr,
                f"#{index}",
                tag_position,
                cv2.FONT_HERSHEY_SIMPLEX,
                0.55,
                highlight_color,
                2,
                cv2.LINE_AA,
            )
            drew_anything = True

    raw_paths = scene_payload.get("paths")
    if isinstance(raw_paths, list):
        for path_entry in raw_paths[:4]:
            if not isinstance(path_entry, Mapping):
                continue
            raw_points = path_entry.get("points")
            if not isinstance(raw_points, list):
                continue
            pixel_points: list[tuple[int, int]] = []
            for raw_point in raw_points[:10]:
                try:
                    point_y, point_x = normalize_point_2d(raw_point)
                except ValueError:
                    continue
                pixel_points.append(
                    (
                        max(0, min(width - 1, round((point_x / 1000.0) * width))),
                        max(0, min(height - 1, round((point_y / 1000.0) * height))),
                    )
                )
            if len(pixel_points) < 2:
                continue
            for segment_index in range(1, len(pixel_points)):
                start_point = pixel_points[segment_index - 1]
                end_point = pixel_points[segment_index]
                cv2.line(canvas_bgr, start_point, end_point, outline_color, 6, cv2.LINE_AA)
                cv2.line(canvas_bgr, start_point, end_point, highlight_color, 3, cv2.LINE_AA)
            for point_index, pixel_point in enumerate(pixel_points, start=1):
                cv2.circle(canvas_bgr, pixel_point, 7, outline_color, -1, cv2.LINE_AA)
                cv2.circle(canvas_bgr, pixel_point, 5, highlight_color, -1, cv2.LINE_AA)
                label_origin = (
                    min(width - 28, max(4, pixel_point[0] + 6)),
                    max(14, min(height - 6, pixel_point[1] - 4)),
                )
                cv2.putText(
                    canvas_bgr,
                    f"P{point_index}",
                    label_origin,
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.48,
                    outline_color,
                    3,
                    cv2.LINE_AA,
                )
                cv2.putText(
                    canvas_bgr,
                    f"P{point_index}",
                    label_origin,
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.48,
                    highlight_color,
                    1,
                    cv2.LINE_AA,
                )
            drew_anything = True

    if not drew_anything:
        return None
    return encode_jpeg(canvas_bgr, max_side=max_side, quality=quality)


__all__ = [
    "crop_bgr_box_2d",
    "crop_cursor_roi_jpeg",
    "encode_annotated_preview_data_url",
    "encode_crop_data_url",
    "render_overlay_reference_jpeg",
]
