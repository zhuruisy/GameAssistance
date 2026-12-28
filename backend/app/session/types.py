"""Contracts, configuration, snapshot, events, and optional engine protocols.

This module defines the pure data types shared across the Watch Loop package
and its downstream consumers (CLI, future FastAPI UI, future TTS):

- ``SessionStatus``, ``ModelRoute``, and ``ReplyOrigin`` (``StrEnum``)
- ``SessionConfig``, ``DecisionOutcome``, ``SessionSnapshot``, and ``UserAskOutcome``
- The 10 immutable ``SessionEvent`` dataclasses
- ``DecisionCapable`` runtime-checkable protocol for engines with ``decide()``
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal, Protocol, get_args, runtime_checkable

from app.config import DEFAULT_APP_LANGUAGE, AppLanguage, GeminiResolution
from app.encode import DEFAULT_MAX_SIDE, DEFAULT_QUALITY
from app.engines.base import ReplyResult, StructuredJsonCapable, Tier, Turn
from app.state import DEFAULT_GAME_SLUG, DEFAULT_MAX_NOTES_CHARS, GAMES_DIR, PacingMode

_VALID_MEDIA_RESOLUTIONS = frozenset(get_args(GeminiResolution))
_VALID_APP_LANGUAGES = frozenset(get_args(AppLanguage))

ReplyPhaseKind = Literal[
    "capturing_frame",
    "escalating_video",
    "routing",
    "thinking",
    "reasoning",
    "synthesizing",
    "streaming_text",
]
VALID_REPLY_PHASES: frozenset[str] = frozenset(get_args(ReplyPhaseKind))


class SessionStatus(StrEnum):
    """Lifecycle states of a ``WatchSession``."""

    IDLE = "idle"
    RUNNING = "running"
    PAUSED = "paused"
    STOPPING = "stopping"
    STOPPED = "stopped"


class ModelRoute(StrEnum):
    """Output route selected for one Watch Loop tick."""

    NONE_SILENT = "none_silent"
    FAST_COMPANION = "fast_companion"
    TACTICAL_ADVICE = "tactical_advice"
    STRONG_ADVICE = "strong_advice"

    @property
    def target_tier(self) -> Tier | None:
        """Map this route to the provider-neutral engine ``Tier``, or ``None`` if silent."""
        if self is ModelRoute.FAST_COMPANION:
            return "fast"
        if self is ModelRoute.TACTICAL_ADVICE:
            return "medium"
        if self is ModelRoute.STRONG_ADVICE:
            return "strong"
        return None


class ReplyOrigin(StrEnum):
    """Whether a spoken reply was triggered by a heartbeat tick, direct ask, or outer agent."""

    PROACTIVE = "proactive"
    USER_ASK = "user_ask"
    AGENT_CHAT = "agent_chat"


class VideoEscalationMode(StrEnum):
    """How ``WatchSession`` attaches temporal context when ``needs_video`` triggers."""

    OFF = "off"
    DUAL_FRAME = "dual_frame"
    MP4 = "mp4"


@dataclass(frozen=True)
class PacingPreset:
    """Curated gating, cooldown, confidence, and notes-budget defaults for one tempo."""

    min_reply_interval_seconds: float
    min_tactical_reply_interval_seconds: float
    min_strong_reply_interval_seconds: float
    fast_route_min_confidence: float
    tactical_route_min_confidence: float
    strong_route_min_confidence: float
    min_state_update_interval_seconds: float
    state_update_min_confidence: float
    max_notes_chars: int


PACING_PRESETS: dict[PacingMode, PacingPreset] = {
    PacingMode.FAST: PacingPreset(
        min_reply_interval_seconds=18.0,
        min_tactical_reply_interval_seconds=75.0,
        min_strong_reply_interval_seconds=90.0,
        fast_route_min_confidence=0.72,
        tactical_route_min_confidence=0.58,
        strong_route_min_confidence=0.36,
        min_state_update_interval_seconds=45.0,
        state_update_min_confidence=0.75,
        max_notes_chars=550,
    ),
    PacingMode.BALANCED: PacingPreset(
        min_reply_interval_seconds=15.0,
        min_tactical_reply_interval_seconds=60.0,
        min_strong_reply_interval_seconds=75.0,
        fast_route_min_confidence=0.66,
        tactical_route_min_confidence=0.56,
        strong_route_min_confidence=0.34,
        min_state_update_interval_seconds=35.0,
        state_update_min_confidence=0.75,
        max_notes_chars=DEFAULT_MAX_NOTES_CHARS,
    ),
    PacingMode.STRATEGY: PacingPreset(
        min_reply_interval_seconds=12.0,
        min_tactical_reply_interval_seconds=20.0,
        min_strong_reply_interval_seconds=35.0,
        fast_route_min_confidence=0.60,
        tactical_route_min_confidence=0.45,
        strong_route_min_confidence=0.32,
        min_state_update_interval_seconds=35.0,
        state_update_min_confidence=0.70,
        max_notes_chars=650,
    ),
}


def _validate_positive_finite(value: float, *, parameter_name: str) -> None:
    if isinstance(value, bool) or not math.isfinite(value) or value <= 0:
        raise ValueError(
            f"{parameter_name} must be finite and positive (got {value!r})."
        )


def _validate_non_negative_finite(value: float, *, parameter_name: str) -> None:
    if isinstance(value, bool) or not math.isfinite(value) or value < 0:
        raise ValueError(
            f"{parameter_name} must be finite and non-negative (got {value!r})."
        )


def _validate_unit_interval(value: float, *, parameter_name: str) -> None:
    if isinstance(value, bool) or not math.isfinite(value) or not (0.0 <= value <= 1.0):
        raise ValueError(
            f"{parameter_name} must be a finite number between 0.0 and 1.0 (got {value!r})."
        )


def _validate_int_bounds(
    value: int, *, parameter_name: str, minimum: int, maximum: int | None = None
) -> None:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{parameter_name} must be an integer (got {value!r}).")
    if value < minimum or (maximum is not None and value > maximum):
        if maximum is None:
            raise ValueError(
                f"{parameter_name} must be at least {minimum} (got {value!r})."
            )
        raise ValueError(
            f"{parameter_name} must be between {minimum} and {maximum} (got {value!r})."
        )


@dataclass(frozen=True)
class SessionConfig:
    """Immutable configuration for one ``WatchSession`` run."""

    game_name: str = DEFAULT_GAME_SLUG
    games_directory: Path = GAMES_DIR
    reply_language: AppLanguage = DEFAULT_APP_LANGUAGE
    pacing_mode: PacingMode = PacingMode.BALANCED
    interval_seconds: float = 5.0
    min_reply_interval_seconds: float = 15.0
    min_tactical_reply_interval_seconds: float = 60.0
    min_strong_reply_interval_seconds: float = 75.0
    max_history_turns: int = 8
    max_notes_chars: int = DEFAULT_MAX_NOTES_CHARS
    jpeg_max_side: int = DEFAULT_MAX_SIDE
    jpeg_quality: int = DEFAULT_QUALITY
    decision_resolution: GeminiResolution = "medium"
    decision_min_confidence: float = 0.70
    enable_motion_gate: bool = True
    motion_pixel_delta_threshold: int = 12
    motion_min_changed_pixel_ratio: float = 0.025
    max_motion_skip_seconds: float = 30.0
    require_notable_event: bool = True
    notable_event_override_confidence: float = 0.85
    fast_route_min_confidence: float = 0.66
    tactical_route_min_confidence: float = 0.56
    strong_route_min_confidence: float = 0.34
    min_state_update_interval_seconds: float = 35.0
    state_update_min_confidence: float = 0.75
    video_escalation_mode: VideoEscalationMode = VideoEscalationMode.DUAL_FRAME
    video_escalation_fast_only: bool = True
    video_window_seconds: float = 6.0
    video_min_confidence: float = 0.75
    video_min_frame_gap_seconds: float = 1.5
    enable_decision: bool = True
    enable_reply: bool = True
    enable_state_updates: bool = True
    state_update_timeout_seconds: float = 15.0
    event_queue_maxsize: int = 256
    enable_match_bootstrap: bool = True
    bootstrap_min_gameplay_confidence: float = 0.80
    bootstrap_min_field_confidence: float = 0.75
    bootstrap_retry_cooldown_seconds: float = 60.0
    bootstrap_timeout_seconds: float = 25.0
    bootstrap_reset_inactive_seconds: float = 150.0
    enable_hud_ocr: bool = True
    enable_auto_hud_ocr_calibration: bool = True
    auto_hud_ocr_calibration_timeout_seconds: float = 30.0

    @classmethod
    def for_pacing(
        cls,
        pacing_mode: PacingMode | str,
        **overrides: Any,
    ) -> SessionConfig:
        """Build a ``SessionConfig`` pre-populated with ``pacing_mode`` defaults."""
        resolved_mode = PacingMode(pacing_mode)
        preset = PACING_PRESETS[resolved_mode]
        parameters: dict[str, Any] = {
            "pacing_mode": resolved_mode,
            "min_reply_interval_seconds": preset.min_reply_interval_seconds,
            "min_tactical_reply_interval_seconds": preset.min_tactical_reply_interval_seconds,
            "min_strong_reply_interval_seconds": preset.min_strong_reply_interval_seconds,
            "fast_route_min_confidence": preset.fast_route_min_confidence,
            "tactical_route_min_confidence": preset.tactical_route_min_confidence,
            "strong_route_min_confidence": preset.strong_route_min_confidence,
            "min_state_update_interval_seconds": preset.min_state_update_interval_seconds,
            "state_update_min_confidence": preset.state_update_min_confidence,
            "max_notes_chars": preset.max_notes_chars,
        }
        parameters.update(overrides)
        return cls(**parameters)

    def __post_init__(self) -> None:
        object.__setattr__(self, "pacing_mode", PacingMode(self.pacing_mode))
        object.__setattr__(
            self,
            "video_escalation_mode",
            VideoEscalationMode(self.video_escalation_mode),
        )
        _validate_positive_finite(
            self.interval_seconds, parameter_name="interval_seconds"
        )
        _validate_non_negative_finite(
            self.min_reply_interval_seconds,
            parameter_name="min_reply_interval_seconds",
        )
        _validate_non_negative_finite(
            self.min_tactical_reply_interval_seconds,
            parameter_name="min_tactical_reply_interval_seconds",
        )
        _validate_non_negative_finite(
            self.min_strong_reply_interval_seconds,
            parameter_name="min_strong_reply_interval_seconds",
        )
        _validate_int_bounds(
            self.max_history_turns, parameter_name="max_history_turns", minimum=0
        )
        _validate_int_bounds(
            self.max_notes_chars, parameter_name="max_notes_chars", minimum=1
        )
        _validate_int_bounds(
            self.jpeg_max_side, parameter_name="jpeg_max_side", minimum=1
        )
        _validate_int_bounds(
            self.jpeg_quality, parameter_name="jpeg_quality", minimum=1, maximum=100
        )
        if self.reply_language not in _VALID_APP_LANGUAGES:
            raise ValueError(
                f"reply_language must be one of {sorted(_VALID_APP_LANGUAGES)} "
                f"(got {self.reply_language!r})."
            )
        if self.decision_resolution not in _VALID_MEDIA_RESOLUTIONS:
            raise ValueError(
                f"decision_resolution must be one of {sorted(_VALID_MEDIA_RESOLUTIONS)} "
                f"(got {self.decision_resolution!r})."
            )
        _validate_unit_interval(
            self.decision_min_confidence, parameter_name="decision_min_confidence"
        )
        _validate_int_bounds(
            self.motion_pixel_delta_threshold,
            parameter_name="motion_pixel_delta_threshold",
            minimum=1,
            maximum=255,
        )
        _validate_unit_interval(
            self.motion_min_changed_pixel_ratio,
            parameter_name="motion_min_changed_pixel_ratio",
        )
        _validate_non_negative_finite(
            self.max_motion_skip_seconds, parameter_name="max_motion_skip_seconds"
        )
        _validate_unit_interval(
            self.notable_event_override_confidence,
            parameter_name="notable_event_override_confidence",
        )
        _validate_unit_interval(
            self.fast_route_min_confidence,
            parameter_name="fast_route_min_confidence",
        )
        _validate_unit_interval(
            self.tactical_route_min_confidence,
            parameter_name="tactical_route_min_confidence",
        )
        _validate_unit_interval(
            self.strong_route_min_confidence,
            parameter_name="strong_route_min_confidence",
        )
        _validate_non_negative_finite(
            self.min_state_update_interval_seconds,
            parameter_name="min_state_update_interval_seconds",
        )
        _validate_unit_interval(
            self.state_update_min_confidence,
            parameter_name="state_update_min_confidence",
        )
        _validate_positive_finite(
            self.video_window_seconds, parameter_name="video_window_seconds"
        )
        _validate_unit_interval(
            self.video_min_confidence, parameter_name="video_min_confidence"
        )
        _validate_non_negative_finite(
            self.video_min_frame_gap_seconds,
            parameter_name="video_min_frame_gap_seconds",
        )
        _validate_positive_finite(
            self.state_update_timeout_seconds,
            parameter_name="state_update_timeout_seconds",
        )
        _validate_int_bounds(
            self.event_queue_maxsize, parameter_name="event_queue_maxsize", minimum=1
        )
        _validate_unit_interval(
            self.bootstrap_min_gameplay_confidence,
            parameter_name="bootstrap_min_gameplay_confidence",
        )
        _validate_unit_interval(
            self.bootstrap_min_field_confidence,
            parameter_name="bootstrap_min_field_confidence",
        )
        _validate_non_negative_finite(
            self.bootstrap_retry_cooldown_seconds,
            parameter_name="bootstrap_retry_cooldown_seconds",
        )
        _validate_positive_finite(
            self.bootstrap_timeout_seconds,
            parameter_name="bootstrap_timeout_seconds",
        )
        _validate_non_negative_finite(
            self.bootstrap_reset_inactive_seconds,
            parameter_name="bootstrap_reset_inactive_seconds",
        )
        _validate_positive_finite(
            self.auto_hud_ocr_calibration_timeout_seconds,
            parameter_name="auto_hud_ocr_calibration_timeout_seconds",
        )


@dataclass(frozen=True)
class DecisionOutcome:
    """Normalized, provider-neutral decision evaluated for one Watch Loop tick."""

    gameplay_active: bool
    gameplay_active_confidence: float
    notable_event: bool
    notable_event_confidence: float
    needs_state_update: bool
    needs_state_update_confidence: float
    model_route: ModelRoute
    model_route_confidence: float
    needs_video: bool
    needs_video_confidence: float
    latency_seconds: float
    input_tokens: int = 0
    image_tokens: int = 0
    used_decision_api: bool = True
    model_route_probabilities: tuple[tuple[ModelRoute, float], ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "model_route", ModelRoute(self.model_route))
        normalized_probabilities: list[tuple[ModelRoute, float]] = []
        for raw_route, raw_probability in self.model_route_probabilities:
            resolved_route = ModelRoute(raw_route)
            _validate_unit_interval(
                raw_probability,
                parameter_name=f"model_route_probabilities[{resolved_route.value}]",
            )
            normalized_probabilities.append((resolved_route, float(raw_probability)))
        object.__setattr__(
            self,
            "model_route_probabilities",
            tuple(normalized_probabilities),
        )
        _validate_unit_interval(
            self.gameplay_active_confidence,
            parameter_name="gameplay_active_confidence",
        )
        _validate_unit_interval(
            self.notable_event_confidence, parameter_name="notable_event_confidence"
        )
        _validate_unit_interval(
            self.needs_state_update_confidence,
            parameter_name="needs_state_update_confidence",
        )
        _validate_unit_interval(
            self.model_route_confidence, parameter_name="model_route_confidence"
        )
        _validate_unit_interval(
            self.needs_video_confidence, parameter_name="needs_video_confidence"
        )
        _validate_non_negative_finite(
            self.latency_seconds, parameter_name="latency_seconds"
        )
        _validate_int_bounds(
            self.input_tokens, parameter_name="input_tokens", minimum=0
        )
        _validate_int_bounds(
            self.image_tokens, parameter_name="image_tokens", minimum=0
        )

    def route_probability(self, route: ModelRoute) -> float | None:
        """Return calibrated probability for ``route``, or ``None`` if unavailable."""
        for stored_route, probability in self.model_route_probabilities:
            if stored_route is route:
                return probability
        return None

    def cumulative_route_confidence(self, target_route: ModelRoute) -> float:
        """Return cumulative probability of routes at least as strong as ``target_route``.

        In a 4-way softmax choice, adjacent advice tiers (``strong_advice`` and
        ``tactical_advice``) frequently split probability mass (for example
        ``0.44`` and ``0.38``). Evaluating cumulative probability prevents a
        cascaded downgrade from over-silencing frames where the model is highly
        confident it should advise or speak:

        - ``STRONG_ADVICE`` -> ``P(strong)``
        - ``TACTICAL_ADVICE`` -> ``P(strong) + P(tactical)``
        - ``FAST_COMPANION`` -> ``P(strong) + P(tactical) + P(fast)``

        Falls back to top-1 ``model_route_confidence`` when full probabilities
        were not supplied by the engine or test fake.
        """
        if not self.model_route_probabilities:
            return self.model_route_confidence
        probability_map = dict(self.model_route_probabilities)
        if target_route is ModelRoute.STRONG_ADVICE:
            total = probability_map.get(ModelRoute.STRONG_ADVICE, 0.0)
        elif target_route is ModelRoute.TACTICAL_ADVICE:
            total = probability_map.get(
                ModelRoute.STRONG_ADVICE, 0.0
            ) + probability_map.get(ModelRoute.TACTICAL_ADVICE, 0.0)
        elif target_route is ModelRoute.FAST_COMPANION:
            total = (
                probability_map.get(ModelRoute.STRONG_ADVICE, 0.0)
                + probability_map.get(ModelRoute.TACTICAL_ADVICE, 0.0)
                + probability_map.get(ModelRoute.FAST_COMPANION, 0.0)
            )
        else:
            total = probability_map.get(ModelRoute.NONE_SILENT, 0.0)
        return min(1.0, max(0.0, total))


@dataclass(frozen=True)
class SessionSnapshot:
    """Immutable runtime and match-state snapshot returned by ``WatchSession.snapshot()``."""

    status: SessionStatus
    game_slug: str
    started_at_epoch: float | None
    ticks_completed: int
    ticks_skipped: int
    decisions_made: int
    replies_completed: int
    replies_cancelled: int
    state_updates_completed: int
    errors_count: int
    last_frame_sequence: int | None
    last_reply_age_seconds: float | None
    last_decision: DecisionOutcome | None
    recent_turns: tuple[Turn, ...]
    match_state: dict[str, Any]
    context_markdown: str
    motion_ticks_skipped: int = 0
    routes_downgraded: int = 0
    video_escalations: int = 0
    pacing_mode: PacingMode = PacingMode.BALANCED
    bootstrap_completed: bool = False


# ---------------------------------------------------------------------------
# Unified async event stream types (consumed by cli.py, future FastAPI & TTS)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SessionStatusEvent:
    """Emitted when session lifecycle status transitions."""

    status: SessionStatus
    reason: str
    timestamp_epoch: float


@dataclass(frozen=True)
class TickSkippedEvent:
    """Emitted when one heartbeat tick is skipped before calling any model."""

    reason: str
    frame_sequence: int | None
    timestamp_epoch: float


@dataclass(frozen=True)
class DecisionEvent:
    """Emitted after one tick's routing decision is evaluated."""

    frame_sequence: int
    outcome: DecisionOutcome
    timestamp_epoch: float
    effective_route: ModelRoute | None = None
    route_reason: str = ""
    frame_captured_at_monotonic: float | None = None
    frame_age_at_decision_seconds: float | None = None
    context_notes_markdown: str = ""


