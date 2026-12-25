"""Cross-game profile loading and layered match state management.

This module is pure Python (standard library only, zero capture or AI SDK
imports). It separates two distinct kinds of data:

1. **Static game profile (``GameProfile``):** per-game knowledge and templates
   loaded once from ``games/<game_slug>/`` (with zero-config built-in defaults
   so any game works immediately).
2. **Dynamic match state (``MatchState``):** live structured fields, visual
   situation notes, anti-anchoring rendering, and atomic disk persistence.
"""

from __future__ import annotations

import json
import math
import os
import re
import tempfile
import time
import unicodedata
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

from app.config import AppLanguage, resolve_default_games_directory

# Local per-game data root (git-ignored in dev; redirected under %LOCALAPPDATA% in portable mode).
GAMES_DIR = resolve_default_games_directory()

DEFAULT_GAME_SLUG = "default"
MAX_SLUG_LENGTH = 64
DEFAULT_MAX_NOTES_CHARS = 550
_TRUNCATION_SUFFIX = "..."
_ATOMIC_REPLACE_RETRIES = 3
_ATOMIC_REPLACE_RETRY_DELAY_SECONDS = 0.015

ANTI_ANCHORING_NOTICE = (
    "> Note: Cached state below may be stale or occluded. Always treat the live "
    "screenshot as ground truth and do not guess unreadable values."
)

# Reserved filenames on Windows that cannot be used as bare directory names.
_WINDOWS_RESERVED_NAMES = frozenset(
    {
        "con",
        "prn",
        "aux",
        "nul",
        *(f"com{number}" for number in range(1, 10)),
        *(f"lpt{number}" for number in range(1, 10)),
    }
)

# Built-in cross-game fallback template used when games/<slug>/state_template.md
# does not exist. Tracks only low-frequency durable context so notes do not
# self-invalidate every 5 seconds on volatile HUD numbers.
DEFAULT_STATE_TEMPLATE_MARKDOWN = """\
- **阶段与定位**：（玩家操控的英雄/角色名、所属阵营与血条颜色区分，以及当前大阶段；不写秒表与倒计时）
- **己方装备与状态**：（画面里看得清的全部核心大件、关键散件、中立装/卡牌联动与买活/关键大招状态；看不清绝不猜，不写跳动金钱、补刀、精确血蓝或 FPS/Ping）
- **敌方核心威胁**：（画面或播报中确认的敌方核心英雄、关键大件如 BKB/跳刀/不朽盾，以及明显强势或推进压力）
- **近期关键转折**：（最近一次实质性变化，如刚买大件、刚打完关键团、刚控盾/拆高或刚买活）"""

DEFAULT_STATE_TEMPLATE_MARKDOWN_EN = """\
- **Phase & Role**: (Player-controlled hero/character, team side & health-bar color, and current match phase; omit timers and countdowns)
- **Own Items & Status**: (All clearly readable core items, key components, neutral/card synergies, and buyback/key cooldown status; never guess blurry icons and omit live gold, CS, exact HP/mana, or FPS/Ping)
- **Enemy Core Threats**: (Enemy heroes confirmed on screen/feed, key enemy items like BKB/Blink/Aegis, and main map pressure)
- **Latest Turning Point**: (Most recent meaningful shift, such as finishing a major item, closing a big fight, taking Roshan/objectives, or buying back)"""


def default_state_template_markdown(language: AppLanguage = "zh-CN") -> str:
    """Return the built-in low-frequency state template for ``language``."""
    if language == "en":
        return DEFAULT_STATE_TEMPLATE_MARKDOWN_EN
    return DEFAULT_STATE_TEMPLATE_MARKDOWN


