"""Outbound JSON event contracts and SSE wire framing for external UI clients.

This module intentionally does **not** import FastAPI, Starlette, or Uvicorn
(only ``app.api.routes`` and ``app.main`` depend on FastAPI). It converts internal
``WatchSession`` events, controller snapshots, and TTS status snapshots into
JSON-safe payloads and formats RFC/WHATWG-compliant Server-Sent Events (SSE)
text frames.
"""

from __future__ import annotations

import json
import math
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal, get_args

from app.engines.base import Turn
from app.session.types import (
    DecisionEvent,
    DecisionOutcome,
    ModelRoute,
    ReplyCancelledEvent,
    ReplyCompletedEvent,
    ReplyPhaseEvent,
    ReplyPhaseKind,
    ReplyStartedEvent,
    ReplyTextDeltaEvent,
    SessionErrorEvent,
    SessionEvent,
    SessionSnapshot,
    SessionStatus,
    SessionStatusEvent,
    StateUpdatedEvent,
    TickSkippedEvent,
    UserQuestionEvent,
    VALID_REPLY_PHASES,
)
from app.tts.base import TTSConfig, TTSStats

SSEEventType = Literal[
    "snapshot",
    "session_status",
    "tick_skipped",
    "decision",
    "user_message",
    "tool_activity",
    "reply_started",
    "reply_phase",
    "reply_delta",
    "reply_completed",
    "reply_cancelled",
    "state_updated",
    "tts_status",
    "voice_status",
    "settings_updated",
    "overlay_scene",
    "overlay_dismiss",
    "session_error",
]

KNOWN_SSE_EVENT_TYPES: frozenset[str] = frozenset(get_args(SSEEventType))


def _validate_finite_number(value: float, *, parameter_name: str) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
    ):
        raise ValueError(f"{parameter_name} must be a finite number (got {value!r}).")
    return float(value)


def _validate_int_minimum(value: int, *, parameter_name: str, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(
            f"{parameter_name} must be an integer >= {minimum} (got {value!r})."
        )
    return value


def _round_float(value: float, digits: int = 3, *, parameter_name: str = "value") -> float:
    finite_value = _validate_finite_number(value, parameter_name=parameter_name)
    return round(finite_value, digits)


def _round_optional(
    value: float | None,
    digits: int = 3,
    *,
    parameter_name: str = "value",
) -> float | None:
    if value is None:
        return None
    return _round_float(value, digits, parameter_name=parameter_name)


def _format_iso_timestamp(epoch_seconds: float | None) -> str | None:
    """Convert UNIX epoch seconds into an ISO-8601 string with millisecond precision."""
    if epoch_seconds is None:
        return None
    finite_epoch = _validate_finite_number(
        epoch_seconds, parameter_name="epoch_seconds"
    )
    utc_timestamp = datetime.fromtimestamp(finite_epoch, tz=timezone.utc)
    try:
        return utc_timestamp.astimezone().isoformat(timespec="milliseconds")
    except (OSError, OverflowError, ValueError):
        return utc_timestamp.isoformat(timespec="milliseconds")


def _sanitize_json_value(value: Any) -> Any:
    """Recursively normalize Python objects (``Path``, ``StrEnum``, mappings) for JSON.

    Non-finite floats (``NaN`` / ``Inf``) are left intact so strict JSON
    encoding (``allow_nan=False``) rejects them loudly rather than masking bugs.
    """
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, StrEnum):
        return value.value
    if isinstance(value, str):
        return value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Mapping):
        return {str(key): _sanitize_json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_sanitize_json_value(item) for item in value]
    return value


