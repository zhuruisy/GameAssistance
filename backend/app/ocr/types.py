"""Pure-stdlib data contracts for local HUD OCR runtime and auto-calibration."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.state import HudRegionSpec

OcrCallable = Callable[..., Any]


@dataclass(frozen=True)
class DetectedTextBox:
    """One text box discovered during full-frame configuration-time OCR."""

    box_id: int
    normalized_box: tuple[float, float, float, float]
    pixel_box: tuple[int, int, int, int]
    raw_text: str
    confidence: float


@dataclass(frozen=True)
class HudOcrReading:
    """One validated HUD value read from a configured crop at runtime."""

    field_name: str
    label: str
    value: str | int | float
    raw_text: str
    confidence: float


@dataclass(frozen=True)
class HudCalibrationResult:
    """Summary returned after auto-calibrating ``games/<slug>/hud_regions.json``."""

    game_slug: str
    regions: tuple[HudRegionSpec, ...]
    saved_path: Path
    candidate_boxes_count: int
    model: str | None


__all__ = [
    "DetectedTextBox",
    "HudCalibrationResult",
    "HudOcrReading",
    "OcrCallable",
]