def slugify_game_name(raw_name: str) -> str:
    """Convert an arbitrary game name or window title into a safe ASCII slug.

    Examples:
        - ``"The Bazaar"`` -> ``"the-bazaar"``
        - ``"Black Myth: Wukong"`` -> ``"black-myth-wukong"``
        - ``"黑神话：悟空"`` -> ``"default"`` (pure non-ASCII falls back safely)
    """
    normalized = (
        unicodedata.normalize("NFKD", raw_name)
        .encode("ascii", "ignore")
        .decode("ascii")
        .lower()
    )
    slug = re.sub(r"[^a-z0-9]+", "-", normalized).strip("-")
    if len(slug) > MAX_SLUG_LENGTH:
        slug = slug[:MAX_SLUG_LENGTH].rstrip("-")
    if not slug:
        return DEFAULT_GAME_SLUG
    if slug in _WINDOWS_RESERVED_NAMES:
        return f"game-{slug}"
    return slug


# Built-in slug pacing hints used only when games/<slug>/profile.json does not
# specify a custom pacing mode and the caller selected "auto".
_FAST_PACING_SLUGS = frozenset(
    {
        "dota-2",
        "counter-strike-2",
        "cs2",
        "csgo",
        "valorant",
        "apex-legends",
        "league-of-legends",
        "black-myth-wukong",
        "overwatch-2",
        "marvel-rivals",
    }
)
_STRATEGY_PACING_SLUGS = frozenset(
    {
        "the-bazaar",
        "hearthstone",
        "teamfight-tactics",
        "tft",
        "slay-the-spire",
        "balatro",
        "civilization-vi",
        "civilization-vii",
    }
)


class PacingMode(StrEnum):
    """Game tempo preset controlling silence gating, cooldowns, and note budgets."""

    FAST = "fast"
    BALANCED = "balanced"
    STRATEGY = "strategy"


def infer_default_pacing(game_slug: str) -> PacingMode:
    """Return a sensible default ``PacingMode`` for ``game_slug`` when unconfigured."""
    normalized = slugify_game_name(game_slug)
    if normalized in _FAST_PACING_SLUGS:
        return PacingMode.FAST
    if normalized in _STRATEGY_PACING_SLUGS:
        return PacingMode.STRATEGY
    return PacingMode.BALANCED


_PROFILE_FLOAT_TUNING_KEYS = frozenset(
    {
        "interval_seconds",
        "min_reply_interval_seconds",
        "min_tactical_reply_interval_seconds",
        "min_strong_reply_interval_seconds",
        "fast_route_min_confidence",
        "tactical_route_min_confidence",
        "strong_route_min_confidence",
        "min_state_update_interval_seconds",
        "state_update_min_confidence",
        "motion_min_changed_pixel_ratio",
        "max_motion_skip_seconds",
        "notable_event_override_confidence",
        "bootstrap_min_gameplay_confidence",
        "bootstrap_min_field_confidence",
        "bootstrap_retry_cooldown_seconds",
        "bootstrap_timeout_seconds",
    }
)
_PROFILE_INT_TUNING_KEYS = frozenset(
    {
        "max_notes_chars",
        "motion_pixel_delta_threshold",
    }
)
_PROFILE_BOOL_TUNING_KEYS = frozenset(
    {
        "enable_motion_gate",
        "require_notable_event",
        "enable_match_bootstrap",
        "enable_hud_ocr",
    }
)


def _extract_tuning_overrides(
    mapping: dict[str, Any],
) -> tuple[tuple[str, Any], ...]:
    """Extract validated primitive L0/L1 tuning overrides from ``profile.json``."""
    candidate_sources: list[dict[str, Any]] = [mapping]
    nested_tuning = mapping.get("tuning")
    if isinstance(nested_tuning, dict):
        candidate_sources.append(nested_tuning)

    extracted: dict[str, Any] = {}
    for source in candidate_sources:
        for key, raw_value in source.items():
            if key in _PROFILE_BOOL_TUNING_KEYS:
                if isinstance(raw_value, bool):
                    extracted[key] = raw_value
            elif key in _PROFILE_INT_TUNING_KEYS:
                if isinstance(raw_value, int) and not isinstance(raw_value, bool):
                    if raw_value > 0:
                        extracted[key] = raw_value
            elif key in _PROFILE_FLOAT_TUNING_KEYS:
                if (
                    isinstance(raw_value, (int, float))
                    and not isinstance(raw_value, bool)
                    and math.isfinite(float(raw_value))
                    and float(raw_value) >= 0.0
                ):
                    extracted[key] = float(raw_value)
    return tuple(sorted(extracted.items()))