@dataclass(frozen=True)
class OutboundSSEEvent:
    """Immutable outbound event envelope broadcast over ``GET /api/events``."""

    event_id: int
    event_type: str
    timestamp_epoch: float
    payload: dict[str, Any]

    def __post_init__(self) -> None:
        _validate_int_minimum(self.event_id, parameter_name="event_id", minimum=1)
        if not isinstance(self.event_type, str) or not self.event_type.strip():
            raise ValueError(
                f"event_type must be a non-empty string (got {self.event_type!r})."
            )
        if any(character in self.event_type for character in ("\r", "\n", "\x00")):
            raise ValueError(
                f"event_type must not contain CR, LF, or NUL (got {self.event_type!r})."
            )
        normalized_event_type = self.event_type.strip()
        if normalized_event_type != self.event_type:
            object.__setattr__(self, "event_type", normalized_event_type)
        finite_epoch = _validate_finite_number(
            self.timestamp_epoch, parameter_name="timestamp_epoch"
        )
        object.__setattr__(self, "timestamp_epoch", finite_epoch)
        if not isinstance(self.payload, dict):
            raise TypeError(
                f"payload must be a dict (got {type(self.payload).__name__})."
            )

    def to_dict(self) -> dict[str, Any]:
        """Assemble the JSON envelope placed inside the SSE ``data:`` field."""
        rounded_epoch = round(self.timestamp_epoch, 3)
        return {
            "event_id": self.event_id,
            "event_type": self.event_type,
            "timestamp_epoch": rounded_epoch,
            "timestamp_iso": _format_iso_timestamp(rounded_epoch),
            "payload": self.payload,
        }


def serialize_turn(turn: Turn) -> dict[str, Any]:
    """Convert one conversation ``Turn`` into a JSON-safe dictionary."""
    return {
        "role": turn.role,
        "text": turn.text,
    }


def serialize_decision_outcome(outcome: DecisionOutcome) -> dict[str, Any]:
    """Convert ``DecisionOutcome`` into a JSON-safe dictionary with 4-way probabilities."""
    route_probabilities = {
        route.value: _round_float(
            probability,
            4,
            parameter_name=f"route_probabilities[{route.value}]",
        )
        for route, probability in outcome.model_route_probabilities
    }
    cumulative_confidence = {
        ModelRoute.STRONG_ADVICE.value: _round_float(
            outcome.cumulative_route_confidence(ModelRoute.STRONG_ADVICE),
            4,
            parameter_name="cumulative_confidence[strong_advice]",
        ),
        ModelRoute.TACTICAL_ADVICE.value: _round_float(
            outcome.cumulative_route_confidence(ModelRoute.TACTICAL_ADVICE),
            4,
            parameter_name="cumulative_confidence[tactical_advice]",
        ),
        ModelRoute.FAST_COMPANION.value: _round_float(
            outcome.cumulative_route_confidence(ModelRoute.FAST_COMPANION),
            4,
            parameter_name="cumulative_confidence[fast_companion]",
        ),
    }
    return {
        "gameplay_active": outcome.gameplay_active,
        "gameplay_active_confidence": _round_float(
            outcome.gameplay_active_confidence,
            4,
            parameter_name="gameplay_active_confidence",
        ),
        "notable_event": outcome.notable_event,
        "notable_event_confidence": _round_float(
            outcome.notable_event_confidence,
            4,
            parameter_name="notable_event_confidence",
        ),
        "needs_state_update": outcome.needs_state_update,
        "needs_state_update_confidence": _round_float(
            outcome.needs_state_update_confidence,
            4,
            parameter_name="needs_state_update_confidence",
        ),
        "requested_route": outcome.model_route.value,
        "requested_route_confidence": _round_float(
            outcome.model_route_confidence,
            4,
            parameter_name="requested_route_confidence",
        ),
        "route_probabilities": route_probabilities,
        "cumulative_confidence": cumulative_confidence,
        "needs_video": outcome.needs_video,
        "needs_video_confidence": _round_float(
            outcome.needs_video_confidence,
            4,
            parameter_name="needs_video_confidence",
        ),
        "latency_seconds": _round_float(
            outcome.latency_seconds,
            3,
            parameter_name="latency_seconds",
        ),
        "input_tokens": outcome.input_tokens,
        "image_tokens": outcome.image_tokens,
        "used_decision_api": outcome.used_decision_api,
    }


