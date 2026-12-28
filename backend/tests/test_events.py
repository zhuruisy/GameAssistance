"""Offline unit tests for outbound JSON event contracts and SSE wire framing."""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from datetime import datetime
from pathlib import Path
from typing import Any

from app.engines.base import ReplyResult, Turn
from app.events import (
    KNOWN_SSE_EVENT_TYPES,
    OutboundSSEEvent,
    build_controller_snapshot_payload,
    build_outbound_event_from_session_event,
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
    format_sse_event,
    format_sse_keepalive,
    serialize_session_event,
)
from app.session.types import (
    DecisionEvent,
    DecisionOutcome,
    ModelRoute,
    ReplyCancelledEvent,
    ReplyCompletedEvent,
    ReplyOrigin,
    ReplyPhaseEvent,
    ReplyStartedEvent,
    ReplyTextDeltaEvent,
    SessionErrorEvent,
    SessionSnapshot,
    SessionStatus,
    SessionStatusEvent,
    StateUpdatedEvent,
    TickSkippedEvent,
    UserQuestionEvent,
)
from app.state import MatchState, PacingMode, StateSource
from app.tts.base import TTSConfig, TTSStats


def _parse_single_sse_frame(frame: str) -> tuple[str, str, dict[str, Any]]:
    """Parse one formatted SSE event frame and verify RFC single-line framing."""
    if not frame.endswith("\n\n"):
        raise AssertionError(f"SSE frame must terminate with blank line: {frame!r}")
    body = frame[:-2]
    lines = body.split("\n")
    if len(lines) != 3:
        raise AssertionError(
            f"Expected exactly 3 lines (id/event/data), got {len(lines)}: {lines!r}"
        )
    if not lines[0].startswith("id: "):
        raise AssertionError(f"Missing id line: {lines[0]!r}")
    if not lines[1].startswith("event: "):
        raise AssertionError(f"Missing event line: {lines[1]!r}")
    if not lines[2].startswith("data: "):
        raise AssertionError(f"Missing data line: {lines[2]!r}")
    return (
        lines[0][len("id: ") :],
        lines[1][len("event: ") :],
        json.loads(lines[2][len("data: ") :]),
    )


def _sample_decision_outcome() -> DecisionOutcome:
    return DecisionOutcome(
        gameplay_active=True,
        gameplay_active_confidence=0.98765,
        notable_event=True,
        notable_event_confidence=0.81234,
        needs_state_update=False,
        needs_state_update_confidence=0.22334,
        model_route=ModelRoute.TACTICAL_ADVICE,
        model_route_confidence=0.41556,
        needs_video=True,
        needs_video_confidence=0.77889,
        latency_seconds=0.53789,
        input_tokens=612,
        image_tokens=527,
        used_decision_api=True,
        model_route_probabilities=(
            (ModelRoute.NONE_SILENT, 0.08444),
            (ModelRoute.FAST_COMPANION, 0.21),
            (ModelRoute.TACTICAL_ADVICE, 0.41556),
            (ModelRoute.STRONG_ADVICE, 0.29),
        ),
    )


class TestEventsModuleIsolation(unittest.TestCase):
    def test_importing_app_events_does_not_import_fastapi(self) -> None:
        backend_root = Path(__file__).resolve().parents[1]
        probe_script = (
            "import json, sys, app.events; "
            "print(json.dumps({"
            "'fastapi': 'fastapi' in sys.modules, "
            "'starlette': 'starlette' in sys.modules, "
            "'uvicorn': 'uvicorn' in sys.modules"
            "}))"
        )
        completed = subprocess.run(
            [sys.executable, "-c", probe_script],
            cwd=backend_root,
            capture_output=True,
            text=True,
            check=True,
        )
        loaded_flags = json.loads(completed.stdout.strip())
        self.assertEqual(
            loaded_flags,
            {"fastapi": False, "starlette": False, "uvicorn": False},
        )


