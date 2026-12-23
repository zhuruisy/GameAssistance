"""Offline ASGI unit tests for SessionController, FastAPI routes, and SSE stream."""

from __future__ import annotations

import asyncio
import json
import tempfile
import time
import unittest
from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx2
import numpy as np
from pydantic import SecretStr

from app.api import SessionController
from app.capture.base import CaptureConfig, CaptureError, CapturedFrame, ClipResult, EncodedFrame
from app.config import GeminiResolution, Settings
from app.engines.base import EngineError, EngineEvent, EngineRequest, ReplyDone, ReplyResult, TextDelta
from app.main import create_app
from app.session.types import ModelRoute, SessionEvent, SessionStatus
from app.tts.base import TTSConfig, TTSError, TTSStats


def _parse_sse_stream(raw_text: str) -> tuple[list[dict[str, Any]], list[str]]:
    """Parse raw SSE stream text into ``(events, comments)``."""
    events: list[dict[str, Any]] = []
    comments: list[str] = []
    current_id: str | None = None
    current_event: str | None = None
    data_lines: list[str] = []

    for line in raw_text.splitlines():
        if line == "":
            if data_lines:
                events.append(
                    {
                        "id": int(current_id) if current_id is not None else None,
                        "event": current_event,
                        "data": json.loads("\n".join(data_lines)),
                    }
                )
            current_id = None
            current_event = None
            data_lines = []
            continue
        if line.startswith(":"):
            comments.append(line)
            continue
        field_name, _, field_value = line.partition(":")
        if field_value.startswith(" "):
            field_value = field_value[1:]
        if field_name == "id":
            current_id = field_value
        elif field_name == "event":
            current_event = field_value
        elif field_name == "data":
            data_lines.append(field_value)
    return events, comments


def _make_distinct_frame(sequence: int) -> CapturedFrame:
    image_bgr = np.zeros((72, 128, 3), dtype=np.uint8)
    # Paint a large distinct block per sequence so the L0 motion gate always detects change.
    stripe_color = (sequence * 73) % 200 + 40
    image_bgr[:, :, sequence % 3] = stripe_color
    image_bgr[10:60, 20:100, (sequence + 1) % 3] = 220
    return CapturedFrame(
        image_bgr=image_bgr,
        captured_at=time.monotonic(),
        wgc_timespan=sequence * 1_000_000,
        sequence=sequence,
        width=128,
        height=72,
    )


@dataclass
class _FakeDecisionResponse:
    answers: dict[str, dict[str, Any]]
    latency_seconds: float = 0.42
    input_tokens: int = 580
    image_tokens: int = 527


class FakeCaptureSource:
    """Offline in-memory ``CaptureSource`` supporting frame updates and window_closed."""

    def __init__(
        self,
        config: CaptureConfig,
        *,
        fail_on_start: Exception | None = None,
    ) -> None:
        self.config = config
        self._fail_on_start = fail_on_start
        self._alive = False
        self._window_closed = False
        self._frame: CapturedFrame | None = None
        self.stopped = False

    @property
    def is_alive(self) -> bool:
        return self._alive

    @property
    def window_closed(self) -> bool:
        return self._window_closed

    def push_frame(self, sequence: int) -> None:
        self._frame = _make_distinct_frame(sequence)

    def trigger_window_closed(self) -> None:
        self._window_closed = True
        self._alive = False

    async def start(self) -> None:
        if self._fail_on_start is not None:
            raise self._fail_on_start
        self._alive = True
        if self._frame is None:
            self.push_frame(1)

    async def stop(self) -> None:
        self._alive = False
        self.stopped = True

    def latest_frame(self) -> CapturedFrame | None:
        return self._frame

    async def recent_frames(
        self,
        duration_seconds: float,
        *,
        max_frames: int | None = None,
    ) -> list[EncodedFrame]:
        del duration_seconds, max_frames
        return []

    async def recent_mp4(self, duration_seconds: float) -> ClipResult:
        del duration_seconds
        raise CaptureError("MP4 export not configured in FakeCaptureSource.")

    async def stats(self) -> dict[str, object]:
        return {"alive": self._alive}


