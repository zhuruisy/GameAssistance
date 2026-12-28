"""Validated Pydantic v2 wire schemas for Smart Overlay visual scenes.

This module intentionally uses only stdlib and Pydantic v2 (zero FastAPI,
OpenCV, or network imports) so ``app.events`` and ``SessionController`` can
validate and serialize structured visual cards and ``[0..1000]`` screen-space
annotations, routes, translated text masks/bubbles, and zones without adding
cold-import overhead.
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SemanticAssetCategory = Literal[
    "weapon",
    "armor",
    "magic",
    "consumable",
    "utility",
    "economy",
    "reroll",
    "defense",
    "quest",
]
ItemRecommendationStatus = Literal["owned", "buy_now", "next", "situational"]
SpatialAnnotationStyle = Literal["pulse_ring", "pointer_arrow", "avoid_cross"]
SpatialAnnotationTone = Literal["recommend", "warning", "info"]
AffixDiffAction = Literal["keep", "reroll", "upgrade"]
AssetResolutionSource = Literal["screen_crop", "catalog_cache", "semantic_badge"]

PathInterpolation = Literal["straight", "curve"]
PathLineStyle = Literal["solid", "dashed", "animated_flow"]
TextOverlayPlacement = Literal["cover", "beside"]
TranslatedTextTone = Literal["neutral", "ally", "enemy", "highlight"]
ZoneOverlayShape = Literal["rect", "ellipse"]

WinConditionVerdict = Literal["fight", "poke", "farm_avoid", "retreat", "smoke_gank"]
ThreatPriority = Literal["kill_first", "interrupt", "kite_avoid"]

MAX_INLINE_IMAGE_DATA_URL_CHARS = 750_000
MIN_BOX_SPAN_UNITS = 4
_INLINE_IMAGE_DATA_URL_PATTERN = re.compile(
    r"^data:image/(?:jpeg|jpg|png|webp);base64,[A-Za-z0-9+/=]+$"
)


def normalize_point_2d(raw_point: Sequence[int | float]) -> tuple[int, int]:
    """Validate and clamp a ``[y, x]`` coordinate pair into ``[0, 1000]``."""
    if isinstance(raw_point, (str, bytes)) or not isinstance(raw_point, Sequence):
        raise ValueError("point must be a 2-element sequence [y, x].")
    if len(raw_point) != 2:
        raise ValueError(f"point must contain exactly 2 coordinates (got {len(raw_point)}).")

    clamped_values: list[int] = []
    for coordinate in raw_point:
        if (
            isinstance(coordinate, bool)
            or not isinstance(coordinate, (int, float))
            or not math.isfinite(float(coordinate))
        ):
            raise ValueError(
                f"point coordinates must be finite numbers (got {raw_point!r})."
            )
        clamped_values.append(max(0, min(1000, round(float(coordinate)))))
    return (clamped_values[0], clamped_values[1])


def normalize_box_2d(raw_box: Sequence[int | float]) -> tuple[int, int, int, int]:
    """Validate and clamp a ``[ymin, xmin, ymax, xmax]`` box into ``[0, 1000]``.

    Automatically swaps inverted min/max pairs, rejects booleans or non-finite
    numbers, and enforces a minimum span of 4 normalized units on both axes so
    annotations and screen crops never collapse to zero area.
    """
    if isinstance(raw_box, (str, bytes)) or not isinstance(raw_box, Sequence):
        raise ValueError("box_2d must be a 4-element sequence [ymin, xmin, ymax, xmax].")
    if len(raw_box) != 4:
        raise ValueError(f"box_2d must contain exactly 4 coordinates (got {len(raw_box)}).")

    clamped_values: list[int] = []
    for coordinate in raw_box:
        if (
            isinstance(coordinate, bool)
            or not isinstance(coordinate, (int, float))
            or not math.isfinite(float(coordinate))
        ):
            raise ValueError(
                f"box_2d coordinates must be finite numbers (got {raw_box!r})."
            )
        clamped = max(0, min(1000, round(float(coordinate))))
        clamped_values.append(clamped)

    ymin, xmin, ymax, xmax = clamped_values
    if ymin > ymax:
        ymin, ymax = ymax, ymin
    if xmin > xmax:
        xmin, xmax = xmax, xmin

    if (ymax - ymin) < MIN_BOX_SPAN_UNITS or (xmax - xmin) < MIN_BOX_SPAN_UNITS:
        raise ValueError(
            f"box_2d span must be at least {MIN_BOX_SPAN_UNITS} units per axis "
            f"(got {(ymin, xmin, ymax, xmax)!r})."
        )
    return (ymin, xmin, ymax, xmax)


def validate_inline_image_data_url(value: str | None) -> str | None:
    """Allow only bounded inline base64 image data URLs; strip external URLs."""
    if value is None:
        return None
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    if not stripped:
        return None
    if len(stripped) > MAX_INLINE_IMAGE_DATA_URL_CHARS:
        return None
    if not _INLINE_IMAGE_DATA_URL_PATTERN.match(stripped):
        return None
    return stripped


def _truncate_clean(value: str | None, max_length: int) -> str | None:
    if value is None:
        return None
    cleaned = " ".join(str(value).split())
    if not cleaned:
        return None
    if len(cleaned) <= max_length:
        return cleaned
    return cleaned[: max(1, max_length - 1)].rstrip() + "…"


# ---------------------------------------------------------------------------
# Screen-Space Visual Layers ([0..1000] normalized coordinates)
# ---------------------------------------------------------------------------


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


# ---------------------------------------------------------------------------
# Smart Visual Cards (8 discriminated card types)
# ---------------------------------------------------------------------------


class RecommendedItemEntry(BaseModel):
    """One visual item/card entry inside ``ItemRecommendationCardPayload``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(min_length=1, max_length=60)
    subtitle: str | None = Field(default=None, max_length=40)
    icon_src: str | None = None
    asset_source: AssetResolutionSource = "semantic_badge"
    category: SemanticAssetCategory = "utility"
    status: ItemRecommendationStatus = "buy_now"
    reason_tag: str | None = Field(default=None, max_length=32)
    crop_box_2d: tuple[int, int, int, int] | None = None

    @field_validator("name", mode="before")
    @classmethod
    def _validate_name(cls, value: Any) -> str:
        cleaned = _truncate_clean(value, 60)
        if not cleaned:
            raise ValueError("Item name must not be empty.")
        return cleaned

    @field_validator("subtitle", mode="before")
    @classmethod
    def _validate_subtitle(cls, value: Any) -> str | None:
        return _truncate_clean(value, 40)

    @field_validator("reason_tag", mode="before")
    @classmethod
    def _validate_reason_tag(cls, value: Any) -> str | None:
        return _truncate_clean(value, 32)

    @field_validator("icon_src", mode="before")
    @classmethod
    def _validate_icon_src(cls, value: Any) -> str | None:
        return validate_inline_image_data_url(value)

    @field_validator("crop_box_2d", mode="before")
    @classmethod
    def _validate_crop_box(cls, value: Any) -> tuple[int, int, int, int] | None:
        if value is None:
            return None
        return normalize_box_2d(value)


