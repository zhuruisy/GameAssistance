"""Screen-space visual layer schemas using normalized ``[0..1000]`` coordinates."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.overlay.schemas.common import (
    PathInterpolation,
    PathLineStyle,
    SpatialAnnotationStyle,
    SpatialAnnotationTone,
    TextOverlayPlacement,
    TranslatedTextTone,
    ZoneOverlayShape,
    _truncate_clean,
    normalize_box_2d,
    normalize_point_2d,
)


class SpatialAnnotation(BaseModel):
    """One distortion-free ``[0..1000]`` highlight/pointer drawn over the game frame."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    annotation_id: str = Field(min_length=1, max_length=48)
    box_2d: tuple[int, int, int, int]
    label: str = Field(min_length=1, max_length=24)
    style: SpatialAnnotationStyle = "pointer_arrow"
    tone: SpatialAnnotationTone = "recommend"
    step_number: int | None = Field(default=None, ge=1, le=9)

    @field_validator("box_2d", mode="before")
    @classmethod
    def _validate_box(cls, value: Any) -> tuple[int, int, int, int]:
        return normalize_box_2d(value)

    @field_validator("annotation_id", "label", mode="before")
    @classmethod
    def _normalize_label(cls, value: Any, info: Any) -> str:
        limit = 48 if info.field_name == "annotation_id" else 24
        cleaned = _truncate_clean(value, limit)
        if not cleaned:
            raise ValueError(f"{info.field_name} must not be empty.")
        return cleaned


class SpatialPathAnnotation(BaseModel):
    """A directed route line or smooth curve (e.g. minimap farming or gank path)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    path_id: str = Field(default="path-1", min_length=1, max_length=48)
    points: tuple[tuple[int, int], ...] = Field(min_length=2, max_length=10)
    interpolation: PathInterpolation = "curve"
    line_style: PathLineStyle = "animated_flow"
    tone: SpatialAnnotationTone = "recommend"
    label: str | None = Field(default=None, max_length=32)
    show_waypoints: bool = True

    @field_validator("path_id", mode="before")
    @classmethod
    def _validate_path_id(cls, value: Any) -> str:
        cleaned = _truncate_clean(value, 48)
        if not cleaned:
            raise ValueError("path_id must not be empty.")
        return cleaned

    @field_validator("points", mode="before")
    @classmethod
    def _validate_points(cls, value: Any) -> tuple[tuple[int, int], ...]:
        if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
            raise ValueError("points must be a list of [y, x] coordinate pairs.")
        normalized = [normalize_point_2d(point) for point in value[:10]]
        if len(normalized) < 2:
            raise ValueError("SpatialPathAnnotation requires at least 2 points.")
        return tuple(normalized)

    @field_validator("label", mode="before")
    @classmethod
    def _validate_label(cls, value: Any) -> str | None:
        return _truncate_clean(value, 32)


class TranslatedTextLine(BaseModel):
    """One translated chat/dialogue line rendered inside a ``SpatialTextOverlay``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    speaker: str | None = Field(default=None, max_length=24)
    text: str = Field(min_length=1, max_length=120)
    tone: TranslatedTextTone = "neutral"

    @field_validator("speaker", mode="before")
    @classmethod
    def _validate_speaker(cls, value: Any) -> str | None:
        return _truncate_clean(value, 24)

    @field_validator("text", mode="before")
    @classmethod
    def _validate_text(cls, value: Any) -> str:
        cleaned = _truncate_clean(value, 120)
        if not cleaned:
            raise ValueError("Translated line text must not be empty.")
        return cleaned


class SpatialTextOverlay(BaseModel):
    """On-screen text mask (``cover``) or floating side callout (``beside``) for translation/notes."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    overlay_id: str = Field(default="text-1", min_length=1, max_length=48)
    box_2d: tuple[int, int, int, int]
    placement: TextOverlayPlacement = "beside"
    title: str | None = Field(default=None, max_length=32)
    lines: tuple[TranslatedTextLine, ...] = Field(min_length=1, max_length=6)

    @field_validator("overlay_id", mode="before")
    @classmethod
    def _validate_overlay_id(cls, value: Any) -> str:
        cleaned = _truncate_clean(value, 48)
        if not cleaned:
            raise ValueError("overlay_id must not be empty.")
        return cleaned

    @field_validator("box_2d", mode="before")
    @classmethod
    def _validate_box(cls, value: Any) -> tuple[int, int, int, int]:
        return normalize_box_2d(value)

    @field_validator("title", mode="before")
    @classmethod
    def _validate_title(cls, value: Any) -> str | None:
        return _truncate_clean(value, 32)


class SpatialZoneOverlay(BaseModel):
    """Translucent shaded map/screen area marking danger, safe farming, or fog zones."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    zone_id: str = Field(default="zone-1", min_length=1, max_length=48)
    box_2d: tuple[int, int, int, int]
    shape: ZoneOverlayShape = "ellipse"
    tone: SpatialAnnotationTone = "warning"
    label: str = Field(min_length=1, max_length=28)

    @field_validator("zone_id", mode="before")
    @classmethod
    def _validate_zone_id(cls, value: Any) -> str:
        cleaned = _truncate_clean(value, 48)
        if not cleaned:
            raise ValueError("zone_id must not be empty.")
        return cleaned

    @field_validator("box_2d", mode="before")
    @classmethod
    def _validate_box(cls, value: Any) -> tuple[int, int, int, int]:
        return normalize_box_2d(value)

    @field_validator("label", mode="before")
    @classmethod
    def _validate_label(cls, value: Any) -> str:
        cleaned = _truncate_clean(value, 28)
        if not cleaned:
            raise ValueError("Zone label must not be empty.")
        return cleaned
