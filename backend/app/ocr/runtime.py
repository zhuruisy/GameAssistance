"""Local CPU RapidOCR runtime for fast cropped HUD region reading.

``rapidocr_onnxruntime`` is imported lazily inside ``create_rapidocr_engine``
so importing ``app.ocr`` or running offline tests with injected fake OCR
callables loads zero ONNX Runtime binaries.
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from typing import Any

import cv2
import numpy as np

from app.ocr.types import HudOcrReading, OcrCallable
from app.state import HudRegionSpec, HudValueType

DEFAULT_OCR_CANVAS_MAX_SIDE = 1280
DEFAULT_CROP_PIXEL_DELTA_THRESHOLD = 10
DEFAULT_CROP_MIN_CHANGED_PIXEL_RATIO = 0.015


def create_rapidocr_engine() -> OcrCallable:
    """Lazily import and initialize the local CPU ``RapidOCR`` engine."""
    try:
        from rapidocr_onnxruntime import RapidOCR  # type: ignore[import-not-found]
    except ImportError:
        from rapidocr import RapidOCR  # type: ignore[import-not-found]
    return RapidOCR()


def resize_to_max_side(
    image_bgr: np.ndarray,
    *,
    max_side: int = DEFAULT_OCR_CANVAS_MAX_SIDE,
) -> np.ndarray:
    """Downscale ``image_bgr`` so its longer side is at most ``max_side`` pixels."""
    if image_bgr.ndim < 2 or image_bgr.shape[0] == 0 or image_bgr.shape[1] == 0:
        raise ValueError("image_bgr must be a non-empty 2D/3D image array.")
    if isinstance(max_side, bool) or max_side <= 0:
        raise ValueError(f"max_side must be a positive integer (got {max_side!r}).")

    height, width = image_bgr.shape[:2]
    longer_side = max(width, height)
    if longer_side <= max_side:
        return image_bgr
    scale_ratio = float(max_side) / float(longer_side)
    target_width = max(1, round(width * scale_ratio))
    target_height = max(1, round(height * scale_ratio))
    return cv2.resize(
        image_bgr,
        (target_width, target_height),
        interpolation=cv2.INTER_AREA,
    )


def crop_normalized_region(
    canvas_bgr: np.ndarray,
    normalized_box: tuple[float, float, float, float],
) -> np.ndarray:
    """Slice one normalized ``(x0, y0, x1, y1)`` region out of ``canvas_bgr``."""
    height, width = canvas_bgr.shape[:2]
    x0 = max(0, min(width - 1, round(normalized_box[0] * width)))
    y0 = max(0, min(height - 1, round(normalized_box[1] * height)))
    x1 = max(x0 + 1, min(width, round(normalized_box[2] * width)))
    y1 = max(y0 + 1, min(height, round(normalized_box[3] * height)))
    return canvas_bgr[y0:y1, x0:x1].copy()


def _coerce_confidence(raw_score: Any) -> float:
    try:
        numeric = float(raw_score)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(numeric):
        return 0.0
    return max(0.0, min(1.0, numeric))


def extract_rapidocr_text_and_confidence(raw_output: Any) -> tuple[str, float]:
    """Normalize ``RapidOCR`` output into ``(combined_text, min_confidence)``."""
    if raw_output is None:
        return "", 0.0

    result_body = raw_output[0] if isinstance(raw_output, tuple) else raw_output
    if result_body is None:
        return "", 0.0

    if hasattr(result_body, "txts") and result_body.txts:
        texts = [str(item).strip() for item in result_body.txts if str(item).strip()]
        scores_attr = getattr(result_body, "scores", None)
        if scores_attr:
            scores = [_coerce_confidence(score) for score in scores_attr]
            confidence = min(scores) if scores else 1.0
        else:
            confidence = 1.0
        return " ".join(texts), confidence

    if isinstance(result_body, list):
        text_pieces: list[str] = []
        confidences: list[float] = []
        for entry in result_body:
            if not isinstance(entry, (list, tuple)):
                continue
            # det+rec shape: [box, text, score]
            if len(entry) >= 3 and isinstance(entry[1], str):
                cleaned = entry[1].strip()
                if cleaned:
                    text_pieces.append(cleaned)
                    confidences.append(_coerce_confidence(entry[2]))
            # rec-only shape: [text, score]
            elif len(entry) >= 2 and isinstance(entry[0], str):
                cleaned = entry[0].strip()
                if cleaned:
                    text_pieces.append(cleaned)
                    confidences.append(_coerce_confidence(entry[1]))
            elif len(entry) == 1 and isinstance(entry[0], str):
                cleaned = entry[0].strip()
                if cleaned:
                    text_pieces.append(cleaned)
                    confidences.append(1.0)
        if not text_pieces:
            return "", 0.0
        return " ".join(text_pieces), (min(confidences) if confidences else 0.0)

    if isinstance(result_body, str):
        cleaned = result_body.strip()
        return cleaned, (1.0 if cleaned else 0.0)
    return "", 0.0


def normalize_and_coerce_ocr_value(
    raw_text: str,
    extraction_regex: str,
    value_type: HudValueType = "str",
) -> str | int | float | None:
    """Extract regex match from ``raw_text`` and coerce to ``str``, ``int``, or ``float``."""
    compact_text = raw_text.strip().replace("：", ":")
    if not compact_text:
        return None
    match = re.search(extraction_regex, compact_text)
    if match is None:
        return None
    extracted = re.sub(r"\s+", "", match.group(0))
    if not extracted:
        return None

    if value_type == "str":
        return extracted

    numeric_text = extracted.replace(",", "")
    if value_type == "int":
        try:
            return int(numeric_text)
        except ValueError:
            return None
    if value_type == "float":
        try:
            parsed_float = float(numeric_text)
        except ValueError:
            return None
        return parsed_float if math.isfinite(parsed_float) else None
    return None


def _to_grayscale(crop_bgr: np.ndarray) -> np.ndarray:
    if crop_bgr.ndim == 2:
        return crop_bgr
    if crop_bgr.shape[2] == 4:
        return cv2.cvtColor(crop_bgr, cv2.COLOR_BGRA2GRAY)
    return cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2GRAY)


class HudOcrRuntime:
    """Fast local cropped HUD reader with per-box pixel-delta skipping.

    Each configured ``HudRegionSpec`` is checked against its previous grayscale
    crop (< 0.1 ms). Unchanged regions skip ONNX recognition completely; changed
    regions run ``RapidOCR(use_det=False)`` (~5 ms/box) with strict regex and
    confidence filtering so occluded tooltips never overwrite valid values.
    """

    def __init__(
        self,
        regions: Sequence[HudRegionSpec],
        *,
        ocr_callable: OcrCallable | None = None,
        max_side: int = DEFAULT_OCR_CANVAS_MAX_SIDE,
        pixel_delta_threshold: int = DEFAULT_CROP_PIXEL_DELTA_THRESHOLD,
        min_changed_pixel_ratio: float = DEFAULT_CROP_MIN_CHANGED_PIXEL_RATIO,
    ) -> None:
        if isinstance(max_side, bool) or max_side <= 0:
            raise ValueError(f"max_side must be a positive integer (got {max_side!r}).")
        if (
            isinstance(pixel_delta_threshold, bool)
            or not isinstance(pixel_delta_threshold, int)
            or not (1 <= pixel_delta_threshold <= 255)
        ):
            raise ValueError(
                "pixel_delta_threshold must be an integer between 1 and 255 "
                f"(got {pixel_delta_threshold!r})."
            )
        if (
            isinstance(min_changed_pixel_ratio, bool)
            or not math.isfinite(min_changed_pixel_ratio)
            or not (0.0 <= min_changed_pixel_ratio <= 1.0)
        ):
            raise ValueError(
                "min_changed_pixel_ratio must be in [0.0, 1.0] "
                f"(got {min_changed_pixel_ratio!r})."
            )

        self._regions = tuple(regions)
        self._ocr_callable = ocr_callable
        self._max_side = max_side
        self._pixel_delta_threshold = pixel_delta_threshold
        self._min_changed_pixel_ratio = min_changed_pixel_ratio
        self._previous_gray_crops: dict[str, np.ndarray] = {}

    @property
    def regions(self) -> tuple[HudRegionSpec, ...]:
        """Immutable tuple of HUD regions tracked by this runtime."""
        return self._regions

    def reset(self) -> None:
        """Clear cached per-region crop baselines so the next frame re-reads all boxes."""
        self._previous_gray_crops.clear()

    def _get_ocr_callable(self) -> OcrCallable:
        if self._ocr_callable is None:
            self._ocr_callable = create_rapidocr_engine()
        return self._ocr_callable

    def _has_crop_changed(self, field_name: str, gray_crop: np.ndarray) -> bool:
        previous_crop = self._previous_gray_crops.get(field_name)
        if previous_crop is None or previous_crop.shape != gray_crop.shape:
            return True
        if gray_crop.size == 0:
            return False
        delta = cv2.absdiff(gray_crop, previous_crop)
        changed_ratio = float(np.count_nonzero(delta >= self._pixel_delta_threshold)) / float(
            gray_crop.size
        )
        return changed_ratio >= self._min_changed_pixel_ratio

    def read_changed_regions(self, image_bgr: np.ndarray) -> list[HudOcrReading]:
        """Inspect ``image_bgr`` and return validated readings for changed HUD boxes."""
        if not self._regions:
            return []

        canvas_bgr = resize_to_max_side(image_bgr, max_side=self._max_side)
        readings: list[HudOcrReading] = []
        ocr_engine: OcrCallable | None = None

        for region in self._regions:
            crop_bgr = crop_normalized_region(canvas_bgr, region.normalized_box)
            gray_crop = _to_grayscale(crop_bgr)
            if not self._has_crop_changed(region.field_name, gray_crop):
                continue

            # Always advance the grayscale baseline on change so that when an
            # occluding tooltip closes, pixels differ again and trigger re-read.
            self._previous_gray_crops[region.field_name] = gray_crop

            if region.upscale_factor > 1:
                prepared_crop = cv2.resize(
                    crop_bgr,
                    (
                        crop_bgr.shape[1] * region.upscale_factor,
                        crop_bgr.shape[0] * region.upscale_factor,
                    ),
                    interpolation=cv2.INTER_CUBIC,
                )
            else:
                prepared_crop = crop_bgr

            if ocr_engine is None:
                ocr_engine = self._get_ocr_callable()

            raw_output = ocr_engine(
                prepared_crop,
                use_det=False,
                use_cls=False,
                use_rec=True,
            )
            raw_text, confidence = extract_rapidocr_text_and_confidence(raw_output)
            if not raw_text or confidence < region.min_confidence:
                continue

            coerced_value = normalize_and_coerce_ocr_value(
                raw_text,
                region.extraction_regex,
                region.value_type,
            )
            if coerced_value is None:
                continue

            readings.append(
                HudOcrReading(
                    field_name=region.field_name,
                    label=region.label,
                    value=coerced_value,
                    raw_text=raw_text,
                    confidence=confidence,
                )
            )

        return readings


__all__ = [
    "DEFAULT_CROP_MIN_CHANGED_PIXEL_RATIO",
    "DEFAULT_CROP_PIXEL_DELTA_THRESHOLD",
    "DEFAULT_OCR_CANVAS_MAX_SIDE",
    "HudOcrRuntime",
    "create_rapidocr_engine",
    "crop_normalized_region",
    "extract_rapidocr_text_and_confidence",
    "normalize_and_coerce_ocr_value",
    "resize_to_max_side",
]