class TestSessionEventSerialization(unittest.TestCase):
    def test_all_nine_session_events_serialize_cleanly(self) -> None:
        base_epoch = 1766430000.4567
        outcome = _sample_decision_outcome()
        reply_result = ReplyResult(
            text="这波拉扯太帅了！\n记得先把蓝鸟拿下。",
            model="gemini-4-helium",
            ttft_s=1.23456,
            total_s=2.87654,
            input_tokens=1500,
            output_tokens=48,
            reasoning_tokens=12,
            cached_tokens=300,
            cache_write_tokens=100,
            image_tokens=1100,
        )

        # 1. SessionStatusEvent
        event_type, timestamp_epoch, payload = serialize_session_event(
            SessionStatusEvent(
                status=SessionStatus.RUNNING,
                reason="started",
                timestamp_epoch=base_epoch,
            )
        )
        self.assertEqual(event_type, "session_status")
        self.assertEqual(timestamp_epoch, base_epoch)
        self.assertEqual(payload, {"status": "running", "reason": "started"})
        self.assertIs(type(payload["status"]), str)

        # 2. TickSkippedEvent
        event_type, timestamp_epoch, payload = serialize_session_event(
            TickSkippedEvent(
                reason="low_motion",
                frame_sequence=17,
                timestamp_epoch=base_epoch + 1,
            )
        )
        self.assertEqual(event_type, "tick_skipped")
        self.assertEqual(payload, {"reason": "low_motion", "frame_sequence": 17})

        _, _, none_frame_payload = serialize_session_event(
            TickSkippedEvent(
                reason="no_frame_yet",
                frame_sequence=None,
                timestamp_epoch=base_epoch + 1.5,
            )
        )
        self.assertIsNone(none_frame_payload["frame_sequence"])

        # 3. DecisionEvent
        event_type, timestamp_epoch, payload = serialize_session_event(
            DecisionEvent(
                frame_sequence=18,
                outcome=outcome,
                timestamp_epoch=base_epoch + 2,
                effective_route=ModelRoute.FAST_COMPANION,
                route_reason="tactical_cooldown_downgraded",
                frame_captured_at_monotonic=123.45,
                frame_age_at_decision_seconds=0.61234,
                context_notes_markdown="- 第 1 天商店\n- 蓝鸟 2 金",
            )
        )
        self.assertEqual(event_type, "decision")
        self.assertEqual(payload["frame_sequence"], 18)
        self.assertEqual(payload["effective_route"], "fast_companion")
        self.assertEqual(payload["route_reason"], "tactical_cooldown_downgraded")
        self.assertEqual(payload["frame_age_at_decision_seconds"], 0.612)
        self.assertEqual(payload["context_notes_markdown"], "- 第 1 天商店\n- 蓝鸟 2 金")
        self.assertNotIn("frame_captured_at_monotonic", payload)
        outcome_payload = payload["outcome"]
        self.assertEqual(outcome_payload["requested_route"], "tactical_advice")
        self.assertEqual(outcome_payload["requested_route_confidence"], 0.4156)
        self.assertEqual(outcome_payload["latency_seconds"], 0.538)
        self.assertEqual(
            outcome_payload["route_probabilities"],
            {
                "none_silent": 0.0844,
                "fast_companion": 0.21,
                "tactical_advice": 0.4156,
                "strong_advice": 0.29,
            },
        )
        self.assertEqual(
            outcome_payload["cumulative_confidence"],
            {
                "strong_advice": 0.29,
                "tactical_advice": 0.7056,
                "fast_companion": 0.9156,
            },
        )

        # DecisionEvent fallback when effective_route is None
        _, _, fallback_decision_payload = serialize_session_event(
            DecisionEvent(
                frame_sequence=19,
                outcome=outcome,
                timestamp_epoch=base_epoch + 2.5,
                effective_route=None,
            )
        )
        self.assertEqual(
            fallback_decision_payload["effective_route"], "tactical_advice"
        )

        # 4. StateUpdatedEvent
        markdown_path = Path("games") / "the-bazaar" / "current_state.md"
        event_type, timestamp_epoch, payload = serialize_session_event(
            StateUpdatedEvent(
                frame_sequence=20,
                notes_markdown="- 阶段：商店\n- 资产：摇钱树",
                markdown_path=markdown_path,
                latency_seconds=1.8456,
                input_tokens=1120,
                output_tokens=95,
                timestamp_epoch=base_epoch + 3,
            )
        )
        self.assertEqual(event_type, "state_updated")
        self.assertEqual(payload["markdown_path"], str(markdown_path))
        self.assertIs(type(payload["markdown_path"]), str)
        self.assertEqual(payload["latency_seconds"], 1.846)
        self.assertEqual(payload["input_tokens"], 1120)
        self.assertEqual(payload["output_tokens"], 95)

        # 5. ReplyStartedEvent (proactive default and user_ask override)
        event_type, timestamp_epoch, payload = serialize_session_event(
            ReplyStartedEvent(
                reply_id=4,
                route=ModelRoute.STRONG_ADVICE,
                tier="strong",
                frame_sequence=21,
                timestamp_epoch=base_epoch + 4,
                scene_age_at_start_seconds=0.8129,
                media_count=2,
                used_video_escalation=True,
            )
        )
        self.assertEqual(event_type, "reply_started")
        self.assertEqual(
            payload,
            {
                "reply_id": 4,
                "origin": "proactive",
                "question_id": None,
                "route": "strong_advice",
                "tier": "strong",
                "frame_sequence": 21,
                "scene_age_at_start_seconds": 0.813,
                "media_count": 2,
                "used_video_escalation": True,
            },
        )

        # 5b. UserQuestionEvent -> user_message
        event_type, timestamp_epoch, payload = serialize_session_event(
            UserQuestionEvent(
                question_id=7,
                text="先出 BKB 还是分身？",
                tier="strong",
                frame_sequence=21,
                timestamp_epoch=base_epoch + 4.2,
            )
        )
        self.assertEqual(event_type, "user_message")
        self.assertIn(event_type, KNOWN_SSE_EVENT_TYPES)
        self.assertEqual(
            payload,
            {
                "question_id": 7,
                "text": "先出 BKB 还是分身？",
                "tier": "strong",
                "frame_sequence": 21,
                "input_source": "text",
            },
        )

        # User-ask ReplyStartedEvent carries origin & question_id
        _, _, ask_started_payload = serialize_session_event(
            ReplyStartedEvent(
                reply_id=6,
                route=ModelRoute.STRONG_ADVICE,
                tier="strong",
                frame_sequence=21,
                timestamp_epoch=base_epoch + 4.3,
                origin=ReplyOrigin.USER_ASK,
                question_id=7,
            )
        )
        self.assertEqual(ask_started_payload["origin"], "user_ask")
        self.assertEqual(ask_started_payload["question_id"], 7)

        # 6. ReplyTextDeltaEvent (explicit and default now_epoch)
        event_type, timestamp_epoch, payload = serialize_session_event(
            ReplyTextDeltaEvent(reply_id=4, text="这波拉扯"),
            now_epoch=base_epoch + 4.5,
        )
        self.assertEqual(event_type, "reply_delta")
        self.assertEqual(timestamp_epoch, base_epoch + 4.5)
        self.assertEqual(payload, {"reply_id": 4, "text": "这波拉扯"})

        default_type, default_epoch, _ = serialize_session_event(
            ReplyTextDeltaEvent(reply_id=4, text="稳！")
        )
        self.assertEqual(default_type, "reply_delta")
        self.assertGreater(default_epoch, 1_700_000_000.0)

        # 7. ReplyCompletedEvent
        event_type, timestamp_epoch, payload = serialize_session_event(
            ReplyCompletedEvent(
                reply_id=4,
                route=ModelRoute.TACTICAL_ADVICE,
                tier="medium",
                frame_sequence=21,
                result=reply_result,
                timestamp_epoch=base_epoch + 5,
                scene_age_at_start_seconds=0.8129,
                scene_to_first_text_seconds=2.0476,
                scene_to_done_seconds=3.6894,
                context_notes_markdown="- 核心资产：摇钱树",
                media_count=1,
                used_video_escalation=False,
            )
        )
        self.assertEqual(event_type, "reply_completed")
        self.assertEqual(payload["reply_id"], 4)
        self.assertEqual(payload["origin"], "proactive")
        self.assertIsNone(payload["question_id"])
        self.assertEqual(payload["route"], "tactical_advice")
        self.assertEqual(payload["tier"], "medium")
        self.assertEqual(payload["model"], "gemini-4-helium")
        self.assertEqual(payload["text"], "这波拉扯太帅了！\n记得先把蓝鸟拿下。")
        self.assertEqual(payload["llm_ttft_seconds"], 1.235)
        self.assertEqual(payload["llm_total_seconds"], 2.877)
        self.assertEqual(payload["scene_age_at_start_seconds"], 0.813)
        self.assertEqual(payload["scene_to_first_text_seconds"], 2.048)
        self.assertEqual(payload["scene_to_done_seconds"], 3.689)
        self.assertEqual(
            payload["tokens"],
            {
                "input_tokens": 1500,
                "output_tokens": 48,
                "reasoning_tokens": 12,
                "cached_tokens": 300,
                "cache_write_tokens": 100,
                "image_tokens": 1100,
            },
        )

        # ReplyCompletedEvent with optional ttft_s=None
        _, _, no_ttft_payload = serialize_session_event(
            ReplyCompletedEvent(
                reply_id=5,
                route=ModelRoute.FAST_COMPANION,
                tier="fast",
                frame_sequence=22,
                result=ReplyResult(
                    text="稳！",
                    model="gemini-3.5-flash",
                    ttft_s=None,
                    total_s=0.4567,
                    input_tokens=400,
                    output_tokens=4,
                    reasoning_tokens=0,
                ),
                timestamp_epoch=base_epoch + 5.5,
            )
        )
        self.assertIsNone(no_ttft_payload["llm_ttft_seconds"])
        self.assertEqual(no_ttft_payload["llm_total_seconds"], 0.457)
        self.assertIsNone(no_ttft_payload["scene_to_first_text_seconds"])
        self.assertIsNone(no_ttft_payload["scene_to_done_seconds"])

        # 8. ReplyCancelledEvent
        event_type, timestamp_epoch, payload = serialize_session_event(
            ReplyCancelledEvent(
                reply_id=5,
                partial_text="先等等——",
                timestamp_epoch=base_epoch + 6,
            )
        )
        self.assertEqual(event_type, "reply_cancelled")
        self.assertEqual(payload, {"reply_id": 5, "partial_text": "先等等——"})

        # 9. SessionErrorEvent
        event_type, timestamp_epoch, payload = serialize_session_event(
            SessionErrorEvent(
                stage="reply",
                message="Upstream timed out.",
                recoverable=True,
                timestamp_epoch=base_epoch + 7,
            )
        )
        self.assertEqual(event_type, "session_error")
        self.assertEqual(
            payload,
            {
                "stage": "reply",
                "message": "Upstream timed out.",
                "recoverable": True,
            },
        )

        # Wrapper helper builds a complete OutboundSSEEvent
        outbound = build_outbound_event_from_session_event(
            ReplyTextDeltaEvent(reply_id=4, text="太秀了"),
            event_id=99,
            now_epoch=base_epoch + 8,
        )
        self.assertEqual(outbound.event_id, 99)
        self.assertEqual(outbound.event_type, "reply_delta")
        self.assertIn(outbound.event_type, KNOWN_SSE_EVENT_TYPES)

    def test_unsupported_session_event_raises_type_error(self) -> None:
        with self.assertRaises(TypeError):
            serialize_session_event(object())  # type: ignore[arg-type]