class ItemRecommendationCardPayload(BaseModel):
    """Visual progression/purchase strip showing item icons and short reasons."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    card_type: Literal["item_recommendation"] = "item_recommendation"
    title: str = Field(min_length=1, max_length=64)
    items: tuple[RecommendedItemEntry, ...] = Field(min_length=1, max_length=4)
    why_tags: tuple[str, ...] = Field(default=(), max_length=4)
    source_label: str | None = Field(default=None, max_length=48)

    @field_validator("title", mode="before")
    @classmethod
    def _validate_title(cls, value: Any) -> str:
        cleaned = _truncate_clean(value, 64)
        if not cleaned:
            raise ValueError("title must not be empty.")
        return cleaned

    @field_validator("why_tags", mode="before")
    @classmethod
    def _validate_why_tags(cls, value: Any) -> tuple[str, ...]:
        if value is None:
            return ()
        normalized: list[str] = []
        for raw_tag in value:
            cleaned = _truncate_clean(raw_tag, 36)
            if cleaned:
                normalized.append(cleaned)
            if len(normalized) >= 4:
                break
        return tuple(normalized)

    @field_validator("source_label", mode="before")
    @classmethod
    def _validate_source_label(cls, value: Any) -> str | None:
        return _truncate_clean(value, 48)


class AffixDiffRow(BaseModel):
    """One keep/reroll/upgrade checklist line for gear affix comparisons."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    action: AffixDiffAction
    current_text: str = Field(min_length=1, max_length=64)
    target_text: str | None = Field(default=None, max_length=64)
    note: str | None = Field(default=None, max_length=40)

    @field_validator("current_text", mode="before")
    @classmethod
    def _validate_current_text(cls, value: Any) -> str:
        cleaned = _truncate_clean(value, 64)
        if not cleaned:
            raise ValueError("current_text must not be empty.")
        return cleaned

    @field_validator("target_text", mode="before")
    @classmethod
    def _validate_target_text(cls, value: Any) -> str | None:
        return _truncate_clean(value, 64)

    @field_validator("note", mode="before")
    @classmethod
    def _validate_note(cls, value: Any) -> str | None:
        return _truncate_clean(value, 40)