def _read_optional_profile_json(
    path: Path,
) -> tuple[PacingMode | None, tuple[tuple[str, Any], ...], bool]:
    """Read optional ``pacing`` and L0/L1 tuning overrides from ``profile.json``."""
    if not path.is_file():
        return None, (), False
    try:
        raw_payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return None, (), False
    if not isinstance(raw_payload, dict):
        return None, (), False

    tuning_overrides = _extract_tuning_overrides(raw_payload)
    raw_pacing = raw_payload.get("pacing")
    if isinstance(raw_pacing, str):
        try:
            return PacingMode(raw_pacing.strip().lower()), tuning_overrides, True
        except ValueError:
            return None, tuning_overrides, True
    return None, tuning_overrides, True


def _read_optional_markdown(path: Path) -> str | None:
    """Return stripped UTF-8 text if ``path`` exists and is non-empty, else ``None``."""
    if not path.is_file():
        return None
    text = path.read_text(encoding="utf-8").strip()
    return text or None


HudValueType = Literal["str", "int", "float"]
_VALID_HUD_VALUE_TYPES = frozenset({"str", "int", "float"})


def _validate_unit_interval(value: float, *, parameter_name: str) -> None:
    """Ensure ``value`` is a finite probability/confidence in ``[0.0, 1.0]``."""
    if isinstance(value, bool) or not math.isfinite(value) or not (0.0 <= value <= 1.0):
        raise ValueError(
            f"{parameter_name} must be a finite number between 0.0 and 1.0 (got {value!r})."
        )


@dataclass(frozen=True)
class HudRegionSpec:
    """Validated specification for one normalized HUD OCR bounding box."""

    field_name: str
    label: str
    normalized_box: tuple[float, float, float, float]
    extraction_regex: str
    value_type: HudValueType = "str"
    upscale_factor: int = 2
    min_confidence: float = 0.65

    def __post_init__(self) -> None:
        if not isinstance(self.field_name, str) or not self.field_name.strip():
            raise ValueError("field_name must be a non-empty string.")
        if not isinstance(self.label, str) or not self.label.strip():
            raise ValueError("label must be a non-empty string.")
        object.__setattr__(self, "field_name", self.field_name.strip())
        object.__setattr__(self, "label", self.label.strip())

        if not isinstance(self.normalized_box, (tuple, list)) or len(self.normalized_box) != 4:
            raise ValueError(
                "normalized_box must be a 4-tuple of floats (x0, y0, x1, y1)."
            )
        coordinates: list[float] = []
        for coordinate in self.normalized_box:
            if (
                isinstance(coordinate, bool)
                or not isinstance(coordinate, (int, float))
                or not math.isfinite(float(coordinate))
            ):
                raise ValueError(
                    f"normalized_box coordinates must be finite numbers (got {self.normalized_box!r})."
                )
            coordinates.append(float(coordinate))
        x0, y0, x1, y1 = coordinates
        if not (0.0 <= x0 < x1 <= 1.0 and 0.0 <= y0 < y1 <= 1.0):
            raise ValueError(
                f"normalized_box must satisfy 0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1 (got {self.normalized_box!r})."
            )
        object.__setattr__(self, "normalized_box", (x0, y0, x1, y1))

        if not isinstance(self.extraction_regex, str) or not self.extraction_regex.strip():
            raise ValueError("extraction_regex must be a non-empty string.")
        try:
            re.compile(self.extraction_regex)
        except re.error as error:
            raise ValueError(
                f"extraction_regex is not a valid regex ({self.extraction_regex!r}): {error}"
            ) from None

        if self.value_type not in _VALID_HUD_VALUE_TYPES:
            raise ValueError(
                f"value_type must be one of {sorted(_VALID_HUD_VALUE_TYPES)} (got {self.value_type!r})."
            )
        if (
            isinstance(self.upscale_factor, bool)
            or not isinstance(self.upscale_factor, int)
            or not (1 <= self.upscale_factor <= 4)
        ):
            raise ValueError(
                f"upscale_factor must be an integer between 1 and 4 (got {self.upscale_factor!r})."
            )
        _validate_unit_interval(self.min_confidence, parameter_name="min_confidence")

    def to_dict(self) -> dict[str, Any]:
        """Serialize this HUD region specification into JSON-compatible fields."""
        return {
            "field_name": self.field_name,
            "label": self.label,
            "normalized_box": [round(value, 5) for value in self.normalized_box],
            "extraction_regex": self.extraction_regex,
            "value_type": self.value_type,
            "upscale_factor": self.upscale_factor,
            "min_confidence": round(self.min_confidence, 4),
        }

    @classmethod
    def from_mapping(cls, mapping: Mapping[str, Any]) -> HudRegionSpec:
        """Parse one ``HudRegionSpec`` from a JSON mapping."""
        raw_box = mapping.get("normalized_box")
        if raw_box is None:
            raw_box = mapping.get("bbox_norm")
        raw_regex = mapping.get("extraction_regex")
        if raw_regex is None:
            raw_regex = mapping.get("pattern")
        raw_field_name = mapping.get("field_name", "")
        raw_label = mapping.get("label") or raw_field_name
        raw_value_type = mapping.get("value_type", "str")
        raw_upscale_factor = mapping.get("upscale_factor", 2)
        raw_min_confidence = mapping.get("min_confidence", 0.65)
        if isinstance(raw_box, list):
            box_tuple: Any = tuple(raw_box)
        else:
            box_tuple = raw_box
        return cls(
            field_name=raw_field_name,
            label=raw_label,
            normalized_box=box_tuple,
            extraction_regex=raw_regex,
            value_type=raw_value_type,
            upscale_factor=raw_upscale_factor,
            min_confidence=raw_min_confidence,
        )


