"""Offline unit tests for OpenRouterEngine, hybrid tier routing, and SessionRecorder."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from collections.abc import AsyncIterator, Mapping, Sequence
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx2
import numpy as np

from app.capture.base import CapturedFrame, ClipResult, EncodedFrame
from app.config import Settings
from app.engines import (
    CompositeRoutingEngine,
    EngineError,
    EngineEvent,
    EngineRequest,
    ReplyDone,
    ReplyResult,
    TextDelta,
    Turn,
    collect_stream,
    create_engine,
    describe_configured_models,
)
from app.engines.openrouter import OpenRouterEngine
from app.session import (
    DecisionCapable,
    ModelRoute,
    PacingMode,
    ReplyCancelledEvent,
    ReplyCompletedEvent,
    ReplyOrigin,
    ReplyStartedEvent,
    SessionConfig,
    SessionRecorder,
    UserQuestionEvent,
    WatchSession,
    default_session_log_path,
)
from app.tts import TTSStats


class TestOpenRouterEngineAndHybridRouting(unittest.IsolatedAsyncioTestCase):
    async def test_sse_streaming_multimodal_messages_and_reasoning_retry(self) -> None:
        captured_payloads: list[dict[str, Any]] = []

        def handler(request: httpx2.Request) -> httpx2.Response:
            payload = json.loads(request.content.decode("utf-8"))
            captured_payloads.append(payload)
            # Simulate a provider rejecting `"reasoning"` on attempt 1.
            if "reasoning" in payload:
                return httpx2.Response(
                    400,
                    json={
                        "error": {
                            "message": "Unsupported parameter: reasoning is not supported"
                        }
                    },
                )
            sse_lines = [
                ": OPENROUTER PROCESSING\n\n",
                'data: {"model":"qwen/qwen3-vl-30b-a3b-instruct","choices":[{"delta":{"content":"刚才那波"}}]}\n\n',
                'data: {"model":"qwen/qwen3-vl-30b-a3b-instruct","choices":[{"delta":{"content":"拉扯太秀啦！"},"finish_reason":"stop"}]}\n\n',
                'data: {"usage":{"prompt_tokens":1420,"completion_tokens":16,"completion_tokens_details":{"reasoning_tokens":0},"prompt_tokens_details":{"cached_tokens":200}}}\n\n',
                "data: [DONE]\n\n",
            ]
            return httpx2.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                content="".join(sse_lines).encode("utf-8"),
            )

        transport = httpx2.MockTransport(handler)
        async with httpx2.AsyncClient(transport=transport) as http_client:
            engine = OpenRouterEngine(
                "sk-or-secret-test-key-999",
                fast_model="qwen/qwen3-vl-30b-a3b-instruct",
                strong_model="qwen/qwen3-vl-235b-a22b-instruct",
                http_client=http_client,
            )
            deltas: list[str] = []
            result = await collect_stream(
                engine.stream(
                    EngineRequest(
                        instructions="你是朋友陪玩。",
                        text="看看画面",
                        history=[Turn(role="assistant", text="上一句")],
                        images=[b"\xff\xd8\xff\xd9"],
                        mime_type="image/jpeg",
                        tier="fast",
                        max_output_tokens=120,
                    )
                ),
                on_text_delta=deltas.append,
            )

        self.assertEqual(len(captured_payloads), 2)
        self.assertIn("reasoning", captured_payloads[0])
        self.assertNotIn("reasoning", captured_payloads[1])

        # Second call to the exact same model skips "reasoning" upfront (no repeat 400).
        async with httpx2.AsyncClient(transport=transport) as second_client:
            engine._http_client = second_client
            second_result = await collect_stream(
                engine.stream(
                    EngineRequest(
                        instructions="你是朋友陪玩。",
                        text="再看一次画面",
                        tier="fast",
                    )
                )
            )
        self.assertEqual(len(captured_payloads), 3)
        self.assertNotIn("reasoning", captured_payloads[2])
        self.assertEqual(second_result.text, "刚才那波拉扯太秀啦！")
        user_message = captured_payloads[1]["messages"][-1]
        self.assertEqual(user_message["role"], "user")
        self.assertEqual(user_message["content"][0]["type"], "image_url")
        self.assertTrue(
            user_message["content"][0]["image_url"]["url"].startswith(
                "data:image/jpeg;base64,"
            )
        )
        self.assertEqual(deltas, ["刚才那波", "拉扯太秀啦！"])
        self.assertEqual(result.text, "刚才那波拉扯太秀啦！")
        self.assertEqual(result.model, "qwen/qwen3-vl-30b-a3b-instruct")
        self.assertIsNotNone(result.ttft_s)
        self.assertEqual(result.input_tokens, 1420)
        self.assertEqual(result.output_tokens, 16)
        self.assertEqual(result.cached_tokens, 200)

    async def test_secret_redaction_on_auth_and_upstream_errors(self) -> None:
        secret = "sk-or-super-secret-value-12345"

        def auth_fail_handler(request: httpx2.Request) -> httpx2.Response:
            return httpx2.Response(
                401,
                text=f"Invalid key {secret}",
            )

        async with httpx2.AsyncClient(
            transport=httpx2.MockTransport(auth_fail_handler)
        ) as client:
            engine = OpenRouterEngine(secret, http_client=client)
            with self.assertRaises(EngineError) as context:
                await collect_stream(
                    engine.stream(EngineRequest(instructions="sys", text="hi"))
                )
            self.assertNotIn(secret, str(context.exception))
            self.assertIn("OPENROUTER_API_KEY", str(context.exception))

        def server_fail_handler(request: httpx2.Request) -> httpx2.Response:
            return httpx2.Response(
                502,
                json={"error": {"message": f"Upstream echoed {secret} in body"}},
            )

        async with httpx2.AsyncClient(
            transport=httpx2.MockTransport(server_fail_handler)
        ) as client:
            engine = OpenRouterEngine(secret, http_client=client)
            with self.assertRaises(EngineError) as context:
                await collect_stream(
                    engine.stream(EngineRequest(instructions="sys", text="hi"))
                )
            self.assertNotIn(secret, str(context.exception))
            self.assertIn("[REDACTED]", str(context.exception))

    async def test_create_engine_pure_openrouter_and_hybrid_decision_routing(
        self,
    ) -> None:
        # 1. Pure OpenRouter without GEMINI_API_KEY -> NOT DecisionCapable.
        with patch.dict(
            os.environ,
            {"ENGINE": "openrouter", "OPENROUTER_API_KEY": "sk-or-only"},
            clear=True,
        ):
            pure_settings = Settings(_env_file=None)
        pure_engine = create_engine(pure_settings)
        try:
            self.assertIsInstance(pure_engine, OpenRouterEngine)
            self.assertFalse(isinstance(pure_engine, DecisionCapable))
            self.assertIsNone(describe_configured_models(pure_settings)["decision"])
        finally:
            await pure_engine.aclose()

        # 2. OpenRouter WITH GEMINI_API_KEY -> CompositeRoutingEngine with Decision 2!
        with patch.dict(
            os.environ,
            {
                "ENGINE": "openrouter",
                "OPENROUTER_API_KEY": "sk-or-both",
                "GEMINI_API_KEY": "gemini-test-key",
            },
            clear=True,
        ):
            hybrid_or_settings = Settings(_env_file=None)
        hybrid_or_engine = create_engine(hybrid_or_settings)
        try:
            self.assertIsInstance(hybrid_or_engine, CompositeRoutingEngine)
            self.assertTrue(isinstance(hybrid_or_engine, DecisionCapable))
            self.assertEqual(
                describe_configured_models(hybrid_or_settings)["decision"],
                "gemini-decision-2",
            )
        finally:
            await hybrid_or_engine.aclose()

        # 3. Gemini mode with slash OpenRouter fast model -> CompositeRoutingEngine!
        with patch.dict(
            os.environ,
            {
                "ENGINE": "gemini",
                "GEMINI_API_KEY": "gemini-test-key",
                "GEMINI_MODEL": "deepseek/deepseek-v4.1-flash",
                "OPENROUTER_API_KEY": "sk-or-hybrid",
            },
            clear=True,
        ):
            mixed_tier_settings = Settings(_env_file=None)
        mixed_engine = create_engine(mixed_tier_settings)
        try:
            self.assertIsInstance(mixed_engine, CompositeRoutingEngine)
            self.assertTrue(isinstance(mixed_engine, DecisionCapable))
            # Fast routes to OpenRouter while utility/medium/strong stay on Gemini
            # (preventing --fast-model from hijacking match state notes!).
            self.assertIsInstance(mixed_engine._tier_engines["fast"], OpenRouterEngine)
            self.assertNotIsInstance(
                mixed_engine._tier_engines["utility"], OpenRouterEngine
            )
            self.assertEqual(
                describe_configured_models(mixed_tier_settings)["utility"],
                "gemini-4-helium",
            )
        finally:
            await mixed_engine.aclose()


class _FakeSteppingCapture:
    def __init__(self, frames: Sequence[CapturedFrame], clock_ref: list[float]) -> None:
        self._frames = list(frames)
        self._index = 0
        self._clock_ref = clock_ref
        self._alive = False
        self._closed = False

    @property
    def is_alive(self) -> bool:
        return self._alive

    @property
    def window_closed(self) -> bool:
        return self._closed

    async def start(self) -> None:
        self._alive = True

    async def stop(self) -> None:
        self._alive = False

    def latest_frame(self) -> CapturedFrame | None:
        if self._index < len(self._frames):
            frame = self._frames[self._index]
            self._index += 1
            # Simulate frame being 0.20s old when polled by WatchSession.
            self._clock_ref[0] = frame.captured_at + 0.20
            return frame
        self._closed = True
        return None

    async def recent_frames(self, seconds: float) -> list[EncodedFrame]:
        del seconds
        return []

    async def recent_mp4(self, seconds: float) -> ClipResult:
        del seconds
        raise NotImplementedError


class _FakeTimedDecisionEngine:
    def __init__(self, clock_ref: list[float]) -> None:
        self._clock_ref = clock_ref
        self._tick = 0

    async def decide(
        self,
        *,
        text: str,
        questions: Mapping[str, Any],
        images: Sequence[bytes] = (),
        mime_type: str = "image/jpeg",
        resolution: str = "medium",
    ) -> dict[str, Any]:
        del text, questions, images, mime_type, resolution
        self._tick += 1
        # Simulate Decision 2 taking 0.80s of clock time.
        self._clock_ref[0] += 0.80
        if self._tick == 1:
            return {
                "answers": {
                    "gameplay_active": {"noul": 0.99},
                    "notable_event": {"noul": 0.92},
                    "needs_state_update": {"noul": 0.95},
                    "model_route": {
                        "choice": "strong_advice",
                        "confidence": 0.45,
                        "probabilities": {
                            "strong_advice": 0.45,
                            "tactical_advice": 0.30,
                            "fast_companion": 0.18,
                            "none_silent": 0.07,
                        },
                    },
                    "needs_video": {"noul": 0.10},
                },
                "latency_seconds": 0.80,
                "input_tokens": 900,
                "image_tokens": 527,
            }
        return {
            "answers": {
                "gameplay_active": {"noul": 0.99},
                "notable_event": {"noul": 0.90},
                "needs_state_update": {"noul": 0.10},
                "model_route": {
                    "choice": "tactical_advice",
                    "confidence": 0.42,
                    "probabilities": {
                        "strong_advice": 0.14,
                        "tactical_advice": 0.42,
                        "fast_companion": 0.32,
                        "none_silent": 0.12,
                    },
                },
                "needs_video": {"noul": 0.10},
            },
            "latency_seconds": 0.80,
            "input_tokens": 950,
            "image_tokens": 527,
        }

    async def stream(self, request: EngineRequest) -> AsyncIterator[EngineEvent]:
        if request.tier == "utility":
            self._clock_ref[0] += 1.10
            notes = "- **阶段与自我定位**：天辉凤凰（绿血条友军），中期游走\n- **核心成型资产**：阿哈利姆神杖"
            yield TextDelta(text=notes)
            yield ReplyDone(
                result=ReplyResult(
                    text=notes,
                    model="gemini-3.5-flash",
                    ttft_s=0.90,
                    total_s=1.10,
                    input_tokens=1500,
                    output_tokens=80,
                    reasoning_tokens=0,
                )
            )
            return

        # Simulate LLM streaming taking 2.50s total (2.00s TTFT).
        self._clock_ref[0] += 2.50
        spoken = (
            "接下来三分钟建议先补盘子保命，对面爆发太高了。"
            if request.tier == "strong"
            else "下路兵线快进塔了，可以顺路过去把钱收了。"
        )
        yield TextDelta(text=spoken)
        yield ReplyDone(
            result=ReplyResult(
                text=spoken,
                model="gemini-4-neon" if request.tier == "strong" else "gemini-4-helium",
                ttft_s=2.00,
                total_s=2.50,
                input_tokens=1600,
                output_tokens=320,
                reasoning_tokens=280,
            )
        )

    async def aclose(self) -> None:
        return None


class TestSessionRecorderAndSceneLatency(unittest.IsolatedAsyncioTestCase):
    async def test_incremental_json_persists_linked_events_notes_and_scene_timings(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            temp_root = Path(temporary_directory)
            log_path = default_session_log_path(
                game_slug="dota-2", sessions_directory=temp_root
            )
            clock_ref = [1000.0]

            frame_one = CapturedFrame(
                image_bgr=np.full((72, 128, 3), 30, dtype=np.uint8),
                width=128,
                height=72,
                sequence=10,
                captured_at=1000.0,
                wgc_timespan=10_000_000_000,
            )
            frame_two = CapturedFrame(
                image_bgr=np.full((72, 128, 3), 180, dtype=np.uint8),
                width=128,
                height=72,
                sequence=22,
                captured_at=1040.0,
                wgc_timespan=10_400_000_000,
            )

            capture = _FakeSteppingCapture([frame_one, frame_two], clock_ref)
            engine = _FakeTimedDecisionEngine(clock_ref)
            config = SessionConfig.for_pacing(
                PacingMode.FAST,
                game_name="Dota 2",
                games_directory=temp_root / "games",
                interval_seconds=0.005,
            )
            session = WatchSession(
                capture,
                engine,
                config,
                monotonic_clock=lambda: clock_ref[0],
            )
            recorder = SessionRecorder(
                log_path,
                target_label='"Dota 2"',
                game_slug="dota-2",
                engine_name="gemini",
                models_metadata={
                    "decision": "gemini-decision-2",
                    "fast": "gemini-3.5-flash",
                    "medium": "gemini-4-helium",
                    "strong": "gemini-4-neon",
                },
                session_config=config,
            )
            recorder.flush()
            self.assertTrue(log_path.is_file())

            mid_run_payloads: list[dict[str, Any]] = []
            await session.start()
            async for event in session.events():
                recorder.record_event(
                    event,
                    match_state_snapshot=session.match_state.to_dict(
                        now_monotonic=clock_ref[0]
                    ),
                )
                # Verify valid parseable JSON exists on disk mid-run BEFORE finalize()!
                mid_run_payloads.append(
                    json.loads(log_path.read_text(encoding="utf-8"))
                )

            recorder.finalize(
                session.snapshot(now_monotonic=clock_ref[0]),
                tts_stats=TTSStats(
                    sentences_synthesized=3,
                    interrupts_count=0,
                    errors_count=0,
                    last_ttfa_seconds=0.49,
                ),
            )

            saved = json.loads(log_path.read_text(encoding="utf-8"))
            self.assertTrue(any(p["replies"] for p in mid_run_payloads))
            self.assertEqual(saved["status"], "stopped")
            self.assertEqual(saved["stop_reason"], "window_closed")
            self.assertEqual(saved["summary"]["replies_completed"], 2)
            self.assertEqual(
                saved["summary"]["replies_by_route"],
                {"strong_advice": 1, "tactical_advice": 1},
            )
            self.assertEqual(saved["summary"]["tts"]["sentences_synthesized"], 3)

            first_reply = saved["replies"][0]
            second_reply = saved["replies"][1]

            # Reply 1 responded to frame #10 BEFORE notes were initialized (empty string),
            # with scene_age_at_start = 0.20 + 0.80 = 1.00s, ttft = 2.00s -> scene_to_first_text = 3.00s!
            self.assertEqual(first_reply["responding_to_frame_sequence"], 10)
            self.assertEqual(first_reply["route"], "strong_advice")
            self.assertEqual(first_reply["state_seen_by_model"]["notes_markdown"], "")
            self.assertAlmostEqual(
                first_reply["timings"]["scene_age_at_reply_start_seconds"], 1.0, places=2
            )
            self.assertAlmostEqual(
                first_reply["timings"]["scene_to_first_text_seconds"], 3.0, places=2
            )
            self.assertAlmostEqual(
                first_reply["timings"]["scene_to_done_seconds"], 3.5, places=2
            )
            self.assertEqual(
                first_reply["trigger_decision"]["requested_route"], "strong_advice"
            )
            self.assertAlmostEqual(
                first_reply["trigger_decision"]["cumulative_confidence"][
                    "tactical_advice"
                ],
                0.75,
            )

            # Reply 2 responded to frame #22 and saw the notes written after frame #10!
            self.assertEqual(second_reply["responding_to_frame_sequence"], 22)
            self.assertEqual(second_reply["route"], "tactical_advice")
            self.assertIn(
                "天辉凤凰", second_reply["state_seen_by_model"]["notes_markdown"]
            )
            self.assertEqual(first_reply["origin"], "proactive")
            self.assertIsNone(first_reply["question_id"])
            self.assertEqual(saved["summary"]["questions_asked"], 0)
            self.assertEqual(saved["questions"], [])

    def test_recorder_tracks_user_questions_origin_and_cancelled_ask(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            log_path = Path(temporary_directory) / "session-ask.json"
            recorder = SessionRecorder(
                log_path,
                target_label='"Dota 2"',
                game_slug="dota-2",
                engine_name="gemini",
                models_metadata={"medium": "gemini-4-helium"},
                session_config=SessionConfig(game_name="Dota 2"),
            )
            base_epoch = 1766431000.0
            recorder.record_event(
                UserQuestionEvent(
                    question_id=1,
                    text="先买 BKB 还是林肯？",
                    tier="medium",
                    frame_sequence=15,
                    timestamp_epoch=base_epoch,
                )
            )
            recorder.record_event(
                ReplyStartedEvent(
                    reply_id=1,
                    route=ModelRoute.TACTICAL_ADVICE,
                    tier="medium",
                    frame_sequence=15,
                    timestamp_epoch=base_epoch + 0.1,
                    origin=ReplyOrigin.USER_ASK,
                    question_id=1,
                )
            )
            recorder.record_event(
                ReplyCompletedEvent(
                    reply_id=1,
                    route=ModelRoute.TACTICAL_ADVICE,
                    tier="medium",
                    frame_sequence=15,
                    result=ReplyResult(
                        text="优先 BKB，对面团控太多。",
                        model="gemini-4-helium",
                        ttft_s=0.4,
                        total_s=0.9,
                        input_tokens=1100,
                        output_tokens=20,
                        reasoning_tokens=5,
                    ),
                    timestamp_epoch=base_epoch + 1.0,
                    origin=ReplyOrigin.USER_ASK,
                    question_id=1,
                )
            )
            recorder.record_event(
                UserQuestionEvent(
                    question_id=2,
                    text="接下来打肉山吗？",
                    tier="strong",
                    frame_sequence=16,
                    timestamp_epoch=base_epoch + 2.0,
                )
            )
            recorder.record_event(
                ReplyStartedEvent(
                    reply_id=2,
                    route=ModelRoute.STRONG_ADVICE,
                    tier="strong",
                    frame_sequence=16,
                    timestamp_epoch=base_epoch + 2.1,
                    origin=ReplyOrigin.USER_ASK,
                    question_id=2,
                )
            )
            recorder.record_event(
                ReplyCancelledEvent(
                    reply_id=2,
                    partial_text="先控视野",
                    timestamp_epoch=base_epoch + 2.5,
                )
            )

            saved = json.loads(log_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["summary"]["questions_asked"], 2)
            self.assertEqual(len(saved["questions"]), 2)
            self.assertEqual(saved["questions"][0]["text"], "先买 BKB 还是林肯？")
            self.assertEqual(saved["replies"][0]["origin"], "user_ask")
            self.assertEqual(saved["replies"][0]["question_id"], 1)
            self.assertIsNone(saved["replies"][0]["trigger_decision"])
            cancelled_entries = [
                item for item in saved["timeline"] if item["type"] == "reply_cancelled"
            ]
            self.assertEqual(len(cancelled_entries), 1)
            self.assertEqual(cancelled_entries[0]["origin"], "user_ask")
            self.assertEqual(cancelled_entries[0]["question_id"], 2)


if __name__ == "__main__":
    unittest.main()