class AffixDiffCardPayload(BaseModel):
    """Visual diff card comparing current gear affixes against target rolls."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    card_type: Literal["affix_diff"] = "affix_diff"
    item_name: str = Field(min_length=1, max_length=64)
    verdict_badge: str | None = Field(default=None, max_length=32)
    icon_src: str | None = None
    category: SemanticAssetCategory = "weapon"
    rows: tuple[AffixDiffRow, ...] = Field(min_length=1, max_length=6)
    source_label: str | None = Field(default=None, max_length=48)

    @field_validator("item_name", mode="before")
    @classmethod
    def _validate_item_name(cls, value: Any) -> str:
        cleaned = _truncate_clean(value, 64)
        if not cleaned:
            raise ValueError("item_name must not be empty.")
        return cleaned

    @field_validator("verdict_badge", mode="before")
    @classmethod
    def _validate_verdict_badge(cls, value: Any) -> str | None:
        return _truncate_clean(value, 32)

    @field_validator("icon_src", mode="before")
    @classmethod
    def _validate_icon_src(cls, value: Any) -> str | None:
        return validate_inline_image_data_url(value)

    @field_validator("source_label", mode="before")
    @classmethod
    def _validate_source_label(cls, value: Any) -> str | None:
        return _truncate_clean(value, 48)


class TacticalQuickBullet(BaseModel):
    """One compact scannable tactical bullet line."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    text: str = Field(min_length=1, max_length=72)
    tone: SpatialAnnotationTone = "info"

    @field_validator("text", mode="before")
    @classmethod
    def _validate_text(cls, value: Any) -> str:
        cleaned = _truncate_clean(value, 72)
        if not cleaned:
            raise ValueError("Bullet text must not be empty.")
        return cleaned


class TacticalQuickCardPayload(BaseModel):
    """Compact headline + action bullets card for quick strategic calls."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    card_type: Literal["tactical_quick"] = "tactical_quick"
    headline: str = Field(min_length=1, max_length=72)
    bullets: tuple[TacticalQuickBullet, ...] = Field(min_length=1, max_length=4)
    source_label: str | None = Field(default=None, max_length=48)

    @field_validator("headline", mode="before")
    @classmethod
    def _validate_headline(cls, value: Any) -> str:
        cleaned = _truncate_clean(value, 72)
        if not cleaned:
            raise ValueError("headline must not be empty.")
        return cleaned

    @field_validator("source_label", mode="before")
    @classmethod
    def _validate_source_label(cls, value: Any) -> str | None:
        return _truncate_clean(value, 48)


class WinConditionCardPayload(BaseModel):
    """Teamfight verdict stamp + bidirectional advantage meter + pros vs risks."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    card_type: Literal["win_condition"] = "win_condition"
    verdict: WinConditionVerdict = "fight"
    headline: str = Field(min_length=1, max_length=56)
    advantage_score: int = Field(default=0, ge=-100, le=100)
    ally_edge_tags: tuple[str, ...] = Field(default=(), max_length=3)
    enemy_risk_tags: tuple[str, ...] = Field(default=(), max_length=3)
    source_label: str | None = Field(default=None, max_length=48)

    @field_validator("headline", mode="before")
    @classmethod
    def _validate_headline(cls, value: Any) -> str:
        cleaned = _truncate_clean(value, 56)
        if not cleaned:
            raise ValueError("headline must not be empty.")
        return cleaned

    @field_validator("advantage_score", mode="before")
    @classmethod
    def _validate_score(cls, value: Any) -> int:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("advantage_score must be an integer between -100 and 100.")
        return max(-100, min(100, round(float(value))))

    @field_validator("ally_edge_tags", "enemy_risk_tags", mode="before")
    @classmethod
    def _validate_tag_tuple(cls, value: Any) -> tuple[str, ...]:
        if value is None:
            return ()
        normalized: list[str] = []
        for raw_tag in value:
            cleaned = _truncate_clean(raw_tag, 32)
            if cleaned:
                normalized.append(cleaned)
            if len(normalized) >= 3:
                break
        return tuple(normalized)

    @field_validator("source_label", mode="before")
    @classmethod
    def _validate_source_label(cls, value: Any) -> str | None:
        return _truncate_clean(value, 48)