def serialize_session_snapshot(snapshot: SessionSnapshot) -> dict[str, Any]:
    """Convert ``SessionSnapshot`` into a JSON-safe dictionary."""
    return {
        "status": snapshot.status.value,
        "game_slug": snapshot.game_slug,
        "pacing_mode": snapshot.pacing_mode.value,
        "started_at_epoch": _round_optional(
            snapshot.started_at_epoch,
            3,
            parameter_name="started_at_epoch",
        ),
        "started_at_iso": _format_iso_timestamp(snapshot.started_at_epoch),
        "ticks_completed": snapshot.ticks_completed,
        "ticks_skipped": snapshot.ticks_skipped,
        "motion_ticks_skipped": snapshot.motion_ticks_skipped,
        "decisions_made": snapshot.decisions_made,
        "replies_completed": snapshot.replies_completed,
        "replies_cancelled": snapshot.replies_cancelled,
        "routes_downgraded": snapshot.routes_downgraded,
        "video_escalations": snapshot.video_escalations,
        "state_updates_completed": snapshot.state_updates_completed,
        "errors_count": snapshot.errors_count,
        "last_frame_sequence": snapshot.last_frame_sequence,
        "last_reply_age_seconds": _round_optional(
            snapshot.last_reply_age_seconds,
            3,
            parameter_name="last_reply_age_seconds",
        ),
        "last_decision": (
            serialize_decision_outcome(snapshot.last_decision)
            if snapshot.last_decision is not None
            else None
        ),
        "recent_turns": [serialize_turn(turn) for turn in snapshot.recent_turns],
        "match_state": _sanitize_json_value(snapshot.match_state),
        "context_markdown": snapshot.context_markdown,
        "bootstrap_completed": bool(snapshot.bootstrap_completed),
    }


def serialize_tts_stats(stats: TTSStats) -> dict[str, Any]:
    """Convert live ``TTSStats`` into a JSON-safe dictionary."""
    return {
        "sentences_enqueued": stats.sentences_enqueued,
        "sentences_synthesized": stats.sentences_synthesized,
        "sentences_cancelled": stats.sentences_cancelled,
        "interrupts_count": stats.interrupts_count,
        "errors_count": stats.errors_count,
        "bytes_played": stats.bytes_played,
        "last_ttfa_seconds": _round_optional(
            stats.last_ttfa_seconds,
            3,
            parameter_name="last_ttfa_seconds",
        ),
        "is_speaking": stats.is_speaking,
        "is_muted": stats.is_muted,
    }


def build_tts_status_payload(
    *,
    enabled: bool,
    status_reason: str = "",
    muted: bool | None = None,
    config: TTSConfig | None = None,
    stats: TTSStats | None = None,
    model: str | None = None,
    voice: str | None = None,
    speed: float | None = None,
    volume: float | None = None,
    output_device: str | None = None,
) -> dict[str, Any]:
    """Build the normalized payload for ``tts_status`` events and controller snapshots."""
    resolved_model = (
        model if model is not None else (config.model if config is not None else None)
    )
    resolved_voice = (
        voice if voice is not None else (config.voice if config is not None else None)
    )
    resolved_speed = (
        speed if speed is not None else (config.speed if config is not None else None)
    )
    resolved_volume = (
        volume
        if volume is not None
        else (config.volume if config is not None else 1.0)
    )
    resolved_output_device = (
        output_device
        if output_device is not None
        else (config.output_device if config is not None else None)
    )
    if muted is not None:
        resolved_muted = bool(muted)
    elif stats is not None:
        resolved_muted = stats.is_muted
    else:
        resolved_muted = False

    return {
        "enabled": bool(enabled),
        "status_reason": status_reason,
        "muted": resolved_muted,
        "model": resolved_model,
        "voice": resolved_voice,
        "speed": _round_optional(resolved_speed, 3, parameter_name="speed"),
        "volume": _round_optional(resolved_volume, 3, parameter_name="volume"),
        "output_device": resolved_output_device,
        "stats": serialize_tts_stats(stats) if stats is not None else None,
    }


