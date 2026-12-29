"""Unit and integration tests for SSD write-amplification mitigations and full pipeline smoothness."""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
import unittest
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from typing import Any

import httpx2
import numpy as np
from pydantic import SecretStr

from app.agent.base import AgentRunRequest, ToolActivityEvent
from app.api.controller import SessionController
from app.main import create_app
from app.capture.base import CapturedFrame, CaptureConfig
from app.config import Settings
from app.engines.base import ReplyDone, ReplyResult, TextDelta
from app.ocr.types import HudOcrReading
from app.session import (
    DEFAULT_MAX_SAVED_SESSION_LOGS,
    DecisionEvent,
    SessionConfig,
    SessionRecorder,
    SessionStatus,
    SessionStatusEvent,
    StateUpdatedEvent,
    WatchSession,
    build_fallback_decision_outcome,
    default_session_log_path,
    prune_old_session_logs,
)


def _make_frame(sequence: int, *, shade: int = 40, width: int = 640, height: int = 360) -> CapturedFrame:
    return CapturedFrame(
        image_bgr=np.full((height, width, 3), shade, dtype=np.uint8),
        width=width,
        height=height,
        sequence=sequence,
        captured_at=100.0 + sequence,
        wgc_timespan=(100 + sequence) * 10_000_000,
    )


class _DummyCaptureSource:
    def __init__(self, frame: CapturedFrame) -> None:
        self._frame = frame
        self.is_alive = False
        self.window_closed = False

    async def start(self) -> None:
        self.is_alive = True

    async def stop(self) -> None:
        self.is_alive = False

    def latest_frame(self) -> CapturedFrame:
        return self._frame

    def recent_frames(self, *, duration_seconds: float) -> list[CapturedFrame]:
        del duration_seconds
        return [self._frame]


class _StubEngine:
    async def decide(self, *, text: str, questions: Any, **kwargs: Any) -> dict[str, Any]:
        del kwargs
        if "agent_complexity" in questions:
            if "下一件" in text or "黑皇杖" in text:
                return {
                    "answers": {
                        "agent_complexity": {"choice": "light_execution", "confidence": 0.95},
                        "needs_fine_grounding": {"probability": 0.05},
                    },
                    "latency_seconds": 0.12,
                }
            return {
                "answers": {
                    "agent_complexity": {"choice": "deep_planning", "confidence": 0.93},
                    "needs_fine_grounding": {"probability": 0.91},
                },
                "latency_seconds": 0.15,
            }
        return {
            "answers": {
                "gameplay_active": {"probability": 0.95},
                "notable_event": {"probability": 0.05},
                "needs_state_update": {"probability": 0.05},
                "model_route": {"choice": "none_silent", "confidence": 0.96},
                "needs_video": {"probability": 0.0},
            },
            "latency_seconds": 0.1,
        }

    async def generate_json(self, request: Any, **_kwargs: Any) -> ReplyResult:
        if "边界" in request.instructions or "小地图" in request.text:
            text = '{"found": true, "box_2d": [750, 0, 1000, 240]}'
        else:
            text = '{"found": true, "points": [[900, 100], [700, 300], [300, 500]]}'
        return ReplyResult(
            text=text,
            model="gemini-4-helium",
            ttft_s=0.05,
            total_s=0.08,
            input_tokens=120,
            output_tokens=20,
            reasoning_tokens=0,
        )

    async def stream(self, request: Any) -> AsyncIterator[Any]:
        del request
        yield TextDelta(text="ok")
        yield ReplyDone(
            result=ReplyResult(
                text="ok",
                model="gemini-4-helium",
                ttft_s=0.02,
                total_s=0.04,
                input_tokens=20,
                output_tokens=10,
                reasoning_tokens=0,
            )
        )

    async def aclose(self) -> None:
        return None