class ComboSequenceStep(BaseModel):
    """One keycap + skill/item action step inside ``ComboSequenceCardPayload``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    key_label: str = Field(min_length=1, max_length=16)
    action_label: str = Field(min_length=1, max_length=32)
    timing_note: str | None = Field(default=None, max_length=20)
    icon_src: str | None = None
    category: SemanticAssetCategory = "magic"

    @field_validator("key_label", mode="before")
    @classmethod
    def _validate_key_label(cls, value: Any) -> str:
        cleaned = _truncate_clean(value, 16)
        if not cleaned:
            raise ValueError("key_label must not be empty.")
        return cleaned

    @field_validator("action_label", mode="before")
    @classmethod
    def _validate_action_label(cls, value: Any) -> str:
        cleaned = _truncate_clean(value, 32)
        if not cleaned:
            raise ValueError("action_label must not be empty.")
        return cleaned

    @field_validator("timing_note", mode="before")
    @classmethod
    def _validate_timing_note(cls, value: Any) -> str | None:
        return _truncate_clean(value, 20)

    @field_validator("icon_src", mode="before")
    @classmethod
    def _validate_icon_src(cls, value: Any) -> str | None:
        return validate_inline_image_data_url(value)


class ComboSequenceCardPayload(BaseModel):
    """Ordered keycap/item combo strip for burst execution or play order."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    card_type: Literal["combo_sequence"] = "combo_sequence"
    title: str = Field(min_length=1, max_length=56)
    steps: tuple[ComboSequenceStep, ...] = Field(min_length=2, max_length=6)
    summary_badge: str | None = Field(default=None, max_length=32)
    tip: str | None = Field(default=None, max_length=72)
    source_label: str | None = Field(default=None, max_length=48)

    @field_validator("title", mode="before")
    @classmethod
    def _validate_title(cls, value: Any) -> str:
        cleaned = _truncate_clean(value, 56)
        if not cleaned:
            raise ValueError("title must not be empty.")
        return cleaned

    @field_validator("summary_badge", mode="before")
    @classmethod
    def _validate_summary_badge(cls, value: Any) -> str | None:
        return _truncate_clean(value, 32)

    @field_validator("tip", mode="before")
    @classmethod
    def _validate_tip(cls, value: Any) -> str | None:
        return _truncate_clean(value, 72)

    @field_validator("source_label", mode="before")
    @classmethod
    def _validate_source_label(cls, value: Any) -> str | None:
        return _truncate_clean(value, 48)


