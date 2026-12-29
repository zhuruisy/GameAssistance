"""Outbound JSON event contracts and SSE wire framing for external UI clients.

This module intentionally does **not** import FastAPI, Starlette, or Uvicorn
(only ``app.api.routes`` and ``app.main`` depend on FastAPI). It converts internal
``WatchSession`` events, controller snapshots, and TTS status snapshots into
JSON-safe payloads and formats RFC/WHATWG-compliant Server-Sent Events (SSE)
text frames.
"""

from __future__ import annotations

from app.events.envelope import (
    KNOWN_SSE_EVENT_TYPES,
    OutboundSSEEvent,
    SSEEventType,
    format_sse_event,
    format_sse_keepalive,
)
from app.events.payload_builders import (
    build_outbound_overlay_dismiss_event,
    build_outbound_overlay_scene_event,
    build_outbound_reply_phase_event,
    build_outbound_tool_activity_event,
    build_overlay_dismiss_payload,
    build_overlay_scene_payload,
    build_reply_phase_payload,
    build_tool_activity_payload,
    build_tts_status_payload,
    build_voice_status_payload,
    serialize_decision_outcome,
    serialize_session_snapshot,
    serialize_tts_stats,
    serialize_turn,
)
from app.events.session_serializers import (
    build_controller_snapshot_payload,
    build_outbound_event_from_session_event,
    serialize_session_event,
)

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
