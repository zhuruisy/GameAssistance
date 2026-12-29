"""Session event serializers and controller snapshot envelope builder."""

from __future__ import annotations

import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from app.events.envelope import (
    OutboundSSEEvent,
    SSEEventType,
    _round_float,
    _round_optional,
    _sanitize_json_value,
    _validate_finite_number,
    _validate_int_minimum,
)
from app.events.payload_builders import (
    build_reply_phase_payload,
    build_tts_status_payload,
    build_voice_status_payload,
    serialize_decision_outcome,
    serialize_session_snapshot,
)
from app.session.types import (
    DecisionEvent,
    ReplyCancelledEvent,
    ReplyCompletedEvent,
    ReplyPhaseEvent,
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
