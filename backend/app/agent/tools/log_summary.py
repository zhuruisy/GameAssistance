"""Post-match session log summarization helper for the Outer Agent."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.state import slugify_game_name


def summarize_latest_session_log(
    sessions_directory: Path,
    *,
    game_slug: str | None = None,
    max_replies: int = 12,
) -> dict[str, Any] | None:
    """Load and summarize the newest ``session-*.json`` log for post-match review."""
    if not sessions_directory.is_dir():
        return None

    candidate_paths = sorted(
        sessions_directory.glob("session-*.json"),
        key=lambda path: (path.name, path.stat().st_mtime),
        reverse=True,
    )
    if not candidate_paths:
        return None

    normalized_slug = slugify_game_name(game_slug) if game_slug else None
    ordered_paths = candidate_paths
    if normalized_slug:
        matching = [
            path
            for path in candidate_paths
            if path.stem.endswith(f"-{normalized_slug}")
        ]
        if matching:
            ordered_paths = matching

    for log_path in ordered_paths:
        try:
            payload = json.loads(log_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            continue
        if not isinstance(payload, dict):
            continue
        if normalized_slug and payload.get("game_slug") != normalized_slug:
            continue

        raw_replies = payload.get("replies")
        replies_list = raw_replies if isinstance(raw_replies, list) else []
        recent_replies = [
            {
                "elapsed_seconds": entry.get("elapsed_seconds"),
                "origin": entry.get("origin"),
                "route": entry.get("route"),
                "text": entry.get("text"),
            }
            for entry in replies_list[-max_replies:]
            if isinstance(entry, dict)
        ]

        raw_questions = payload.get("questions")
        questions_list = raw_questions if isinstance(raw_questions, list) else []
        recent_questions = [
            {
                "elapsed_seconds": entry.get("elapsed_seconds"),
                "tier": entry.get("tier"),
                "text": entry.get("text"),
            }
            for entry in questions_list[-max_replies:]
            if isinstance(entry, dict)
        ]

        raw_errors = payload.get("errors")
        errors_list = raw_errors if isinstance(raw_errors, list) else []
        recent_errors = [
            {
                "elapsed_seconds": entry.get("elapsed_seconds"),
                "stage": entry.get("stage"),
                "message": entry.get("message"),
            }
            for entry in errors_list[-5:]
            if isinstance(entry, dict)
        ]

        latest_state = payload.get("latest_state")
        notes_markdown = ""
        structured_fields: dict[str, Any] = {}
        if isinstance(latest_state, dict):
            notes_markdown = str(latest_state.get("notes_markdown") or "")
            match_state = latest_state.get("match_state")
            if isinstance(match_state, dict):
                raw_fields = match_state.get("structured_fields")
                if isinstance(raw_fields, dict):
                    structured_fields = {
                        field_name: {
                            "label": field_data.get("label"),
                            "value": field_data.get("value"),
                            "source": field_data.get("source"),
                        }
                        for field_name, field_data in raw_fields.items()
                        if isinstance(field_data, dict)
                    }

        return {
            "log_file": log_path.name,
            "game_slug": payload.get("game_slug"),
            "target_window": payload.get("target_window"),
            "status": payload.get("status"),
            "stop_reason": payload.get("stop_reason"),
            "started_at_iso": payload.get("started_at_iso"),
            "ended_at_iso": payload.get("ended_at_iso"),
            "summary": payload.get("summary") or {},
            "latest_notes_markdown": notes_markdown,
            "latest_structured_fields": structured_fields,
            "recent_questions": recent_questions,
            "recent_replies": recent_replies,
            "recent_errors": recent_errors,
        }
    return None