def parse_hud_regions_json(path: Path) -> tuple[HudRegionSpec, ...]:
    """Read optional ``hud_regions.json``, safely skipping malformed entries."""
    if not path.is_file():
        return ()
    try:
        raw_payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return ()

    raw_regions: Any
    if isinstance(raw_payload, dict):
        raw_regions = raw_payload.get("regions")
    elif isinstance(raw_payload, list):
        raw_regions = raw_payload
    else:
        return ()

    if not isinstance(raw_regions, list):
        return ()

    parsed_regions: list[HudRegionSpec] = []
    seen_field_names: set[str] = set()
    for entry in raw_regions:
        if not isinstance(entry, Mapping):
            continue
        try:
            region = HudRegionSpec.from_mapping(entry)
        except (TypeError, ValueError):
            continue
        if region.field_name in seen_field_names:
            continue
        seen_field_names.add(region.field_name)
        parsed_regions.append(region)
    return tuple(parsed_regions)


def save_hud_regions_json(
    path: Path,
    *,
    game_slug: str,
    regions: Sequence[HudRegionSpec],
) -> Path:
    """Atomically save normalized HUD OCR region definitions to ``path``."""
    payload = {
        "schema_version": 1,
        "game_slug": slugify_game_name(game_slug),
        "regions": [region.to_dict() for region in regions],
    }
    serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    atomic_write_text(path, serialized)
    return path


@dataclass(frozen=True)
class GameProfile:
    """Static per-game knowledge, templates, and live state file paths.

    Loaded once when a watch session starts and kept immutable throughout the
    match. All files under ``games/<game_slug>/`` are optional: when missing,
    ``state_template_markdown`` falls back to ``DEFAULT_STATE_TEMPLATE_MARKDOWN``.
    """

    game_slug: str
    directory: Path
    wiki_markdown: str | None
    state_template_markdown: str
    has_custom_wiki: bool
    has_custom_template: bool
    current_state_markdown_path: Path
    current_state_json_path: Path
    pacing: PacingMode | None = None
    has_custom_profile: bool = False
    tuning_overrides: tuple[tuple[str, Any], ...] = ()
    hud_regions_json_path: Path | None = None
    has_hud_regions: bool = False
    hud_regions: tuple[HudRegionSpec, ...] = ()

    @property
    def tuning_overrides_dict(self) -> dict[str, Any]:
        """Return optional per-game L0/L1 ``SessionConfig`` overrides from ``profile.json``."""
        return dict(self.tuning_overrides)