def build_voice_status_payload(
    *,
    state: Literal["idle", "recording", "transcribing", "error"] = "idle",
    trigger_mode: Literal["hold", "toggle"] = "hold",
    input_device: str | None = None,
    started_at_epoch: float | None = None,
    duration_seconds: float | None = None,
    rms_level: float | None = None,
    last_transcript: str | None = None,
    last_stt_latency_seconds: float | None = None,
    last_stt_model: str | None = None,
    error_message: str | None = None,
) -> dict[str, Any]:
    """Build the normalized payload for ``voice_status`` events and controller snapshots."""
    if state not in ("idle", "recording", "transcribing", "error"):
        raise ValueError(
            f"state must be 'idle', 'recording', 'transcribing', or 'error' (got {state!r})."
        )
    if trigger_mode not in ("hold", "toggle"):
        raise ValueError(
            f"trigger_mode must be 'hold' or 'toggle' (got {trigger_mode!r})."
        )
    return {
        "state": state,
        "trigger_mode": trigger_mode,
        "input_device": input_device,
        "started_at_epoch": _round_optional(
            started_at_epoch,
            3,
            parameter_name="started_at_epoch",
        ),
        "duration_seconds": _round_optional(
            duration_seconds,
            3,
            parameter_name="duration_seconds",
        ),
        "rms_level": _round_optional(
            rms_level,
            5,
            parameter_name="rms_level",
        ),
        "last_transcript": last_transcript,
        "last_stt_latency_seconds": _round_optional(
            last_stt_latency_seconds,
            3,
            parameter_name="last_stt_latency_seconds",
        ),
        "last_stt_model": last_stt_model,
        "error_message": error_message,
    }


def build_tool_activity_payload(
    *,
    reply_id: int,
    question_id: int | None,
    call_id: str,
    tool_name: str,
    status: Literal["started", "progress", "completed", "failed"],
    sub_step: str | None = None,
    arguments_summary: str = "",
    result_summary: str | None = None,
    latency_seconds: float | None = None,
) -> dict[str, Any]:
    """Build the normalized JSON payload for an outer-agent ``tool_activity`` SSE event."""
    _validate_int_minimum(reply_id, parameter_name="reply_id", minimum=1)
    if question_id is not None:
        _validate_int_minimum(question_id, parameter_name="question_id", minimum=1)
    if status not in ("started", "progress", "completed", "failed"):
        raise ValueError(
            f"status must be 'started', 'progress', 'completed', or 'failed' (got {status!r})."
        )
    cleaned_sub_step = (
        str(sub_step).strip() if sub_step is not None and str(sub_step).strip() else None
    )
    return {
        "reply_id": reply_id,
        "question_id": question_id,
        "call_id": str(call_id),
        "tool_name": str(tool_name),
        "status": status,
        "sub_step": cleaned_sub_step,
        "arguments_summary": str(arguments_summary),
        "result_summary": (
            str(result_summary) if result_summary is not None else None
        ),
        "latency_seconds": _round_optional(
            latency_seconds,
            3,
            parameter_name="latency_seconds",
        ),
    }


def build_outbound_tool_activity_event(
    *,
    event_id: int,
    reply_id: int,
    question_id: int | None,
    call_id: str,
    tool_name: str,
    status: Literal["started", "progress", "completed", "failed"],
    sub_step: str | None = None,
    arguments_summary: str = "",
    result_summary: str | None = None,
    latency_seconds: float | None = None,
    timestamp_epoch: float | None = None,
) -> OutboundSSEEvent:
    """Wrap one ``tool_activity`` payload into an immutable ``OutboundSSEEvent``."""
    return OutboundSSEEvent(
        event_id=event_id,
        event_type="tool_activity",
        timestamp_epoch=(
            time.time() if timestamp_epoch is None else timestamp_epoch
        ),
        payload=build_tool_activity_payload(
            reply_id=reply_id,
            question_id=question_id,
            call_id=call_id,
            tool_name=tool_name,
            status=status,
            sub_step=sub_step,
            arguments_summary=arguments_summary,
            result_summary=result_summary,
            latency_seconds=latency_seconds,
        ),
    )