@dataclass(frozen=True)
class StateUpdatedEvent:
    """Emitted after match state notes or structured anchors are updated and persisted."""

    frame_sequence: int
    notes_markdown: str
    markdown_path: Path
    latency_seconds: float
    input_tokens: int
    output_tokens: int
    timestamp_epoch: float
    match_state: dict[str, Any] | None = None


@dataclass(frozen=True)
class UserQuestionEvent:
    """Emitted immediately when a user question or chat turn is accepted."""

    question_id: int
    text: str
    tier: Tier | Literal["agent"]
    frame_sequence: int | None
    timestamp_epoch: float
    input_source: Literal["text", "voice"] = "text"


@dataclass(frozen=True)
class UserAskOutcome:
    """Outcome of one preemptive in-game user question."""

    question_id: int
    reply_id: int
    frame_sequence: int
    tier: Tier
    cancelled: bool
    result: ReplyResult | None


@dataclass(frozen=True)
class ReplyStartedEvent:
    """Emitted right before streaming a companion, strategy, user-ask, or outer-agent reply."""

    reply_id: int
    route: ModelRoute
    tier: Tier | Literal["agent"]
    frame_sequence: int
    timestamp_epoch: float
    scene_age_at_start_seconds: float | None = None
    media_count: int = 1
    used_video_escalation: bool = False
    origin: ReplyOrigin = ReplyOrigin.PROACTIVE
    question_id: int | None = None