class TestSnapshotAndTtsPayloadBuilders(unittest.TestCase):
    def test_build_tts_status_payload_active_and_disabled(self) -> None:
        tts_config = TTSConfig(
            model="bytedance-seed/seed-tts-3-0",
            voice="multi_female_kailangjiejie_v3_uranus_bigtts",
            speed=1.1256,
            volume=0.8556,
            output_device="USB Headset",
        )
        tts_stats = TTSStats(
            sentences_enqueued=6,
            sentences_synthesized=5,
            sentences_cancelled=1,
            interrupts_count=1,
            errors_count=0,
            bytes_played=48000,
            last_ttfa_seconds=0.5624,
            is_speaking=True,
            is_muted=True,
        )

        active_payload = build_tts_status_payload(
            enabled=True,
            status_reason="active",
            config=tts_config,
            stats=tts_stats,
        )
        self.assertEqual(
            active_payload,
            {
                "enabled": True,
                "status_reason": "active",
                "muted": True,
                "model": "bytedance-seed/seed-tts-3-0",
                "voice": "multi_female_kailangjiejie_v3_uranus_bigtts",
                "speed": 1.126,
                "volume": 0.856,
                "output_device": "USB Headset",
                "stats": {
                    "sentences_enqueued": 6,
                    "sentences_synthesized": 5,
                    "sentences_cancelled": 1,
                    "interrupts_count": 1,
                    "errors_count": 0,
                    "bytes_played": 48000,
                    "last_ttfa_seconds": 0.562,
                    "is_speaking": True,
                    "is_muted": True,
                },
            },
        )

        explicit_unmuted = build_tts_status_payload(
            enabled=True,
            status_reason="active",
            muted=False,
            config=tts_config,
            stats=tts_stats,
            voice="custom_voice",
        )
        self.assertFalse(explicit_unmuted["muted"])
        self.assertEqual(explicit_unmuted["voice"], "custom_voice")

        disabled_payload = build_tts_status_payload(
            enabled=False,
            status_reason="missing_api_key",
        )
        self.assertEqual(
            disabled_payload,
            {
                "enabled": False,
                "status_reason": "missing_api_key",
                "muted": False,
                "model": None,
                "voice": None,
                "speed": None,
                "volume": 1.0,
                "output_device": None,
                "stats": None,
            },
        )

    def test_controller_snapshot_schema_matches_between_idle_and_active(self) -> None:
        idle_payload = build_controller_snapshot_payload(
            active=False,
            subscribers_count=2,
            last_event_id=7,
        )
        self.assertFalse(idle_payload["active"])
        self.assertEqual(idle_payload["status"], "idle")
        self.assertIsNone(idle_payload["session_id"])
        self.assertIsNone(idle_payload["target_hwnd"])
        self.assertIsNone(idle_payload["session"])
        self.assertEqual(idle_payload["subscribers_count"], 2)
        self.assertEqual(idle_payload["last_event_id"], 7)
        self.assertFalse(idle_payload["tts"]["enabled"])
        self.assertEqual(idle_payload["tts"]["status_reason"], "idle")
        self.assertEqual(idle_payload["chat_history"], [])

        match_state = MatchState(game_slug="The Bazaar")
        match_state.set_field(
            "gameplay_active",
            True,
            source=StateSource.DECISION,
            frame_sequence=10,
            confidence=0.96,
            updated_at=100.0,
            updated_at_epoch=1766430000.0,
        )
        match_state.update_notes(
            "- 阶段：第 1 天商店\n- 资产：摇钱树",
            frame_sequence=10,
            updated_at=100.0,
            updated_at_epoch=1766430000.0,
        )
        snapshot = SessionSnapshot(
            status=SessionStatus.PAUSED,
            game_slug="the-bazaar",
            started_at_epoch=1766429900.1234,
            ticks_completed=12,
            ticks_skipped=3,
            decisions_made=9,
            replies_completed=2,
            replies_cancelled=1,
            state_updates_completed=2,
            errors_count=0,
            last_frame_sequence=10,
            last_reply_age_seconds=14.5678,
            last_decision=_sample_decision_outcome(),
            recent_turns=(Turn(role="assistant", text="蓝鸟直接拿下！"),),
            match_state=match_state.to_dict(now_monotonic=105.0),
            context_markdown=match_state.render_context_markdown(now_monotonic=105.0),
            motion_ticks_skipped=2,
            routes_downgraded=1,
            video_escalations=1,
            pacing_mode=PacingMode.STRATEGY,
        )
        log_path = Path("backend") / "captures" / "sessions" / "session-test.json"
        active_payload = build_controller_snapshot_payload(
            active=True,
            session_id=3,
            session_snapshot=snapshot,
            target_label="The Bazaar",
            target_hwnd=123456,
            engine_name="gemini",
            models={"fast": "gemini-3.5-flash", "strong": "gemini-4-neon"},
            dry_run=False,
            session_log_path=log_path,
            tts_status=build_tts_status_payload(
                enabled=True,
                status_reason="active",
                config=TTSConfig(),
                stats=TTSStats(sentences_synthesized=2),
            ),
            subscribers_count=1,
            last_event_id=42,
            chat_history=(
                {
                    "item_id": "q-1",
                    "kind": "user",
                    "question_id": 1,
                    "text": "蓝鸟值得拿吗？",
                    "tier": "medium",
                    "frame_sequence": 10,
                },
            ),
        )

        # Identical top-level contract keys across idle and active states.
        self.assertEqual(set(idle_payload.keys()), set(active_payload.keys()))
        self.assertEqual(len(active_payload["chat_history"]), 1)
        self.assertEqual(active_payload["chat_history"][0]["item_id"], "q-1")
        self.assertTrue(active_payload["active"])
        self.assertEqual(active_payload["status"], "paused")
        self.assertEqual(active_payload["session_id"], 3)
        self.assertEqual(active_payload["target_hwnd"], 123456)
        self.assertEqual(active_payload["game_slug"], "the-bazaar")
        self.assertEqual(active_payload["pacing_mode"], "strategy")
        self.assertEqual(active_payload["session_log_path"], str(log_path))
        self.assertEqual(
            active_payload["session"]["recent_turns"],
            [{"role": "assistant", "text": "蓝鸟直接拿下！"}],
        )
        self.assertEqual(
            active_payload["session"]["match_state"]["structured_fields"][
                "gameplay_active"
            ]["source"],
            "decision",
        )
        self.assertIs(
            type(
                active_payload["session"]["match_state"]["structured_fields"][
                    "gameplay_active"
                ]["source"]
            ),
            str,
        )
        # Ensure full JSON serialization succeeds with allow_nan=False.
        encoded = json.dumps(active_payload, ensure_ascii=False, allow_nan=False)
        self.assertIn("蓝鸟直接拿下！", encoded)

    def test_controller_snapshot_validates_counters(self) -> None:
        with self.assertRaises(ValueError):
            build_controller_snapshot_payload(active=False, session_id=0)
        with self.assertRaises(ValueError):
            build_controller_snapshot_payload(active=False, target_hwnd=0)
        with self.assertRaises(ValueError):
            build_controller_snapshot_payload(active=False, subscribers_count=-1)
        with self.assertRaises(ValueError):
            build_controller_snapshot_payload(active=False, last_event_id=-1)
        with self.assertRaises(ValueError):
            build_controller_snapshot_payload(
                active=False, subscribers_count=True  # type: ignore[arg-type]
            )