def resolve_pacing_mode(
    requested_pacing: PacingMode | Literal["auto"] | str | None,
    profile: GameProfile,
) -> PacingMode:
    """Resolve effective ``PacingMode`` from explicit override, ``profile.json``, or slug."""
    if requested_pacing is not None and requested_pacing != "auto":
        return PacingMode(str(requested_pacing).strip().lower())
    if profile.pacing is not None:
        return profile.pacing
    return infer_default_pacing(profile.game_slug)


def load_game_profile(
    game_name: str = DEFAULT_GAME_SLUG,
    *,
    games_directory: Path = GAMES_DIR,
    default_language: AppLanguage = "zh-CN",
) -> GameProfile:
    """Load optional static files from ``games/<slug>/`` without side effects.

    Does not create ``games/<slug>/`` on disk; directories are created lazily
    only when state files are written.
    """
    game_slug = slugify_game_name(game_name)
    directory = games_directory / game_slug

    wiki_markdown = _read_optional_markdown(directory / "wiki.md")
    custom_template = _read_optional_markdown(directory / "state_template.md")
    custom_pacing, tuning_overrides, has_custom_profile = _read_optional_profile_json(
        directory / "profile.json"
    )
    hud_regions_json_path = directory / "hud_regions.json"
    hud_regions = parse_hud_regions_json(hud_regions_json_path)

    return GameProfile(
        game_slug=game_slug,
        directory=directory,
        wiki_markdown=wiki_markdown,
        state_template_markdown=(
            custom_template
            if custom_template is not None
            else default_state_template_markdown(default_language)
        ),
        has_custom_wiki=wiki_markdown is not None,
        has_custom_template=custom_template is not None,
        current_state_markdown_path=directory / "current_state.md",
        current_state_json_path=directory / "current_state.json",
        pacing=custom_pacing,
        has_custom_profile=has_custom_profile,
        tuning_overrides=tuning_overrides,
        hud_regions_json_path=hud_regions_json_path,
        has_hud_regions=bool(hud_regions),
        hud_regions=hud_regions,
    )


class StateSource(StrEnum):
    """Authority-ordered sources that can write into ``MatchState``.

    Each member is both a plain ``str`` (serializes directly to JSON and
    Markdown as ``"vision"``, ``"decision"``, ``"ocr"``, ``"bootstrap"``,
    ``"log"``) and carries an integer ``priority`` (higher authority wins on
    conflict).
    """

    priority: int

    def __new__(cls, value: str, priority: int) -> StateSource:
        member = str.__new__(cls, value)
        member._value_ = value
        member.priority = priority
        return member

    VISION = ("vision", 1)
    DECISION = ("decision", 2)
    OCR = ("ocr", 3)
    BOOTSTRAP = ("bootstrap", 4)
    LOG = ("log", 5)


def _values_equal(first_value: Any, second_value: Any) -> bool:
    """Compare two field values without conflating ``bool`` with ``int`` (``True == 1``)."""
    if isinstance(first_value, bool) != isinstance(second_value, bool):
        return False
    return bool(first_value == second_value)


def _truncate_notes(raw_markdown: str, max_chars: int) -> str:
    """Normalize line endings/whitespace and cap notes at ``max_chars`` characters.

    When truncation is required, prefers breaking on a nearby newline so bullet
    lists do not end abruptly mid-line unless no clean break is close.
    """
    if isinstance(max_chars, bool) or max_chars <= 0:
        raise ValueError(f"max_notes_chars must be a positive integer (got {max_chars!r}).")

    cleaned = raw_markdown.replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(cleaned) <= max_chars:
        return cleaned
    if max_chars <= len(_TRUNCATION_SUFFIX):
        return cleaned[:max_chars]

    budget = max_chars - len(_TRUNCATION_SUFFIX)
    prefix = cleaned[:budget]
    last_newline = prefix.rfind("\n")
    if last_newline >= int(budget * 0.7):
        prefix = prefix[:last_newline]
    return prefix.rstrip() + _TRUNCATION_SUFFIX


