"""Multi-step playbook schemas, persistence inference, and ``OverlayScenePayload``."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.overlay.schemas.cards import SmartVisualCardPayload
from app.overlay.schemas.common import (
    OverlayPersistencePolicy,
    SpatialAnnotationTone,
    _truncate_clean,
    validate_inline_image_data_url,
)
from app.overlay.schemas.spatial import (
    SpatialAnnotation,
    SpatialPathAnnotation,
    SpatialTextOverlay,
    SpatialZoneOverlay,
)


class OverlayPlaybookStepProgress(BaseModel):
    """Progress metadata rendered for one step of a guided multi-step playbook."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    playbook_id: str = Field(min_length=1, max_length=48)
    title: str = Field(min_length=1, max_length=56)
    step_index: int = Field(ge=1, le=8)
    total_steps: int = Field(ge=2, le=8)
    instruction: str = Field(min_length=1, max_length=96)
    next_step_preview: str | None = Field(default=None, max_length=72)

    @field_validator("playbook_id", "title", "instruction", mode="before")
    @classmethod
    def _validate_required_text(cls, value: Any, info: Any) -> str:
        limits = {"playbook_id": 48, "title": 56, "instruction": 96}
        cleaned = _truncate_clean(value, limits.get(info.field_name, 96))
        if not cleaned:
            raise ValueError(f"{info.field_name} must not be empty.")
        return cleaned

    @field_validator("next_step_preview", mode="before")
    @classmethod
    def _validate_next_step_preview(cls, value: Any) -> str | None:
        return _truncate_clean(value, 72)

    @field_validator("step_index", "total_steps", mode="before")
    @classmethod
    def _reject_bool_step_numbers(cls, value: Any) -> Any:
        if isinstance(value, bool):
            raise ValueError("Boolean values are not valid step numbers.")
        return value

    @model_validator(mode="after")
    def _validate_step_bounds(self) -> OverlayPlaybookStepProgress:
        if self.step_index > self.total_steps:
            raise ValueError(
                f"step_index ({self.step_index}) must be <= total_steps ({self.total_steps})."
            )
        return self


class GuidedPlaybookStepSpec(BaseModel):
    """One declarative step inside a multi-step ``GuidedOverlayPlaybook``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    instruction: str = Field(min_length=1, max_length=96)
    advance_when: str = Field(min_length=1, max_length=160)
    auto_locate_targets: tuple[str, ...] = Field(default=(), max_length=3)
    annotations: tuple[SpatialAnnotation, ...] = Field(default=(), max_length=4)
    tone: SpatialAnnotationTone = "recommend"

    @field_validator("instruction", "advance_when", mode="before")
    @classmethod
    def _validate_step_text(cls, value: Any, info: Any) -> str:
        max_len = 96 if info.field_name == "instruction" else 160
        cleaned = _truncate_clean(value, max_len)
        if not cleaned:
            raise ValueError(f"{info.field_name} must not be empty.")
        return cleaned

    @field_validator("auto_locate_targets", mode="before")
    @classmethod
    def _normalize_targets(cls, value: Any) -> tuple[str, ...]:
        if value is None:
            return ()
        cleaned_targets: list[str] = []
        for entry in value:
            cleaned = _truncate_clean(entry, 64)
            if cleaned:
                cleaned_targets.append(cleaned)
        return tuple(cleaned_targets[:3])


class GuidedOverlayPlaybook(BaseModel):
    """Multi-step UI guidance plan executed silently by ``OverlayDirector``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    playbook_id: str = Field(min_length=1, max_length=48)
    reply_id: int = Field(ge=1)
    question_id: int | None = Field(default=None, ge=1)
    game_slug: str | None = Field(default=None, max_length=64)
    title: str = Field(min_length=1, max_length=56)
    steps: tuple[GuidedPlaybookStepSpec, ...] = Field(min_length=2, max_length=6)
    abort_when: str | None = Field(default=None, max_length=160)
    spoken_summary: str | None = Field(default=None, max_length=140)

    @field_validator("reply_id", "question_id", mode="before")
    @classmethod
    def _reject_bool_ids(cls, value: Any) -> Any:
        if isinstance(value, bool):
            raise ValueError("Boolean values are not valid identifier integers.")
        return value

    @field_validator("playbook_id", "title", mode="before")
    @classmethod
    def _validate_required_title(cls, value: Any, info: Any) -> str:
        max_len = 48 if info.field_name == "playbook_id" else 56
        cleaned = _truncate_clean(value, max_len)
        if not cleaned:
            raise ValueError(f"{info.field_name} must not be empty.")
        return cleaned

    @field_validator("game_slug", mode="before")
    @classmethod
    def _validate_game_slug(cls, value: Any) -> str | None:
        return _truncate_clean(value, 64)

    @field_validator("abort_when", mode="before")
    @classmethod
    def _validate_abort_when(cls, value: Any) -> str | None:
        return _truncate_clean(value, 160)

    @field_validator("spoken_summary", mode="before")
    @classmethod
    def _validate_spoken_summary(cls, value: Any) -> str | None:
        return _truncate_clean(value, 140)