class ThreatTargetEntry(BaseModel):
    """One prioritized enemy threat row inside ``ThreatTargetCardPayload``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    target_name: str = Field(min_length=1, max_length=40)
    priority: ThreatPriority = "kill_first"
    action_hint: str = Field(min_length=1, max_length=44)
    danger_tags: tuple[str, ...] = Field(default=(), max_length=3)

    @field_validator("target_name", mode="before")
    @classmethod
    def _validate_target_name(cls, value: Any) -> str:
        cleaned = _truncate_clean(value, 40)
        if not cleaned:
            raise ValueError("target_name must not be empty.")
        return cleaned

    @field_validator("action_hint", mode="before")
    @classmethod
    def _validate_action_hint(cls, value: Any) -> str:
        cleaned = _truncate_clean(value, 44)
        if not cleaned:
            raise ValueError("action_hint must not be empty.")
        return cleaned

    @field_validator("danger_tags", mode="before")
    @classmethod
    def _validate_danger_tags(cls, value: Any) -> tuple[str, ...]:
        if value is None:
            return ()
        normalized: list[str] = []
        for raw_tag in value:
            cleaned = _truncate_clean(raw_tag, 24)
            if cleaned:
                normalized.append(cleaned)
            if len(normalized) >= 3:
                break
        return tuple(normalized)


class ThreatTargetCardPayload(BaseModel):
    """Ranked enemy focus / interrupt / kite checklist for fights."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    card_type: Literal["threat_target"] = "threat_target"
    title: str = Field(min_length=1, max_length=56)
    targets: tuple[ThreatTargetEntry, ...] = Field(min_length=1, max_length=4)
    source_label: str | None = Field(default=None, max_length=48)

    @field_validator("title", mode="before")
    @classmethod
    def _validate_title(cls, value: Any) -> str:
        cleaned = _truncate_clean(value, 56)
        if not cleaned:
            raise ValueError("title must not be empty.")
        return cleaned

    @field_validator("source_label", mode="before")
    @classmethod
    def _validate_source_label(cls, value: Any) -> str | None:
        return _truncate_clean(value, 48)


class RecipeComponentEntry(BaseModel):
    """One owned/missing recipe component inside ``CraftingRecipeCardPayload``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(min_length=1, max_length=44)
    cost_label: str | None = Field(default=None, max_length=20)
    owned: bool = False
    icon_src: str | None = None
    category: SemanticAssetCategory = "utility"

    @field_validator("name", mode="before")
    @classmethod
    def _validate_name(cls, value: Any) -> str:
        cleaned = _truncate_clean(value, 44)
        if not cleaned:
            raise ValueError("Component name must not be empty.")
        return cleaned

    @field_validator("cost_label", mode="before")
    @classmethod
    def _validate_cost_label(cls, value: Any) -> str | None:
        return _truncate_clean(value, 20)

    @field_validator("icon_src", mode="before")
    @classmethod
    def _validate_icon_src(cls, value: Any) -> str | None:
        return validate_inline_image_data_url(value)


class CraftingRecipeCardPayload(BaseModel):
    """Visual build-tree & gold deficit card for crafting target items."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    card_type: Literal["crafting_recipe"] = "crafting_recipe"
    target_item_name: str = Field(min_length=1, max_length=56)
    target_icon_src: str | None = None
    target_category: SemanticAssetCategory = "defense"
    total_cost_label: str | None = Field(default=None, max_length=24)
    deficit_label: str | None = Field(default=None, max_length=32)
    progress_percent: int | None = Field(default=None, ge=0, le=100)
    components: tuple[RecipeComponentEntry, ...] = Field(min_length=1, max_length=5)
    source_label: str | None = Field(default=None, max_length=48)

    @field_validator("target_item_name", mode="before")
    @classmethod
    def _validate_target_item_name(cls, value: Any) -> str:
        cleaned = _truncate_clean(value, 56)
        if not cleaned:
            raise ValueError("target_item_name must not be empty.")
        return cleaned

    @field_validator("target_icon_src", mode="before")
    @classmethod
    def _validate_target_icon_src(cls, value: Any) -> str | None:
        return validate_inline_image_data_url(value)

    @field_validator("total_cost_label", mode="before")
    @classmethod
    def _validate_total_cost_label(cls, value: Any) -> str | None:
        return _truncate_clean(value, 24)

    @field_validator("deficit_label", mode="before")
    @classmethod
    def _validate_deficit_label(cls, value: Any) -> str | None:
        return _truncate_clean(value, 32)

    @field_validator("progress_percent", mode="before")
    @classmethod
    def _validate_progress(cls, value: Any) -> int | None:
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("progress_percent must be an integer between 0 and 100.")
        return max(0, min(100, round(float(value))))

    @field_validator("source_label", mode="before")
    @classmethod
    def _validate_source_label(cls, value: Any) -> str | None:
        return _truncate_clean(value, 48)