class FakeDecisionAndStreamEngine:
    """Offline ``Engine`` + ``DecisionCapable`` fake with optional pause-for-cancel hook."""

    def __init__(
        self,
        *,
        route: ModelRoute = ModelRoute.TACTICAL_ADVICE,
        reply_chunks: Sequence[str] = ("这波拉扯", "非常漂亮！"),
        state_notes: str = "- 阶段：第 1 天商店\n- 核心资产：摇钱树",
        block_after_first_delta: asyncio.Event | None = None,
        first_delta_emitted: asyncio.Event | None = None,
        state_update_done: asyncio.Event | None = None,
    ) -> None:
        self._route = route
        self._reply_chunks = tuple(reply_chunks)
        self._state_notes = state_notes
        self._block_after_first_delta = block_after_first_delta
        self._first_delta_emitted = first_delta_emitted
        self._state_update_done = state_update_done
        self.closed = False
        self.decide_calls = 0
        self.stream_calls: list[str] = []

    async def decide(
        self,
        *,
        text: str,
        questions: Mapping[str, Any],
        images: Sequence[bytes] = (),
        mime_type: str = "image/jpeg",
        resolution: GeminiResolution = "medium",
    ) -> _FakeDecisionResponse:
        del text, questions, images, mime_type, resolution
        self.decide_calls += 1
        probabilities = {
            ModelRoute.NONE_SILENT.value: 0.05,
            ModelRoute.FAST_COMPANION.value: 0.15,
            ModelRoute.TACTICAL_ADVICE.value: 0.55,
            ModelRoute.STRONG_ADVICE.value: 0.25,
        }
        return _FakeDecisionResponse(
            answers={
                "gameplay_active": {"noul": 0.98, "confidence": 0.98},
                "notable_event": {"noul": 0.91, "confidence": 0.91},
                "needs_state_update": {"noul": 0.89, "confidence": 0.89},
                "model_route": {
                    "choice": self._route.value,
                    "confidence": 0.55,
                    "probabilities": probabilities,
                },
                "needs_video": {"noul": 0.12, "confidence": 0.88},
            }
        )

    async def stream(self, request: EngineRequest) -> AsyncIterator[EngineEvent]:
        self.stream_calls.append(request.tier)
        if request.tier == "utility":
            yield TextDelta(text=self._state_notes)
            yield ReplyDone(
                result=ReplyResult(
                    text=self._state_notes,
                    model="fake-helium-utility",
                    ttft_s=0.05,
                    total_s=0.12,
                    input_tokens=800,
                    output_tokens=30,
                    reasoning_tokens=0,
                    image_tokens=500,
                )
            )
            if self._state_update_done is not None:
                self._state_update_done.set()
            return

        emitted: list[str] = []
        for index, chunk in enumerate(self._reply_chunks):
            yield TextDelta(text=chunk)
            emitted.append(chunk)
            if index == 0 and self._first_delta_emitted is not None:
                self._first_delta_emitted.set()
            if index == 0 and self._block_after_first_delta is not None:
                await self._block_after_first_delta.wait()

        full_text = "".join(emitted)
        yield ReplyDone(
            result=ReplyResult(
                text=full_text,
                model=f"fake-{request.tier}",
                ttft_s=0.08,
                total_s=0.22,
                input_tokens=1100,
                output_tokens=20,
                reasoning_tokens=4,
                image_tokens=1000,
            )
        )

    async def aclose(self) -> None:
        self.closed = True


