"""Offline ASGI unit tests for SessionController, FastAPI routes, and SSE stream."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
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

from app.agent import (
    AgentRunRequest,
    AgentStreamEvent,
    GroundedSearchResult,
    GroundedWebSearcher,
    ToolActivityEvent,
)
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
        volume: float | None = None,
        output_device: str | None = None,
        fail_warmup: bool = False,
        speaking_when_interrupted: bool = False,
    ) -> None:
        self.config = TTSConfig(
            model="bytedance-seed/seed-tts-3-0",
            voice=voice or "multi_female_kailangjiejie_v3_uranus_bigtts",
            speed=speed if speed is not None else 1.12,
            volume=volume if volume is not None else 1.0,
            output_device=output_device,
        )
        self._fail_warmup = fail_warmup
        self._is_muted = False
        self._speaking = speaking_when_interrupted
        self.interrupt_reasons: list[str] = []
        self.updated_configs: list[TTSConfig] = []
        self.updated_volumes: list[float] = []
        self.closed = False
        self.events_seen = 0
        self._interrupts_count = 0

    def set_volume(self, volume: float) -> float:
        self.updated_volumes.append(volume)
        self.config = TTSConfig(
            model=self.config.model,
            voice=self.config.voice,
            speed=self.config.speed,
            volume=volume,
            output_device=self.config.output_device,
        )
        return volume

    def update_config(self, new_config: TTSConfig) -> TTSConfig:
        self.updated_configs.append(new_config)
        self.config = new_config
        return new_config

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
    proactive_commentary_enabled: bool = True,
) -> Settings:
    return Settings(
        _env_file=None,
        engine="gemini",
        gemini_api_key=SecretStr(gemini_key) if gemini_key else None,
        openrouter_api_key=SecretStr(openrouter_key) if openrouter_key else None,
        proactive_commentary_enabled=proactive_commentary_enabled,
    )


class TestApiPackageIsolation(unittest.TestCase):
    def test_controller_and_schemas_do_not_import_fastapi(self) -> None:
        backend_root = Path(__file__).resolve().parents[1]
        probe_script = (
            "import json, sys; "
            "from app.api import ChatRequest, SessionController, SessionStartRequest, SessionAskRequest; "
            "from app.api.controller import SessionConflictError; "
            "from app.api.schemas import MuteRequest; "
            "import app.agent, app.events; "
            "before = {"
            "'fastapi': 'fastapi' in sys.modules, "
            "'starlette': 'starlette' in sys.modules, "
            "'uvicorn': 'uvicorn' in sys.modules, "
            "'langchain': 'langchain' in sys.modules"
            "}; "
            "from app.api import router, get_session_controller; "
            "print(json.dumps({'before': before, 'prefix': router.prefix, 'callable': callable(get_session_controller)}))"
        )
        completed = subprocess.run(
            [sys.executable, "-c", probe_script],
            cwd=backend_root,
            capture_output=True,
            text=True,
            check=True,
        )
        payload = json.loads(completed.stdout.strip())
        self.assertEqual(
            payload["before"],
            {
                "fastapi": False,
                "starlette": False,
                "uvicorn": False,
                "langchain": False,
            },
        )
        self.assertEqual(payload["prefix"], "/api")
        self.assertTrue(payload["callable"])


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

                # Localhost & Tauri origins (including Windows WebView2 http(s)://tauri.localhost) are allowed by CORS.
                for allowed_origin in (
                    "http://localhost:5173",
                    "http://127.0.0.1:3000",
                    "tauri://localhost",
                    "http://tauri.localhost",
                    "https://tauri.localhost",
                ):
                    for target_path, method_name in (
                        ("/api/session/start", "POST"),
                        ("/api/settings", "PATCH"),
                    ):
                        preflight = await client.options(
                            target_path,
                            headers={
                                "Origin": allowed_origin,
                                "Access-Control-Request-Method": method_name,
                                "Access-Control-Request-Headers": "content-type",
                            },
                        )
                        self.assertEqual(
                            preflight.status_code,
                            200,
                            msg=f"origin={allowed_origin!r} method={method_name}",
                        )
                        self.assertEqual(
                            preflight.headers.get("access-control-allow-origin"),
                            allowed_origin,
                        )
                        self.assertIn(
                            method_name,
                            preflight.headers.get("access-control-allow-methods", ""),
                        )

                # External and spoofed origins are NOT allowed.
                for blocked_origin in (
                    "https://evil.example",
                    "http://tauri.localhost.evil.example",
                    "http://evil-tauri.localhost",
                ):
                    blocked_preflight = await client.options(
                        "/api/session/start",
                        headers={
                            "Origin": blocked_origin,
                            "Access-Control-Request-Method": "POST",
                        },
                    )
                    self.assertIsNone(
                        blocked_preflight.headers.get("access-control-allow-origin"),
                        msg=f"origin={blocked_origin!r}",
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
                {
                    "reply_cancelled": False,
                    "tts_interrupted": False,
                    "voice_cancelled": False,
                },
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
                self.assertEqual(start_2_json["target_label"], "Dota 2")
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
                    {
                        "reply_cancelled": True,
                        "tts_interrupted": True,
                        "voice_cancelled": False,
                    },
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
            dismiss_events = [
                item for item in events if item["event"] == "overlay_dismiss"
            ]
            self.assertEqual(len(dismiss_events), 1)
            self.assertEqual(
                dismiss_events[0]["data"]["payload"]["reason"], "user_cancel"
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

    async def test_ask_preempts_proactive_reply_streams_same_rail_and_hydrates_snapshot(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            temp_root = Path(temporary_directory)
            first_proactive_delta = asyncio.Event()
            proactive_hold = asyncio.Event()
            ask_two_delta = asyncio.Event()
            ask_two_hold = asyncio.Event()
            created_captures: list[FakeCaptureSource] = []
            created_tts: list[FakeSpeechConsumer] = []

            class _AskCapableEngine(FakeDecisionAndStreamEngine):
                def __init__(self) -> None:
                    super().__init__()
                    self.reply_call_count = 0

                async def stream(
                    self, request: EngineRequest
                ) -> AsyncIterator[EngineEvent]:
                    self.stream_calls.append(request.tier)
                    if request.tier == "utility":
                        yield TextDelta(text="- 商店阶段")
                        yield ReplyDone(
                            result=ReplyResult(
                                text="- 商店阶段",
                                model="fake-helium-utility",
                                ttft_s=0.05,
                                total_s=0.1,
                                input_tokens=500,
                                output_tokens=20,
                                reasoning_tokens=0,
                            )
                        )
                        return

                    self.reply_call_count += 1
                    call_index = self.reply_call_count
                    if call_index == 1:
                        # Proactive reply that gets preempted by user ask #1.
                        yield TextDelta(text="先看看这波")
                        first_proactive_delta.set()
                        await proactive_hold.wait()
                    elif call_index == 2:
                        # User ask #1 while RUNNING.
                        chunks = ("优先买", "蓝鸟很赚！")
                        for chunk in chunks:
                            yield TextDelta(text=chunk)
                        yield ReplyDone(
                            result=ReplyResult(
                                text="".join(chunks),
                                model=f"fake-{request.tier}",
                                ttft_s=0.06,
                                total_s=0.14,
                                input_tokens=900,
                                output_tokens=16,
                                reasoning_tokens=0,
                            )
                        )
                        return
                    elif call_index == 3:
                        # User ask #2 while PAUSED.
                        yield TextDelta(text="暂停时也看得很清楚。")
                        yield ReplyDone(
                            result=ReplyResult(
                                text="暂停时也看得很清楚。",
                                model=f"fake-{request.tier}",
                                ttft_s=0.05,
                                total_s=0.11,
                                input_tokens=920,
                                output_tokens=18,
                                reasoning_tokens=0,
                            )
                        )
                        return
                    else:
                        # User ask #3 cancelled mid-stream via /api/session/cancel.
                        yield TextDelta(text="正在思考")
                        ask_two_delta.set()
                        await ask_two_hold.wait()

            def capture_factory(config: CaptureConfig) -> FakeCaptureSource:
                capture = FakeCaptureSource(config)
                created_captures.append(capture)
                return capture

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
                capture_factory=capture_factory,
                engine_factory=lambda _: _AskCapableEngine(),
                tts_consumer_factory=tts_factory,
                games_directory=temp_root / "games",
                sessions_log_directory=temp_root / "sessions",
            )
            application = create_app(controller=controller)
            transport = httpx2.ASGITransport(app=application)

            async with httpx2.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                # 1. Asking while IDLE returns 409 Conflict; invalid payloads return 422.
                idle_ask = await client.post(
                    "/api/session/ask",
                    json={"text": "现在买啥？"},
                )
                self.assertEqual(idle_ask.status_code, 409)

                for bad_body in (
                    {"text": "   "},
                    {"text": "x" * 501},
                    {"text": "看图", "tier": "utility"},
                    {"text": "看图", "extra_field": True},
                ):
                    bad_response = await client.post("/api/session/ask", json=bad_body)
                    self.assertEqual(
                        bad_response.status_code, 422, msg=f"bad_body={bad_body!r}"
                    )

                # Connect persistent SSE stream before starting.
                sse_task = asyncio.create_task(client.get("/api/events"))
                while controller.subscribers_count < 1:
                    await asyncio.sleep(0.01)

                start_response = await client.post(
                    "/api/session/start",
                    json={
                        "window_name": "The Bazaar",
                        "interval_seconds": 60.0,
                        "enable_motion_gate": False,
                        "enable_session_log": False,
                    },
                )
                self.assertEqual(start_response.status_code, 200)

                # Wait until proactive reply #1 is mid-stream, then preempt with ask #1.
                await asyncio.wait_for(first_proactive_delta.wait(), timeout=2.0)
                created_captures[0].push_frame(2)
                ask_1 = await client.post(
                    "/api/session/ask",
                    json={"text": "买蓝鸟还是刷新？", "tier": "strong"},
                )
                self.assertEqual(ask_1.status_code, 200)
                ask_1_json = ask_1.json()
                self.assertEqual(ask_1_json["question_id"], 1)
                self.assertEqual(ask_1_json["frame_sequence"], 2)
                self.assertEqual(ask_1_json["tier"], "strong")
                self.assertFalse(ask_1_json["cancelled"])
                self.assertEqual(ask_1_json["text"], "优先买蓝鸟很赚！")
                self.assertEqual(ask_1_json["model"], "fake-strong")
                self.assertIn("user_ask", created_tts[0].interrupt_reasons)

                # Pause the session and verify ask #2 succeeds while PAUSED.
                pause_response = await client.post("/api/session/pause")
                self.assertEqual(pause_response.status_code, 200)
                created_captures[0].push_frame(3)
                ask_2 = await client.post(
                    "/api/session/ask",
                    json={"text": "暂停下帮我看看棋盘", "tier": "medium"},
                )
                self.assertEqual(ask_2.status_code, 200)
                self.assertEqual(ask_2.json()["question_id"], 2)
                self.assertEqual(ask_2.json()["text"], "暂停时也看得很清楚。")

                # Start ask #3 and cancel it mid-stream via POST /api/session/cancel.
                ask_3_task = asyncio.create_task(
                    client.post(
                        "/api/session/ask",
                        json={"text": "这个问题会被打断", "tier": "fast"},
                    )
                )
                await asyncio.wait_for(ask_two_delta.wait(), timeout=2.0)
                cancel_res = await client.post("/api/session/cancel")
                self.assertEqual(cancel_res.status_code, 200)
                self.assertTrue(cancel_res.json()["reply_cancelled"])
                ask_3 = await asyncio.wait_for(ask_3_task, timeout=2.0)
                self.assertEqual(ask_3.status_code, 200)
                self.assertTrue(ask_3.json()["cancelled"])
                self.assertEqual(ask_3.json()["text"], "")

                # Verify GET /api/session snapshot restores full chat_history and clean recent_turns.
                session_snapshot = (await client.get("/api/session")).json()
                recent_turns = session_snapshot["session"]["recent_turns"]
                self.assertEqual(
                    recent_turns,
                    [
                        {"role": "user", "text": "买蓝鸟还是刷新？"},
                        {"role": "assistant", "text": "优先买蓝鸟很赚！"},
                        {"role": "user", "text": "暂停下帮我看看棋盘"},
                        {"role": "assistant", "text": "暂停时也看得很清楚。"},
                    ],
                )
                chat_history = session_snapshot["chat_history"]
                self.assertEqual(
                    [(item["item_id"], item["kind"], item.get("status")) for item in chat_history],
                    [
                        ("r-1", "assistant", "cancelled"),
                        ("q-1", "user", None),
                        ("r-2", "assistant", "completed"),
                        ("q-2", "user", None),
                        ("r-3", "assistant", "completed"),
                        ("q-3", "user", None),
                        ("r-4", "assistant", "cancelled"),
                    ],
                )
                self.assertEqual(chat_history[0]["text"], "先看看这波")
                self.assertEqual(chat_history[2]["origin"], "user_ask")
                self.assertEqual(chat_history[2]["question_id"], 1)
                self.assertEqual(chat_history[6]["text"], "正在思考")

                # Reconnecting SSE client receives chat_history inside its initial snapshot frame.
                reconnect_stream = controller.subscribe_sse()
                first_reconnect_frame = await asyncio.wait_for(
                    reconnect_stream.__anext__(), timeout=1.0
                )
                await reconnect_stream.aclose()
                reconnect_events, _ = _parse_sse_stream(first_reconnect_frame)
                self.assertEqual(reconnect_events[0]["event"], "snapshot")
                self.assertEqual(
                    len(reconnect_events[0]["data"]["payload"]["chat_history"]),
                    len(chat_history),
                )

                await controller.shutdown()
                sse_response = await asyncio.wait_for(sse_task, timeout=3.0)

            events, _ = _parse_sse_stream(sse_response.text)
            relevant = [
                (item["event"], item["data"]["payload"])
                for item in events
                if item["event"]
                in (
                    "reply_cancelled",
                    "user_message",
                    "reply_started",
                    "reply_delta",
                    "reply_completed",
                )
            ]
            # First proactive reply cancelled -> user_message #1 -> reply_started (user_ask) -> deltas -> completed.
            event_names = [name for name, _ in relevant]
            cancel_index = event_names.index("reply_cancelled")
            first_user_msg_index = event_names.index("user_message")
            self.assertLess(cancel_index, first_user_msg_index)
            self.assertEqual(
                relevant[first_user_msg_index][1]["text"], "买蓝鸟还是刷新？"
            )
            ask_started_payload = next(
                payload
                for name, payload in relevant
                if name == "reply_started" and payload["origin"] == "user_ask"
            )
            self.assertEqual(ask_started_payload["question_id"], 1)
            ask_completed_payload = next(
                payload
                for name, payload in relevant
                if name == "reply_completed" and payload["origin"] == "user_ask"
            )
            self.assertEqual(ask_completed_payload["question_id"], 1)
            self.assertEqual(ask_completed_payload["text"], "优先买蓝鸟很赚！")

    async def test_ask_no_frame_400_and_engine_error_502_redacts_secrets(self) -> None:
        gemini_secret = "gem-ask-secret-12345"
        created_captures: list[FakeCaptureSource] = []

        class _FailingAskEngine(FakeDecisionAndStreamEngine):
            async def stream(
                self, request: EngineRequest
            ) -> AsyncIterator[EngineEvent]:
                del request
                raise EngineError(f"Ask failed with key {gemini_secret}")
                yield  # pragma: no cover

        def capture_factory(config: CaptureConfig) -> FakeCaptureSource:
            capture = FakeCaptureSource(config)
            created_captures.append(capture)
            return capture

        controller = SessionController(
            settings_loader=lambda: _make_test_settings(gemini_key=gemini_secret),
            capture_factory=capture_factory,
            engine_factory=lambda _: _FailingAskEngine(),
        )
        application = create_app(controller=controller)
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=application),
            base_url="http://testserver",
        ) as client:
            sse_task = asyncio.create_task(client.get("/api/events"))
            while controller.subscribers_count < 1:
                await asyncio.sleep(0.01)

            start_res = await client.post(
                "/api/session/start",
                json={
                    "window_name": "Dota 2",
                    "interval_seconds": 60.0,
                    "dry_run": True,
                    "enable_tts": False,
                    "enable_session_log": False,
                },
            )
            self.assertEqual(start_res.status_code, 200)
            await client.post("/api/session/pause")

            # Frame unavailable -> 400 Bad Request.
            created_captures[0]._frame = None
            no_frame_res = await client.post(
                "/api/session/ask",
                json={"text": "现在能看图吗？"},
            )
            self.assertEqual(no_frame_res.status_code, 400)
            self.assertIn("frame", no_frame_res.json()["detail"].lower())

            # EngineError during ask -> 502 Bad Gateway with secrets redacted in HTTP & SSE.
            created_captures[0].push_frame(9)
            engine_err_res = await client.post(
                "/api/session/ask",
                json={"text": "触发上游错误"},
            )
            self.assertEqual(engine_err_res.status_code, 502)
            detail_502 = engine_err_res.json()["detail"]
            self.assertNotIn(gemini_secret, detail_502)
            self.assertIn("[REDACTED]", detail_502)

            await controller.shutdown()
            sse_response = await asyncio.wait_for(sse_task, timeout=2.0)

        self.assertNotIn(gemini_secret, sse_response.text)
        events, _ = _parse_sse_stream(sse_response.text)
        error_events = [item for item in events if item["event"] == "session_error"]
        self.assertEqual(len(error_events), 1)
        self.assertEqual(error_events[0]["data"]["payload"]["stage"], "user_ask")
        self.assertIn("[REDACTED]", error_events[0]["data"]["payload"]["message"])


class _ScriptedOuterAgentBackend:
    """Offline ``AgentBackend`` fake invoking real controller tools deterministically."""

    def __init__(
        self,
        *,
        tools: Sequence[Any],
        recorded_requests: list[AgentRunRequest],
        tool_calls_to_run: Sequence[tuple[str, dict[str, Any]]] = (),
        reply_chunks: Sequence[str] = ("收到，", "已经处理好了！"),
        block_after_first_delta: asyncio.Event | None = None,
        first_delta_emitted: asyncio.Event | None = None,
        fail_with: Exception | None = None,
    ) -> None:
        self._tool_map = {tool_item.name: tool_item for tool_item in tools}
        self._recorded_requests = recorded_requests
        self._tool_calls_to_run = tuple(tool_calls_to_run)
        self._reply_chunks = tuple(reply_chunks)
        self._block_after_first_delta = block_after_first_delta
        self._first_delta_emitted = first_delta_emitted
        self._fail_with = fail_with
        self.closed = False

    async def stream(
        self,
        request: AgentRunRequest,
    ) -> AsyncIterator[AgentStreamEvent]:
        self._recorded_requests.append(request)
        if self._fail_with is not None:
            raise self._fail_with

        for index, (tool_name, tool_args) in enumerate(self._tool_calls_to_run, start=1):
            call_id = f"call-{index}-{tool_name}"
            yield ToolActivityEvent(
                call_id=call_id,
                tool_name=tool_name,
                status="started",
                arguments_summary=json.dumps(tool_args, ensure_ascii=False),
            )
            tool_item = self._tool_map[tool_name]
            output = await tool_item.ainvoke(tool_args)
            yield ToolActivityEvent(
                call_id=call_id,
                tool_name=tool_name,
                status="completed",
                arguments_summary=json.dumps(tool_args, ensure_ascii=False),
                result_summary=str(output)[:120],
                latency_seconds=0.042,
            )

        emitted: list[str] = []
        for index, chunk in enumerate(self._reply_chunks):
            yield TextDelta(text=chunk)
            emitted.append(chunk)
            if index == 0 and self._first_delta_emitted is not None:
                self._first_delta_emitted.set()
            if index == 0 and self._block_after_first_delta is not None:
                await self._block_after_first_delta.wait()

        yield ReplyDone(
            result=ReplyResult(
                text="".join(emitted),
                model="fake-langchain-agent",
                ttft_s=0.05,
                total_s=0.18,
                input_tokens=450,
                output_tokens=30,
                reasoning_tokens=4,
            )
        )

    async def aclose(self) -> None:
        self.closed = True


class TestAlwaysOnChatCoordinator(unittest.IsolatedAsyncioTestCase):
    """Offline ASGI tests for Task 012 Step 12c unified chat coordinator."""

    async def test_idle_chat_tools_start_watch_tts_and_persistent_history(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            temp_root = Path(temporary_directory)
            created_captures: list[FakeCaptureSource] = []
            created_tts: list[FakeSpeechConsumer] = []
            recorded_agent_requests: list[AgentRunRequest] = []
            agent_call_counter = {"count": 0}

            class _WikiReadyEngine(FakeDecisionAndStreamEngine):
                async def generate_json(
                    self,
                    request: EngineRequest,
                    *,
                    response_json_schema: Mapping[str, Any] | None = None,
                ) -> ReplyResult:
                    del request, response_json_schema
                    return ReplyResult(
                        text=json.dumps(
                            {
                                "pacing": "fast",
                                "wiki_markdown": "# Dota 2\n\n顶部为 5v5 英雄栏，己方绿血条。",
                                "state_template_markdown": "- **玩家与阵营**：英雄名\n- **核心装备**：大件进度",
                            },
                            ensure_ascii=False,
                        ),
                        model="fake-medium-json",
                        ttft_s=0.02,
                        total_s=0.05,
                        input_tokens=120,
                        output_tokens=40,
                        reasoning_tokens=0,
                    )

            def capture_factory(config: CaptureConfig) -> FakeCaptureSource:
                capture = FakeCaptureSource(config)
                created_captures.append(capture)
                return capture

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

            def web_searcher_factory(settings: Settings) -> GroundedWebSearcher:
                async def _fake_search(query: str) -> GroundedSearchResult:
                    return GroundedSearchResult(
                        query=query,
                        summary_markdown="Dota 2 7.38 补丁机制摘要。",
                        sources=(("Liquipedia", "https://liquipedia.net/dota2"),),
                        available=True,
                    )

                return GroundedWebSearcher(settings, search_handler=_fake_search)

            def agent_backend_factory(
                settings: Settings,
                *,
                tools: Sequence[Any] = (),
                **kwargs: Any,
            ) -> _ScriptedOuterAgentBackend:
                del settings, kwargs
                agent_call_counter["count"] += 1
                if agent_call_counter["count"] == 1:
                    return _ScriptedOuterAgentBackend(
                        tools=tools,
                        recorded_requests=recorded_agent_requests,
                        tool_calls_to_run=(
                            (
                                "build_or_update_game_wiki",
                                {"game_name": "Dota 2", "focus_topic": "基础 HUD"},
                            ),
                            (
                                "control_watch_session",
                                {
                                    "action": "start",
                                    "window_name": "Dota 2",
                                    "pacing": "fast",
                                },
                            ),
                        ),
                        reply_chunks=("Wiki 建好了，", "也已经连上 Dota 2 开始观战啦！"),
                    )
                return _ScriptedOuterAgentBackend(
                    tools=tools,
                    recorded_requests=recorded_agent_requests,
                    reply_chunks=("复盘完毕，这局节奏打得挺稳。",),
                )

            controller = SessionController(
                settings_loader=_make_test_settings,
                capture_factory=capture_factory,
                engine_factory=lambda _: _WikiReadyEngine(),
                tts_consumer_factory=tts_factory,
                agent_backend_factory=agent_backend_factory,
                web_searcher_factory=web_searcher_factory,
                games_directory=temp_root / "games",
                sessions_log_directory=temp_root / "sessions",
            )
            application = create_app(controller=controller)
            async with httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=application),
                base_url="http://testserver",
            ) as client:
                # Invalid ChatRequest payloads -> 422.
                for bad_body in (
                    {"text": "   "},
                    {"text": "a" * 1001},
                    {"text": "hi", "mode": "utility"},
                    {"text": "hi", "unknown_flag": True},
                ):
                    bad_res = await client.post("/api/chat", json=bad_body)
                    self.assertEqual(bad_res.status_code, 422, msg=f"bad_body={bad_body!r}")

                sse_task = asyncio.create_task(client.get("/api/events"))
                while controller.subscribers_count < 1:
                    await asyncio.sleep(0.01)

                # Turn 1: IDLE chat builds Dota 2 wiki and starts watching Dota 2 via tools.
                chat_1 = await client.post(
                    "/api/chat",
                    json={"text": "帮我建 Dota 2 Wiki 并连上 Dota 2 开始观战", "mode": "agent"},
                )
                self.assertEqual(chat_1.status_code, 200)
                chat_1_json = chat_1.json()
                self.assertEqual(chat_1_json["origin"], "agent_chat")
                self.assertEqual(chat_1_json["question_id"], 1)
                self.assertEqual(chat_1_json["reply_id"], 1)
                self.assertFalse(chat_1_json["cancelled"])
                self.assertEqual(
                    chat_1_json["text"],
                    "Wiki 建好了，也已经连上 Dota 2 开始观战啦！",
                )
                self.assertTrue((temp_root / "games" / "dota-2" / "wiki.md").is_file())
                self.assertTrue(controller.is_active)
                # Idle TTS + active session TTS received spoken events.
                self.assertGreaterEqual(len(created_tts), 1)
                self.assertTrue(any(consumer.events_seen >= 2 for consumer in created_tts))

                # Simulate game window closing -> controller returns to IDLE, keeping chat_history.
                created_captures[0].trigger_window_closed()
                deadline = time.monotonic() + 3.0
                while controller.is_active and time.monotonic() < deadline:
                    await asyncio.sleep(0.02)
                await asyncio.sleep(0.05)

                # Turn 2: Post-match IDLE chat sees Turn 1 in pure-text history and keeps non-colliding IDs.
                chat_2 = await client.post(
                    "/api/chat",
                    json={"text": "帮我复盘刚才那局", "mode": "agent"},
                )
                self.assertEqual(chat_2.status_code, 200)
                self.assertEqual(chat_2.json()["question_id"], 2)
                self.assertGreater(chat_2.json()["reply_id"], 1)
                self.assertGreaterEqual(len(recorded_agent_requests[1].history), 2)

                # F5 GET /api/session restores continuous chat_history with tool_activities intact.
                snapshot_after = (await client.get("/api/session")).json()
                self.assertEqual(snapshot_after["agent_backend"], "langchain")
                history = snapshot_after["chat_history"]
                first_assistant = next(
                    item for item in history if item["item_id"] == "r-1"
                )
                self.assertEqual(first_assistant["origin"], "agent_chat")
                self.assertEqual(len(first_assistant["tool_activities"]), 2)
                self.assertEqual(
                    first_assistant["tool_activities"][0]["tool_name"],
                    "build_or_update_game_wiki",
                )
                self.assertEqual(
                    first_assistant["tool_activities"][0]["status"],
                    "completed",
                )

                # POST /api/chat/clear empties controller chat_history cleanly.
                clear_res = await client.post("/api/chat/clear")
                self.assertEqual(clear_res.status_code, 200)
                self.assertEqual(clear_res.json(), {"cleared": True, "chat_history": []})
                self.assertEqual((await client.get("/api/session")).json()["chat_history"], [])

                await controller.shutdown()
                sse_response = await asyncio.wait_for(sse_task, timeout=3.0)

            events, _ = _parse_sse_stream(sse_response.text)
            event_names = [item["event"] for item in events]
            for required_event in (
                "snapshot",
                "user_message",
                "reply_started",
                "reply_phase",
                "tool_activity",
                "reply_delta",
                "reply_completed",
            ):
                self.assertIn(required_event, event_names)

            tool_events = [
                item["data"]["payload"]
                for item in events
                if item["event"] == "tool_activity"
            ]
            self.assertEqual(
                [(t["tool_name"], t["status"], t.get("sub_step")) for t in tool_events],
                [
                    ("build_or_update_game_wiki", "started", None),
                    ("build_or_update_game_wiki", "progress", "searching_web"),
                    ("build_or_update_game_wiki", "progress", "drafting_wiki"),
                    ("build_or_update_game_wiki", "progress", "saving_wiki"),
                    ("build_or_update_game_wiki", "completed", None),
                    ("control_watch_session", "started", None),
                    ("control_watch_session", "progress", "controlling_session"),
                    ("control_watch_session", "completed", None),
                ],
            )

    async def test_in_game_chat_routing_agent_vs_direct_ask_and_idle_cancel(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            temp_root = Path(temporary_directory)
            proactive_first_delta = asyncio.Event()
            proactive_hold = asyncio.Event()
            idle_agent_first_delta = asyncio.Event()
            idle_agent_hold = asyncio.Event()
            recorded_requests: list[AgentRunRequest] = []
            created_captures: list[FakeCaptureSource] = []

            class _PreemptableWatchEngine(FakeDecisionAndStreamEngine):
                def __init__(self) -> None:
                    super().__init__()
                    self._calls = 0

                async def stream(
                    self, request: EngineRequest
                ) -> AsyncIterator[EngineEvent]:
                    if request.tier == "utility":
                        async for item in super().stream(request):
                            yield item
                        return
                    self._calls += 1
                    if self._calls == 1:
                        yield TextDelta(text="主动解说中")
                        proactive_first_delta.set()
                        await proactive_hold.wait()
                    else:
                        yield TextDelta(text="直连快答：直接开雾打肉山！")
                        yield ReplyDone(
                            result=ReplyResult(
                                text="直连快答：直接开雾打肉山！",
                                model="fake-direct-medium",
                                ttft_s=0.04,
                                total_s=0.09,
                                input_tokens=900,
                                output_tokens=18,
                                reasoning_tokens=0,
                            )
                        )

            def capture_factory(config: CaptureConfig) -> FakeCaptureSource:
                capture = FakeCaptureSource(config)
                created_captures.append(capture)
                return capture

            agent_turn_index = {"count": 0}

            def agent_backend_factory(
                settings: Settings,
                *,
                tools: Sequence[Any] = (),
                **kwargs: Any,
            ) -> _ScriptedOuterAgentBackend:
                del settings, kwargs
                agent_turn_index["count"] += 1
                if agent_turn_index["count"] == 1:
                    # IDLE turn that will be cancelled mid-stream via POST /api/session/cancel.
                    return _ScriptedOuterAgentBackend(
                        tools=tools,
                        recorded_requests=recorded_requests,
                        reply_chunks=("正在查资料", "后面不会说完"),
                        first_delta_emitted=idle_agent_first_delta,
                        block_after_first_delta=idle_agent_hold,
                    )
                return _ScriptedOuterAgentBackend(
                    tools=tools,
                    recorded_requests=recorded_requests,
                    reply_chunks=("带图 Agent 分析：你现在优势很大！",),
                )

            controller = SessionController(
                settings_loader=_make_test_settings,
                capture_factory=capture_factory,
                engine_factory=lambda _: _PreemptableWatchEngine(),
                agent_backend_factory=agent_backend_factory,
                games_directory=temp_root / "games",
                sessions_log_directory=temp_root / "sessions",
            )
            application = create_app(controller=controller)
            async with httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=application),
                base_url="http://testserver",
            ) as client:
                # 1. IDLE outer agent cancel via POST /api/session/cancel does not pollute history.
                idle_chat_task = asyncio.create_task(
                    client.post(
                        "/api/chat",
                        json={"text": "帮我写长攻略", "mode": "agent", "speak_tts": False},
                    )
                )
                await asyncio.wait_for(idle_agent_first_delta.wait(), timeout=2.0)
                cancel_res = await client.post("/api/session/cancel")
                self.assertEqual(cancel_res.status_code, 200)
                self.assertTrue(cancel_res.json()["reply_cancelled"])
                cancelled_chat = await asyncio.wait_for(idle_chat_task, timeout=2.0)
                self.assertEqual(cancelled_chat.status_code, 200)
                self.assertTrue(cancelled_chat.json()["cancelled"])
                self.assertEqual(len(controller._conversation_turns), 0)

                # 2. Start WatchSession; preempt proactive reply with mode="agent" (attaches live frame!).
                start_res = await client.post(
                    "/api/session/start",
                    json={
                        "window_name": "Dota 2",
                        "interval_seconds": 60.0,
                        "enable_motion_gate": False,
                        "enable_tts": False,
                        "enable_session_log": False,
                    },
                )
                self.assertEqual(start_res.status_code, 200)
                await asyncio.wait_for(proactive_first_delta.wait(), timeout=2.0)
                created_captures[0].push_frame(7)

                in_game_agent = await client.post(
                    "/api/chat",
                    json={"text": "结合画面和工具帮我看看团战", "mode": "agent", "speak_tts": False},
                )
                self.assertEqual(in_game_agent.status_code, 200)
                in_game_agent_json = in_game_agent.json()
                self.assertEqual(in_game_agent_json["origin"], "agent_chat")
                self.assertEqual(in_game_agent_json["frame_sequence"], 7)
                self.assertEqual(len(recorded_requests[-1].images), 1)
                self.assertEqual(recorded_requests[-1].history, ())  # Cancelled IDLE turn never polluted history!

                # 3. In-game mode="medium" routes to low-latency direct WatchSession.ask().
                created_captures[0].push_frame(8)
                direct_ask = await client.post(
                    "/api/chat",
                    json={"text": "现在能打肉山吗？", "mode": "medium", "speak_tts": False},
                )
                self.assertEqual(direct_ask.status_code, 200)
                direct_json = direct_ask.json()
                self.assertEqual(direct_json["origin"], "user_ask")
                self.assertEqual(direct_json["mode"], "medium")
                self.assertEqual(direct_json["frame_sequence"], 8)
                self.assertEqual(direct_json["text"], "直连快答：直接开雾打肉山！")

                await controller.shutdown()


class TestSettingsAudioAndPreviewApi(unittest.IsolatedAsyncioTestCase):
    """Offline ASGI tests for Task 015 Step 15b settings, hot-reload, devices, preview & test-key."""

    async def test_settings_crud_hot_reload_sse_and_zero_key_leakage(self) -> None:
        from app.settings_store import UserSettingsStore

        with tempfile.TemporaryDirectory() as temporary_directory:
            temp_root = Path(temporary_directory)
            settings_file = temp_root / "settings.json"
            store = UserSettingsStore(
                settings_path=settings_file,
                base_settings_factory=lambda: _make_test_settings(
                    gemini_key="AIzaEnvGeminiBase1111"
                ),
            )
            created_tts: list[FakeSpeechConsumer] = []

            def tts_factory(settings: Settings, **kwargs: Any) -> FakeSpeechConsumer:
                consumer = FakeSpeechConsumer(
                    voice=kwargs.get("voice") or settings.tts_voice,
                    speed=kwargs.get("speed") or settings.tts_speed,
                    volume=settings.tts_volume,
                    output_device=settings.tts_output_device,
                )
                created_tts.append(consumer)
                return consumer

            controller = SessionController(
                settings_store=store,
                capture_factory=lambda config: FakeCaptureSource(config),
                engine_factory=lambda _: FakeDecisionAndStreamEngine(),
                tts_consumer_factory=tts_factory,
                games_directory=temp_root / "games",
                sessions_log_directory=temp_root / "sessions",
            )
            application = create_app(controller=controller)
            async with httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=application),
                base_url="http://testserver",
            ) as client:
                sse_task = asyncio.create_task(client.get("/api/events"))
                while controller.subscribers_count < 1:
                    await asyncio.sleep(0.01)

                # 1. GET /api/settings exposes masked metadata only.
                initial_res = await client.get("/api/settings")
                self.assertEqual(initial_res.status_code, 200)
                initial_json = initial_res.json()
                self.assertTrue(initial_json["has_any_llm_key"])
                self.assertEqual(
                    initial_json["api_keys"]["gemini_api_key"]["source"], "env"
                )
                self.assertNotIn("AIzaEnvGeminiBase1111", initial_res.text)

                # 2. Save OpenRouter key + volume + start session with active TTS.
                user_or_key = "sk-or-v1-live-hot-reload-secret-8888"
                patch_key_res = await client.patch(
                    "/api/settings",
                    json={
                        "openrouter_api_key": user_or_key,
                        "tts_volume": 0.9,
                    },
                )
                self.assertEqual(patch_key_res.status_code, 200)
                self.assertNotIn(user_or_key, patch_key_res.text)
                self.assertEqual(
                    patch_key_res.json()["settings"]["api_keys"]["openrouter_api_key"][
                        "source"
                    ],
                    "user_settings",
                )

                start_res = await client.post(
                    "/api/session/start",
                    json={
                        "window_name": "Dota 2",
                        "interval_seconds": 60.0,
                        "enable_tts": True,
                        "enable_session_log": False,
                    },
                )
                self.assertEqual(start_res.status_code, 200)
                self.assertEqual(len(created_tts), 1)
                self.assertAlmostEqual(created_tts[0].config.volume, 0.9)

                # 3. Live PATCH during active session hot-reloads volume, voice, persona, AND models live!
                original_engine = controller._active_run.session.model_engine  # type: ignore[union-attr]
                hot_patch_res = await client.patch(
                    "/api/settings",
                    json={
                        "tts_volume": 0.55,
                        "tts_voice": "female-shaonv",
                        "tts_speed": 1.3,
                        "assistant_persona_prompt": "用有点嫌弃但刀子嘴豆腐心的损友口吻说话",
                        "gemini_model": "qwen/qwen3-vl-235b-a22b-instruct",
                    },
                )
                self.assertEqual(hot_patch_res.status_code, 200)
                hot_json = hot_patch_res.json()
                self.assertTrue(hot_json["hot_reload"]["volume_applied_live"])
                self.assertTrue(hot_json["hot_reload"]["tts_config_applied"])
                self.assertTrue(hot_json["hot_reload"]["persona_applied_live"])
                self.assertTrue(hot_json["hot_reload"]["models_applied_live"])
                self.assertFalse(
                    hot_json["hot_reload"]["requires_session_restart_for_models"]
                )
                self.assertEqual(
                    controller._active_run.session.persona_prompt,  # type: ignore[union-attr]
                    "用有点嫌弃但刀子嘴豆腐心的损友口吻说话",
                )
                self.assertIsNot(
                    controller._active_run.session.model_engine,  # type: ignore[union-attr]
                    original_engine,
                )
                self.assertEqual(len(created_tts[0].updated_configs), 1)
                self.assertAlmostEqual(created_tts[0].config.volume, 0.55)
                self.assertEqual(created_tts[0].config.voice, "female-shaonv")

                # 4. Invalid payload rejected with 422.
                bad_res = await client.patch(
                    "/api/settings",
                    json={"tts_volume": 9.9},
                )
                self.assertEqual(bad_res.status_code, 422)

                await controller.shutdown()
                sse_response = await asyncio.wait_for(sse_task, timeout=2.0)

            self.assertNotIn(user_or_key, sse_response.text)
            events, _ = _parse_sse_stream(sse_response.text)
            event_names = [entry["event"] for entry in events]
            self.assertIn("settings_updated", event_names)
            tts_events = [entry for entry in events if entry["event"] == "tts_status"]
            self.assertTrue(
                any(
                    abs((item["data"]["payload"].get("volume") or 0) - 0.55) < 0.001
                    for item in tts_events
                )
            )

    async def test_audio_devices_tts_preview_and_test_api_key_endpoints(self) -> None:
        from app.settings_store import UserSettingsStore
        from app.tts.base import AudioOutputDevice, AudioSpec, PcmAudioStream

        with tempfile.TemporaryDirectory() as temporary_directory:
            temp_root = Path(temporary_directory)
            store = UserSettingsStore(
                settings_path=temp_root / "settings.json",
                base_settings_factory=lambda: _make_test_settings(),
            )

            recorded_preview_configs: list[TTSConfig] = []
            recorded_preview_players: list[dict[str, Any]] = []

            class _FakePreviewProvider:
                async def synthesize_stream(
                    self, text: str, config: TTSConfig
                ) -> PcmAudioStream:
                    del text
                    recorded_preview_configs.append(config)

                    async def _chunks() -> AsyncIterator[bytes]:
                        yield b"\x01\x00\x02\x00"
                        yield b"\x03\x00\x04\x00"

                    return PcmAudioStream(
                        audio_spec=AudioSpec(24000, 1, 2),
                        chunks=_chunks(),
                    )

                async def aclose(self) -> None:
                    return None

            class _FakePreviewPlayer:
                def __init__(self, **kwargs: Any) -> None:
                    recorded_preview_players.append(dict(kwargs))
                    self.device_name = kwargs.get("output_device_name") or "USB Headset"
                    self.enqueued: list[bytes] = []
                    self._playing = False

                def start(self, audio_spec: AudioSpec) -> None:
                    del audio_spec

                def enqueue(self, pcm_bytes: bytes, *, generation_id: int) -> bool:
                    del generation_id
                    self.enqueued.append(pcm_bytes)
                    return True

                def mark_utterance_complete(self, *, generation_id: int) -> bool:
                    del generation_id
                    return True

                def clear(self, *, new_generation_id: int) -> None:
                    del new_generation_id
                    self._playing = False

                def is_playing(self) -> bool:
                    return self._playing

                def buffered_seconds(self) -> float:
                    return 0.0

                def close(self) -> None:
                    self._playing = False

            async def _fake_key_tester(
                provider: str, api_key: str
            ) -> tuple[bool, float, str]:
                if api_key.startswith("valid-"):
                    return True, 0.123, f"{provider} 验证通过"
                return False, 0.088, f"{provider} 拒绝密钥 {api_key}"

            controller = SessionController(
                settings_store=store,
                audio_devices_lister=lambda: [
                    AudioOutputDevice(
                        name="USB Headset",
                        host_api="Windows WASAPI",
                        is_default=True,
                        is_wasapi=True,
                    ),
                    AudioOutputDevice(
                        name="Monitor Speakers",
                        host_api="Windows WASAPI",
                        is_default=False,
                        is_wasapi=True,
                    ),
                ],
                speech_provider_factory=lambda _: _FakePreviewProvider(),
                audio_player_factory=lambda **kwargs: _FakePreviewPlayer(**kwargs),
                api_key_tester=_fake_key_tester,
                games_directory=temp_root / "games",
                sessions_log_directory=temp_root / "sessions",
            )
            application = create_app(controller=controller)
            async with httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=application),
                base_url="http://testserver",
            ) as client:
                # 1. GET /api/audio/devices
                dev_res = await client.get("/api/audio/devices")
                self.assertEqual(dev_res.status_code, 200)
                dev_json = dev_res.json()
                self.assertEqual(len(dev_json["devices"]), 2)
                self.assertTrue(dev_json["devices"][0]["is_default"])
                self.assertEqual(dev_json["devices"][0]["name"], "USB Headset")

                # 2. POST /api/tts/preview with unsaved overrides (never pollutes chat_history).
                preview_res = await client.post(
                    "/api/tts/preview",
                    json={
                        "text": "测试试听效果",
                        "voice": "female-shaonv",
                        "speed": 1.25,
                        "volume": 1.35,
                        "output_device": "Monitor Speakers",
                    },
                )
                self.assertEqual(preview_res.status_code, 200)
                preview_json = preview_res.json()
                self.assertTrue(preview_json["ok"])
                self.assertEqual(preview_json["voice"], "female-shaonv")
                self.assertAlmostEqual(preview_json["volume"], 1.35)
                self.assertEqual(preview_json["output_device"], "Monitor Speakers")
                self.assertEqual(len(recorded_preview_configs), 1)
                self.assertEqual(
                    recorded_preview_players[0]["output_device_name"],
                    "Monitor Speakers",
                )
                self.assertEqual(len(controller._chat_history), 0)

                # 3. POST /api/settings/test-key: missing, draft valid, draft invalid (redacted!).
                missing_key_res = await client.post(
                    "/api/settings/test-key",
                    json={"provider": "gemini"},
                )
                self.assertEqual(missing_key_res.status_code, 200)
                self.assertFalse(missing_key_res.json()["ok"])

                valid_key_res = await client.post(
                    "/api/settings/test-key",
                    json={"provider": "gemini", "api_key": "valid-gemini-key-12345"},
                )
                self.assertEqual(valid_key_res.status_code, 200)
                self.assertTrue(valid_key_res.json()["ok"])

                bad_secret = "invalid-secret-key-xyz999"
                invalid_key_res = await client.post(
                    "/api/settings/test-key",
                    json={"provider": "openrouter", "api_key": bad_secret},
                )
                self.assertEqual(invalid_key_res.status_code, 200)
                self.assertFalse(invalid_key_res.json()["ok"])
                self.assertNotIn(bad_secret, invalid_key_res.text)
                self.assertIn("[REDACTED]", invalid_key_res.json()["detail"])

                await controller.shutdown()


class TestVoicePushToTalkAndHotkeys(unittest.IsolatedAsyncioTestCase):
    """Offline ASGI tests for Task 016 Step 16a PTT voice pipeline and hotkey endpoints."""

    async def test_ptt_in_game_idle_guardrails_toggle_pause_and_voice_test(
        self,
    ) -> None:
        from app.settings_store import UserSettingsStore
        from app.tts.base import AudioOutputDevice
        from app.voice.base import (
            AudioInputDevice,
            RecordedAudio,
            TranscriptionRequest,
            TranscriptionResult,
        )
        from app.voice.recorder import encode_pcm_to_wav_bytes

        sample_wav = encode_pcm_to_wav_bytes(b"\x00\x20" * 4000)

        class _ScriptedRecorder:
            def __init__(self, clips: list[RecordedAudio]) -> None:
                self._clips = list(clips)
                self._recording = False
                self._device: str | None = None
                self.cancel_count = 0

            @property
            def is_recording(self) -> bool:
                return self._recording

            @property
            def active_device_name(self) -> str | None:
                return self._device

            def start(
                self,
                *,
                input_device_name: str | None = None,
                max_duration_seconds: float = 25.0,
                on_max_duration_reached: Any = None,
            ) -> str | None:
                del max_duration_seconds, on_max_duration_reached
                self._recording = True
                self._device = input_device_name or "USB Gaming Mic"
                return self._device

            def stop(self) -> RecordedAudio | None:
                if not self._recording:
                    return None
                self._recording = False
                return self._clips.pop(0) if self._clips else None

            def cancel(self) -> bool:
                was = self._recording
                self._recording = False
                if was:
                    self.cancel_count += 1
                return was

            def close(self) -> None:
                self._recording = False

        stt_requests: list[TranscriptionRequest] = []
        recorded_cues: list[str] = []
        recorded_agent_requests: list[AgentRunRequest] = []

        class _FakeSttProvider:
            provider_name = "gemini"
            model_name = "gemini-3.5-transcribe"

            def __init__(self, transcripts: list[str]) -> None:
                self._transcripts = list(transcripts)

            async def transcribe(
                self, request: TranscriptionRequest
            ) -> TranscriptionResult:
                stt_requests.append(request)
                text = self._transcripts.pop(0) if self._transcripts else ""
                return TranscriptionResult(
                    text=text,
                    provider="gemini",
                    model="gemini-3.5-transcribe",
                    latency_seconds=0.32,
                )

            async def aclose(self) -> None:
                return None

        recorder = _ScriptedRecorder(
            [
                # 1. IDLE voice question -> Agent
                RecordedAudio(
                    wav_bytes=sample_wav,
                    duration_seconds=1.4,
                    sample_rate_hz=16000,
                    channels=1,
                    rms_level=0.12,
                    peak_level=0.45,
                    device_name="USB Gaming Mic",
                ),
                # 2. Too-short tap guardrail
                RecordedAudio(
                    wav_bytes=sample_wav,
                    duration_seconds=0.12,
                    sample_rate_hz=16000,
                    channels=1,
                    rms_level=0.12,
                    peak_level=0.4,
                    device_name="USB Gaming Mic",
                ),
                # 3. Silence guardrail
                RecordedAudio(
                    wav_bytes=sample_wav,
                    duration_seconds=1.2,
                    sample_rate_hz=16000,
                    channels=1,
                    rms_level=0.0005,
                    peak_level=0.002,
                    device_name="USB Gaming Mic",
                ),
                # 4. In-game PTT question (default medium / Helium)
                RecordedAudio(
                    wav_bytes=sample_wav,
                    duration_seconds=1.8,
                    sample_rate_hz=16000,
                    channels=1,
                    rms_level=0.15,
                    peak_level=0.5,
                    device_name="USB Gaming Mic",
                ),
                # 5. Diagnostic /api/voice/test clip
                RecordedAudio(
                    wav_bytes=sample_wav,
                    duration_seconds=1.0,
                    sample_rate_hz=16000,
                    channels=1,
                    rms_level=0.18,
                    peak_level=0.52,
                    device_name="USB Gaming Mic",
                ),
            ]
        )
        stt_provider = _FakeSttProvider(
            [
                "帮我介绍一下 Dota 2 肉山机制",
                "这波我先出 BKB 还是林肯？",
                "麦克风测试一二三",
            ]
        )

        with tempfile.TemporaryDirectory() as temporary_directory:
            temp_root = Path(temporary_directory)
            store = UserSettingsStore(
                settings_path=temp_root / "settings.json",
                base_settings_factory=lambda: _make_test_settings(),
            )
            controller = SessionController(
                settings_store=store,
                capture_factory=lambda config: FakeCaptureSource(config),
                engine_factory=lambda _: FakeDecisionAndStreamEngine(),
                tts_consumer_factory=lambda settings, **kwargs: FakeSpeechConsumer(),
                audio_devices_lister=lambda: [
                    AudioOutputDevice(
                        name="USB Headset",
                        host_api="Windows WASAPI",
                        is_default=True,
                        is_wasapi=True,
                    )
                ],
                audio_input_devices_lister=lambda: [
                    AudioInputDevice(
                        name="USB Gaming Mic",
                        host_api="Windows WASAPI",
                        is_default=True,
                        is_wasapi=True,
                    )
                ],
                audio_recorder_factory=lambda: recorder,
                stt_provider_factory=lambda settings, **kwargs: stt_provider,
                cue_player=lambda kind, **kwargs: recorded_cues.append(kind),
                agent_backend_factory=lambda settings, tools=(), **kwargs: _ScriptedOuterAgentBackend(
                    tools=tools,
                    recorded_requests=recorded_agent_requests,
                    reply_chunks=("肉山刷新在河道。",),
                ),
                games_directory=temp_root / "games",
                sessions_log_directory=temp_root / "sessions",
            )
            application = create_app(controller=controller)
            async with httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=application),
                base_url="http://testserver",
            ) as client:
                sse_task = asyncio.create_task(client.get("/api/events"))
                while controller.subscribers_count < 1:
                    await asyncio.sleep(0.01)

                # 1. GET /api/audio/devices returns both output & input lists.
                dev_res = await client.get("/api/audio/devices")
                self.assertEqual(dev_res.status_code, 200)
                dev_json = dev_res.json()
                self.assertEqual(len(dev_json["input_devices"]), 1)
                self.assertEqual(dev_json["input_devices"][0]["name"], "USB Gaming Mic")

                # 2. IDLE toggle-pause returns 409 and plays error cue when from_hotkey.
                idle_tp = await client.post(
                    "/api/session/toggle-pause",
                    json={"from_hotkey": True},
                )
                self.assertEqual(idle_tp.status_code, 409)
                self.assertIn("ptt_error", recorded_cues)

                # 3. IDLE PTT start -> stop routes voice transcript into Outer Agent.
                start_1 = await client.post(
                    "/api/voice/ptt/start",
                    json={"source": "hotkey"},
                )
                self.assertEqual(start_1.status_code, 200)
                self.assertEqual(start_1.json()["voice"]["state"], "recording")
                stop_1 = await client.post("/api/voice/ptt/stop")
                self.assertEqual(stop_1.status_code, 200)
                self.assertTrue(stop_1.json()["accepted"])

                # Wait for async STT + Agent chat dispatch to finish.
                for _ in range(50):
                    if len(controller._chat_history) >= 2 and controller._voice_state == "idle":
                        break
                    await asyncio.sleep(0.02)
                self.assertEqual(len(recorded_agent_requests), 1)
                self.assertEqual(
                    recorded_agent_requests[0].user_text,
                    "帮我介绍一下 Dota 2 肉山机制",
                )
                self.assertEqual(controller._chat_history[0]["input_source"], "voice")

                # 4. Guardrail: too_short tap is discarded without invoking STT.
                await client.post("/api/voice/ptt/toggle", json={"source": "hotkey"})
                short_res = await client.post("/api/voice/ptt/toggle")
                self.assertEqual(short_res.status_code, 200)
                self.assertFalse(short_res.json()["accepted"])
                self.assertEqual(short_res.json()["reason"], "too_short")
                self.assertEqual(len(stt_requests), 1)

                # 5. Guardrail: muted mic silence surfaces error without invoking STT.
                await client.post("/api/voice/ptt/start", json={"source": "hotkey"})
                silence_res = await client.post("/api/voice/ptt/stop")
                self.assertEqual(silence_res.status_code, 200)
                self.assertFalse(silence_res.json()["accepted"])
                self.assertEqual(silence_res.json()["reason"], "silence")
                self.assertEqual(len(stt_requests), 1)

                # 6. Start active session, test toggle-pause & in-game PTT -> medium ask.
                start_watch = await client.post(
                    "/api/session/start",
                    json={
                        "window_name": "Dota 2",
                        "interval_seconds": 60.0,
                        "enable_tts": False,
                        "enable_session_log": False,
                    },
                )
                self.assertEqual(start_watch.status_code, 200)

                tp_pause = await client.post(
                    "/api/session/toggle-pause",
                    json={"from_hotkey": True},
                )
                self.assertEqual(tp_pause.status_code, 200)
                self.assertEqual(tp_pause.json()["status"], "paused")

                tp_resume = await client.post(
                    "/api/session/toggle-pause",
                    json={"from_hotkey": True},
                )
                self.assertEqual(tp_resume.status_code, 200)
                self.assertEqual(tp_resume.json()["status"], "running")

                # Start & cancel recording via /api/voice/ptt/cancel.
                await client.post("/api/voice/ptt/start", json={"source": "ui"})
                cancel_ptt = await client.post("/api/voice/ptt/cancel")
                self.assertEqual(cancel_ptt.status_code, 200)
                self.assertTrue(cancel_ptt.json()["cancelled"])
                self.assertEqual(recorder.cancel_count, 1)

                # Active in-game PTT start -> stop sends vocab & dispatches medium ask.
                await client.post("/api/voice/ptt/start", json={"source": "hotkey"})
                stop_ingame = await client.post("/api/voice/ptt/stop")
                self.assertEqual(stop_ingame.status_code, 200)
                self.assertTrue(stop_ingame.json()["accepted"])

                for _ in range(50):
                    if len(controller._chat_history) >= 4 and controller._voice_state == "idle":
                        break
                    await asyncio.sleep(0.02)
                self.assertEqual(len(stt_requests), 2)
                self.assertIn("Dota 2", stt_requests[1].custom_vocabulary)
                voice_user_items = [
                    item
                    for item in controller._chat_history
                    if item["kind"] == "user" and item.get("input_source") == "voice"
                ]
                self.assertEqual(len(voice_user_items), 2)
                self.assertEqual(voice_user_items[1]["tier"], "agent")

                # 7. Diagnostic /api/voice/test returns transcript without polluting chat_history.
                history_count_before = len(controller._chat_history)
                test_res = await client.post(
                    "/api/voice/test",
                    json={"duration_seconds": 1.0},
                )
                self.assertEqual(test_res.status_code, 200)
                test_json = test_res.json()
                self.assertTrue(test_json["ok"])
                self.assertEqual(test_json["transcript"], "麦克风测试一二三")
                self.assertEqual(len(controller._chat_history), history_count_before)

                await controller.shutdown()
                sse_response = await asyncio.wait_for(sse_task, timeout=2.0)

            events, _ = _parse_sse_stream(sse_response.text)
            voice_events = [item for item in events if item["event"] == "voice_status"]
            states_seen = [item["data"]["payload"]["state"] for item in voice_events]
            self.assertIn("recording", states_seen)
            self.assertIn("transcribing", states_seen)
            self.assertIn("idle", states_seen)

    async def test_hwnd_start_prefers_game_name_for_target_label_with_hwnd_fallback(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            temp_root = Path(temporary_directory)
            controller = SessionController(
                settings_loader=_make_test_settings,
                capture_factory=lambda config: FakeCaptureSource(config),
                engine_factory=lambda _settings: FakeDecisionAndStreamEngine(),
                games_directory=temp_root / "games",
                sessions_log_directory=temp_root / "sessions",
            )
            application = create_app(controller=controller)
            transport = httpx2.ASGITransport(app=application)

            async with httpx2.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                with_game_name = await client.post(
                    "/api/session/start",
                    json={
                        "window_hwnd": 54321,
                        "game_name": "The Bazaar",
                        "dry_run": True,
                        "enable_session_log": False,
                    },
                )
                self.assertEqual(with_game_name.status_code, 200)
                self.assertEqual(with_game_name.json()["target_label"], "The Bazaar")
                self.assertEqual(with_game_name.json()["game_slug"], "the-bazaar")
                await client.post("/api/session/stop")

                without_game_name = await client.post(
                    "/api/session/start",
                    json={
                        "window_hwnd": 54321,
                        "dry_run": True,
                        "enable_session_log": False,
                    },
                )
                self.assertEqual(without_game_name.status_code, 200)
                self.assertEqual(
                    without_game_name.json()["target_label"], "HWND 54321"
                )
                self.assertEqual(without_game_name.json()["game_slug"], "default")
                await controller.shutdown()

    async def test_wiki_endpoints_read_edit_and_build_with_hot_reload(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            temp_root = Path(temporary_directory)
            games_dir = temp_root / "games"
            (games_dir / "dota-2").mkdir(parents=True, exist_ok=True)
            (games_dir / "dota-2" / "wiki.md").write_text(
                "# Dota 2\nInitial wiki\n",
                encoding="utf-8",
            )
            (games_dir / "dota-2" / "profile.json").write_text(
                json.dumps({"schema_version": 1, "game_name": "Dota 2", "pacing": "fast"}),
                encoding="utf-8",
            )

            from app.agent import GroundedSearchResult, GroundedWebSearcher

            class _WikiJsonEngine:
                async def generate_json(self, request: Any, *, response_json_schema: Any = None) -> ReplyResult:
                    del request, response_json_schema
                    return ReplyResult(
                        text=json.dumps(
                            {
                                "pacing": "fast",
                                "wiki_markdown": "# Dota 2\n## OpenData\n- api.opendota.com\n",
                                "state_template_markdown": "- **阵容**: 5v5\n",
                            },
                            ensure_ascii=False,
                        ),
                        model="fake-wiki-model",
                        ttft_s=0.1,
                        total_s=0.2,
                        input_tokens=10,
                        output_tokens=10,
                        reasoning_tokens=0,
                    )

                async def stream(self, request: Any) -> AsyncIterator[Any]:
                    del request
                    yield TextDelta(text="{}")
                    yield ReplyDone(
                        result=ReplyResult(
                            text="{}",
                            model="fake-wiki-model",
                            ttft_s=0.1,
                            total_s=0.2,
                            input_tokens=10,
                            output_tokens=10,
                            reasoning_tokens=0,
                        )
                    )

                async def aclose(self) -> None:
                    return None

            def _web_searcher_factory(settings: Settings) -> GroundedWebSearcher:
                async def _fake_search(query: str) -> GroundedSearchResult:
                    return GroundedSearchResult(
                        query=query,
                        summary_markdown="OpenDota API & Liquipedia",
                        sources=(("OpenDota", "https://api.opendota.com"),),
                        available=True,
                    )

                return GroundedWebSearcher(settings, search_handler=_fake_search)

            controller = SessionController(
                settings_loader=_make_test_settings,
                capture_factory=lambda config: FakeCaptureSource(config),
                engine_factory=lambda _settings: _WikiJsonEngine(),
                web_searcher_factory=_web_searcher_factory,
                games_directory=games_dir,
                sessions_log_directory=temp_root / "sessions",
            )
            application = create_app(controller=controller)
            transport = httpx2.ASGITransport(app=application)

            async with httpx2.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                # 1. GET /api/wiki lists profiles and reads wiki.md
                get_response = await client.get("/api/wiki")
                self.assertEqual(get_response.status_code, 200)
                get_payload = get_response.json()
                self.assertEqual(get_payload["game_slug"], "dota-2")
                self.assertTrue(get_payload["has_custom_wiki"])
                self.assertIn("Initial wiki", get_payload["wiki_markdown"])

                # 2. PATCH /api/wiki edits and saves markdown
                patch_response = await client.patch(
                    "/api/wiki",
                    json={
                        "game_name": "Dota 2",
                        "wiki_markdown": "# Dota 2\nEdited by user\n",
                        "pacing": "fast",
                    },
                )
                self.assertEqual(patch_response.status_code, 200)
                self.assertIn("Edited by user", patch_response.json()["wiki_markdown"])

                # 3. POST /api/wiki/build regenerates with grounded search
                build_response = await client.post(
                    "/api/wiki/build",
                    json={"game_name": "Dota 2", "focus_topic": "OpenDota"},
                )
                self.assertEqual(build_response.status_code, 200)
                build_payload = build_response.json()
                self.assertIn("api.opendota.com", build_payload["wiki_markdown"])
                self.assertEqual(build_payload["build_summary"]["grounded_sources_count"], 1)

                await controller.shutdown()

    async def test_agent_router_spatial_memory_and_session_log_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            temp_root = Path(temporary_directory)
            sessions_dir = temp_root / "sessions"
            recorded_model_overrides: list[str | None] = []
            recorded_agent_requests: list[Any] = []

            class _DecisionAwareWatchEngine:
                async def decide(self, *, text: str, questions: Any, **kwargs: Any) -> dict[str, Any]:
                    del kwargs
                    if "agent_complexity" in questions:
                        if "翻译" in text:
                            return {
                                "answers": {
                                    "agent_complexity": {"choice": "light_execution", "confidence": 0.96},
                                    "needs_fine_grounding": {"probability": 0.02},
                                },
                                "latency_seconds": 0.22,
                            }
                        return {
                            "answers": {
                                "agent_complexity": {"choice": "deep_planning", "confidence": 0.92},
                                "needs_fine_grounding": {"probability": 0.91},
                            },
                            "latency_seconds": 0.25,
                        }
                    return {
                        "answers": {
                            "gameplay_active": {"probability": 0.9},
                            "notable_event": {"probability": 0.1},
                            "needs_state_update": {"probability": 0.1},
                            "model_route": {"choice": "none_silent", "confidence": 0.95},
                            "needs_video": {"probability": 0.0},
                        },
                        "latency_seconds": 0.1,
                    }

                async def stream(self, request: Any) -> AsyncIterator[Any]:
                    del request
                    yield TextDelta(text="ok")
                    yield ReplyDone(
                        result=ReplyResult(
                            text="ok",
                            model="fake-watch-engine",
                            ttft_s=0.05,
                            total_s=0.1,
                            input_tokens=5,
                            output_tokens=5,
                            reasoning_tokens=0,
                        )
                    )

                async def aclose(self) -> None:
                    return None

            def _agent_factory(
                settings: Settings,
                *,
                tools: Sequence[Any] = (),
                model_override: str | None = None,
                **kwargs: Any,
            ) -> _ScriptedOuterAgentBackend:
                del settings, kwargs
                recorded_model_overrides.append(model_override)
                if len(recorded_model_overrides) == 1:
                    return _ScriptedOuterAgentBackend(
                        tools=tools,
                        recorded_requests=recorded_agent_requests,
                        tool_calls_to_run=(
                            (
                                "present_smart_overlay",
                                {
                                    "card_type": None,
                                    "annotations": [
                                        {
                                            "annotation_id": "hero-1",
                                            "box_2d": [410, 220, 460, 260],
                                            "label": "幻影长矛手",
                                            "style": "pulse_ring",
                                            "tone": "recommend",
                                        }
                                    ],
                                },
                            ),
                        ),
                        reply_chunks=("帮你圈出幻影长矛手了。",),
                    )
                return _ScriptedOuterAgentBackend(
                    tools=tools,
                    recorded_requests=recorded_agent_requests,
                    reply_chunks=("意思是集合打盾。",),
                )

            def _settings_with_agent_router() -> Settings:
                return _make_test_settings().model_copy(
                    update={
                        "engine": "gemini",
                        "gemini_medium_model": "gemini-4-helium",
                        "gemini_strong_model": "gemini-4-neon",
                        "agent_model": "gemini:gemini-4-neon",
                        "agent_auto_routing": True,
                    }
                )

            controller = SessionController(
                settings_loader=_settings_with_agent_router,
                capture_factory=lambda config: FakeCaptureSource(config),
                engine_factory=lambda _settings: _DecisionAwareWatchEngine(),
                agent_backend_factory=_agent_factory,
                games_directory=temp_root / "games",
                sessions_log_directory=sessions_dir,
            )
            application = create_app(controller=controller)
            transport = httpx2.ASGITransport(app=application)

            async with httpx2.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                start_response = await client.post(
                    "/api/session/start",
                    json={
                        "window_name": "Dota 2",
                        "enable_tts": False,
                        "enable_session_log": True,
                    },
                )
                self.assertEqual(start_response.status_code, 200)

                # Turn 1: fine grounding -> Neon + overlay_scene annotation memory.
                turn1 = await client.post(
                    "/api/chat",
                    json={"text": "高亮一下幻影长矛手在哪", "mode": "agent", "speak_tts": False},
                )
                self.assertEqual(turn1.status_code, 200)
                self.assertEqual(recorded_model_overrides[0], "gemini:gemini-4-neon")
                self.assertTrue(turn1.json()["agent_route"]["needs_fine_grounding"])

                # Turn 2: translation -> Helium, and sees previous annotation coordinates in history.
                turn2 = await client.post(
                    "/api/chat",
                    json={"text": "赶紧帮我翻译一下聊天框", "mode": "agent", "speak_tts": False},
                )
                self.assertEqual(turn2.status_code, 200)
                self.assertEqual(recorded_model_overrides[1], "gemini:gemini-4-helium")
                self.assertEqual(turn2.json()["agent_route"]["complexity"], "light_execution")
                self.assertTrue(
                    any("幻影长矛手@[410, 220, 460, 260]" in turn.text for turn in recorded_agent_requests[1].history)
                )

                await controller.shutdown()

            log_files = list(sessions_dir.glob("session-*.json"))
            self.assertEqual(len(log_files), 1)
            log_payload = json.loads(log_files[0].read_text(encoding="utf-8"))
            self.assertEqual(len(log_payload["questions"]), 2)
            self.assertEqual(len(log_payload["replies"]), 2)
            first_reply = log_payload["replies"][0]
            self.assertEqual(first_reply["agent_route"]["resolved_model"], "gemini-4-neon")
            self.assertTrue(first_reply["tool_activities"])
            self.assertEqual(
                first_reply["overlay_scene"]["annotations"][0]["box_2d"],
                [410, 220, 460, 260],
            )
            serialized_log = json.dumps(log_payload, ensure_ascii=False)
            self.assertNotIn("data:image/jpeg;base64,", serialized_log)

    async def test_quiet_on_demand_default_suppresses_proactive_chatter_and_hot_reloads(
        self,
    ) -> None:
        from app.settings_store import UserSettingsStore

        default_settings = Settings(_env_file=None)
        self.assertFalse(default_settings.proactive_commentary_enabled)
        self.assertEqual(default_settings.voice_in_game_mode, "agent")
        self.assertFalse(default_settings.show_telemetry)

        with tempfile.TemporaryDirectory() as temporary_directory:
            temp_root = Path(temporary_directory)
            settings_store = UserSettingsStore(
                settings_path=temp_root / "settings.json",
                base_settings_factory=lambda: Settings(
                    _env_file=None,
                    engine="gemini",
                    gemini_api_key=SecretStr("gem-secret-key-999"),
                ),
            )
            controller = SessionController(
                settings_store=settings_store,
                capture_factory=lambda config: FakeCaptureSource(config),
                engine_factory=lambda _settings: FakeDecisionAndStreamEngine(),
                games_directory=temp_root / "games",
                sessions_log_directory=temp_root / "sessions",
            )
            application = create_app(controller=controller)
            transport = httpx2.ASGITransport(app=application)

            async with httpx2.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                start_response = await client.post(
                    "/api/session/start",
                    json={
                        "window_name": "Dota 2",
                        "interval_seconds": 60.0,
                        "enable_tts": False,
                        "enable_session_log": False,
                    },
                )
                self.assertEqual(start_response.status_code, 200)
                active_run = controller._active_run
                assert active_run is not None
                self.assertFalse(active_run.session.config.enable_reply)
                self.assertTrue(active_run.session.config.enable_match_bootstrap)
                self.assertTrue(active_run.session.config.enable_state_updates)

                # Hot-enable proactive commentary via PATCH /api/settings.
                enable_response = await client.patch(
                    "/api/settings",
                    json={"proactive_commentary_enabled": True},
                )
                self.assertEqual(enable_response.status_code, 200)
                self.assertTrue(
                    enable_response.json()["hot_reload"][
                        "proactive_commentary_applied_live"
                    ]
                )
                self.assertTrue(active_run.session.config.enable_reply)

                # Hot-disable proactive commentary again.
                disable_response = await client.patch(
                    "/api/settings",
                    json={"proactive_commentary_enabled": False},
                )
                self.assertEqual(disable_response.status_code, 200)
                self.assertFalse(active_run.session.config.enable_reply)

                await controller.shutdown()


if __name__ == "__main__":
    unittest.main()
