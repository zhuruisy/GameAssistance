"""Bounded chat-history mutation and snapshot helpers for SessionController."""

from __future__ import annotations

from collections import deque
from typing import Any

from app.events import OutboundSSEEvent
from app.session import (
    ReplyCancelledEvent,
    ReplyCompletedEvent,
    ReplyStartedEvent,
    ReplyTextDeltaEvent,
    SessionEvent,
    UserQuestionEvent,
)


def _find_reply_history_item(
    chat_history: deque[dict[str, Any]],
    reply_id: int,
) -> dict[str, Any] | None:
    """Locate the assistant chat history entry matching ``reply_id`` from newest first."""
    target_item_id = f"r-{reply_id}"
    for entry in reversed(chat_history):
        if entry.get("item_id") == target_item_id:
            return entry
    return None


def _upsert_tool_activity_history(
    chat_history: deque[dict[str, Any]],
    *,
    reply_id: int,
    activity_payload: dict[str, Any],
) -> None:
    """Attach or update one ``tool_activity`` record on the matching assistant item."""
    entry = _find_reply_history_item(chat_history, reply_id)
    if entry is None:
        return
    activities = entry.setdefault("tool_activities", [])
    activity_record = {
        "call_id": activity_payload["call_id"],
        "tool_name": activity_payload["tool_name"],
        "status": activity_payload["status"],
        "sub_step": activity_payload.get("sub_step"),
        "arguments_summary": activity_payload["arguments_summary"],
        "result_summary": activity_payload["result_summary"],
        "latency_seconds": activity_payload["latency_seconds"],
    }
    for index, existing in enumerate(activities):
        if existing.get("call_id") == activity_record["call_id"]:
            activities[index] = activity_record
            return
    activities.append(activity_record)


def _upsert_overlay_scene_history(
    chat_history: deque[dict[str, Any]],
    *,
    reply_id: int,
    scene_payload: dict[str, Any],
) -> None:
    """Attach or replace the structured ``overlay_scene`` payload on an assistant item."""
    entry = _find_reply_history_item(chat_history, reply_id)
    if entry is None:
        return
    entry["overlay_scene"] = dict(scene_payload)


def _record_chat_history_event(
    chat_history: deque[dict[str, Any]],
    event: SessionEvent,
    outbound: OutboundSSEEvent,
) -> None:
    """Update the controller's bounded UI chat history from one ``SessionEvent``."""
    envelope = outbound.to_dict()
    timestamp_epoch = envelope["timestamp_epoch"]
    timestamp_iso = envelope["timestamp_iso"]

    if isinstance(event, UserQuestionEvent):
        chat_history.append(
            {
                "item_id": f"q-{event.question_id}",
                "kind": "user",
                "question_id": event.question_id,
                "text": event.text,
                "tier": event.tier,
                "frame_sequence": event.frame_sequence,
                "input_source": event.input_source,
                "timestamp_epoch": timestamp_epoch,
                "timestamp_iso": timestamp_iso,
            }
        )
        return

    if isinstance(event, ReplyStartedEvent):
        chat_history.append(
            {
                "item_id": f"r-{event.reply_id}",
                "kind": "assistant",
                "reply_id": event.reply_id,
                "origin": event.origin.value,
                "question_id": event.question_id,
                "route": event.route.value,
                "tier": event.tier,
                "frame_sequence": event.frame_sequence,
                "text": "",
                "status": "streaming",
                "model": None,
                "used_video_escalation": event.used_video_escalation,
                "scene_to_first_text_seconds": None,
                "llm_total_seconds": None,
                "tool_activities": [],
                "overlay_scene": None,
                "timestamp_epoch": timestamp_epoch,
                "timestamp_iso": timestamp_iso,
            }
        )
        return

    if isinstance(event, ReplyTextDeltaEvent):
        entry = _find_reply_history_item(chat_history, event.reply_id)
        if entry is not None:
            entry["text"] = f"{entry.get('text', '')}{event.text}"
        return

    if isinstance(event, ReplyCompletedEvent):
        entry = _find_reply_history_item(chat_history, event.reply_id)
        payload = envelope["payload"]
        if entry is not None:
            entry["status"] = "completed"
            entry["text"] = event.result.text
            entry["model"] = event.result.model
            entry["scene_to_first_text_seconds"] = payload[
                "scene_to_first_text_seconds"
            ]
            entry["llm_total_seconds"] = payload["llm_total_seconds"]
        return

    if isinstance(event, ReplyCancelledEvent):
        entry = _find_reply_history_item(chat_history, event.reply_id)
        if entry is not None:
            entry["status"] = "cancelled"
            entry["text"] = event.partial_text


def _clone_chat_history(
    chat_history: deque[dict[str, Any]],
) -> tuple[dict[str, Any], ...]:
    """Return a shallow JSON-safe snapshot copy of ``chat_history`` entries."""
    cloned: list[dict[str, Any]] = []
    for entry in chat_history:
        copied = dict(entry)
        if "tool_activities" in copied and isinstance(copied["tool_activities"], list):
            copied["tool_activities"] = [
                dict(activity) for activity in copied["tool_activities"]
            ]
        if isinstance(copied.get("overlay_scene"), dict):
            copied["overlay_scene"] = dict(copied["overlay_scene"])
        cloned.append(copied)
    return tuple(cloned)