class TestSSEFramingAndValidation(unittest.TestCase):
    def test_format_sse_event_keeps_multiline_utf8_on_single_data_line(self) -> None:
        multiline_text = "第一行：先买蓝鸟\n第二行：别乱刷新\r\ndata: injected"
        outbound = OutboundSSEEvent(
            event_id=12,
            event_type="state_updated",
            timestamp_epoch=1766430000.1234,
            payload={
                "frame_sequence": 33,
                "notes_markdown": multiline_text,
            },
        )
        frame = format_sse_event(outbound)
        # UTF-8 Chinese characters must NOT be \uXXXX escaped.
        self.assertIn("第一行：先买蓝鸟", frame)
        self.assertNotIn("\\u7b2c", frame)

        parsed_id, parsed_event, parsed_envelope = _parse_single_sse_frame(frame)
        self.assertEqual(parsed_id, "12")
        self.assertEqual(parsed_event, "state_updated")
        self.assertEqual(parsed_envelope["event_id"], 12)
        self.assertEqual(parsed_envelope["event_type"], "state_updated")
        self.assertEqual(parsed_envelope["timestamp_epoch"], 1766430000.123)
        self.assertIsInstance(parsed_envelope["timestamp_iso"], str)
        self.assertEqual(
            parsed_envelope["payload"]["notes_markdown"], multiline_text
        )

    def test_format_sse_event_rejects_nan_and_infinity(self) -> None:
        for non_finite in (float("nan"), float("inf"), float("-inf")):
            outbound = OutboundSSEEvent(
                event_id=1,
                event_type="decision",
                timestamp_epoch=1766430000.0,
                payload={"broken_metric": non_finite},
            )
            with self.assertRaises(ValueError):
                format_sse_event(outbound)

    def test_outbound_event_validation_and_epoch_zero_safety(self) -> None:
        with self.assertRaises(ValueError):
            OutboundSSEEvent(
                event_id=0,
                event_type="snapshot",
                timestamp_epoch=1766430000.0,
                payload={},
            )
        with self.assertRaises(ValueError):
            OutboundSSEEvent(
                event_id=True,  # type: ignore[arg-type]
                event_type="snapshot",
                timestamp_epoch=1766430000.0,
                payload={},
            )
        with self.assertRaises(ValueError):
            OutboundSSEEvent(
                event_id=1,
                event_type="snapshot\nevent: forged",
                timestamp_epoch=1766430000.0,
                payload={},
            )
        with self.assertRaises(ValueError):
            OutboundSSEEvent(
                event_id=1,
                event_type="   ",
                timestamp_epoch=1766430000.0,
                payload={},
            )
        with self.assertRaises(ValueError):
            OutboundSSEEvent(
                event_id=1,
                event_type="snapshot",
                timestamp_epoch=float("nan"),
                payload={},
            )
        with self.assertRaises(TypeError):
            OutboundSSEEvent(
                event_id=1,
                event_type="snapshot",
                timestamp_epoch=1766430000.0,
                payload="not-a-dict",  # type: ignore[arg-type]
            )
        with self.assertRaises(TypeError):
            format_sse_event({"not": "outbound"})  # type: ignore[arg-type]

        # Epoch 0.0 must never raise OSError on negative-UTC Windows hosts.
        epoch_zero_event = OutboundSSEEvent(
            event_id=1,
            event_type=" snapshot ",
            timestamp_epoch=0.0,
            payload={"active": False},
        )
        self.assertEqual(epoch_zero_event.event_type, "snapshot")
        frame = format_sse_event(epoch_zero_event)
        _, parsed_event, parsed_envelope = _parse_single_sse_frame(frame)
        self.assertEqual(parsed_event, "snapshot")
        parsed_timestamp = datetime.fromisoformat(parsed_envelope["timestamp_iso"])
        self.assertEqual(parsed_timestamp.timestamp(), 0.0)

    def test_format_sse_keepalive_sanitizes_control_characters(self) -> None:
        self.assertEqual(format_sse_keepalive(), ": keepalive\n\n")
        self.assertEqual(format_sse_keepalive("heartbeat"), ": heartbeat\n\n")
        self.assertEqual(
            format_sse_keepalive("ping\nevent: fake\r\ndata: {}\x00"),
            ": ping event: fake data: {}\n\n",
        )
        self.assertEqual(format_sse_keepalive("   \r\n  "), ":\n\n")
        with self.assertRaises(TypeError):
            format_sse_keepalive(123)  # type: ignore[arg-type]