def _age_seconds(updated_at: float, now_monotonic: float) -> int:
    """Return non-negative whole seconds elapsed since ``updated_at``."""
    return max(0, round(now_monotonic - updated_at))


def _format_iso_timestamp(epoch_seconds: float | None) -> str | None:
    """Convert UNIX epoch seconds into a local-timezone ISO-8601 string."""
    if epoch_seconds is None:
        return None
    return (
        datetime.fromtimestamp(epoch_seconds, tz=timezone.utc)
        .astimezone()
        .isoformat(timespec="seconds")
    )


def _format_inline_value(value: Any) -> str:
    """Format one structured field value cleanly for single-line Markdown."""
    if value is None:
        text = "null"
    elif isinstance(value, (dict, list)):
        text = json.dumps(value, ensure_ascii=False)
    else:
        text = str(value)
    return text.replace("\r\n", " ").replace("\n", " ").replace("`", "'")


@dataclass(frozen=True)
class StateField:
    """One immutable observation stored in ``MatchState.structured_fields``."""

    value: Any
    label: str
    source: StateSource
    updated_at: float
    updated_at_epoch: float
    frame_sequence: int
    confidence: float | None = None
    previous_value: Any = None
    has_previous_value: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "source", StateSource(self.source))
        if self.frame_sequence < 0:
            raise ValueError(
                f"frame_sequence must be non-negative (got {self.frame_sequence!r})."
            )
        if self.confidence is not None:
            _validate_unit_interval(self.confidence, parameter_name="confidence")


