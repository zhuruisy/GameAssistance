"""Local CPU HUD OCR package with PEP 562 lazy submodule loading.

Importing ``app.ocr`` only loads pure-stdlib data contracts from ``types.py``;
OpenCV, NumPy, and ``rapidocr_onnxruntime`` are imported lazily on first access
to runtime or calibration symbols.
"""

from __future__ import annotations

from typing import Any

from app.ocr.types import (
    DetectedTextBox,
    HudCalibrationResult,
    HudOcrReading,
    OcrCallable,
)

_RUNTIME_EXPORTS = frozenset(
    {
        "DEFAULT_CROP_MIN_CHANGED_PIXEL_RATIO",
        "DEFAULT_CROP_PIXEL_DELTA_THRESHOLD",
        "DEFAULT_OCR_CANVAS_MAX_SIDE",
        "HudOcrRuntime",
        "create_rapidocr_engine",
        "crop_normalized_region",
        "extract_rapidocr_text_and_confidence",
        "normalize_and_coerce_ocr_value",
        "resize_to_max_side",
    }
)
_CALIBRATOR_EXPORTS = frozenset(
    {
        "DEFAULT_DETECTION_MIN_CONFIDENCE",
        "DEFAULT_HORIZONTAL_PADDING",
        "DEFAULT_VERTICAL_PADDING",
        "HUD_CALIBRATION_JSON_SCHEMA",
        "HUD_CALIBRATION_SYSTEM_PROMPT",
        "calibrate_hud_regions",
        "detect_full_frame_text_boxes",
    }
)


def __getattr__(attribute_name: str) -> Any:
    if attribute_name in _RUNTIME_EXPORTS:
        from app.ocr import runtime

        return getattr(runtime, attribute_name)
    if attribute_name in _CALIBRATOR_EXPORTS:
        from app.ocr import calibrator

        return getattr(calibrator, attribute_name)
    raise AttributeError(f"module {__name__!r} has no attribute {attribute_name!r}")


__all__ = [
    "DEFAULT_CROP_MIN_CHANGED_PIXEL_RATIO",
    "DEFAULT_CROP_PIXEL_DELTA_THRESHOLD",
    "DEFAULT_DETECTION_MIN_CONFIDENCE",
    "DEFAULT_HORIZONTAL_PADDING",
    "DEFAULT_OCR_CANVAS_MAX_SIDE",
    "DEFAULT_VERTICAL_PADDING",
    "DetectedTextBox",
    "HUD_CALIBRATION_JSON_SCHEMA",
    "HUD_CALIBRATION_SYSTEM_PROMPT",
    "HudCalibrationResult",
    "HudOcrReading",
    "HudOcrRuntime",
    "OcrCallable",
    "calibrate_hud_regions",
    "create_rapidocr_engine",
    "crop_normalized_region",
    "detect_full_frame_text_boxes",
    "extract_rapidocr_text_and_confidence",
    "normalize_and_coerce_ocr_value",
    "resize_to_max_side",
]
