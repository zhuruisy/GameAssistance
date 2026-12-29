"""Outbound SSE event type registry, envelope dataclass, and wire framing.

This module intentionally does **not** import FastAPI, Starlette, or Uvicorn.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal, get_args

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
