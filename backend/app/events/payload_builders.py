"""Payload builders for outbound SSE events and domain snapshots."""

from __future__ import annotations

import time
from collections.abc import Mapping
from typing import Any, Literal

from app.engines.base import Turn
from app.events.envelope import (
    OutboundSSEEvent,
    _format_iso_timestamp,
    _round_float,
    _round_optional,
    _sanitize_json_value,
    _validate_int_minimum,
)
from app.session.types import (
    DecisionOutcome,
    ModelRoute,
    ReplyPhaseKind,
    SessionSnapshot,
    VALID_REPLY_PHASES,
)
from app.tts.base import TTSConfig, TTSStats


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
