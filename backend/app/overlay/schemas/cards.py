"""Discriminated Pydantic v2 schemas for the 8 Smart Overlay visual card types."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.overlay.schemas.common import (
    AffixDiffAction,
    AssetResolutionSource,
    ItemRecommendationStatus,
    SemanticAssetCategory,
    SpatialAnnotationTone,
    ThreatPriority,
    WinConditionVerdict,
    _truncate_clean,
    normalize_box_2d,
    validate_inline_image_data_url,
)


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