class TestSsdWriteMitigation(unittest.IsolatedAsyncioTestCase):
    def test_recorder_skips_ocr_spam_deduplicates_notes_and_debounces_flushes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            temp_root = Path(temporary_directory)
            log_path = default_session_log_path(
                game_slug="dota-2", sessions_directory=temp_root
            )
            clock = [1000.0]
            config = SessionConfig(game_name="Dota 2", games_directory=temp_root / "games")
            recorder = SessionRecorder(
                log_path,
                target_label="Dota 2",
                game_slug="dota-2",
                engine_name="gemini",
                models_metadata={"medium": "gemini-4-helium"},
                session_config=config,
                min_flush_interval_seconds=60.0,
                monotonic_clock=lambda: clock[0],
            )
            recorder.record_event(
                SessionStatusEvent(
                    status=SessionStatus.RUNNING,
                    reason="started",
                    timestamp_epoch=1766500000.0,
                )
            )
            initial_flushes = recorder.flush_count
            self.assertEqual(initial_flushes, 1)

            for tick in range(60):
                clock[0] += 5.0
                epoch = 1766500005.0 + tick * 5.0
                latest_gold = 500 + tick * 7
                notes_text = "notes-v1" if tick < 40 else "notes-v2"
                recorder.record_event(
                    DecisionEvent(
                        frame_sequence=tick + 1,
                        outcome=build_fallback_decision_outcome(needs_state_update=False),
                        timestamp_epoch=epoch,
                        context_notes_markdown=notes_text,
                    ),
                    match_state_snapshot={"structured_fields": {"gold": {"value": latest_gold}}},
                )
                # Pure zero-token OCR numeric update with unchanged notes_markdown.
                recorder.record_event(
                    StateUpdatedEvent(
                        frame_sequence=tick + 1,
                        notes_markdown=notes_text,
                        markdown_path=temp_root / "current_state.md",
                        latency_seconds=0.0,
                        input_tokens=0,
                        output_tokens=0,
                        timestamp_epoch=epoch + 0.1,
                        match_state={"structured_fields": {"gold": {"value": latest_gold}}},
                    ),
                    match_state_snapshot={"structured_fields": {"gold": {"value": latest_gold}}},
                )

            # Over 300s with 60s coalescing interval, flushes stay strictly bounded (<< 70).
            self.assertLessEqual(recorder.flush_count, 7)

            # Finalize always writes final snapshot synchronously.
            payload = recorder.build_payload()
            self.assertEqual(payload["state_updates"], [])
            self.assertEqual(
                payload["latest_state"]["match_state"]["structured_fields"]["gold"]["value"],
                500 + 59 * 7,
            )
            decision_entries = [
                entry for entry in payload["timeline"] if entry.get("type") == "decision"
            ]
            notes_occurrences = [
                entry["notes_seen_by_decision"]
                for entry in decision_entries
                if "notes_seen_by_decision" in entry
            ]
            self.assertEqual(notes_occurrences, ["notes-v1", "notes-v2"])

            recorder.flush()
            saved = json.loads(log_path.read_text(encoding="utf-8"))
            self.assertEqual(
                saved["latest_state"]["match_state"]["structured_fields"]["gold"]["value"],
                500 + 59 * 7,
            )

    def test_prune_old_session_logs_enforces_retention_cap(self) -> None:
        self.assertEqual(DEFAULT_MAX_SAVED_SESSION_LOGS, 30)
        with tempfile.TemporaryDirectory() as temporary_directory:
            sessions_dir = Path(temporary_directory)
            base_mtime = 1_760_000_000.0
            for index in range(35):
                stale = sessions_dir / f"session-20261201-{index:06d}-dota-2.json"
                stale.write_text("{}", encoding="utf-8")
                os.utime(stale, (base_mtime + index, base_mtime + index))
            unrelated = sessions_dir / "keep-me.json"
            unrelated.write_text("{}", encoding="utf-8")

            active_path = sessions_dir / "session-20261228-235959-dota-2.json"
            recorder = SessionRecorder(
                active_path,
                target_label="Dota 2",
                game_slug="dota-2",
                engine_name="gemini",
                models_metadata={},
                session_config=SessionConfig(game_name="Dota 2"),
                max_saved_logs=30,
            )
            recorder.flush()

            remaining = sorted(p.name for p in sessions_dir.glob("session-*.json"))
            self.assertEqual(len(remaining), 30)
            self.assertIn(active_path.name, remaining)
            self.assertNotIn("session-20261201-000000-dota-2.json", remaining)
            self.assertNotIn("session-20261201-000005-dota-2.json", remaining)
            self.assertIn("session-20261201-000006-dota-2.json", remaining)
            self.assertTrue(unrelated.is_file())
            self.assertEqual(prune_old_session_logs(sessions_dir, max_saved_logs=0), 0)

    async def test_watch_session_debounces_ocr_disk_writes_and_flushes_on_stop(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            temp_root = Path(temporary_directory)
            clock = [50.0]
            capture = _DummyCaptureSource(_make_frame(1))
            session = WatchSession(
                capture,
                _StubEngine(),
                SessionConfig(
                    game_name="Dota 2",
                    games_directory=temp_root / "games",
                    enable_decision=False,
                    enable_reply=False,
                    enable_state_updates=False,
                    enable_match_bootstrap=False,
                    enable_hud_ocr=False,
                    enable_motion_gate=False,
                ),
                monotonic_clock=lambda: clock[0],
            )
            emitted_events: list[Any] = []

            async def _drain() -> None:
                async for event in session.events():
                    emitted_events.append(event)

            drain_task = asyncio.create_task(_drain())
            await session.start()
            for step in range(10):
                clock[0] += 1.5
                await session._apply_ocr_readings(
                    frame_sequence=step + 1,
                    readings=(
                        HudOcrReading(
                            field_name="gold",
                            label="Gold",
                            value=100 + step * 10,
                            raw_text=str(100 + step * 10),
                            confidence=0.99,
                        ),
                    ),
                )

            # In-memory state and UI events stay 100% live on every single tick.
            self.assertEqual(session.match_state.get_field("gold").value, 190)  # type: ignore[union-attr]
            state_events = [
                event for event in emitted_events if isinstance(event, StateUpdatedEvent)
            ]
            # Wait briefly for subscriber queue drain.
            await asyncio.sleep(0.02)
            state_events = [
                event for event in emitted_events if isinstance(event, StateUpdatedEvent)
            ]
            self.assertEqual(len(state_events), 10)
            # Only the 1st write hit disk within 15s (<60s debounce interval).
            self.assertEqual(session._state_persist_count, 1)

            await session.stop(reason="user_stop")
            await drain_task

            # Shutdown flushed dirty state exactly once more (2 total vs 10 unthrottled).
            self.assertEqual(session._state_persist_count, 2)
            saved_state = json.loads(
                session.profile.current_state_json_path.read_text(encoding="utf-8")
            )
            self.assertEqual(saved_state["structured_fields"]["gold"]["value"], 190)

    async def test_full_uncommitted_pipeline_end_to_end_smoothness(self) -> None:
        recorded_overrides: list[str | None] = []
        recorded_requests: list[AgentRunRequest] = []

        class _EndToEndFakeAgent:
            def __init__(self, turn_number: int) -> None:
                self._turn_number = turn_number

            async def stream(self, request: AgentRunRequest) -> AsyncIterator[Any]:
                recorded_requests.append(request)
                if self._turn_number == 2:
                    overlay_tool = next(
                        tool for tool in request.tools if tool.name == "present_smart_overlay"
                    )
                    yield ToolActivityEvent(
                        call_id="ov-1",
                        tool_name="present_smart_overlay",
                        status="started",
                        arguments_summary="paths=1",
                    )
                    await overlay_tool.ainvoke(
                        {
                            "card_type": None,
                            "paths": [
                                {
                                    "path_id": "route-1",
                                    "region_hint": "左下角小地图",
                                    "waypoint_targets": ["天辉塔", "夜魇塔", "肉山坑"],
                                    "label": "中路肉山路线",
                                }
                            ],
                            "spoken_summary": "路线已经画在小地图上了。",
                        }
                    )
                    yield ToolActivityEvent(
                        call_id="ov-1",
                        tool_name="present_smart_overlay",
                        status="completed",
                        arguments_summary="paths=1",
                        result_summary="ok",
                    )
                reply_text = (
                    "优先 BKB 保命。" if self._turn_number == 1 else "路线已经画在小地图上了。"
                )
                yield TextDelta(text=reply_text)
                yield ReplyDone(
                    result=ReplyResult(
                        text=reply_text,
                        model="gemini-4-helium" if self._turn_number == 1 else "gemini-4-neon",
                        ttft_s=0.02,
                        total_s=0.05,
                        input_tokens=150,
                        output_tokens=20,
                        reasoning_tokens=0,
                    )
                )

            async def aclose(self) -> None:
                return None

        def _agent_factory(
            _settings: Settings,
            *,
            model_override: str | None = None,
            **_kwargs: Any,
        ) -> _EndToEndFakeAgent:
            recorded_overrides.append(model_override)
            return _EndToEndFakeAgent(len(recorded_overrides))

        def _settings_loader() -> Settings:
            return Settings(
                _env_file=None,
                engine="gemini",
                gemini_api_key=SecretStr("AIza-fake-local"),
                gemini_medium_model="gemini-4-helium",
                gemini_strong_model="gemini-4-neon",
                agent_auto_routing=True,
                app_language="zh-CN",
            )

        with tempfile.TemporaryDirectory() as temporary_directory:
            temp_root = Path(temporary_directory)
            dota_dir = temp_root / "games" / "dota-2"
            dota_dir.mkdir(parents=True, exist_ok=True)
            (dota_dir / "wiki.md").write_text(
                "## 核心规则\n- 试玩图单条兵线，左侧仍有肉山坑。\n",
                encoding="utf-8",
            )
            sessions_dir = temp_root / "sessions"
            live_frame = _make_frame(42, shade=55)

            controller = SessionController(
                settings_loader=_settings_loader,
                capture_factory=lambda _cfg: _DummyCaptureSource(live_frame),
                engine_factory=lambda _s: _StubEngine(),
                agent_backend_factory=_agent_factory,
                games_directory=temp_root / "games",
                sessions_log_directory=sessions_dir,
            )
            app = create_app(controller=controller)
            transport = httpx2.ASGITransport(app=app)

            async with httpx2.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                start_res = await client.post(
                    "/api/session/start",
                    json={
                        "window_name": "Dota 2",
                        "enable_tts": False,
                        "enable_session_log": True,
                        "dry_run": True,
                    },
                )
                self.assertEqual(start_res.status_code, 200)

                # Turn 1: routine item Q -> Helium + static wiki in instructions.
                turn1 = await client.post(
                    "/api/chat",
                    json={"text": "黑皇杖下一件什么时候出？", "mode": "agent", "speak_tts": False},
                )
                self.assertEqual(turn1.status_code, 200)
                self.assertEqual(recorded_overrides[0], "gemini:gemini-4-helium")
                self.assertIn("试玩图单条兵线", recorded_requests[0].instructions)

                # Turn 2: draw minimap route via 2-stage zoom.
                turn2 = await client.post(
                    "/api/chat",
                    json={"text": "帮我高亮小地图到肉山路线", "mode": "agent", "speak_tts": False},
                )
                self.assertEqual(turn2.status_code, 200)
                self.assertEqual(recorded_overrides[1], "gemini:gemini-4-neon")
                self.assertEqual(
                    recorded_requests[0].instructions,
                    recorded_requests[1].instructions,
                )

                # Turn 3: correction attaches magenta visual echo without mutating source frame.
                original_pixels = live_frame.image_bgr.copy()
                turn3 = await client.post(
                    "/api/chat",
                    json={"text": "你看你这个路线没有到对面塔底下", "mode": "agent", "speak_tts": False},
                )
                self.assertEqual(turn3.status_code, 200)
                self.assertEqual(recorded_overrides[2], "gemini:gemini-4-neon")
                self.assertTrue(turn3.json()["agent_route"]["needs_fine_grounding"])
                self.assertGreaterEqual(len(recorded_requests[2].images), 2)
                self.assertIn("上一轮 Overlay 视觉回显", recorded_requests[2].dynamic_context)
                self.assertTrue(np.array_equal(live_frame.image_bgr, original_pixels))

                # Cancel emits overlay_dismiss cleanly.
                cancel_res = await client.post("/api/session/cancel")
                self.assertEqual(cancel_res.status_code, 200)

                stop_res = await client.post("/api/session/stop")
                self.assertEqual(stop_res.status_code, 200)

            await controller.shutdown()

            log_files = list(sessions_dir.glob("session-*.json"))
            self.assertEqual(len(log_files), 1)
            saved_log = json.loads(log_files[0].read_text(encoding="utf-8"))
            self.assertEqual(saved_log["status"], "stopped")
            self.assertEqual(saved_log["summary"]["replies_completed"], 3)
            self.assertTrue(
                any(entry.get("type") == "overlay_dismiss" for entry in saved_log["timeline"])
            )


if __name__ == "__main__":
    unittest.main()
