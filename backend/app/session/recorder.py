"""Crash-safe incremental JSON session recorder for Watch Loop runs.

Persists every decision, state update, spoken reply (linked directly to its
triggering ``frame_sequence``, full decision probabilities, end-to-end
scene-to-reaction latency, and the exact ``notes_markdown`` / ``match_state``
context the model was looking at), and summary statistics into
``backend/captures/sessions/session-<timestamp>.json``.

Checkpoints are written atomically via ``atomic_write_text`` throughout the
run (on startup, after every reply/cancellation/state-update/error, periodically
on decision ticks, and on final shutdown) so terminal freezes or abrupt exits
never lose recorded session telemetry.
"""

from __future__ import annotations

import contextlib
import json
import statistics
import time
from collections import Counter
from collections.abc import Callable, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

from app.capture import CAPTURES_DIR
from app.session.types import (
    DecisionEvent,
    DecisionOutcome,
    ModelRoute,
    ReplyCancelledEvent,
    ReplyCompletedEvent,
    ReplyOrigin,
    ReplyStartedEvent,
    ReplyTextDeltaEvent,
    SessionConfig,
    SessionErrorEvent,
    SessionEvent,
    SessionSnapshot,
    SessionStatusEvent,
    StateUpdatedEvent,
    TickSkippedEvent,
    UserQuestionEvent,
)
from app.state import atomic_write_text

SESSIONS_LOG_DIR = CAPTURES_DIR / "sessions"
_PERIODIC_DECISION_FLUSH_INTERVAL = 6
DEFAULT_MIN_RECORDER_FLUSH_INTERVAL_SECONDS = 60.0
DEFAULT_MAX_SAVED_SESSION_LOGS = 30


def prune_old_session_logs(
    sessions_directory: Path,
    *,
    max_saved_logs: int = DEFAULT_MAX_SAVED_SESSION_LOGS,
    exclude_path: Path | None = None,
) -> int:
    """Delete oldest ``session-*.json`` files beyond ``max_saved_logs``."""
    if max_saved_logs <= 0 or not sessions_directory.is_dir():
        return 0
    resolved_exclude = (
        exclude_path.resolve() if exclude_path is not None else None
    )
    candidates: list[tuple[float, str, Path]] = []
    for entry in sessions_directory.glob("session-*.json"):
        if not entry.is_file():
            continue
        if resolved_exclude is not None:
            try:
                if entry.resolve() == resolved_exclude:
                    continue
            except OSError:
                continue
        try:
            modified_epoch = entry.stat().st_mtime
        except OSError:
            continue
        candidates.append((modified_epoch, entry.name, entry))
    candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
    removed_count = 0
    for _, _, stale_path in candidates[max_saved_logs:]:
        try:
            stale_path.unlink(missing_ok=True)
            removed_count += 1
        except OSError:
            continue
    return removed_count


def _iso_from_epoch(epoch_seconds: float | None = None) -> str:
    target = (
        datetime.now().astimezone()
        if epoch_seconds is None
        else datetime.fromtimestamp(epoch_seconds).astimezone()
    )
    return target.isoformat(timespec="milliseconds")


def default_session_log_path(
    *,
    game_slug: str = "session",
    sessions_directory: Path = SESSIONS_LOG_DIR,
    now: datetime | None = None,
) -> Path:
    """Return ``<sessions_directory>/session-<YYYYMMDD-HHMMSS>-<game_slug>.json``."""
    timestamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
    safe_slug = game_slug.strip() or "session"
    return sessions_directory / f"session-{timestamp}-{safe_slug}.json"


def _round_optional(value: float | None, digits: int = 3) -> float | None:
    return round(value, digits) if value is not None else None


def _median_optional(values: list[float]) -> float | None:
    return round(float(statistics.median(values)), 3) if values else None


def _max_optional(values: list[float]) -> float | None:
    return round(float(max(values)), 3) if values else None