class FakeSpeechConsumer:
    """Offline fake matching ``SpeechConsumer``'s interface without audio hardware."""

    def __init__(
        self,
        *,
        voice: str | None = None,
        speed: float | None = None,
        fail_warmup: bool = False,
        speaking_when_interrupted: bool = False,
    ) -> None:
        self.config = TTSConfig(
            model="bytedance-seed/seed-tts-3-0",
            voice=voice or "multi_female_kailangjiejie_v3_uranus_bigtts",
            speed=speed if speed is not None else 1.12,
        )
        self._fail_warmup = fail_warmup
        self._is_muted = False
        self._speaking = speaking_when_interrupted
        self.interrupt_reasons: list[str] = []
        self.closed = False
        self.events_seen = 0
        self._interrupts_count = 0

    @property
    def is_muted(self) -> bool:
        return self._is_muted

    def warmup_player(self) -> None:
        if self._fail_warmup:
            raise TTSError("No audio output device available.")

    def stats(self) -> TTSStats:
        return TTSStats(
            sentences_enqueued=1,
            sentences_synthesized=1,
            interrupts_count=self._interrupts_count,
            last_ttfa_seconds=0.48,
            is_speaking=self._speaking,
            is_muted=self._is_muted,
        )

    async def run(self, events: AsyncIterator[SessionEvent]) -> None:
        async for _ in events:
            self.events_seen += 1

    async def interrupt(self, *, reason: str = "user_interrupt") -> bool:
        self.interrupt_reasons.append(reason)
        if self._speaking:
            self._speaking = False
            self._interrupts_count += 1
            return True
        return False

    async def set_muted(self, muted: bool) -> None:
        self._is_muted = bool(muted)

    async def toggle_mute(self) -> bool:
        self._is_muted = not self._is_muted
        return self._is_muted

    async def aclose(self) -> None:
        self.closed = True


def _make_test_settings(
    *,
    gemini_key: str | None = "gem-secret-key-999",
    openrouter_key: str | None = "sk-or-secret-key-888",
) -> Settings:
    return Settings(
        _env_file=None,
        engine="gemini",
        gemini_api_key=SecretStr(gemini_key) if gemini_key else None,
        openrouter_api_key=SecretStr(openrouter_key) if openrouter_key else None,
    )