@dataclass
class MatchState:
    """Live per-match state combining cross-game structured fields and notes.

    ``structured_fields`` holds dynamic key-value observations without
    hardcoding any game-specific schema. Higher-authority sources (``log``,
    ``ocr``) are protected from accidental overwrites by lower-authority
    sources (``decision``, ``vision``).
    """

    game_slug: str = DEFAULT_GAME_SLUG
    structured_fields: dict[str, StateField] = field(default_factory=dict)
    notes_markdown: str = ""
    notes_updated_at: float | None = None
    notes_updated_at_epoch: float | None = None
    notes_frame_sequence: int | None = None
    max_notes_chars: int = DEFAULT_MAX_NOTES_CHARS

    def __post_init__(self) -> None:
        self.game_slug = slugify_game_name(self.game_slug)
        if isinstance(self.max_notes_chars, bool) or self.max_notes_chars <= 0:
            raise ValueError(
                f"max_notes_chars must be a positive integer (got {self.max_notes_chars!r})."
            )
        if self.notes_frame_sequence is not None and self.notes_frame_sequence < 0:
            raise ValueError(
                f"notes_frame_sequence must be non-negative (got {self.notes_frame_sequence!r})."
            )
        if self.notes_markdown:
            self.notes_markdown = _truncate_notes(
                self.notes_markdown, self.max_notes_chars
            )

    def get_field(self, field_name: str) -> StateField | None:
        """Return the stored ``StateField`` for ``field_name``, or ``None``."""
        return self.structured_fields.get(field_name.strip())

    def set_field(
        self,
        field_name: str,
        value: Any,
        *,
        source: StateSource,
        frame_sequence: int,
        label: str | None = None,
        confidence: float | None = None,
        min_confidence: float | None = None,
        updated_at: float | None = None,
        updated_at_epoch: float | None = None,
        force: bool = False,
    ) -> bool:
        """Write or update one structured field subject to confidence and source rules.

        Returns ``True`` if the field was written, or ``False`` if rejected by
        ``min_confidence`` or by an existing higher-priority source.
        """
        normalized_name = field_name.strip()
        if not normalized_name:
            raise ValueError("field_name must not be empty.")
        resolved_source = StateSource(source)
        if frame_sequence < 0:
            raise ValueError(
                f"frame_sequence must be non-negative (got {frame_sequence!r})."
            )
        if confidence is not None:
            _validate_unit_interval(confidence, parameter_name="confidence")
        if min_confidence is not None:
            _validate_unit_interval(min_confidence, parameter_name="min_confidence")
            if confidence is None or confidence < min_confidence:
                return False

        existing = self.structured_fields.get(normalized_name)
        if existing is not None and not force:
            if resolved_source.priority < existing.source.priority:
                return False

        resolved_label = (
            label.strip()
            if label is not None and label.strip()
            else (existing.label if existing is not None else normalized_name)
        )

        has_previous_value = False
        previous_value: Any = None
        if existing is not None and not _values_equal(existing.value, value):
            has_previous_value = True
            previous_value = existing.value

        monotonic_now = time.monotonic() if updated_at is None else updated_at
        epoch_now = time.time() if updated_at_epoch is None else updated_at_epoch

        self.structured_fields[normalized_name] = StateField(
            value=value,
            label=resolved_label,
            source=resolved_source,
            updated_at=monotonic_now,
            updated_at_epoch=epoch_now,
            frame_sequence=frame_sequence,
            confidence=confidence,
            previous_value=previous_value,
            has_previous_value=has_previous_value,
        )
        return True

    def clear_fields_by_source(
        self,
        source: StateSource,
        *,
        keep_fields: Collection[str] = (),
    ) -> list[str]:
        """Remove stored fields originating from ``source`` except those in ``keep_fields``.

        Returns the list of removed field names in insertion order.
        """
        resolved_source = StateSource(source)
        preserved = {field_name.strip() for field_name in keep_fields if field_name.strip()}
        removed_fields = [
            field_name
            for field_name, record in self.structured_fields.items()
            if record.source is resolved_source and field_name not in preserved
        ]
        for field_name in removed_fields:
            del self.structured_fields[field_name]
        return removed_fields

    def update_notes(
        self,
        markdown: str,
        *,
        frame_sequence: int,
        updated_at: float | None = None,
        updated_at_epoch: float | None = None,
    ) -> str:
        """Overwrite ``notes_markdown`` with a normalized, length-capped snapshot.

        Notes are replaced as a whole (never appended) so stale visual details
        cannot accumulate over a long match, and ``structured_fields`` remain
        untouched. Returns the stored text.
        """
        if frame_sequence < 0:
            raise ValueError(
                f"frame_sequence must be non-negative (got {frame_sequence!r})."
            )
        normalized = _truncate_notes(markdown, self.max_notes_chars)
        self.notes_markdown = normalized
        self.notes_frame_sequence = frame_sequence
        self.notes_updated_at = time.monotonic() if updated_at is None else updated_at
        self.notes_updated_at_epoch = (
            time.time() if updated_at_epoch is None else updated_at_epoch
        )
        return normalized

    def render_context_markdown(self, *, now_monotonic: float | None = None) -> str:
        """Render both state layers into one anti-anchoring Markdown context view."""
        current_monotonic = time.monotonic() if now_monotonic is None else now_monotonic

        lines: list[str] = [
            f"# Current Match State (`{self.game_slug}`)",
            "",
            ANTI_ANCHORING_NOTICE,
            "",
            "## Structured State",
        ]

        if not self.structured_fields:
            lines.append("_No structured fields recorded yet._")
        else:
            for field_name, record in self.structured_fields.items():
                value_text = _format_inline_value(record.value)
                change_suffix = ""
                if record.has_previous_value:
                    previous_text = _format_inline_value(record.previous_value)
                    change_suffix = f" (was `{previous_text}`)"

                metadata_parts: list[str] = [f"source: {record.source}"]
                if record.confidence is not None:
                    metadata_parts.append(f"conf: {record.confidence:.2f}")
                metadata_parts.append(
                    f"updated {_age_seconds(record.updated_at, current_monotonic)}s ago"
                )
                metadata_parts.append(f"frame #{record.frame_sequence}")

                lines.append(
                    f"- **{record.label}** (`{field_name}`): `{value_text}`"
                    f"{change_suffix} [{', '.join(metadata_parts)}]"
                )

        lines.extend(["", "## Visual Situation Notes"])
        if not self.notes_markdown:
            lines.append("_No visual notes recorded yet._")
        else:
            if (
                self.notes_updated_at is not None
                and self.notes_frame_sequence is not None
            ):
                age_value = _age_seconds(self.notes_updated_at, current_monotonic)
                lines.append(
                    f"_Updated {age_value}s ago (frame #{self.notes_frame_sequence})_"
                )
            lines.append(self.notes_markdown)

        return "\n".join(lines) + "\n"

    def to_dict(self, *, now_monotonic: float | None = None) -> dict[str, Any]:
        """Return a JSON-serializable snapshot of this match state."""
        current_monotonic = time.monotonic() if now_monotonic is None else now_monotonic

        serialized_fields: dict[str, dict[str, Any]] = {}
        for field_name, record in self.structured_fields.items():
            serialized_fields[field_name] = {
                "value": record.value,
                "label": record.label,
                "source": record.source,
                "priority": record.source.priority,
                "frame_sequence": record.frame_sequence,
                "confidence": record.confidence,
                "updated_at_epoch": record.updated_at_epoch,
                "updated_at_iso": _format_iso_timestamp(record.updated_at_epoch),
                "age_seconds": _age_seconds(record.updated_at, current_monotonic),
                "has_previous_value": record.has_previous_value,
                "previous_value": record.previous_value,
            }

        notes_age_seconds = (
            _age_seconds(self.notes_updated_at, current_monotonic)
            if self.notes_updated_at is not None
            else None
        )

        return {
            "game_slug": self.game_slug,
            "max_notes_chars": self.max_notes_chars,
            "structured_fields": serialized_fields,
            "notes": {
                "markdown": self.notes_markdown,
                "frame_sequence": self.notes_frame_sequence,
                "updated_at_epoch": self.notes_updated_at_epoch,
                "updated_at_iso": _format_iso_timestamp(self.notes_updated_at_epoch),
                "age_seconds": notes_age_seconds,
            },
        }