class TestStep12cToolActivityAndMatchStateEvents(unittest.TestCase):
    """Verify the 17 SSE events (including overlay_scene & overlay_dismiss), match_state delta, and agent_backend."""

    def test_known_sse_event_types_has_seventeen_named_events(self) -> None:
        self.assertEqual(len(KNOWN_SSE_EVENT_TYPES), 18)
        self.assertIn("tool_activity", KNOWN_SSE_EVENT_TYPES)
        self.assertIn("reply_phase", KNOWN_SSE_EVENT_TYPES)
        self.assertIn("settings_updated", KNOWN_SSE_EVENT_TYPES)
        self.assertIn("voice_status", KNOWN_SSE_EVENT_TYPES)
        self.assertIn("overlay_scene", KNOWN_SSE_EVENT_TYPES)
        self.assertIn("overlay_dismiss", KNOWN_SSE_EVENT_TYPES)

    def test_reply_phase_and_tool_progress_sub_step_framing(self) -> None:
        phase_event = ReplyPhaseEvent(
            reply_id=4,
            question_id=2,
            phase="reasoning",
            detail="deep",
            timestamp_epoch=1766430300.0,
        )
        event_type, _, payload = serialize_session_event(phase_event)
        self.assertEqual(event_type, "reply_phase")
        self.assertEqual(
            payload,
            {
                "reply_id": 4,
                "question_id": 2,
                "phase": "reasoning",
                "detail": "deep",
            },
        )
        outbound_phase = build_outbound_reply_phase_event(
            event_id=30,
            reply_id=4,
            question_id=2,
            phase="routing",
            detail="",
            timestamp_epoch=1766430301.0,
        )
        phase_id, phase_name, phase_envelope = _parse_single_sse_frame(
            format_sse_event(outbound_phase)
        )
        self.assertEqual(phase_id, "30")
        self.assertEqual(phase_name, "reply_phase")
        self.assertEqual(phase_envelope["payload"]["phase"], "routing")

        with self.assertRaises(ValueError):
            build_reply_phase_payload(reply_id=4, phase="not_a_real_phase")

        progress_payload = build_tool_activity_payload(
            reply_id=4,
            question_id=2,
            call_id="call-wiki-1",
            tool_name="build_or_update_game_wiki",
            status="progress",
            sub_step="drafting_wiki",
            arguments_summary='game_name="Dota 2"',
            result_summary="Dota 2",
        )
        self.assertEqual(progress_payload["status"], "progress")
        self.assertEqual(progress_payload["sub_step"], "drafting_wiki")

    def test_overlay_scene_payload_and_single_line_sse_framing(self) -> None:
        scene_payload = build_overlay_scene_payload(
            {
                "reply_id": 5,
                "question_id": 2,
                "game_slug": "dota-2",
                "spoken_summary": "先做 BKB。",
                "card": {
                    "card_type": "item_recommendation",
                    "title": "下件装备建议",
                    "items": [
                        {
                            "name": "Black King Bar",
                            "category": "defense",
                            "status": "buy_now",
                            "reason_tag": "反控保命",
                        }
                    ],
                },
                "annotations": [
                    {
                        "annotation_id": "shop-1",
                        "box_2d": [720, 810, 780, 890],
                        "label": "点击购买",
                        "style": "pulse_ring",
                        "tone": "recommend",
                        "step_number": 1,
                    }
                ],
            }
        )
        self.assertEqual(scene_payload["reply_id"], 5)
        self.assertEqual(scene_payload["annotations"][0]["box_2d"], [720, 810, 780, 890])
        outbound = build_outbound_overlay_scene_event(
            event_id=22,
            scene=scene_payload,
            timestamp_epoch=1766430205.0,
        )
        frame = format_sse_event(outbound)
        parsed_id, parsed_event, parsed_envelope = _parse_single_sse_frame(frame)
        self.assertEqual(parsed_id, "22")
        self.assertEqual(parsed_event, "overlay_scene")
        self.assertEqual(parsed_envelope["payload"]["card"]["card_type"], "item_recommendation")

    def test_overlay_dismiss_payload_and_single_line_sse_framing(self) -> None:
        self.assertEqual(build_overlay_dismiss_payload(), {"reason": "user_cancel"})
        self.assertEqual(
            build_overlay_dismiss_payload(reason="  hotkey_cancel  "),
            {"reason": "hotkey_cancel"},
        )
        self.assertEqual(
            build_overlay_dismiss_payload(reason="   "),
            {"reason": "user_cancel"},
        )
        outbound = build_outbound_overlay_dismiss_event(
            event_id=21,
            reason="hotkey_cancel",
            timestamp_epoch=1766430200.0,
        )
        frame = format_sse_event(outbound)
        parsed_id, parsed_event, parsed_envelope = _parse_single_sse_frame(frame)
        self.assertEqual(parsed_id, "21")
        self.assertEqual(parsed_event, "overlay_dismiss")
        self.assertEqual(parsed_envelope["payload"], {"reason": "hotkey_cancel"})

    def test_voice_status_payload_and_user_message_input_source(self) -> None:
        voice_payload = build_voice_status_payload(
            state="transcribing",
            trigger_mode="toggle",
            input_device="USB Gaming Mic",
            duration_seconds=2.3456,
            rms_level=0.123456,
            last_transcript="这波能打吗？",
            last_stt_latency_seconds=0.4567,
            last_stt_model="gemini-3.5-transcribe",
        )
        self.assertEqual(voice_payload["state"], "transcribing")
        self.assertEqual(voice_payload["trigger_mode"], "toggle")
        self.assertEqual(voice_payload["duration_seconds"], 2.346)
        self.assertEqual(voice_payload["rms_level"], 0.12346)
        self.assertEqual(voice_payload["last_stt_latency_seconds"], 0.457)

        event_type, _, user_payload = serialize_session_event(
            UserQuestionEvent(
                question_id=9,
                text="对面幽鬼出 BKB 了吗？",
                tier="medium",
                frame_sequence=42,
                timestamp_epoch=1766430105.0,
                input_source="voice",
            )
        )
        self.assertEqual(event_type, "user_message")
        self.assertEqual(user_payload["input_source"], "voice")

        idle_snapshot = build_controller_snapshot_payload(active=False)
        self.assertEqual(idle_snapshot["voice"]["state"], "idle")
        self.assertEqual(idle_snapshot["voice"]["trigger_mode"], "hold")

    def test_tool_activity_payload_and_single_line_sse_framing(self) -> None:
        started_payload = build_tool_activity_payload(
            reply_id=3,
            question_id=2,
            call_id="call-web-1",
            tool_name="web_search_game_info",
            status="started",
            arguments_summary='query="Dota 2 7.38 BKB"',
        )
        self.assertEqual(
            started_payload,
            {
                "reply_id": 3,
                "question_id": 2,
                "call_id": "call-web-1",
                "tool_name": "web_search_game_info",
                "status": "started",
                "sub_step": None,
                "arguments_summary": 'query="Dota 2 7.38 BKB"',
                "result_summary": None,
                "latency_seconds": None,
            },
        )

        completed_outbound = build_outbound_tool_activity_event(
            event_id=14,
            reply_id=3,
            question_id=2,
            call_id="call-web-1",
            tool_name="web_search_game_info",
            status="completed",
            arguments_summary='query="Dota 2 7.38 BKB"',
            result_summary="7.38 补丁说明：BKB 冷却微调。",
            latency_seconds=1.23456,
            timestamp_epoch=1766430100.0,
        )
        frame = format_sse_event(completed_outbound)
        parsed_id, parsed_event, parsed_envelope = _parse_single_sse_frame(frame)
        self.assertEqual(parsed_id, "14")
        self.assertEqual(parsed_event, "tool_activity")
        self.assertEqual(parsed_envelope["payload"]["latency_seconds"], 1.235)
        self.assertEqual(parsed_envelope["payload"]["status"], "completed")

        with self.assertRaises(ValueError):
            build_tool_activity_payload(
                reply_id=0,
                question_id=None,
                call_id="c1",
                tool_name="web_search_game_info",
                status="started",
            )
        with self.assertRaises(ValueError):
            build_tool_activity_payload(
                reply_id=1,
                question_id=None,
                call_id="c1",
                tool_name="web_search_game_info",
                status="unknown",  # type: ignore[arg-type]
            )

    def test_state_updated_serializes_match_state_and_snapshot_has_agent_backend(
        self,
    ) -> None:
        match_state = MatchState(game_slug="dota-2")
        match_state.set_field(
            "allied_roster",
            "幽鬼、拉比克、马尔斯、宙斯、巫医",
            label="己方阵容",
            source=StateSource.BOOTSTRAP,
            frame_sequence=5,
            confidence=0.95,
            updated_at=10.0,
            updated_at_epoch=1766430100.0,
        )
        match_state.set_field(
            "gold",
            2450,
            label="金币",
            source=StateSource.OCR,
            frame_sequence=6,
            confidence=0.98,
            updated_at=12.0,
            updated_at_epoch=1766430102.0,
        )
        _, _, payload = serialize_session_event(
            StateUpdatedEvent(
                frame_sequence=6,
                notes_markdown="- 己方天辉推中",
                markdown_path=Path("games") / "dota-2" / "current_state.md",
                latency_seconds=0.45,
                input_tokens=0,
                output_tokens=0,
                timestamp_epoch=1766430102.0,
                match_state=match_state.to_dict(now_monotonic=12.0),
            )
        )
        self.assertIsInstance(payload["match_state"], dict)
        fields = payload["match_state"]["structured_fields"]
        self.assertEqual(fields["allied_roster"]["source"], "bootstrap")
        self.assertEqual(fields["gold"]["source"], "ocr")
        self.assertEqual(fields["gold"]["value"], 2450)

        idle_snapshot = build_controller_snapshot_payload(active=False)
        self.assertEqual(idle_snapshot["agent_backend"], "langchain")


if __name__ == "__main__":
    unittest.main()