@dataclass(frozen=True)
class ReplyTextDeltaEvent:
    """Emitted for each streamed text chunk of an active reply."""

    reply_id: int
    text: str


@dataclass(frozen=True)
class ReplyPhaseEvent:
    """Emitted strictly on deduplicated execution phase transitions for one reply."""

    reply_id: int
    phase: ReplyPhaseKind
    timestamp_epoch: float
    question_id: int | None = None
    detail: str = ""

    def __post_init__(self) -> None:
        _validate_int_bounds(self.reply_id, parameter_name="reply_id", minimum=1)
        if self.question_id is not None:
            _validate_int_bounds(
                self.question_id, parameter_name="question_id", minimum=1
            )
        if self.phase not in VALID_REPLY_PHASES:
            raise ValueError(
                f"phase must be one of {sorted(VALID_REPLY_PHASES)} (got {self.phase!r})."
            )
        if isinstance(self.timestamp_epoch, bool) or not math.isfinite(
            self.timestamp_epoch
        ):
            raise ValueError(
                f"timestamp_epoch must be finite (got {self.timestamp_epoch!r})."
            )


@dataclass(frozen=True)
class ReplyCompletedEvent:
    """Emitted once an active reply finishes streaming completely."""

    reply_id: int
    route: ModelRoute
    tier: Tier | Literal["agent"]
    frame_sequence: int
    result: ReplyResult
    timestamp_epoch: float
    scene_age_at_start_seconds: float | None = None
    scene_to_first_text_seconds: float | None = None
    scene_to_done_seconds: float | None = None
    context_notes_markdown: str = ""
    media_count: int = 1
    used_video_escalation: bool = False
    origin: ReplyOrigin = ReplyOrigin.PROACTIVE
    question_id: int | None = None


@dataclass(frozen=True)
class ReplyCancelledEvent:
    """Emitted when ``cancel_reply()`` interrupts an in-flight reply stream."""

    reply_id: int
    partial_text: str
    timestamp_epoch: float


@dataclass(frozen=True)
class SessionErrorEvent:
    """Emitted when a stage fails without terminating the Watch Loop."""

    stage: str
    message: str
    recoverable: bool
    timestamp_epoch: float


SessionEvent = (
    SessionStatusEvent
    | TickSkippedEvent
    | DecisionEvent
    | StateUpdatedEvent
    | UserQuestionEvent
    | ReplyStartedEvent
    | ReplyPhaseEvent
    | ReplyTextDeltaEvent
    | ReplyCompletedEvent
    | ReplyCancelledEvent
    | SessionErrorEvent
)


@runtime_checkable
class DecisionCapable(Protocol):
    """Optional capability implemented by engines with a parallel Decisions API."""

    async def decide(
        self,
        *,
        text: str,
        questions: Mapping[str, Any],
        images: Sequence[bytes] = (),
        mime_type: str = "image/jpeg",
        resolution: GeminiResolution = "medium",
    ) -> Any:
        """Evaluate closed-set questions on the provided text and media."""
        ...