class TestFastApiSessionAndSSE(unittest.IsolatedAsyncioTestCase):
    async def test_idle_health_session_and_localhost_cors(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            temp_root = Path(temporary_directory)
            controller = SessionController(
                settings_loader=_make_test_settings,
                games_directory=temp_root / "games",
                sessions_log_directory=temp_root / "sessions",
            )
            application = create_app(controller=controller)
            transport = httpx2.ASGITransport(app=application)

            async with httpx2.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                health_response = await client.get("/api/health")
                self.assertEqual(health_response.status_code, 200)
                self.assertEqual(
                    health_response.json(),
                    {
                        "status": "ok",
                        "session_active": False,
                        "session_status": "idle",
                        "subscribers_count": 0,
                    },
                )

                session_response = await client.get("/api/session")
                self.assertEqual(session_response.status_code, 200)
                snapshot = session_response.json()
                self.assertFalse(snapshot["active"])
                self.assertEqual(snapshot["status"], "idle")
                self.assertIsNone(snapshot["session"])
                self.assertFalse(snapshot["tts"]["enabled"])

                # Localhost & Tauri origins are allowed by CORS.
                for allowed_origin in (
                    "http://localhost:5173",
                    "http://127.0.0.1:3000",
                    "tauri://localhost",
                ):
                    preflight = await client.options(
                        "/api/session/start",
                        headers={
                            "Origin": allowed_origin,
                            "Access-Control-Request-Method": "POST",
                        },
                    )
                    self.assertEqual(
                        preflight.headers.get("access-control-allow-origin"),
                        allowed_origin,
                    )

                # External origins are NOT allowed.
                blocked_preflight = await client.options(
                    "/api/session/start",
                    headers={
                        "Origin": "https://evil.example",
                        "Access-Control-Request-Method": "POST",
                    },
                )
                self.assertIsNone(
                    blocked_preflight.headers.get("access-control-allow-origin")
                )

    async def test_request_validation_422_and_idle_conflicts(self) -> None:
        controller = SessionController(settings_loader=_make_test_settings)
        application = create_app(controller=controller)
        transport = httpx2.ASGITransport(app=application)

        async with httpx2.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as client:
            invalid_bodies: list[dict[str, Any]] = [
                {},  # missing both window_name and window_hwnd
                {"window_name": "Dota 2", "window_hwnd": 1234},  # both provided
                {"window_name": "   "},  # blank window_name
                {"window_hwnd": 0},  # non-positive hwnd
                {"window_hwnd": True},  # bool masquerading as int
                {"window_name": "Dota 2", "interval_seconds": 0},  # non-positive interval
                {"window_name": "Dota 2", "tts_speed": 9.0},  # out-of-range speed
                {"window_name": "Dota 2", "unknown_field": 1},  # extra field forbidden
            ]
            for body in invalid_bodies:
                response = await client.post("/api/session/start", json=body)
                self.assertEqual(response.status_code, 422, msg=f"body={body!r}")

            pause_response = await client.post("/api/session/pause")
            self.assertEqual(pause_response.status_code, 409)

            resume_response = await client.post("/api/session/resume")
            self.assertEqual(resume_response.status_code, 409)

            # Idempotent stop & safe cancel while idle.
            stop_response = await client.post("/api/session/stop")
            self.assertEqual(stop_response.status_code, 200)
            self.assertEqual(stop_response.json()["status"], "idle")

            cancel_response = await client.post("/api/session/cancel")
            self.assertEqual(cancel_response.status_code, 200)
            self.assertEqual(
                cancel_response.json(),
                {"reply_cancelled": False, "tts_interrupted": False},
            )

    async def test_persistent_sse_across_window_closed_and_second_session(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            temp_root = Path(temporary_directory)
            created_captures: list[FakeCaptureSource] = []
            created_engines: list[FakeDecisionAndStreamEngine] = []
            created_tts: list[FakeSpeechConsumer] = []
            first_state_done = asyncio.Event()

            def capture_factory(config: CaptureConfig) -> FakeCaptureSource:
                capture = FakeCaptureSource(config)
                created_captures.append(capture)
                return capture

            def engine_factory(settings: Settings) -> FakeDecisionAndStreamEngine:
                del settings
                engine = FakeDecisionAndStreamEngine(
                    state_update_done=(
                        first_state_done if not created_engines else None
                    )
                )
                created_engines.append(engine)
                return engine

            def tts_factory(
                settings: Settings,
                *,
                voice: str | None = None,
                speed: float | None = None,
                on_error: Any = None,
            ) -> FakeSpeechConsumer:
                del settings, on_error
                consumer = FakeSpeechConsumer(voice=voice, speed=speed)
                created_tts.append(consumer)
                return consumer

            controller = SessionController(
                settings_loader=_make_test_settings,
                capture_factory=capture_factory,
                engine_factory=engine_factory,
                tts_consumer_factory=tts_factory,
                games_directory=temp_root / "games",
                sessions_log_directory=temp_root / "sessions",
            )
            application = create_app(controller=controller)
            transport = httpx2.ASGITransport(app=application)

            async with httpx2.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                # Connect ONE persistent GET /api/events stream before Session #1 starts.
                sse_task = asyncio.create_task(client.get("/api/events"))
                while controller.subscribers_count < 1:
                    await asyncio.sleep(0.01)

                # Start Session #1.
                start_1 = await client.post(
                    "/api/session/start",
                    json={
                        "window_name": "The Bazaar",
                        "interval_seconds": 0.05,
                        "cooldown_seconds": 0.0,
                        "enable_motion_gate": False,
                        "tts_speed": 1.2,
                    },
                )
                self.assertEqual(start_1.status_code, 200)
                start_1_json = start_1.json()
                self.assertTrue(start_1_json["active"])
                self.assertEqual(start_1_json["session_id"], 1)
                self.assertEqual(start_1_json["game_slug"], "the-bazaar")
                self.assertTrue(start_1_json["tts"]["enabled"])
                self.assertEqual(start_1_json["tts"]["speed"], 1.2)
                log_path_1 = Path(start_1_json["session_log_path"])

                # Duplicate start while active -> 409 Conflict.
                duplicate_start = await client.post(
                    "/api/session/start",
                    json={"window_name": "Another Game"},
                )
                self.assertEqual(duplicate_start.status_code, 409)

                # Wait for Session #1 to finish one complete tick (decision + reply + state).
                await asyncio.wait_for(first_state_done.wait(), timeout=3.0)
                await asyncio.sleep(0.05)

                # Toggle mute on, then explicitly unmute.
                mute_toggle = await client.post("/api/session/mute")
                self.assertEqual(mute_toggle.status_code, 200)
                self.assertTrue(mute_toggle.json()["muted"])

                unmute_explicit = await client.post(
                    "/api/session/mute",
                    json={"muted": False},
                )
                self.assertEqual(unmute_explicit.status_code, 200)
                self.assertFalse(unmute_explicit.json()["muted"])

                # Simulate game window closing -> Session #1 must auto-finalize.
                created_captures[0].trigger_window_closed()
                deadline = time.monotonic() + 3.0
                while controller.is_active and time.monotonic() < deadline:
                    await asyncio.sleep(0.02)
                await asyncio.sleep(0.05)

                self.assertFalse(controller.is_active)
                self.assertTrue(created_tts[0].closed)
                self.assertTrue(log_path_1.is_file())
                recorded_doc = json.loads(log_path_1.read_text(encoding="utf-8"))
                self.assertEqual(recorded_doc["stop_reason"], "window_closed")
                self.assertGreaterEqual(recorded_doc["summary"]["replies_completed"], 1)

                # SSE subscriber is STILL connected -> start Session #2 via HWND (dry_run).
                self.assertEqual(controller.subscribers_count, 1)
                start_2 = await client.post(
                    "/api/session/start",
                    json={
                        "window_hwnd": 98765,
                        "game_name": "Dota 2",
                        "interval_seconds": 0.2,
                        "dry_run": True,
                        "enable_session_log": False,
                    },
                )
                self.assertEqual(start_2.status_code, 200)
                start_2_json = start_2.json()
                self.assertEqual(start_2_json["session_id"], 2)
                self.assertEqual(start_2_json["game_slug"], "dota-2")
                self.assertFalse(start_2_json["tts"]["enabled"])
                self.assertEqual(start_2_json["tts"]["status_reason"], "dry_run")
                self.assertIsNone(start_2_json["session_log_path"])

                stop_2 = await client.post("/api/session/stop")
                self.assertEqual(stop_2.status_code, 200)
                self.assertFalse(stop_2.json()["active"])
                self.assertEqual(stop_2.json()["status"], "stopped")

                # Close server SSE stream cleanly and verify the entire wire transcript.
                await controller.shutdown()
                sse_response = await asyncio.wait_for(sse_task, timeout=3.0)

            self.assertEqual(sse_response.status_code, 200)
            self.assertTrue(
                sse_response.headers["content-type"].startswith("text/event-stream")
            )
            self.assertEqual(sse_response.headers.get("cache-control"), "no-cache")

            events, _ = _parse_sse_stream(sse_response.text)
            self.assertGreaterEqual(len(events), 10)

            # Monotonic 1-based event IDs across both sessions on the same stream.
            event_ids = [item["id"] for item in events]
            self.assertEqual(event_ids, list(range(1, len(events) + 1)))

            event_types = [item["event"] for item in events]
            self.assertEqual(event_types[0], "snapshot")
            self.assertFalse(events[0]["data"]["payload"]["active"])

            for expected_type in (
                "session_status",
                "decision",
                "reply_started",
                "reply_delta",
                "reply_completed",
                "state_updated",
                "tts_status",
            ):
                self.assertIn(expected_type, event_types)

            # Confirm both Session #1 window_closed and Session #2 started/stopped arrived.
            status_pairs = [
                (item["data"]["payload"]["status"], item["data"]["payload"]["reason"])
                for item in events
                if item["event"] == "session_status"
            ]
            self.assertIn(("stopped", "window_closed"), status_pairs)
            self.assertIn(("stopped", "user_stop"), status_pairs)
            self.assertGreaterEqual(status_pairs.count(("running", "started")), 2)

            # Verify decision 4-way probabilities and reply scene timings.
            decision_event = next(item for item in events if item["event"] == "decision")
            self.assertIn(
                "tactical_advice",
                decision_event["data"]["payload"]["outcome"]["route_probabilities"],
            )
            self.assertIn(
                "fast_companion",
                decision_event["data"]["payload"]["outcome"]["cumulative_confidence"],
            )

            completed_event = next(
                item for item in events if item["event"] == "reply_completed"
            )
            completed_payload = completed_event["data"]["payload"]
            self.assertEqual(completed_payload["text"], "这波拉扯非常漂亮！")
            self.assertIsNotNone(completed_payload["scene_to_first_text_seconds"])
            self.assertIsNotNone(completed_payload["scene_to_done_seconds"])

    async def test_pause_resume_and_unified_cancel(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            temp_root = Path(temporary_directory)
            first_delta_emitted = asyncio.Event()
            release_stream = asyncio.Event()
            created_tts: list[FakeSpeechConsumer] = []

            def engine_factory(settings: Settings) -> FakeDecisionAndStreamEngine:
                del settings
                return FakeDecisionAndStreamEngine(
                    reply_chunks=("先等等，", "后面这句会被打断"),
                    block_after_first_delta=release_stream,
                    first_delta_emitted=first_delta_emitted,
                )

            def tts_factory(
                settings: Settings,
                *,
                voice: str | None = None,
                speed: float | None = None,
                on_error: Any = None,
            ) -> FakeSpeechConsumer:
                del settings, on_error
                consumer = FakeSpeechConsumer(
                    voice=voice,
                    speed=speed,
                    speaking_when_interrupted=True,
                )
                created_tts.append(consumer)
                return consumer

            controller = SessionController(
                settings_loader=_make_test_settings,
                capture_factory=FakeCaptureSource,
                engine_factory=engine_factory,
                tts_consumer_factory=tts_factory,
                games_directory=temp_root / "games",
                sessions_log_directory=temp_root / "sessions",
            )
            application = create_app(controller=controller)
            transport = httpx2.ASGITransport(app=application)

            async with httpx2.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                sse_task = asyncio.create_task(client.get("/api/events"))
                while controller.subscribers_count < 1:
                    await asyncio.sleep(0.01)

                start_response = await client.post(
                    "/api/session/start",
                    json={
                        "window_name": "The Bazaar",
                        "interval_seconds": 5.0,
                        "enable_motion_gate": False,
                        "enable_session_log": False,
                    },
                )
                self.assertEqual(start_response.status_code, 200)

                # Wait until the model has emitted its first delta and is mid-stream.
                await asyncio.wait_for(first_delta_emitted.wait(), timeout=3.0)

                cancel_response = await client.post("/api/session/cancel")
                self.assertEqual(cancel_response.status_code, 200)
                self.assertEqual(
                    cancel_response.json(),
                    {"reply_cancelled": True, "tts_interrupted": True},
                )
                self.assertIn("user_cancel", created_tts[0].interrupt_reasons)

                # Pause silences trailing TTS and transitions to PAUSED.
                pause_response = await client.post("/api/session/pause")
                self.assertEqual(pause_response.status_code, 200)
                self.assertEqual(pause_response.json()["status"], "paused")
                self.assertIn("session_pause", created_tts[0].interrupt_reasons)

                # Resume transitions back to RUNNING.
                resume_response = await client.post("/api/session/resume")
                self.assertEqual(resume_response.status_code, 200)
                self.assertEqual(resume_response.json()["status"], "running")

                await controller.shutdown()
                sse_response = await asyncio.wait_for(sse_task, timeout=3.0)

            events, _ = _parse_sse_stream(sse_response.text)
            cancelled_events = [
                item for item in events if item["event"] == "reply_cancelled"
            ]
            self.assertEqual(len(cancelled_events), 1)
            self.assertEqual(
                cancelled_events[0]["data"]["payload"]["partial_text"], "先等等，"
            )

    async def test_tts_graceful_fallback_missing_key_and_audio_device_failure(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            temp_root = Path(temporary_directory)

            # Case A: missing OPENROUTER_API_KEY falls back to text-only cleanly.
            controller_no_key = SessionController(
                settings_loader=lambda: _make_test_settings(openrouter_key=None),
                capture_factory=FakeCaptureSource,
                engine_factory=lambda _: FakeDecisionAndStreamEngine(),
                games_directory=temp_root / "games",
                sessions_log_directory=temp_root / "sessions",
            )
            app_no_key = create_app(controller=controller_no_key)
            async with httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=app_no_key),
                base_url="http://testserver",
            ) as client:
                response = await client.post(
                    "/api/session/start",
                    json={
                        "window_name": "Dota 2",
                        "interval_seconds": 5.0,
                        "enable_session_log": False,
                    },
                )
                self.assertEqual(response.status_code, 200)
                tts_block = response.json()["tts"]
                self.assertFalse(tts_block["enabled"])
                self.assertEqual(tts_block["status_reason"], "missing_api_key")
                await controller_no_key.shutdown()

            # Case B: audio device warmup failure falls back cleanly and closes consumer.
            failed_consumers: list[FakeSpeechConsumer] = []

            def failing_tts_factory(
                settings: Settings,
                *,
                voice: str | None = None,
                speed: float | None = None,
                on_error: Any = None,
            ) -> FakeSpeechConsumer:
                del settings, on_error
                consumer = FakeSpeechConsumer(
                    voice=voice, speed=speed, fail_warmup=True
                )
                failed_consumers.append(consumer)
                return consumer

            controller_no_audio = SessionController(
                settings_loader=_make_test_settings,
                capture_factory=FakeCaptureSource,
                engine_factory=lambda _: FakeDecisionAndStreamEngine(),
                tts_consumer_factory=failing_tts_factory,
                games_directory=temp_root / "games",
                sessions_log_directory=temp_root / "sessions",
            )
            app_no_audio = create_app(controller=controller_no_audio)
            async with httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=app_no_audio),
                base_url="http://testserver",
            ) as client:
                response = await client.post(
                    "/api/session/start",
                    json={
                        "window_name": "Dota 2",
                        "interval_seconds": 5.0,
                        "enable_session_log": False,
                    },
                )
                self.assertEqual(response.status_code, 200)
                tts_block = response.json()["tts"]
                self.assertFalse(tts_block["enabled"])
                self.assertEqual(tts_block["status_reason"], "audio_device_unavailable")
                self.assertTrue(failed_consumers[0].closed)
                await controller_no_audio.shutdown()

    async def test_error_mapping_and_secret_redaction(self) -> None:
        gemini_secret = "gem-super-secret-token-777"
        openrouter_secret = "sk-or-super-secret-token-666"
        failure_mode = {"mode": "capture"}

        def capture_factory(config: CaptureConfig) -> FakeCaptureSource:
            if failure_mode["mode"] == "capture":
                return FakeCaptureSource(
                    config,
                    fail_on_start=CaptureError(
                        f"Window not found (debug leaked {gemini_secret})"
                    ),
                )
            return FakeCaptureSource(config)

        def engine_factory(settings: Settings) -> FakeDecisionAndStreamEngine:
            del settings
            if failure_mode["mode"] == "engine":
                raise EngineError(
                    f"Provider auth failed for {openrouter_secret}"
                )
            return FakeDecisionAndStreamEngine()

        controller = SessionController(
            settings_loader=lambda: _make_test_settings(
                gemini_key=gemini_secret,
                openrouter_key=openrouter_secret,
            ),
            capture_factory=capture_factory,
            engine_factory=engine_factory,
        )
        application = create_app(controller=controller)
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=application),
            base_url="http://testserver",
        ) as client:
            # CaptureError -> 400 Bad Request, no secret leak, no traceback.
            capture_fail = await client.post(
                "/api/session/start",
                json={"window_name": "Missing Window", "enable_tts": False, "enable_session_log": False},
            )
            self.assertEqual(capture_fail.status_code, 400)
            detail_400 = capture_fail.json()["detail"]
            self.assertNotIn(gemini_secret, detail_400)
            self.assertIn("[REDACTED]", detail_400)
            self.assertNotIn("Traceback", detail_400)
            self.assertFalse(controller.is_active)

            # EngineError -> 502 Bad Gateway, no secret leak.
            failure_mode["mode"] = "engine"
            engine_fail = await client.post(
                "/api/session/start",
                json={"window_name": "Dota 2", "enable_tts": False, "enable_session_log": False},
            )
            self.assertEqual(engine_fail.status_code, 502)
            detail_502 = engine_fail.json()["detail"]
            self.assertNotIn(openrouter_secret, detail_502)
            self.assertIn("[REDACTED]", detail_502)
            self.assertFalse(controller.is_active)

            # Controller recovers cleanly for a valid start right after failures.
            failure_mode["mode"] = "ok"
            recovery = await client.post(
                "/api/session/start",
                json={"window_name": "Dota 2", "interval_seconds": 5.0, "enable_tts": False, "enable_session_log": False},
            )
            self.assertEqual(recovery.status_code, 200)
            self.assertTrue(recovery.json()["active"])
            await controller.shutdown()

    async def test_keepalive_and_lifespan_shutdown_teardown(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            temp_root = Path(temporary_directory)
            created_captures: list[FakeCaptureSource] = []
            created_engines: list[FakeDecisionAndStreamEngine] = []
            created_tts: list[FakeSpeechConsumer] = []

            def capture_factory(config: CaptureConfig) -> FakeCaptureSource:
                capture = FakeCaptureSource(config)
                created_captures.append(capture)
                return capture

            def engine_factory(settings: Settings) -> FakeDecisionAndStreamEngine:
                del settings
                engine = FakeDecisionAndStreamEngine()
                created_engines.append(engine)
                return engine

            def tts_factory(
                settings: Settings,
                *,
                voice: str | None = None,
                speed: float | None = None,
                on_error: Any = None,
            ) -> FakeSpeechConsumer:
                del settings, on_error
                consumer = FakeSpeechConsumer(voice=voice, speed=speed)
                created_tts.append(consumer)
                return consumer

            controller = SessionController(
                settings_loader=_make_test_settings,
                capture_factory=capture_factory,
                engine_factory=engine_factory,
                tts_consumer_factory=tts_factory,
                keepalive_interval_seconds=0.04,
                games_directory=temp_root / "games",
                sessions_log_directory=temp_root / "sessions",
            )
            application = create_app(controller=controller)

            # Verify live keepalive generation directly on subscribe_sse().
            received_chunks: list[str] = []
            stream_iterator = controller.subscribe_sse()
            first_frame = await asyncio.wait_for(stream_iterator.__anext__(), timeout=1.0)
            keepalive_frame = await asyncio.wait_for(stream_iterator.__anext__(), timeout=1.0)
            self.assertIn("event: snapshot\n", first_frame)
            self.assertEqual(keepalive_frame, ": keepalive\n\n")
            await stream_iterator.aclose()
            self.assertEqual(controller.subscribers_count, 0)

            # Verify FastAPI lifespan teardown stops active session & closes open SSE streams.
            async with application.router.lifespan_context(application):
                async with httpx2.AsyncClient(
                    transport=httpx2.ASGITransport(app=application),
                    base_url="http://testserver",
                ) as client:
                    async def consume_until_shutdown() -> None:
                        async for chunk in controller.subscribe_sse():
                            received_chunks.append(chunk)

                    subscriber_task = asyncio.create_task(consume_until_shutdown())
                    while controller.subscribers_count < 1:
                        await asyncio.sleep(0.01)

                    start_response = await client.post(
                        "/api/session/start",
                        json={
                            "window_name": "The Bazaar",
                            "interval_seconds": 5.0,
                            "enable_session_log": False,
                        },
                    )
                    self.assertEqual(start_response.status_code, 200)
                    self.assertTrue(controller.is_active)

            # Exiting lifespan_context must have torn down session + SSE cleanly.
            await asyncio.wait_for(subscriber_task, timeout=2.0)
            self.assertFalse(controller.is_active)
            self.assertEqual(controller.subscribers_count, 0)
            self.assertTrue(created_captures[0].stopped)
            self.assertTrue(created_engines[0].closed)
            self.assertTrue(created_tts[0].closed)
            self.assertGreaterEqual(len(received_chunks), 2)


if __name__ == "__main__":
    unittest.main()