class CountdownTimerEntry(BaseModel):
    """One live countdown bar item inside ``CountdownTimersCardPayload``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    timer_id: str = Field(default="timer-1", min_length=1, max_length=40)
    label: str = Field(min_length=1, max_length=44)
    duration_seconds: int = Field(ge=3, le=1200)
    started_at_epoch: float = Field(gt=0)
    tone: SpatialAnnotationTone = "warning"

    @field_validator("timer_id", mode="before")
    @classmethod
    def _validate_timer_id(cls, value: Any) -> str:
        cleaned = _truncate_clean(value, 40)
        if not cleaned:
            raise ValueError("timer_id must not be empty.")
        return cleaned

    @field_validator("label", mode="before")
    @classmethod
    def _validate_label(cls, value: Any) -> str:
        cleaned = _truncate_clean(value, 44)
        if not cleaned:
            raise ValueError("Timer label must not be empty.")
        return cleaned

    @field_validator("duration_seconds", "started_at_epoch", mode="before")
    @classmethod
    def _reject_bool_numbers(cls, value: Any) -> Any:
        if isinstance(value, bool):
            raise ValueError("Boolean values are not valid timer numbers.")
        return value


class CountdownTimersCardPayload(BaseModel):
    """Live ticking key cooldown & objective timer card (Roshan, buyback, runes)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    card_type: Literal["countdown_timers"] = "countdown_timers"
    title: str = Field(min_length=1, max_length=56)
    timers: tuple[CountdownTimerEntry, ...] = Field(min_length=1, max_length=4)
    source_label: str | None = Field(default=None, max_length=48)

    @field_validator("title", mode="before")
    @classmethod
    def _validate_title(cls, value: Any) -> str:
        cleaned = _truncate_clean(value, 56)
        if not cleaned:
            raise ValueError("title must not be empty.")
        return cleaned

    @field_validator("source_label", mode="before")
    @classmethod
    def _validate_source_label(cls, value: Any) -> str | None:
        return _truncate_clean(value, 48)


SmartVisualCardPayload = Annotated[
    ItemRecommendationCardPayload
    | AffixDiffCardPayload
    | TacticalQuickCardPayload
    | WinConditionCardPayload
    | ComboSequenceCardPayload
    | ThreatTargetCardPayload
    | CraftingRecipeCardPayload
    | CountdownTimersCardPayload,
    Field(discriminator="card_type"),
]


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
    preview_thumbnail_src: str | None = None

    @field_validator("reply_id", "question_id", mode="before")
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
        if self.card is None and not has_spatial:
            raise ValueError(
                "OverlayScenePayload must contain a card or at least one spatial layer "
                "(annotations, paths, text_overlays, or zones)."
            )
        return self

    def to_wire_dict(self) -> dict[str, Any]:
        """Serialize into pure JSON-compatible dicts and lists for SSE transport."""
        return self.model_dump(mode="json")


__all__ = [
    "AffixDiffAction",
    "AffixDiffCardPayload",
    "AffixDiffRow",
    "AssetResolutionSource",
    "ComboSequenceCardPayload",
    "ComboSequenceStep",
    "CountdownTimerEntry",
    "CountdownTimersCardPayload",
    "CraftingRecipeCardPayload",
    "ItemRecommendationCardPayload",
    "ItemRecommendationStatus",
    "MAX_INLINE_IMAGE_DATA_URL_CHARS",
    "MIN_BOX_SPAN_UNITS",
    "OverlayScenePayload",
    "PathInterpolation",
    "PathLineStyle",
    "RecipeComponentEntry",
    "RecommendedItemEntry",
    "SemanticAssetCategory",
    "SmartVisualCardPayload",
    "SpatialAnnotation",
    "SpatialAnnotationStyle",
    "SpatialAnnotationTone",
    "SpatialPathAnnotation",
    "SpatialTextOverlay",
    "SpatialZoneOverlay",
    "TacticalQuickBullet",
    "TacticalQuickCardPayload",
    "TextOverlayPlacement",
    "ThreatPriority",
    "ThreatTargetCardPayload",
    "ThreatTargetEntry",
    "TranslatedTextLine",
    "TranslatedTextTone",
    "WinConditionCardPayload",
    "WinConditionVerdict",
    "ZoneOverlayShape",
    "normalize_box_2d",
    "normalize_point_2d",
    "validate_inline_image_data_url",
]