def _serialize_decision_outcome(outcome: DecisionOutcome) -> dict[str, Any]:
    probabilities = {
        route.value: round(probability, 4)
        for route, probability in outcome.model_route_probabilities
    }
    return {
        "gameplay_active": outcome.gameplay_active,
        "gameplay_active_confidence": round(outcome.gameplay_active_confidence, 4),
        "notable_event": outcome.notable_event,
        "notable_event_confidence": round(outcome.notable_event_confidence, 4),
        "needs_state_update": outcome.needs_state_update,
        "needs_state_update_confidence": round(
            outcome.needs_state_update_confidence, 4
        ),
        "requested_route": outcome.model_route.value,
        "requested_route_confidence": round(outcome.model_route_confidence, 4),
        "route_probabilities": probabilities,
        "cumulative_confidence": {
            ModelRoute.STRONG_ADVICE.value: round(
                outcome.cumulative_route_confidence(ModelRoute.STRONG_ADVICE), 4
            ),
            ModelRoute.TACTICAL_ADVICE.value: round(
                outcome.cumulative_route_confidence(ModelRoute.TACTICAL_ADVICE), 4
            ),
            ModelRoute.FAST_COMPANION.value: round(
                outcome.cumulative_route_confidence(ModelRoute.FAST_COMPANION), 4
            ),
        },
        "needs_video": outcome.needs_video,
        "needs_video_confidence": round(outcome.needs_video_confidence, 4),
        "latency_seconds": round(outcome.latency_seconds, 3),
        "input_tokens": outcome.input_tokens,
        "image_tokens": outcome.image_tokens,
        "used_decision_api": outcome.used_decision_api,
    }


