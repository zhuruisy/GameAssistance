"""Contracts, configuration, snapshot, events, and optional engine protocols.

This module defines the pure data types shared across the Watch Loop package
and its downstream consumers (CLI, future FastAPI UI, future TTS):

- ``SessionStatus`` and ``ModelRoute`` (``StrEnum``)
- ``SessionConfig``, ``DecisionOutcome``, and ``SessionSnapshot``
- The 9 immutable ``SessionEvent`` dataclasses
- ``DecisionCapable`` runtime-checkable protocol for engines with ``decide()``
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol, get_args, runtime_checkable

from app.config import GeminiResolution
from app.encode import DEFAULT_MAX_SIDE, DEFAULT_QUALITY
from app.engines.base import ReplyResult, Tier, Turn
from app.state import DEFAULT_GAME_SLUG, DEFAULT_MAX_NOTES_CHARS, GAMES_DIR

_VALID_MEDIA_RESOLUTIONS = frozenset(get_args(GeminiResolution))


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
    STRONG_ADVICE = "strong_advice"

    @property
    def target_tier(self) -> Tier | None:
        """Map this route to the provider-neutral engine ``Tier``, or ``None`` if silent."""
        if self is ModelRoute.FAST_COMPANION:
            return "fast"
        if self is ModelRoute.STRONG_ADVICE:
            return "strong"
        return None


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
    interval_seconds: float = 5.0
    min_reply_interval_seconds: float = 12.0
    max_history_turns: int = 6
    max_notes_chars: int = DEFAULT_MAX_NOTES_CHARS
    jpeg_max_side: int = DEFAULT_MAX_SIDE
    jpeg_quality: int = DEFAULT_QUALITY
    decision_resolution: GeminiResolution = "medium"
    decision_min_confidence: float = 0.70
    enable_decision: bool = True
    enable_reply: bool = True
    enable_state_updates: bool = True
    state_update_timeout_seconds: float = 15.0
    event_queue_maxsize: int = 256

    def __post_init__(self) -> None:
        _validate_positive_finite(
            self.interval_seconds, parameter_name="interval_seconds"
        )
        _validate_non_negative_finite(
            self.min_reply_interval_seconds,
            parameter_name="min_reply_interval_seconds",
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
        if self.decision_resolution not in _VALID_MEDIA_RESOLUTIONS:
            raise ValueError(
                f"decision_resolution must be one of {sorted(_VALID_MEDIA_RESOLUTIONS)} "
                f"(got {self.decision_resolution!r})."
            )
        _validate_unit_interval(
            self.decision_min_confidence, parameter_name="decision_min_confidence"
        )
        _validate_positive_finite(
            self.state_update_timeout_seconds,
            parameter_name="state_update_timeout_seconds",
        )
        _validate_int_bounds(
            self.event_queue_maxsize, parameter_name="event_queue_maxsize", minimum=1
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

    def __post_init__(self) -> None:
        object.__setattr__(self, "model_route", ModelRoute(self.model_route))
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


@dataclass(frozen=True)
class StateUpdatedEvent:
    """Emitted after ``notes_markdown`` is refreshed and persisted atomically."""

    frame_sequence: int
    notes_markdown: str
    markdown_path: Path
    latency_seconds: float
    input_tokens: int
    output_tokens: int
    timestamp_epoch: float


@dataclass(frozen=True)
class ReplyStartedEvent:
    """Emitted right before streaming a companion or strategy reply."""

    reply_id: int
    route: ModelRoute
    tier: Tier
    frame_sequence: int
    timestamp_epoch: float


@dataclass(frozen=True)
class ReplyTextDeltaEvent:
    """Emitted for each streamed text chunk of an active reply."""

    reply_id: int
    text: str


@dataclass(frozen=True)
class ReplyCompletedEvent:
    """Emitted once an active reply finishes streaming completely."""

    reply_id: int
    route: ModelRoute
    tier: Tier
    frame_sequence: int
    result: ReplyResult
    timestamp_epoch: float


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
    | ReplyStartedEvent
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