def atomic_write_text(target_path: Path, content: str) -> None:
    """Atomically write UTF-8 ``content`` to ``target_path`` via a sibling temp file.

    Writing to a temporary file in the same directory and replacing via
    ``os.replace`` prevents external readers (such as VS Code or a future UI)
    from observing partially written files. Retries briefly on Windows
    ``PermissionError`` in case a file watcher momentarily holds a read handle.
    """
    target_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=target_path.parent,
            prefix=f".{target_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
            temporary_file.write(content)
            temporary_file.flush()

        for attempt in range(_ATOMIC_REPLACE_RETRIES):
            try:
                os.replace(temporary_path, target_path)
                temporary_path = None
                return
            except PermissionError:
                if attempt + 1 >= _ATOMIC_REPLACE_RETRIES:
                    raise
                time.sleep(_ATOMIC_REPLACE_RETRY_DELAY_SECONDS)
    finally:
        if temporary_path is not None:
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError:
                pass


def save_match_state(
    match_state: MatchState,
    profile: GameProfile,
    *,
    now_monotonic: float | None = None,
) -> tuple[Path, Path]:
    """Atomically persist ``current_state.md`` and ``current_state.json`` for ``profile``."""
    current_monotonic = time.monotonic() if now_monotonic is None else now_monotonic

    markdown_text = match_state.render_context_markdown(
        now_monotonic=current_monotonic
    )
    json_payload = match_state.to_dict(now_monotonic=current_monotonic)
    json_text = json.dumps(json_payload, ensure_ascii=False, indent=2) + "\n"

    atomic_write_text(profile.current_state_markdown_path, markdown_text)
    atomic_write_text(profile.current_state_json_path, json_text)
    return profile.current_state_markdown_path, profile.current_state_json_path