def _sanitize_overlay_scene_for_log(value: Any) -> Any:
    """Strip inline base64 ``data:image/...`` strings so session logs stay compact."""
    if isinstance(value, str):
        if value.startswith("data:image/"):
            return "[inline_image_omitted]"
        return value
    if isinstance(value, Mapping):
        return {
            str(key): _sanitize_overlay_scene_for_log(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_sanitize_overlay_scene_for_log(item) for item in value]
    if isinstance(value, tuple):
        return [_sanitize_overlay_scene_for_log(item) for item in value]
    return value


def _serialize_session_config(config: SessionConfig) -> dict[str, Any]:
    return {
        "game_name": config.game_name,
        "pacing_mode": config.pacing_mode.value,
        "interval_seconds": config.interval_seconds,
        "min_reply_interval_seconds": config.min_reply_interval_seconds,
        "min_tactical_reply_interval_seconds": config.min_tactical_reply_interval_seconds,
        "min_strong_reply_interval_seconds": config.min_strong_reply_interval_seconds,
        "fast_route_min_confidence": config.fast_route_min_confidence,
        "tactical_route_min_confidence": config.tactical_route_min_confidence,
        "strong_route_min_confidence": config.strong_route_min_confidence,
        "require_notable_event": config.require_notable_event,
        "notable_event_override_confidence": config.notable_event_override_confidence,
        "min_state_update_interval_seconds": config.min_state_update_interval_seconds,
        "state_update_min_confidence": config.state_update_min_confidence,
        "max_notes_chars": config.max_notes_chars,
        "max_history_turns": config.max_history_turns,
        "enable_motion_gate": config.enable_motion_gate,
        "motion_pixel_delta_threshold": config.motion_pixel_delta_threshold,
        "motion_min_changed_pixel_ratio": config.motion_min_changed_pixel_ratio,
        "max_motion_skip_seconds": config.max_motion_skip_seconds,
        "video_escalation_mode": config.video_escalation_mode.value,
        "video_escalation_fast_only": config.video_escalation_fast_only,
        "video_window_seconds": config.video_window_seconds,
        "video_min_confidence": config.video_min_confidence,
        "decision_resolution": config.decision_resolution,
        "decision_min_confidence": config.decision_min_confidence,
        "jpeg_max_side": config.jpeg_max_side,
        "jpeg_quality": config.jpeg_quality,
        "enable_decision": config.enable_decision,
        "enable_reply": config.enable_reply,
        "enable_state_updates": config.enable_state_updates,
        "enable_match_bootstrap": config.enable_match_bootstrap,
        "enable_hud_ocr": config.enable_hud_ocr,
    }


class SessionRecorder:
    """Incrementally records ``WatchSession`` events and state into one JSON file."""

    def __init__(
        self,
        output_path: Path,
        *,
        target_label: str,
        game_slug: str,
        engine_name: str,
        models_metadata: Mapping[str, Any],
        session_config: SessionConfig,
        periodic_decision_flush: int = _PERIODIC_DECISION_FLUSH_INTERVAL,
        min_flush_interval_seconds: float = DEFAULT_MIN_RECORDER_FLUSH_INTERVAL_SECONDS,
        max_saved_logs: int = DEFAULT_MAX_SAVED_SESSION_LOGS,
        monotonic_clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._output_path = output_path
        self._target_label = target_label
        self._game_slug = game_slug
        self._engine_name = engine_name
        self._models_metadata = dict(models_metadata)
        self._serialized_config = _serialize_session_config(session_config)
        self._periodic_decision_flush = max(1, periodic_decision_flush)
        self._min_flush_interval_seconds = max(0.0, float(min_flush_interval_seconds))
        self._max_saved_logs = int(max_saved_logs)
        self._monotonic_clock = monotonic_clock
        self._last_flush_monotonic: float | None = None
        self._last_logged_decision_notes: str | None = None
        self._pruned_old_logs = False
        self._flush_count = 0

        self._created_at_epoch = time.time()
        self._started_at_epoch: float | None = None
        self._ended_at_epoch: float | None = None
        self._status = "idle"
        self._stop_reason: str | None = None

        self._decisions_by_frame: dict[int, dict[str, Any]] = {}
        self._active_reply_starts: dict[int, dict[str, Any]] = {}
        self._questions: list[dict[str, Any]] = []
        self._replies: list[dict[str, Any]] = []
        self._cancelled_replies: list[dict[str, Any]] = []
        self._state_updates: list[dict[str, Any]] = []
        self._errors: list[dict[str, Any]] = []
        self._timeline: list[dict[str, Any]] = []

        self._skip_reasons: Counter[str] = Counter()
        self._raw_routes: Counter[str] = Counter()
        self._effective_routes: Counter[str] = Counter()
        self._route_reasons: Counter[str] = Counter()
        self._spoken_routes: Counter[str] = Counter()
        self._decisions_since_flush = 0
        self._latest_notes_markdown = ""
        self._latest_match_state: dict[str, Any] = {}
        self._tts_summary: dict[str, Any] | None = None
        self._agent_routes_by_reply_id: dict[int, dict[str, Any]] = {}
        self._tool_activities_by_reply_id: dict[int, list[dict[str, Any]]] = {}
        self._overlay_scenes_by_reply_id: dict[int, dict[str, Any]] = {}

    def record_agent_route(
        self,
        reply_id: int,
        route_payload: Mapping[str, Any],
    ) -> None:
        """Attach entrance Decision Router metadata to ``reply_id``."""
        self._agent_routes_by_reply_id[reply_id] = dict(route_payload)

    def record_tool_activity(
        self,
        reply_id: int,
        activity_payload: Mapping[str, Any],
    ) -> None:
        """Record or update one outer-agent tool call for ``reply_id``."""
        activities = self._tool_activities_by_reply_id.setdefault(reply_id, [])
        sanitized_activity = dict(activity_payload)
        call_id = sanitized_activity.get("call_id")
        if call_id is not None:
            for index, existing in enumerate(activities):
                if existing.get("call_id") == call_id:
                    activities[index] = sanitized_activity
                    return
        activities.append(sanitized_activity)

    def record_overlay_scene(
        self,
        reply_id: int,
        scene_payload: Mapping[str, Any],
    ) -> None:
        """Persist a compact, base64-stripped ``overlay_scene`` for ``reply_id``."""
        sanitized_scene = _sanitize_overlay_scene_for_log(scene_payload)
        if not isinstance(sanitized_scene, dict):
            return
        self._overlay_scenes_by_reply_id[reply_id] = sanitized_scene
        updated = False
        for existing_reply in self._replies:
            if existing_reply.get("reply_id") == reply_id:
                existing_reply["overlay_scene"] = sanitized_scene
                updated = True
        for timeline_entry in self._timeline:
            if (
                timeline_entry.get("type") == "reply_completed"
                and timeline_entry.get("reply_id") == reply_id
            ):
                timeline_entry["overlay_scene"] = sanitized_scene
                updated = True
        playbook_step = sanitized_scene.get("playbook_step")
        if isinstance(playbook_step, dict):
            now_epoch = time.time()
            self._timeline.append(
                {
                    "type": "overlay_playbook_step",
                    "timestamp_epoch": now_epoch,
                    "t_session_s": self._elapsed_session_seconds(now_epoch),
                    "reply_id": reply_id,
                    "playbook_step": dict(playbook_step),
                    "annotations_count": len(sanitized_scene.get("annotations") or []),
                }
            )
            updated = True
        if updated:
            self._flush_if_interval_elapsed()

    def record_overlay_dismiss(
        self,
        reason: str,
        *,
        timestamp_epoch: float | None = None,
    ) -> None:
        """Append one ``overlay_dismiss`` timeline record and flush when interval elapsed."""
        effective_epoch = time.time() if timestamp_epoch is None else float(timestamp_epoch)
        self._timeline.append(
            {
                "type": "overlay_dismiss",
                "timestamp_epoch": effective_epoch,
                "t_session_s": self._elapsed_session_seconds(effective_epoch),
                "reason": str(reason),
            }
        )
        self._flush_if_interval_elapsed()

    @property
    def output_path(self) -> Path:
        """Target JSON file written atomically on checkpoints and shutdown."""
        return self._output_path

    @property
    def flush_count(self) -> int:
        """Number of full JSON disk flushes completed by this recorder."""
        return self._flush_count

    def _flush_if_interval_elapsed(self) -> None:
        """Coalesce frequent telemetry updates to avoid SSD write amplification."""
        now_monotonic = self._monotonic_clock()
        if (
            self._last_flush_monotonic is not None
            and (now_monotonic - self._last_flush_monotonic)
            < self._min_flush_interval_seconds
        ):
            return
        self.flush()

    def _elapsed_session_seconds(self, timestamp_epoch: float) -> float:
        anchor = (
            self._started_at_epoch
            if self._started_at_epoch is not None
            else self._created_at_epoch
        )
        return round(max(0.0, timestamp_epoch - anchor), 3)

    def record_event(
        self,
        event: SessionEvent,
        *,
        match_state_snapshot: Mapping[str, Any] | None = None,
    ) -> None:
        """Record one ``SessionEvent`` and atomically flush important milestones."""
        if isinstance(event, ReplyTextDeltaEvent):
            # Individual streaming token deltas are aggregated in ReplyCompletedEvent.
            return

        if match_state_snapshot is not None:
            self._latest_match_state = dict(match_state_snapshot)

        should_flush_immediate = False
        should_flush_debounced = False

        if isinstance(event, SessionStatusEvent):
            self._status = event.status.value
            if event.status.value == "running" and self._started_at_epoch is None:
                self._started_at_epoch = event.timestamp_epoch
            elif event.status.value == "stopped":
                self._ended_at_epoch = event.timestamp_epoch
                self._stop_reason = event.reason
            self._timeline.append(
                {
                    "type": "status",
                    "timestamp_iso": _iso_from_epoch(event.timestamp_epoch),
                    "elapsed_seconds": self._elapsed_session_seconds(
                        event.timestamp_epoch
                    ),
                    "status": event.status.value,
                    "reason": event.reason,
                }
            )
            should_flush_immediate = event.status.value in ("running", "paused", "stopped")

        elif isinstance(event, TickSkippedEvent):
            self._skip_reasons[event.reason] += 1
            self._timeline.append(
                {
                    "type": "tick_skipped",
                    "timestamp_iso": _iso_from_epoch(event.timestamp_epoch),
                    "elapsed_seconds": self._elapsed_session_seconds(
                        event.timestamp_epoch
                    ),
                    "frame_sequence": event.frame_sequence,
                    "reason": event.reason,
                }
            )

        elif isinstance(event, DecisionEvent):
            outcome = event.outcome
            effective_route = event.effective_route or outcome.model_route
            self._raw_routes[outcome.model_route.value] += 1
            self._effective_routes[effective_route.value] += 1
            self._route_reasons[event.route_reason or "unknown"] += 1
            if event.context_notes_markdown:
                self._latest_notes_markdown = event.context_notes_markdown

            decision_entry: dict[str, Any] = {
                "type": "decision",
                "timestamp_iso": _iso_from_epoch(event.timestamp_epoch),
                "elapsed_seconds": self._elapsed_session_seconds(
                    event.timestamp_epoch
                ),
                "frame_sequence": event.frame_sequence,
                "frame_age_at_decision_seconds": _round_optional(
                    event.frame_age_at_decision_seconds
                ),
                "effective_route": effective_route.value,
                "route_reason": event.route_reason,
                "outcome": _serialize_decision_outcome(outcome),
            }
            if event.context_notes_markdown != self._last_logged_decision_notes:
                decision_entry["notes_seen_by_decision"] = event.context_notes_markdown
                self._last_logged_decision_notes = event.context_notes_markdown
            self._decisions_by_frame[event.frame_sequence] = decision_entry
            self._timeline.append(decision_entry)
            self._decisions_since_flush += 1
            if self._decisions_since_flush >= self._periodic_decision_flush:
                should_flush_debounced = True

        elif isinstance(event, UserQuestionEvent):
            question_entry: dict[str, Any] = {
                "type": "user_question",
                "question_id": event.question_id,
                "timestamp_iso": _iso_from_epoch(event.timestamp_epoch),
                "elapsed_seconds": self._elapsed_session_seconds(
                    event.timestamp_epoch
                ),
                "text": event.text,
                "tier": event.tier,
                "frame_sequence": event.frame_sequence,
            }
            self._questions.append(question_entry)
            self._timeline.append(question_entry)
            should_flush_debounced = True

        elif isinstance(event, ReplyStartedEvent):
            self._active_reply_starts[event.reply_id] = {
                "started_at_epoch": event.timestamp_epoch,
                "started_at_iso": _iso_from_epoch(event.timestamp_epoch),
                "frame_sequence": event.frame_sequence,
                "origin": event.origin.value,
                "question_id": event.question_id,
                "route": event.route.value,
                "tier": event.tier,
                "scene_age_at_start_seconds": event.scene_age_at_start_seconds,
                "media_count": event.media_count,
                "used_video_escalation": event.used_video_escalation,
            }

        elif isinstance(event, ReplyCompletedEvent):
            start_info = self._active_reply_starts.pop(event.reply_id, {})
            trigger_decision = (
                self._decisions_by_frame.get(event.frame_sequence)
                if event.origin is ReplyOrigin.PROACTIVE
                else None
            )
            result = event.result
            self._spoken_routes[event.route.value] += 1
            if event.context_notes_markdown:
                self._latest_notes_markdown = event.context_notes_markdown

            decision_latency_seconds = (
                trigger_decision["outcome"]["latency_seconds"]
                if trigger_decision is not None
                else None
            )
            reply_entry: dict[str, Any] = {
                "reply_id": event.reply_id,
                "origin": event.origin.value,
                "question_id": event.question_id,
                "timestamp_iso": _iso_from_epoch(event.timestamp_epoch),
                "elapsed_seconds": self._elapsed_session_seconds(
                    event.timestamp_epoch
                ),
                "responding_to_frame_sequence": event.frame_sequence,
                "route": event.route.value,
                "tier": event.tier,
                "model": result.model,
                "text": result.text.strip(),
                "char_count": len(result.text.strip()),
                "media_count": event.media_count,
                "used_video_escalation": event.used_video_escalation,
                "timings": {
                    "decision_latency_seconds": decision_latency_seconds,
                    "scene_age_at_reply_start_seconds": _round_optional(
                        event.scene_age_at_start_seconds
                    ),
                    "llm_ttft_seconds": _round_optional(result.ttft_s),
                    "llm_total_seconds": _round_optional(result.total_s),
                    "scene_to_first_text_seconds": _round_optional(
                        event.scene_to_first_text_seconds
                    ),
                    "scene_to_done_seconds": _round_optional(
                        event.scene_to_done_seconds
                    ),
                },
                "tokens": {
                    "input_tokens": result.input_tokens,
                    "output_tokens": result.output_tokens,
                    "reasoning_tokens": result.reasoning_tokens,
                    "cached_tokens": result.cached_tokens,
                    "image_tokens": result.image_tokens,
                },
                "state_seen_by_model": {
                    "notes_markdown": event.context_notes_markdown,
                    "match_state": dict(self._latest_match_state),
                },
                "trigger_decision": (
                    {
                        "requested_route": trigger_decision["outcome"][
                            "requested_route"
                        ],
                        "requested_route_confidence": trigger_decision["outcome"][
                            "requested_route_confidence"
                        ],
                        "route_probabilities": trigger_decision["outcome"][
                            "route_probabilities"
                        ],
                        "cumulative_confidence": trigger_decision["outcome"][
                            "cumulative_confidence"
                        ],
                        "effective_route": trigger_decision["effective_route"],
                        "route_reason": trigger_decision["route_reason"],
                        "notable_event": trigger_decision["outcome"]["notable_event"],
                        "needs_video": trigger_decision["outcome"]["needs_video"],
                    }
                    if trigger_decision is not None
                    else None
                ),
                "started_at_iso": start_info.get("started_at_iso"),
            }
            agent_route = self._agent_routes_by_reply_id.pop(event.reply_id, None)
            if agent_route is not None:
                reply_entry["agent_route"] = agent_route
            tool_activities = self._tool_activities_by_reply_id.pop(
                event.reply_id, None
            )
            if tool_activities:
                reply_entry["tool_activities"] = tool_activities
            overlay_scene = self._overlay_scenes_by_reply_id.get(event.reply_id)
            if overlay_scene is not None:
                reply_entry["overlay_scene"] = overlay_scene
            self._replies.append(reply_entry)
            self._timeline.append({"type": "reply_completed", **reply_entry})
            should_flush_immediate = True

        elif isinstance(event, ReplyCancelledEvent):
            start_info = self._active_reply_starts.pop(event.reply_id, {})
            cancelled_entry: dict[str, Any] = {
                "type": "reply_cancelled",
                "reply_id": event.reply_id,
                "origin": start_info.get("origin"),
                "question_id": start_info.get("question_id"),
                "timestamp_iso": _iso_from_epoch(event.timestamp_epoch),
                "elapsed_seconds": self._elapsed_session_seconds(
                    event.timestamp_epoch
                ),
                "responding_to_frame_sequence": start_info.get("frame_sequence"),
                "route": start_info.get("route"),
                "partial_text": event.partial_text,
            }
            agent_route = self._agent_routes_by_reply_id.pop(event.reply_id, None)
            if agent_route is not None:
                cancelled_entry["agent_route"] = agent_route
            tool_activities = self._tool_activities_by_reply_id.pop(
                event.reply_id, None
            )
            if tool_activities:
                cancelled_entry["tool_activities"] = tool_activities
            overlay_scene = self._overlay_scenes_by_reply_id.pop(event.reply_id, None)
            if overlay_scene is not None:
                cancelled_entry["overlay_scene"] = overlay_scene
            self._cancelled_replies.append(cancelled_entry)
            self._timeline.append(cancelled_entry)
            should_flush_immediate = True

        elif isinstance(event, StateUpdatedEvent):
            is_llm_notes_update = (
                event.input_tokens > 0 or event.output_tokens > 0
            )
            notes_changed = event.notes_markdown != self._latest_notes_markdown
            if is_llm_notes_update or notes_changed:
                self._latest_notes_markdown = event.notes_markdown
                state_entry = {
                    "type": "state_updated",
                    "timestamp_iso": _iso_from_epoch(event.timestamp_epoch),
                    "elapsed_seconds": self._elapsed_session_seconds(
                        event.timestamp_epoch
                    ),
                    "frame_sequence": event.frame_sequence,
                    "latency_seconds": round(event.latency_seconds, 3),
                    "input_tokens": event.input_tokens,
                    "output_tokens": event.output_tokens,
                    "char_count": len(event.notes_markdown),
                    "notes_markdown": event.notes_markdown,
                }
                self._state_updates.append(state_entry)
                self._timeline.append(state_entry)
            should_flush_debounced = True

        elif isinstance(event, SessionErrorEvent):
            error_entry = {
                "type": "error",
                "timestamp_iso": _iso_from_epoch(event.timestamp_epoch),
                "elapsed_seconds": self._elapsed_session_seconds(
                    event.timestamp_epoch
                ),
                "stage": event.stage,
                "message": event.message,
                "recoverable": event.recoverable,
            }
            self._errors.append(error_entry)
            self._timeline.append(error_entry)
            should_flush_immediate = True

        if should_flush_immediate:
            self.flush()
        elif should_flush_debounced:
            self._flush_if_interval_elapsed()

    def finalize(
        self,
        snapshot: SessionSnapshot,
        *,
        tts_stats: Any | None = None,
    ) -> Path:
        """Record final ``SessionSnapshot`` and ``TTSStats``, then flush atomically."""
        self._status = snapshot.status.value
        if self._ended_at_epoch is None:
            self._ended_at_epoch = time.time()
        self._latest_match_state = dict(snapshot.match_state)
        notes_block = snapshot.match_state.get("notes")
        if isinstance(notes_block, Mapping):
            markdown = notes_block.get("markdown")
            if isinstance(markdown, str) and markdown:
                self._latest_notes_markdown = markdown

        if tts_stats is not None:
            self._tts_summary = {
                "sentences_synthesized": getattr(
                    tts_stats, "sentences_synthesized", 0
                ),
                "interrupts_count": getattr(tts_stats, "interrupts_count", 0),
                "errors_count": getattr(tts_stats, "errors_count", 0),
                "last_ttfa_seconds": _round_optional(
                    getattr(tts_stats, "last_ttfa_seconds", None)
                ),
            }
        self.flush(snapshot=snapshot)
        return self._output_path

    def build_payload(
        self, *, snapshot: SessionSnapshot | None = None
    ) -> dict[str, Any]:
        """Assemble the complete JSON-serializable session document."""
        now_epoch = time.time()
        end_or_now = (
            self._ended_at_epoch if self._ended_at_epoch is not None else now_epoch
        )
        duration_seconds = (
            round(max(0.0, end_or_now - self._started_at_epoch), 3)
            if self._started_at_epoch is not None
            else 0.0
        )

        llm_ttfts = [
            float(item["timings"]["llm_ttft_seconds"])
            for item in self._replies
            if item["timings"]["llm_ttft_seconds"] is not None
        ]
        scene_first_texts = [
            float(item["timings"]["scene_to_first_text_seconds"])
            for item in self._replies
            if item["timings"]["scene_to_first_text_seconds"] is not None
        ]
        scene_dones = [
            float(item["timings"]["scene_to_done_seconds"])
            for item in self._replies
            if item["timings"]["scene_to_done_seconds"] is not None
        ]
        char_counts = [int(item["char_count"]) for item in self._replies]

        summary: dict[str, Any] = {
            "duration_seconds": duration_seconds,
            "ticks_completed": (
                snapshot.ticks_completed
                if snapshot is not None
                else len(self._decisions_by_frame)
            ),
            "ticks_skipped": (
                snapshot.ticks_skipped
                if snapshot is not None
                else sum(self._skip_reasons.values())
            ),
            "motion_ticks_skipped": (
                snapshot.motion_ticks_skipped
                if snapshot is not None
                else self._skip_reasons.get("low_motion", 0)
            ),
            "skip_reasons": dict(self._skip_reasons),
            "decisions_made": len(self._decisions_by_frame),
            "raw_decision_routes": dict(self._raw_routes),
            "effective_post_l1_routes": dict(self._effective_routes),
            "l1_route_reasons": dict(self._route_reasons),
            "questions_asked": len(self._questions),
            "replies_completed": len(self._replies),
            "replies_by_route": dict(self._spoken_routes),
            "replies_cancelled": len(self._cancelled_replies),
            "routes_downgraded": (
                snapshot.routes_downgraded if snapshot is not None else None
            ),
            "video_escalations": (
                snapshot.video_escalations
                if snapshot is not None
                else sum(
                    1 for item in self._replies if item.get("used_video_escalation")
                )
            ),
            "state_updates_completed": len(self._state_updates),
            "errors_count": len(self._errors),
            "avg_reply_chars": (
                round(float(statistics.mean(char_counts)), 1)
                if char_counts
                else 0.0
            ),
            "llm_ttft_median_seconds": _median_optional(llm_ttfts),
            "llm_ttft_max_seconds": _max_optional(llm_ttfts),
            "scene_to_first_text_median_seconds": _median_optional(scene_first_texts),
            "scene_to_first_text_max_seconds": _max_optional(scene_first_texts),
            "scene_to_done_median_seconds": _median_optional(scene_dones),
            "scene_to_done_max_seconds": _max_optional(scene_dones),
            "tts": self._tts_summary,
        }

        return {
            "schema_version": 1,
            "status": self._status,
            "stop_reason": self._stop_reason,
            "started_at_iso": (
                _iso_from_epoch(self._started_at_epoch)
                if self._started_at_epoch is not None
                else None
            ),
            "updated_at_iso": _iso_from_epoch(now_epoch),
            "ended_at_iso": (
                _iso_from_epoch(self._ended_at_epoch)
                if self._ended_at_epoch is not None
                else None
            ),
            "target_window": self._target_label,
            "game_slug": self._game_slug,
            "engine": self._engine_name,
            "models": self._models_metadata,
            "session_config": self._serialized_config,
            "summary": summary,
            "latest_state": {
                "notes_markdown": self._latest_notes_markdown,
                "match_state": self._latest_match_state,
            },
            "questions": list(self._questions),
            "replies": list(self._replies),
            "state_updates": list(self._state_updates),
            "errors": list(self._errors),
            "timeline": list(self._timeline),
        }

    def flush(self, *, snapshot: SessionSnapshot | None = None) -> None:
        """Atomically persist the current JSON document to ``output_path``."""
        self._decisions_since_flush = 0
        self._last_flush_monotonic = self._monotonic_clock()
        self._flush_count += 1
        payload = self.build_payload(snapshot=snapshot)
        serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
        try:
            atomic_write_text(self._output_path, serialized)
        except OSError:
            # Telemetry persistence must never crash an active game session.
            return
        if not self._pruned_old_logs and self._max_saved_logs > 0:
            self._pruned_old_logs = True
            with contextlib.suppress(OSError):
                prune_old_session_logs(
                    self._output_path.parent,
                    max_saved_logs=max(0, self._max_saved_logs - 1),
                    exclude_path=self._output_path,
                )