def build_reply_phase_payload(
    *,
    reply_id: int,
    phase: ReplyPhaseKind | str,
    question_id: int | None = None,
    detail: str = "",
) -> dict[str, Any]:
    """Build the normalized JSON payload for a ``reply_phase`` SSE event."""
    _validate_int_minimum(reply_id, parameter_name="reply_id", minimum=1)
    if question_id is not None:
        _validate_int_minimum(question_id, parameter_name="question_id", minimum=1)
    if phase not in VALID_REPLY_PHASES:
        raise ValueError(
            f"phase must be one of {sorted(VALID_REPLY_PHASES)} (got {phase!r})."
        )
    return {
        "reply_id": reply_id,
        "question_id": question_id,
        "phase": str(phase),
        "detail": str(detail or ""),
    }


def build_outbound_reply_phase_event(
    *,
    event_id: int,
    reply_id: int,
    phase: ReplyPhaseKind | str,
    question_id: int | None = None,
    detail: str = "",
    timestamp_epoch: float | None = None,
) -> OutboundSSEEvent:
    """Wrap one ``reply_phase`` payload into an immutable ``OutboundSSEEvent``."""
    return OutboundSSEEvent(
        event_id=event_id,
        event_type="reply_phase",
        timestamp_epoch=(
            time.time() if timestamp_epoch is None else timestamp_epoch
        ),
        payload=build_reply_phase_payload(
            reply_id=reply_id,
            phase=phase,
            question_id=question_id,
            detail=detail,
        ),
    )


def build_overlay_scene_payload(
    scene: Mapping[str, Any] | Any,
) -> dict[str, Any]:
    """Validate and normalize an ``overlay_scene`` payload for SSE transport."""
    from app.overlay.schemas import OverlayScenePayload

    if isinstance(scene, OverlayScenePayload):
        return scene.to_wire_dict()
    if isinstance(scene, Mapping):
        validated = OverlayScenePayload.model_validate(dict(scene))
        return validated.to_wire_dict()
    raise TypeError(
        f"scene must be an OverlayScenePayload or mapping (got {type(scene).__name__})."
    )


def build_outbound_overlay_scene_event(
    *,
    event_id: int,
    scene: Mapping[str, Any] | Any,
    timestamp_epoch: float | None = None,
) -> OutboundSSEEvent:
    """Wrap one validated ``overlay_scene`` payload into an ``OutboundSSEEvent``."""
    return OutboundSSEEvent(
        event_id=event_id,
        event_type="overlay_scene",
        timestamp_epoch=(
            time.time() if timestamp_epoch is None else timestamp_epoch
        ),
        payload=build_overlay_scene_payload(scene),
    )


def build_overlay_dismiss_payload(
    *,
    reason: str = "user_cancel",
) -> dict[str, Any]:
    """Build the normalized JSON payload for an ``overlay_dismiss`` SSE event."""
    cleaned_reason = str(reason).strip() if reason is not None else ""
    return {
        "reason": cleaned_reason or "user_cancel",
    }


def build_outbound_overlay_dismiss_event(
    *,
    event_id: int,
    reason: str = "user_cancel",
    timestamp_epoch: float | None = None,
) -> OutboundSSEEvent:
    """Wrap one ``overlay_dismiss`` payload into an immutable ``OutboundSSEEvent``."""
    return OutboundSSEEvent(
        event_id=event_id,
        event_type="overlay_dismiss",
        timestamp_epoch=(
            time.time() if timestamp_epoch is None else timestamp_epoch
        ),
        payload=build_overlay_dismiss_payload(reason=reason),
    )


