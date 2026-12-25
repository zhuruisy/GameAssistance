"""Unit tests for Task 020 Step 20a: 3-provider routing, custom base URL, native-only Decision & Plan B [SKIP]."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
from collections.abc import AsyncIterator, Mapping, Sequence
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx2
import numpy as np

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.agent.langchain_backend import build_langchain_chat_model, resolve_agent_model
from app.capture.base import CapturedFrame
from app.config import (
    Settings,
    is_official_openai_base_url,
    normalize_openai_base_url,
)
from app.engines import (
    CompositeRoutingEngine,
    CompositeTierEngine,
    DISABLED_DECISION_SPEC,
    EngineError,
    EngineEvent,
    EngineRequest,
    ReplyDone,
    ReplyResult,
    TextDelta,
    create_engine,
    describe_configured_models,
    parse_model_spec,
    resolve_effective_model_routes,
)
from app.engines.gemini import GeminiEngine
from app.engines.openrouter import OpenRouterDecisionClient, OpenRouterEngine
from app.session import (
    DecisionCapable,
    ModelRoute,
    ReplyCompletedEvent,
    ReplyStartedEvent,
    SessionConfig,
    TickSkippedEvent,
    WatchSession,
)
from app.session.prompts import build_reply_request, parse_decision_outcome
from app.state import MatchState, load_game_profile
from app.voice.transcriber import (
    OpenAISpeechToTextProvider,
    create_speech_to_text_provider,
)


def _make_frame(sequence: int, *, fill_value: int = 120) -> CapturedFrame:
    image = np.full((36, 64, 3), fill_value, dtype=np.uint8)
    return CapturedFrame(
        sequence=sequence,
        image_bgr=image,
        captured_at=float(sequence),
        wgc_timespan=sequence * 1000,
        width=64,
        height=36,
    )


class _OneFrameCapture:
    def __init__(self, frame: CapturedFrame) -> None:
        self._frame = frame
        self._alive = False

    @property
    def is_alive(self) -> bool:
        return self._alive

    @property
    def window_closed(self) -> bool:
        return False

    @property
    def target_title(self) -> str:
        return "Test Game"

    async def start(self) -> None:
        self._alive = True

    async def stop(self) -> None:
        self._alive = False

    def latest_frame(self) -> CapturedFrame | None:
        return self._frame


class _ScriptedNoDecisionEngine:
    """Engine without ``decide()`` so WatchSession runs Plan B fallback."""

    def __init__(self, replies: Sequence[Sequence[str]]) -> None:
        self._replies = [list(chunks) for chunks in replies]
        self._index = 0
        self.requests: list[EngineRequest] = []

    async def stream(self, request: EngineRequest) -> AsyncIterator[EngineEvent]:
        self.requests.append(request)
        chunks = self._replies[self._index] if self._index < len(self._replies) else ["hi"]
        self._index += 1
        for piece in chunks:
            yield TextDelta(text=piece)
        yield ReplyDone(
            result=ReplyResult(
                text="".join(chunks),
                model="fake-vision",
                ttft_s=0.05,
                total_s=0.1,
                input_tokens=10,
                output_tokens=5,
                reasoning_tokens=0,
            )
        )

    async def aclose(self) -> None:
        return None


class TestMultiProviderRouting(unittest.IsolatedAsyncioTestCase):
    def test_openai_base_url_normalization_and_validation(self) -> None:
        self.assertIsNone(normalize_openai_base_url(None))
        self.assertIsNone(normalize_openai_base_url("   "))
        self.assertEqual(
            normalize_openai_base_url("https://api.siliconflow.cn/v1/"),
            "https://api.siliconflow.cn/v1",
        )
        self.assertTrue(is_official_openai_base_url(None))
        self.assertTrue(is_official_openai_base_url("https://api.openai.com/v1/"))
        self.assertFalse(is_official_openai_base_url("https://api.siliconflow.cn/v1"))

        with self.assertRaises(ValueError):
            normalize_openai_base_url("ftp://example.com/v1")
        with self.assertRaises(ValueError):
            Settings(_env_file=None, openai_base_url="not-a-url")

    def test_parse_model_spec_explicit_and_siliconflow_slash(self) -> None:
        self.assertEqual(
            parse_model_spec("openrouter:qwen/qwen3-vl-235b-a22b-instruct", fallback_provider="gemini"),
            ("openrouter", "qwen/qwen3-vl-235b-a22b-instruct"),
        )
        self.assertEqual(
            parse_model_spec("openai:Qwen/Qwen3-VL-32B-Instruct", fallback_provider="gemini"),
            ("openai", "Qwen/Qwen3-VL-32B-Instruct"),
        )
        self.assertEqual(
            parse_model_spec("google_genai:gemini-4-neon", fallback_provider="openrouter"),
            ("gemini", "gemini-4-neon"),
        )
        # Bare slash model keeps openai when fallback_provider is openai (SiliconFlow/vLLM).
        self.assertEqual(
            parse_model_spec("Qwen/Qwen3-VL-32B-Instruct", fallback_provider="openai"),
            ("openai", "Qwen/Qwen3-VL-32B-Instruct"),
        )
        # Bare slash model routes to openrouter when fallback_provider is gemini (CLI hybrid).
        self.assertEqual(
            parse_model_spec("deepseek/deepseek-v4.1-flash", fallback_provider="gemini"),
            ("openrouter", "deepseek/deepseek-v4.1-flash"),
        )

    def test_single_non_gemini_key_resolves_without_gemini_key(self) -> None:
        # User only configures OpenRouter while settings.engine stays default "gemini".
        openrouter_only = Settings(
            _env_file=None,
            engine="gemini",
            gemini_api_key=None,
            openrouter_api_key="sk-or-only-key",
        )
        routes = resolve_effective_model_routes(openrouter_only)
        self.assertEqual(routes.base_provider, "openrouter")
        self.assertEqual(routes.fast.provider, "openrouter")
        self.assertEqual(routes.medium.provider, "openrouter")
        self.assertEqual(routes.strong.provider, "openrouter")
        self.assertTrue(routes.decision.disabled)
        self.assertEqual(routes.decision.spec, DISABLED_DECISION_SPEC)

        # User only configures OpenAI-compatible key + base URL.
        compat_only = Settings(
            _env_file=None,
            engine="gemini",
            openai_api_key="sk-compat-key",
            openai_base_url="https://api.siliconflow.cn/v1/",
            strong_model_spec="openai:Qwen/Qwen3-VL-235B-A22B-Instruct",
            medium_model_spec="openai:Qwen/Qwen3-VL-32B-Instruct",
            fast_model_spec="openai:Qwen/Qwen2.5-VL-7B-Instruct",
        )
        compat_routes = resolve_effective_model_routes(compat_only)
        self.assertEqual(compat_routes.base_provider, "openai")
        self.assertEqual(compat_routes.utility.spec, "openai:Qwen/Qwen3-VL-32B-Instruct")
        self.assertEqual(compat_routes.agent.spec, "openai:Qwen/Qwen3-VL-32B-Instruct")
        self.assertEqual(resolve_agent_model(compat_only), ("openai", "Qwen/Qwen3-VL-32B-Instruct"))

    async def test_create_engine_custom_base_url_and_disabled_decision_flag(self) -> None:
        # 1. Custom openai_base_url switches inner engine to OpenRouterEngine (/chat/completions)
        #    with include_reasoning_parameter=False and disables DecisionCapable when decision="disabled".
        compat_settings = Settings(
            _env_file=None,
            openai_api_key="sk-compat-secret",
            openai_base_url="https://api.siliconflow.cn/v1/",
            strong_model_spec="openai:Qwen/Qwen3-VL-235B-A22B-Instruct",
            medium_model_spec="openai:Qwen/Qwen3-VL-32B-Instruct",
            fast_model_spec="openai:Qwen/Qwen2.5-VL-7B-Instruct",
            decision_model_spec="disabled",
        )
        compat_engine = create_engine(compat_settings)
        try:
            self.assertIsInstance(compat_engine, OpenRouterEngine)
            self.assertFalse(isinstance(compat_engine, DecisionCapable))
            self.assertEqual(
                compat_engine._endpoint_url,
                "https://api.siliconflow.cn/v1/chat/completions",
            )
            self.assertFalse(compat_engine._include_reasoning_parameter)
            self.assertIsNone(describe_configured_models(compat_settings)["decision"])
        finally:
            await compat_engine.aclose()

        # 2. Gemini with explicit decision_model_spec="disabled" wraps in CompositeTierEngine
        #    so isinstance(engine, DecisionCapable) is False!
        gemini_no_decision = Settings(
            _env_file=None,
            gemini_api_key="gemini-key",
            decision_model_spec="disabled",
        )
        wrapped_engine = create_engine(gemini_no_decision)
        try:
            self.assertIsInstance(wrapped_engine, CompositeTierEngine)
            self.assertNotIsInstance(wrapped_engine, CompositeRoutingEngine)
            self.assertFalse(isinstance(wrapped_engine, DecisionCapable))
        finally:
            await wrapped_engine.aclose()

        # 3. Three-provider mix with native Gemini Decision 2 -> CompositeRoutingEngine!
        mixed_with_native_decision = Settings(
            _env_file=None,
            gemini_api_key="gemini-key",
            openrouter_api_key="sk-or-key",
            openai_api_key="sk-compat-key",
            openai_base_url="http://127.0.0.1:11434/v1",
            strong_model_spec="gemini:gemini-4-neon",
            medium_model_spec="openrouter:qwen/qwen3-vl-235b-a22b-instruct",
            fast_model_spec="openai:llava:latest",
            decision_model_spec="gemini:gemini-decision-2",
        )
        mixed_engine = create_engine(mixed_with_native_decision)
        try:
            self.assertIsInstance(mixed_engine, CompositeRoutingEngine)
            self.assertTrue(isinstance(mixed_engine, DecisionCapable))
            self.assertIsInstance(mixed_engine._decision_engine, GeminiEngine)
            self.assertIsInstance(mixed_engine._tier_engines["fast"], OpenRouterEngine)
            self.assertEqual(
                mixed_engine._tier_engines["fast"]._endpoint_url,
                "http://127.0.0.1:11434/v1/chat/completions",
            )
            self.assertEqual(
                describe_configured_models(mixed_with_native_decision)["decision"],
                "gemini-decision-2",
            )
        finally:
            await mixed_engine.aclose()

        # 4. Pure OpenRouter with native OpenRouter Decisions model (e.g. typesafe/jev-1.16)
        #    -> CompositeRoutingEngine backed by OpenRouterDecisionClient!
        openrouter_with_jev = Settings(
            _env_file=None,
            openrouter_api_key="sk-or-key",
            strong_model_spec="openrouter:qwen/qwen3-vl-235b-a22b-instruct",
            medium_model_spec="openrouter:qwen/qwen3-vl-235b-a22b-instruct",
            fast_model_spec="openrouter:qwen/qwen3-vl-30b-a3b-instruct",
            decision_model_spec="openrouter:typesafe/jev-1.16",
        )
        jev_engine = create_engine(openrouter_with_jev)
        try:
            self.assertIsInstance(jev_engine, CompositeRoutingEngine)
            self.assertTrue(isinstance(jev_engine, DecisionCapable))
            self.assertIsInstance(
                jev_engine._decision_engine, OpenRouterDecisionClient
            )
            self.assertEqual(
                jev_engine._decision_engine.decision_model,
                "typesafe/jev-1.16",
            )
            self.assertEqual(
                describe_configured_models(openrouter_with_jev)["decision"],
                "typesafe/jev-1.16",
            )
        finally:
            await jev_engine.aclose()

        # 5. Non-specialist model (OpenAI or regular Gemini VLM) in decision_model_spec
        #    safely degrades to Plan B (CompositeTierEngine, NOT DecisionCapable).
        non_specialist_decision = Settings(
            _env_file=None,
            openrouter_api_key="sk-or-key",
            openai_api_key="sk-compat-key",
            openai_base_url="http://127.0.0.1:11434/v1",
            strong_model_spec="openrouter:qwen/qwen3-vl-235b-a22b-instruct",
            medium_model_spec="openrouter:qwen/qwen3-vl-235b-a22b-instruct",
            fast_model_spec="openai:llava:latest",
            decision_model_spec="openai:llava:latest",
        )
        fallback_mixed = create_engine(non_specialist_decision)
        try:
            self.assertIsInstance(fallback_mixed, CompositeTierEngine)
            self.assertNotIsInstance(fallback_mixed, CompositeRoutingEngine)
            self.assertFalse(isinstance(fallback_mixed, DecisionCapable))
            self.assertIsNone(
                describe_configured_models(non_specialist_decision)["decision"]
            )
        finally:
            await fallback_mixed.aclose()

    def test_langchain_and_stt_propagate_custom_openai_base_url(self) -> None:
        custom_settings = Settings(
            _env_file=None,
            openai_api_key="sk-compat-key",
            openai_base_url="https://api.siliconflow.cn/v1/",
            medium_model_spec="openai:Qwen/Qwen3-VL-32B-Instruct",
        )
        chat_model, model_name = build_langchain_chat_model(custom_settings)
        self.assertEqual(model_name, "Qwen/Qwen3-VL-32B-Instruct")
        self.assertEqual(chat_model.openai_api_base, "https://api.siliconflow.cn/v1")
        # Custom OpenAI-compatible servers must NOT receive OpenAI-only store=False.
        self.assertNotIn("store", getattr(chat_model, "model_kwargs", {}))
        self.assertFalse(bool(getattr(chat_model, "store", False)))

        stt_provider = create_speech_to_text_provider(
            custom_settings,
            provider_override="openai",
        )
        self.assertIsInstance(stt_provider, OpenAISpeechToTextProvider)
        self.assertEqual(stt_provider._base_url, "https://api.siliconflow.cn/v1")

    async def test_openrouter_generate_json_falls_back_on_response_format_400(self) -> None:
        seen_payloads: list[dict[str, Any]] = []

        def _handler(request: httpx2.Request) -> httpx2.Response:
            payload = json.loads(request.content.decode("utf-8"))
            seen_payloads.append(payload)
            if "response_format" in payload:
                return httpx2.Response(
                    400,
                    json={"error": {"message": "response_format is not supported by this model"}},
                )
            sse_body = (
                'data: {"model":"compat/vlm","choices":[{"delta":{"content":"{\\"ok\\":true}"},"finish_reason":"stop"}]}\n\n'
                'data: {"usage":{"prompt_tokens":12,"completion_tokens":4}}\n\n'
                "data: [DONE]\n\n"
            )
            return httpx2.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                content=sse_body.encode("utf-8"),
            )

        async with httpx2.AsyncClient(transport=httpx2.MockTransport(_handler)) as client:
            engine = OpenRouterEngine(
                "sk-compat-secret",
                fast_model="compat/vlm",
                include_reasoning_parameter=False,
                provider_label="OpenAI-Compatible",
                api_key_env_hint="OPENAI_API_KEY",
                endpoint_url="https://compat.example/v1/chat/completions",
                http_client=client,
            )
            result = await engine.generate_json(
                EngineRequest(instructions="json", text="hi", tier="fast")
            )
            self.assertEqual(result.text, '{"ok":true}')
            self.assertEqual(len(seen_payloads), 2)
            self.assertNotIn("reasoning", seen_payloads[0])
            self.assertIn("response_format", seen_payloads[0])
            self.assertNotIn("response_format", seen_payloads[1])

            # Second call hits cached exclusion immediately without wasting a 400.
            await engine.generate_json(
                EngineRequest(instructions="json", text="hi again", tier="fast")
            )
            self.assertEqual(len(seen_payloads), 3)
            self.assertNotIn("response_format", seen_payloads[2])

    async def test_openrouter_decision_client_calls_native_decisions_endpoint(
        self,
    ) -> None:
        captured: list[dict[str, Any]] = []

        def _handler(request: httpx2.Request) -> httpx2.Response:
            self.assertEqual(
                str(request.url), "https://openrouter.ai/api/v1/decisions"
            )
            self.assertEqual(
                request.headers.get("Authorization"), "Bearer sk-or-dec-secret"
            )
            captured.append(json.loads(request.content.decode("utf-8")))
            return httpx2.Response(
                200,
                json={
                    "model": "typesafe/jev-1.16",
                    "answers": {
                        "gameplay_active": {"type": "noul", "noul": 0.96},
                        "notable_event": {"type": "noul", "noul": 0.88},
                        "needs_state_update": {"type": "noul", "noul": 0.20},
                        "needs_video": {"type": "noul", "noul": 0.10},
                        "model_route": {
                            "type": "choice",
                            "choice": "fast_companion",
                            "confidence": 0.84,
                            "probabilities": {
                                "none_silent": 0.10,
                                "fast_companion": 0.84,
                                "tactical_advice": 0.04,
                                "strong_advice": 0.02,
                            },
                        },
                    },
                    "usage": {"input_tokens": 1200, "output_tokens": 0},
                },
            )

        async with httpx2.AsyncClient(transport=httpx2.MockTransport(_handler)) as client:
            decision_client = OpenRouterDecisionClient(
                "sk-or-dec-secret",
                decision_model="typesafe/jev-1.16",
                http_client=client,
            )
            raw = await decision_client.decide(
                text="Match state",
                questions={"gameplay_active": {"type": "noul", "instructions": "Active?"}},
                images=[b"fake-jpeg"],
            )

        self.assertEqual(len(captured), 1)
        self.assertEqual(captured[0]["model"], "typesafe/jev-1.16")
        self.assertEqual(captured[0]["state"][0]["type"], "text")
        self.assertEqual(captured[0]["state"][1]["type"], "image_url")
        outcome = parse_decision_outcome(raw)
        self.assertTrue(outcome.used_decision_api)
        self.assertTrue(outcome.gameplay_active)
        self.assertEqual(outcome.model_route, ModelRoute.FAST_COMPANION)
        self.assertEqual(outcome.input_tokens, 1200)

    async def test_plan_b_skip_suppresses_output_while_normal_reply_streams(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            profile = load_game_profile("Test Game", games_directory=Path(temp_dir))
            state = MatchState(game_slug="test-game")
            skip_request = build_reply_request(
                route=ModelRoute.FAST_COMPANION,
                profile=profile,
                match_state=state,
                recent_turns=(),
                jpeg_bytes=b"jpeg",
                language="en",
                allow_self_skip=True,
            )
            self.assertIn("[SKIP]", skip_request.instructions)

            # 1. [SKIP] streamed across two chunks -> TickSkippedEvent, ZERO ReplyStartedEvent.
            skip_engine = _ScriptedNoDecisionEngine([["[SK", "IP]"]])
            skip_session = WatchSession(
                _OneFrameCapture(_make_frame(1)),
                skip_engine,
                config=SessionConfig(
                    game_name="Test Game",
                    games_directory=Path(temp_dir),
                    enable_decision=False,
                    enable_state_updates=False,
                    enable_motion_gate=False,
                    enable_match_bootstrap=False,
                    interval_seconds=10.0,
                    min_reply_interval_seconds=0.0,
                ),
            )
            skip_events: list[Any] = []

            async def _collect(session: WatchSession, bucket: list[Any]) -> None:
                async for event in session.events():
                    bucket.append(event)

            collector = asyncio.create_task(_collect(skip_session, skip_events))
            await skip_session.start()
            await asyncio.sleep(0.15)
            await skip_session.stop()
            await collector

            self.assertFalse(
                any(isinstance(event, ReplyStartedEvent) for event in skip_events)
            )
            self.assertFalse(
                any(isinstance(event, ReplyCompletedEvent) for event in skip_events)
            )
            self.assertTrue(
                any(
                    isinstance(event, TickSkippedEvent)
                    and event.reason == "fallback_self_skip"
                    for event in skip_events
                )
            )

            # 2. Normal speech streams through cleanly with ReplyStartedEvent + ReplyCompletedEvent.
            talk_engine = _ScriptedNoDecisionEngine([["Nice ", "play!"]])
            talk_session = WatchSession(
                _OneFrameCapture(_make_frame(2)),
                talk_engine,
                config=SessionConfig(
                    game_name="Test Game",
                    games_directory=Path(temp_dir),
                    enable_decision=False,
                    enable_state_updates=False,
                    enable_motion_gate=False,
                    enable_match_bootstrap=False,
                    interval_seconds=10.0,
                    min_reply_interval_seconds=0.0,
                ),
            )
            talk_events: list[Any] = []
            collector2 = asyncio.create_task(_collect(talk_session, talk_events))
            await talk_session.start()
            await asyncio.sleep(0.15)
            await talk_session.stop()
            await collector2

            self.assertTrue(
                any(isinstance(event, ReplyStartedEvent) for event in talk_events)
            )
            completed = [
                event for event in talk_events if isinstance(event, ReplyCompletedEvent)
            ]
            self.assertEqual(len(completed), 1)
            self.assertEqual(completed[0].result.text, "Nice play!")


if __name__ == "__main__":
    unittest.main()