def infer_overlay_persistence_policy(
    card: Any | None,
    *,
    annotations: Sequence[Any] = (),
    paths: Sequence[Any] = (),
    text_overlays: Sequence[Any] = (),
    zones: Sequence[Any] = (),
    playbook_step: Any | None = None,
) -> tuple[OverlayPersistencePolicy, int | None]:
    """Infer context-aware overlay lifetime policy and ceiling fade seconds."""
    if playbook_step is not None:
        return ("scene_bound", 90)
    card_type = (
        card.get("card_type")
        if isinstance(card, Mapping)
        else getattr(card, "card_type", None)
    )
    if card is not None and card_type == "countdown_timers":
        return ("pinned_countdown", None)
    if card is None and text_overlays and not annotations and not paths and not zones:
        return ("ephemeral", 8)
    if annotations:
        return ("scene_bound", 45)
    if card is not None or paths or zones:
        return ("reference_card", 22)
    return ("standard", None)


class OverlayScenePayload(BaseModel):
    """Structured Channel-2 visual payload shared by Overlay HUD and main chat."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    reply_id: int = Field(ge=1)
    question_id: int | None = Field(default=None, ge=1)
    game_slug: str | None = Field(default=None, max_length=64)
    spoken_summary: str | None = Field(default=None, max_length=140)
    card: SmartVisualCardPayload | None = None
    annotations: tuple[SpatialAnnotation, ...] = Field(default=(), max_length=6)
    paths: tuple[SpatialPathAnnotation, ...] = Field(default=(), max_length=4)
    text_overlays: tuple[SpatialTextOverlay, ...] = Field(default=(), max_length=4)
    zones: tuple[SpatialZoneOverlay, ...] = Field(default=(), max_length=4)
    persistence_policy: OverlayPersistencePolicy = "standard"
    auto_fade_seconds: int | None = Field(default=None, ge=3, le=600)
    playbook_step: OverlayPlaybookStepProgress | None = None
    preview_thumbnail_src: str | None = None

    @field_validator("reply_id", "question_id", "auto_fade_seconds", mode="before")
    @classmethod
    def _reject_bool_ids(cls, value: Any) -> Any:
        if isinstance(value, bool):
            raise ValueError("Boolean values are not valid identifier integers.")
        return value

    @field_validator("game_slug", mode="before")
    @classmethod
    def _normalize_game_slug(cls, value: Any) -> str | None:
        return _truncate_clean(value, 64)

    @field_validator("spoken_summary", mode="before")
    @classmethod
    def _normalize_spoken_summary(cls, value: Any) -> str | None:
        return _truncate_clean(value, 140)

    @field_validator("preview_thumbnail_src", mode="before")
    @classmethod
    def _validate_thumbnail(cls, value: Any) -> str | None:
        return validate_inline_image_data_url(value)

    @model_validator(mode="after")
    def _require_visual_content(self) -> OverlayScenePayload:
        has_spatial = bool(
            self.annotations or self.paths or self.text_overlays or self.zones
        )
        if self.card is None and self.playbook_step is None and not has_spatial:
            raise ValueError(
                "OverlayScenePayload must contain a card, playbook_step, or at least one "
                "spatial layer (annotations, paths, text_overlays, or zones)."
            )
        return self

    def to_wire_dict(self) -> dict[str, Any]:
        """Serialize into pure JSON-compatible dicts and lists for SSE transport."""
        return self.model_dump(mode="json")