def build_controller_snapshot_payload(
    *,
    active: bool,
    session_id: int | None = None,
    session_snapshot: SessionSnapshot | None = None,
    target_label: str | None = None,
    target_hwnd: int | None = None,
    engine_name: str | None = None,
    agent_backend: str | None = "langchain",
    models: Mapping[str, Any] | None = None,
    dry_run: bool = False,
    session_log_path: Path | str | None = None,
    tts_status: Mapping[str, Any] | None = None,
    voice_status: Mapping[str, Any] | None = None,
    subscribers_count: int = 0,
    last_event_id: int = 0,
    chat_history: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Build the uniform state document for ``GET /api/session`` and SSE ``snapshot``.

    Produces the exact same top-level schema whether the server is idle
    (``active=False``, ``session_snapshot=None``) or actively running / paused.
    """
    if session_id is not None:
        _validate_int_minimum(session_id, parameter_name="session_id", minimum=1)
    if target_hwnd is not None:
        _validate_int_minimum(target_hwnd, parameter_name="target_hwnd", minimum=1)
    _validate_int_minimum(
        subscribers_count, parameter_name="subscribers_count", minimum=0
    )
    _validate_int_minimum(last_event_id, parameter_name="last_event_id", minimum=0)

    serialized_session = (
        serialize_session_snapshot(session_snapshot)
        if session_snapshot is not None
        else None
    )
    resolved_status = (
        session_snapshot.status.value
        if session_snapshot is not None
        else SessionStatus.IDLE.value
    )
    resolved_game_slug = (
        session_snapshot.game_slug if session_snapshot is not None else None
    )
    resolved_pacing_mode = (
        session_snapshot.pacing_mode.value if session_snapshot is not None else None
    )
    resolved_tts = (
        _sanitize_json_value(dict(tts_status))
        if tts_status is not None
        else build_tts_status_payload(enabled=False, status_reason="idle")
    )
    resolved_voice = (
        _sanitize_json_value(dict(voice_status))
        if voice_status is not None
        else build_voice_status_payload()
    )

    return {
        "active": bool(active),
        "status": resolved_status,
        "session_id": session_id,
        "target_label": target_label,
        "target_hwnd": target_hwnd,
        "game_slug": resolved_game_slug,
        "pacing_mode": resolved_pacing_mode,
        "engine": engine_name,
        "agent_backend": agent_backend,
        "models": _sanitize_json_value(dict(models)) if models is not None else {},
        "dry_run": bool(dry_run),
        "session_log_path": (
            str(session_log_path) if session_log_path is not None else None
        ),
        "subscribers_count": subscribers_count,
        "last_event_id": last_event_id,
        "tts": resolved_tts,
        "voice": resolved_voice,
        "session": serialized_session,
        "chat_history": _sanitize_json_value(list(chat_history)),
    }


def serialize_session_event(
    event: SessionEvent,
    *,
    now_epoch: float | None = None,
) -> tuple[SSEEventType, float, dict[str, Any]]:
    """Serialize any of the 10 ``WatchSession`` events into ``(event_type, timestamp_epoch, payload)``."""
    if isinstance(event, SessionStatusEvent):
        return (
            "session_status",
            _validate_finite_number(
                event.timestamp_epoch, parameter_name="timestamp_epoch"
            ),
            {
                "status": event.status.value,
                "reason": event.reason,
            },
        )

    if isinstance(event, TickSkippedEvent):
        return (
            "tick_skipped",
            _validate_finite_number(
                event.timestamp_epoch, parameter_name="timestamp_epoch"
            ),
            {
                "reason": event.reason,
                "frame_sequence": event.frame_sequence,
            },
        )

    if isinstance(event, DecisionEvent):
        effective_route = event.effective_route or event.outcome.model_route
        return (
            "decision",
            _validate_finite_number(
                event.timestamp_epoch, parameter_name="timestamp_epoch"
            ),
            {
                "frame_sequence": event.frame_sequence,
                "effective_route": effective_route.value,
                "route_reason": event.route_reason,
                "frame_age_at_decision_seconds": _round_optional(
                    event.frame_age_at_decision_seconds,
                    3,
                    parameter_name="frame_age_at_decision_seconds",
                ),
                "context_notes_markdown": event.context_notes_markdown,
                "outcome": serialize_decision_outcome(event.outcome),
            },
        )

    if isinstance(event, StateUpdatedEvent):
        return (
            "state_updated",
            _validate_finite_number(
                event.timestamp_epoch, parameter_name="timestamp_epoch"
            ),
            {
                "frame_sequence": event.frame_sequence,
                "notes_markdown": event.notes_markdown,
                "markdown_path": str(event.markdown_path),
                "latency_seconds": _round_float(
                    event.latency_seconds,
                    3,
                    parameter_name="latency_seconds",
                ),
                "input_tokens": event.input_tokens,
                "output_tokens": event.output_tokens,
                "match_state": (
                    _sanitize_json_value(event.match_state)
                    if event.match_state is not None
                    else None
                ),
            },
        )

    if isinstance(event, UserQuestionEvent):
        return (
            "user_message",
            _validate_finite_number(
                event.timestamp_epoch, parameter_name="timestamp_epoch"
            ),
            {
                "question_id": event.question_id,
                "text": event.text,
                "tier": event.tier,
                "frame_sequence": event.frame_sequence,
                "input_source": event.input_source,
            },
        )

    if isinstance(event, ReplyStartedEvent):
        return (
            "reply_started",
            _validate_finite_number(
                event.timestamp_epoch, parameter_name="timestamp_epoch"
            ),
            {
                "reply_id": event.reply_id,
                "origin": event.origin.value,
                "question_id": event.question_id,
                "route": event.route.value,
                "tier": event.tier,
                "frame_sequence": event.frame_sequence,
                "scene_age_at_start_seconds": _round_optional(
                    event.scene_age_at_start_seconds,
                    3,
                    parameter_name="scene_age_at_start_seconds",
                ),
                "media_count": event.media_count,
                "used_video_escalation": event.used_video_escalation,
            },
        )

    if isinstance(event, ReplyPhaseEvent):
        return (
            "reply_phase",
            _validate_finite_number(
                event.timestamp_epoch, parameter_name="timestamp_epoch"
            ),
            build_reply_phase_payload(
                reply_id=event.reply_id,
                phase=event.phase,
                question_id=event.question_id,
                detail=event.detail,
            ),
        )

    if isinstance(event, ReplyTextDeltaEvent):
        timestamp_epoch = (
            time.time()
            if now_epoch is None
            else _validate_finite_number(now_epoch, parameter_name="now_epoch")
        )
        return (
            "reply_delta",
            timestamp_epoch,
            {
                "reply_id": event.reply_id,
                "text": event.text,
            },
        )

    if isinstance(event, ReplyCompletedEvent):
        result = event.result
        return (
            "reply_completed",
            _validate_finite_number(
                event.timestamp_epoch, parameter_name="timestamp_epoch"
            ),
            {
                "reply_id": event.reply_id,
                "origin": event.origin.value,
                "question_id": event.question_id,
                "route": event.route.value,
                "tier": event.tier,
                "frame_sequence": event.frame_sequence,
                "model": result.model,
                "text": result.text,
                "media_count": event.media_count,
                "used_video_escalation": event.used_video_escalation,
                "llm_ttft_seconds": _round_optional(
                    result.ttft_s,
                    3,
                    parameter_name="llm_ttft_seconds",
                ),
                "llm_total_seconds": _round_float(
                    result.total_s,
                    3,
                    parameter_name="llm_total_seconds",
                ),
                "scene_age_at_start_seconds": _round_optional(
                    event.scene_age_at_start_seconds,
                    3,
                    parameter_name="scene_age_at_start_seconds",
                ),
                "scene_to_first_text_seconds": _round_optional(
                    event.scene_to_first_text_seconds,
                    3,
                    parameter_name="scene_to_first_text_seconds",
                ),
                "scene_to_done_seconds": _round_optional(
                    event.scene_to_done_seconds,
                    3,
                    parameter_name="scene_to_done_seconds",
                ),
                "context_notes_markdown": event.context_notes_markdown,
                "tokens": {
                    "input_tokens": result.input_tokens,
                    "output_tokens": result.output_tokens,
                    "reasoning_tokens": result.reasoning_tokens,
                    "cached_tokens": result.cached_tokens,
                    "cache_write_tokens": result.cache_write_tokens,
                    "image_tokens": result.image_tokens,
                },
            },
        )

    if isinstance(event, ReplyCancelledEvent):
        return (
            "reply_cancelled",
            _validate_finite_number(
                event.timestamp_epoch, parameter_name="timestamp_epoch"
            ),
            {
                "reply_id": event.reply_id,
                "partial_text": event.partial_text,
            },
        )

    if isinstance(event, SessionErrorEvent):
        return (
            "session_error",
            _validate_finite_number(
                event.timestamp_epoch, parameter_name="timestamp_epoch"
            ),
            {
                "stage": event.stage,
                "message": event.message,
                "recoverable": event.recoverable,
            },
        )

    raise TypeError(f"Unsupported session event type: {type(event).__name__}.")


def build_outbound_event_from_session_event(
    event: SessionEvent,
    *,
    event_id: int,
    now_epoch: float | None = None,
) -> OutboundSSEEvent:
    """Serialize one ``SessionEvent`` and wrap it in an ``OutboundSSEEvent`` envelope."""
    event_type, timestamp_epoch, payload = serialize_session_event(
        event, now_epoch=now_epoch
    )
    return OutboundSSEEvent(
        event_id=event_id,
        event_type=event_type,
        timestamp_epoch=timestamp_epoch,
        payload=payload,
    )


def format_sse_event(outbound: OutboundSSEEvent) -> str:
    """Format one ``OutboundSSEEvent`` as an SSE text frame.

    Emits ``id:``, ``event:``, and compact single-line UTF-8 JSON ``data:``
    terminated by a blank line (``\\n\\n``). Rejects ``NaN`` and ``Infinity``
    values so browser ``JSON.parse()`` never fails on invalid JSON literals.
    """
    if not isinstance(outbound, OutboundSSEEvent):
        raise TypeError(
            f"outbound must be an OutboundSSEEvent (got {type(outbound).__name__})."
        )
    json_data = json.dumps(
        outbound.to_dict(),
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    )
    if "\n" in json_data or "\r" in json_data:
        raise ValueError("Serialized SSE JSON data must not contain raw newlines.")
    return (
        f"id: {outbound.event_id}\n"
        f"event: {outbound.event_type}\n"
        f"data: {json_data}\n\n"
    )


def format_sse_keepalive(comment: str = "keepalive") -> str:
    """Format an SSE comment heartbeat frame (``: keepalive\\n\\n``).

    Any CR/LF control characters in ``comment`` are replaced with spaces so a
    comment can never inject additional SSE fields.
    """
    if not isinstance(comment, str):
        raise TypeError(f"comment must be a str (got {type(comment).__name__}).")
    sanitized = (
        comment.replace("\r\n", " ")
        .replace("\r", " ")
        .replace("\n", " ")
        .replace("\x00", "")
        .strip()
    )
    if not sanitized:
        return ":\n\n"
    return f": {sanitized}\n\n"


__all__ = [
    "KNOWN_SSE_EVENT_TYPES",
    "OutboundSSEEvent",
    "SSEEventType",
    "build_controller_snapshot_payload",
    "build_outbound_event_from_session_event",
    "build_outbound_overlay_dismiss_event",
    "build_outbound_overlay_scene_event",
    "build_outbound_reply_phase_event",
    "build_outbound_tool_activity_event",
    "build_overlay_dismiss_payload",
    "build_overlay_scene_payload",
    "build_reply_phase_payload",
    "build_tool_activity_payload",
    "build_tts_status_payload",
    "build_voice_status_payload",
    "format_sse_event",
    "format_sse_keepalive",
    "serialize_decision_outcome",
    "serialize_session_event",
    "serialize_session_snapshot",
    "serialize_tts_stats",
    "serialize_turn",
]
