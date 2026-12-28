"""Offline unit tests for ``app.session`` (Watch Loop contracts, prompts, and loop)."""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import FrozenInstanceError, dataclass
from pathlib import Path
from typing import Any

import numpy as np

from app.capture.base import CapturedFrame, CaptureError, ClipResult, EncodedFrame
from app.engines.base import (
    EngineError,
    EngineEvent,
    EngineRequest,
    ReplyDone,
    ReplyResult,
    TextDelta,
    Turn,
)
from app.engines.gemini import DecisionResult, GeminiEngine
from app.engines.openai_responses import OpenAIResponsesEngine
from app.session import (
    FAST_REPLY_MAX_OUTPUT_TOKENS,
    STATE_UPDATE_MAX_OUTPUT_TOKENS,
    TACTICAL_ADVICE_SYSTEM_PROMPT,
    TACTICAL_ADVICE_SYSTEM_PROMPT_EN,
    UNIVERSAL_DECISION_QUESTIONS,
    USER_ASK_SYSTEM_PROMPT,
    DecisionCapable,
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
    SessionStatus,
    SessionStatusEvent,
    StateUpdatedEvent,
    TickSkippedEvent,
    UserAskOutcome,
    UserQuestionEvent,
    WatchSession,
    build_decision_input_text,
    build_fallback_decision_outcome,
    build_reply_request,
    build_state_update_request,
    build_user_ask_request,
    parse_decision_outcome,
)
from app.state import MatchState, StateSource, load_game_profile


class _DummyDecisionEngine:
    async def decide(
        self,
        *,
        text: str,
        questions: Mapping[str, Any],
        images: Sequence[bytes] = (),
        mime_type: str = "image/jpeg",
        resolution: str = "medium",
    ) -> dict[str, Any]:
        return {}


class _DummyPlainEngine:
    async def stream(self, request: Any) -> Any:
        yield request


class TestSessionContracts(unittest.TestCase):
    def test_enums_serialize_as_strings_and_map_routes_to_tiers(self) -> None:
        self.assertEqual(SessionStatus.RUNNING, "running")
        self.assertEqual(str(SessionStatus.PAUSED), "paused")
        self.assertEqual(
            json.dumps({"status": SessionStatus.IDLE, "route": ModelRoute.STRONG_ADVICE}),
            '{"status": "idle", "route": "strong_advice"}',
        )
        self.assertIsNone(ModelRoute.NONE_SILENT.target_tier)
        self.assertEqual(ModelRoute.FAST_COMPANION.target_tier, "fast")
        self.assertEqual(ModelRoute.TACTICAL_ADVICE.target_tier, "medium")
        self.assertEqual(ModelRoute.STRONG_ADVICE.target_tier, "strong")

    def test_session_config_defaults_and_immutability(self) -> None:
        config = SessionConfig()
        self.assertEqual(config.interval_seconds, 5.0)
        self.assertEqual(config.min_reply_interval_seconds, 15.0)
        self.assertEqual(config.min_tactical_reply_interval_seconds, 60.0)
        self.assertEqual(config.min_strong_reply_interval_seconds, 75.0)
        self.assertEqual(config.tactical_route_min_confidence, 0.56)
        self.assertEqual(config.min_state_update_interval_seconds, 35.0)
        self.assertEqual(config.bootstrap_reset_inactive_seconds, 150.0)
        self.assertTrue(config.enable_auto_hud_ocr_calibration)
        self.assertEqual(config.auto_hud_ocr_calibration_timeout_seconds, 30.0)
        self.assertEqual(config.max_history_turns, 8)
        self.assertEqual(config.decision_resolution, "medium")
        self.assertEqual(config.decision_min_confidence, 0.70)
        self.assertTrue(config.enable_motion_gate)

        # Boundary valid values (zero cooldown and zero history allowed).
        custom = SessionConfig(
            game_name="The Bazaar",
            min_reply_interval_seconds=0.0,
            max_history_turns=0,
            decision_min_confidence=0.0,
        )
        self.assertEqual(custom.min_reply_interval_seconds, 0.0)
        self.assertEqual(custom.max_history_turns, 0)

        with self.assertRaises(FrozenInstanceError):
            config.interval_seconds = 10.0  # type: ignore[misc]

    def test_session_config_rejects_invalid_values(self) -> None:
        invalid_cases: list[dict[str, Any]] = [
            {"interval_seconds": 0.0},
            {"interval_seconds": -1.0},
            {"interval_seconds": float("nan")},
            {"interval_seconds": True},
            {"min_reply_interval_seconds": -0.1},
            {"max_history_turns": -1},
            {"max_history_turns": True},
            {"max_notes_chars": 0},
            {"jpeg_max_side": 0},
            {"jpeg_quality": 0},
            {"jpeg_quality": 101},
            {"decision_resolution": "super_ultra"},
            {"decision_min_confidence": 1.2},
            {"decision_min_confidence": float("inf")},
            {"state_update_timeout_seconds": 0.0},
            {"event_queue_maxsize": 0},
        ]
        for kwargs in invalid_cases:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    SessionConfig(**kwargs)

    def test_decision_outcome_coerces_route_and_validates_bounds(self) -> None:
        outcome = DecisionOutcome(
            gameplay_active=True,
            gameplay_active_confidence=0.98,
            notable_event=True,
            notable_event_confidence=0.91,
            needs_state_update=False,
            needs_state_update_confidence=0.88,
            model_route="fast_companion",  # type: ignore[arg-type]
            model_route_confidence=0.82,
            needs_video=False,
            needs_video_confidence=0.85,
            latency_seconds=0.54,
            input_tokens=1200,
            image_tokens=527,
        )
        self.assertIs(outcome.model_route, ModelRoute.FAST_COMPANION)

        with self.assertRaises(ValueError):
            DecisionOutcome(
                gameplay_active=True,
                gameplay_active_confidence=0.9,
                notable_event=False,
                notable_event_confidence=0.9,
                needs_state_update=False,
                needs_state_update_confidence=0.9,
                model_route="unknown_route",  # type: ignore[arg-type]
                model_route_confidence=0.9,
                needs_video=False,
                needs_video_confidence=0.9,
                latency_seconds=0.5,
            )

        with self.assertRaises(ValueError):
            DecisionOutcome(
                gameplay_active=True,
                gameplay_active_confidence=1.5,
                notable_event=False,
                notable_event_confidence=0.9,
                needs_state_update=False,
                needs_state_update_confidence=0.9,
                model_route=ModelRoute.NONE_SILENT,
                model_route_confidence=0.9,
                needs_video=False,
                needs_video_confidence=0.9,
                latency_seconds=0.5,
            )

    def test_all_ten_event_types_and_snapshot_are_immutable(self) -> None:
        outcome = DecisionOutcome(
            gameplay_active=True,
            gameplay_active_confidence=0.99,
            notable_event=True,
            notable_event_confidence=0.90,
            needs_state_update=True,
            needs_state_update_confidence=0.85,
            model_route=ModelRoute.FAST_COMPANION,
            model_route_confidence=0.80,
            needs_video=False,
            needs_video_confidence=0.92,
            latency_seconds=0.6,
        )
        reply_result = ReplyResult(
            text="买下蓝鸟很赚！",
            model="gemini-4-helium",
            ttft_s=1.8,
            total_s=2.1,
            input_tokens=1200,
            output_tokens=40,
            reasoning_tokens=10,
        )
        events = [
            SessionStatusEvent(SessionStatus.RUNNING, "started", 100.0),
            TickSkippedEvent("same_frame", 10, 101.0),
            DecisionEvent(11, outcome, 102.0),
            StateUpdatedEvent(11, "- 商店", Path("current_state.md"), 1.5, 1100, 50, 103.0),
            UserQuestionEvent(1, "先出 BKB 还是林肯？", "medium", 11, 102.05),
            ReplyStartedEvent(1, ModelRoute.FAST_COMPANION, "fast", 11, 102.1),
            ReplyTextDeltaEvent(1, "买下"),
            ReplyCompletedEvent(1, ModelRoute.FAST_COMPANION, "fast", 11, reply_result, 104.0),
            ReplyCancelledEvent(2, "刚说一", 105.0),
            SessionErrorEvent("decision", "timeout", True, 106.0),
        ]
        self.assertEqual(len(events), 10)
        self.assertIs(events[5].origin, ReplyOrigin.PROACTIVE)  # type: ignore[union-attr]
        self.assertIsNone(events[5].question_id)  # type: ignore[union-attr]
        self.assertIs(events[7].origin, ReplyOrigin.PROACTIVE)  # type: ignore[union-attr]
        self.assertIsNone(events[7].question_id)  # type: ignore[union-attr]
        ask_outcome = UserAskOutcome(
            question_id=1,
            reply_id=3,
            frame_sequence=11,
            tier="medium",
            cancelled=False,
            result=reply_result,
        )
        self.assertEqual(ask_outcome.question_id, 1)
        with self.assertRaises(FrozenInstanceError):
            ask_outcome.cancelled = True  # type: ignore[misc]
        for event in events:
            with self.assertRaises(FrozenInstanceError):
                setattr(event, "timestamp_epoch", 999.0)

        snapshot = SessionSnapshot(
            status=SessionStatus.RUNNING,
            game_slug="the-bazaar",
            started_at_epoch=100.0,
            ticks_completed=1,
            ticks_skipped=1,
            decisions_made=1,
            replies_completed=1,
            replies_cancelled=0,
            state_updates_completed=1,
            errors_count=0,
            last_frame_sequence=11,
            last_reply_age_seconds=2.0,
            last_decision=outcome,
            recent_turns=(Turn(role="assistant", text="买下蓝鸟很赚！"),),
            match_state={"game_slug": "the-bazaar"},
            context_markdown="# Current Match State",
        )
        self.assertEqual(snapshot.status, SessionStatus.RUNNING)
        self.assertEqual(len(snapshot.recent_turns), 1)
        with self.assertRaises(FrozenInstanceError):
            snapshot.ticks_completed = 99  # type: ignore[misc]

    def test_decision_capable_protocol_matches_gemini_and_rejects_openai(self) -> None:
        gemini_engine = GeminiEngine("dummy-key")
        openai_engine = OpenAIResponsesEngine("dummy-key")

        self.assertIsInstance(gemini_engine, DecisionCapable)
        self.assertNotIsInstance(openai_engine, DecisionCapable)
        self.assertIsInstance(_DummyDecisionEngine(), DecisionCapable)
        self.assertNotIsInstance(_DummyPlainEngine(), DecisionCapable)


@dataclass
class _FakeNoulAnswer:
    noul: float
    confidence: float
    type: str = "noul"


@dataclass
class _FakeChoiceAnswer:
    choice: str
    confidence: float
    type: str = "choice"


class TestDecisionParsingAndPromptBuilders(unittest.TestCase):
    def test_universal_decision_questions_match_decisions_api_schema(self) -> None:
        self.assertEqual(
            set(UNIVERSAL_DECISION_QUESTIONS.keys()),
            {
                "gameplay_active",
                "notable_event",
                "needs_state_update",
                "model_route",
                "needs_video",
            },
        )
        for question_id, spec in UNIVERSAL_DECISION_QUESTIONS.items():
            self.assertIn(spec["type"], {"noul", "choice"})
            self.assertTrue(spec["instructions"].strip(), msg=question_id)
            if spec["type"] == "noul":
                self.assertIn("true_description", spec["criteria"])
                self.assertIn("false_description", spec["criteria"])
            else:
                self.assertEqual(
                    set(spec["criteria"].keys()),
                    {
                        "none_silent",
                        "fast_companion",
                        "tactical_advice",
                        "strong_advice",
                    },
                )

    def test_parse_decision_outcome_handles_sdk_objects_and_dicts(self) -> None:
        sdk_like = DecisionResult(
            answers={
                "gameplay_active": _FakeNoulAnswer(noul=0.98, confidence=0.98),
                "notable_event": _FakeNoulAnswer(noul=0.91, confidence=0.91),
                "needs_state_update": _FakeNoulAnswer(noul=0.87, confidence=0.87),
                "model_route": _FakeChoiceAnswer(
                    choice="strong_advice", confidence=0.84
                ),
                "needs_video": _FakeNoulAnswer(noul=0.12, confidence=0.88),
            },
            model="gemini-decision-2",
            total_s=0.54,
            input_tokens=1240,
            image_tokens=527,
        )
        outcome = parse_decision_outcome(sdk_like)
        self.assertTrue(outcome.gameplay_active)
        self.assertAlmostEqual(outcome.gameplay_active_confidence, 0.98)
        self.assertTrue(outcome.notable_event)
        self.assertTrue(outcome.needs_state_update)
        self.assertIs(outcome.model_route, ModelRoute.STRONG_ADVICE)
        self.assertAlmostEqual(outcome.model_route_confidence, 0.84)
        self.assertFalse(outcome.needs_video)
        self.assertAlmostEqual(outcome.needs_video_confidence, 0.88)
        self.assertAlmostEqual(outcome.latency_seconds, 0.54)
        self.assertEqual(outcome.input_tokens, 1240)
        self.assertEqual(outcome.image_tokens, 527)
        self.assertTrue(outcome.used_decision_api)

        # Plain dict fake (with missing confidence -> derived from noul probability).
        dict_fake = {
            "answers": {
                "gameplay_active": {"noul": 0.05},
                "model_route": {"choice": "none_silent", "confidence": 0.95},
            },
            "latency_seconds": 0.41,
            "input_tokens": 900,
            "image_tokens": 527,
        }
        dict_outcome = parse_decision_outcome(dict_fake)
        self.assertFalse(dict_outcome.gameplay_active)
        self.assertAlmostEqual(dict_outcome.gameplay_active_confidence, 0.95)
        self.assertIs(dict_outcome.model_route, ModelRoute.NONE_SILENT)
        self.assertFalse(dict_outcome.notable_event)
        self.assertEqual(dict_outcome.notable_event_confidence, 0.0)
        self.assertAlmostEqual(dict_outcome.latency_seconds, 0.41)

    def test_parse_decision_outcome_recovers_safely_from_malformed_answers(self) -> None:
        malformed = {
            "answers": {
                "gameplay_active": {"noul": "bad"},
                "model_route": {"choice": "not_a_real_route", "confidence": 0.99},
                "needs_video": {"noul": float("nan"), "confidence": float("inf")},
            },
            "latency_seconds": -5.0,
            "input_tokens": -10,
        }
        outcome = parse_decision_outcome(malformed)
        self.assertFalse(outcome.gameplay_active)
        self.assertEqual(outcome.gameplay_active_confidence, 0.0)
        self.assertIs(outcome.model_route, ModelRoute.NONE_SILENT)
        self.assertEqual(outcome.model_route_confidence, 0.0)
        self.assertFalse(outcome.needs_video)
        self.assertEqual(outcome.latency_seconds, 0.0)
        self.assertEqual(outcome.input_tokens, 0)

    def test_fallback_decision_outcome(self) -> None:
        fallback = build_fallback_decision_outcome(needs_state_update=True)
        self.assertTrue(fallback.gameplay_active)
        self.assertTrue(fallback.needs_state_update)
        self.assertIs(fallback.model_route, ModelRoute.FAST_COMPANION)
        self.assertFalse(fallback.used_decision_api)

    def test_prompt_builders_include_state_memory_wiki_and_correct_tiers(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as temporary_directory:
            games_root = Path(temporary_directory)
            game_dir = games_root / "the-bazaar"
            game_dir.mkdir()
            (game_dir / "wiki.md").write_text("商店卡牌没有名字。", encoding="utf-8")
            (game_dir / "state_template.md").write_text("- 金币\n- 棋盘", encoding="utf-8")
            profile = load_game_profile("The Bazaar", games_directory=games_root)

        state = MatchState(game_slug=profile.game_slug)
        state.set_field(
            "gameplay_active",
            True,
            label="Gameplay Active",
            source=StateSource.DECISION,
            frame_sequence=3,
            confidence=0.99,
            updated_at=98.0,
            updated_at_epoch=1700000098.0,
        )
        state.update_notes(
            "- 第 1 天商店，15 金币",
            frame_sequence=3,
            updated_at=98.0,
            updated_at_epoch=1700000098.0,
        )
        turns = [Turn(role="assistant", text="第一天手头 15 块很宽裕！")]
        fake_jpeg = b"\xff\xd8fake-jpeg\xff\xd9"

        decision_text = build_decision_input_text(
            profile=profile,
            match_state=state,
            recent_turns=turns,
            last_reply_age_seconds=14.2,
            now_monotonic=100.0,
        )
        self.assertIn("商店卡牌没有名字。", decision_text)
        self.assertIn("第 1 天商店，15 金币", decision_text)
        self.assertIn("距离上次发言：14 秒前", decision_text)
        self.assertIn("第一天手头 15 块很宽裕！", decision_text)

        fast_request = build_reply_request(
            route=ModelRoute.FAST_COMPANION,
            profile=profile,
            match_state=state,
            recent_turns=turns,
            jpeg_bytes=fake_jpeg,
            now_monotonic=100.0,
        )
        self.assertEqual(fast_request.tier, "fast")
        self.assertEqual(fast_request.max_output_tokens, FAST_REPLY_MAX_OUTPUT_TOKENS)
        self.assertEqual(fast_request.images, [fake_jpeg])
        self.assertEqual(fast_request.history, turns)
        self.assertIn("商店卡牌没有名字。", fast_request.instructions)
        self.assertIn("禁止使用任何 Markdown 格式", fast_request.instructions)
        self.assertIn("严禁微操指挥", fast_request.instructions)
        self.assertIn("第 1 天商店，15 金币", fast_request.text)

        tactical_request = build_reply_request(
            route=ModelRoute.TACTICAL_ADVICE,
            profile=profile,
            match_state=state,
            recent_turns=turns,
            jpeg_bytes=fake_jpeg,
            now_monotonic=100.0,
        )
        self.assertEqual(tactical_request.tier, "medium")
        self.assertIsNone(tactical_request.max_output_tokens)
        self.assertIn(TACTICAL_ADVICE_SYSTEM_PROMPT, tactical_request.instructions)
        self.assertIn("禁止祈使命令", tactical_request.text)
        self.assertIn("严禁主题复读", tactical_request.instructions)

        strong_request = build_reply_request(
            route=ModelRoute.STRONG_ADVICE,
            profile=profile,
            match_state=state,
            recent_turns=turns,
            jpeg_bytes=fake_jpeg,
            now_monotonic=100.0,
        )
        self.assertEqual(strong_request.tier, "strong")
        self.assertIsNone(strong_request.max_output_tokens)
        self.assertIn("大局观察", strong_request.text)
        self.assertIn("严禁同主题车轱辘复读", strong_request.instructions)
        self.assertIn("严禁微操指挥", strong_request.instructions)
        # Ensure rigid canned death comfort sentence is no longer hardcoded in companion prompt.
        self.assertNotIn("对面这么多人包过来", fast_request.instructions)
        self.assertIn("严禁复读", fast_request.instructions)
        # Decision questions include topic-level anti-repetition guardrails.
        self.assertIn(
            "同一战术话题",
            UNIVERSAL_DECISION_QUESTIONS["model_route"]["criteria"]["none_silent"],
        )

        with self.assertRaises(ValueError):
            build_reply_request(
                route=ModelRoute.NONE_SILENT,
                profile=profile,
                match_state=state,
                recent_turns=turns,
                jpeg_bytes=fake_jpeg,
            )

        state_request = build_state_update_request(
            profile=profile,
            match_state=state,
            jpeg_bytes=fake_jpeg,
            now_monotonic=100.0,
        )
        self.assertEqual(state_request.tier, "utility")
        self.assertEqual(state_request.max_output_tokens, STATE_UPDATE_MAX_OUTPUT_TOKENS)
        self.assertEqual(state_request.history, [])
        self.assertEqual(state_request.images, [fake_jpeg])
        self.assertIn("- 金币\n- 棋盘", state_request.text)
        self.assertIn("未知/被遮挡", state_request.instructions)
        self.assertIn("FPS/Ping", state_request.instructions)

        # build_user_ask_request validates inputs, sets max_output_tokens only on fast,
        # and decision memory renders both user questions and assistant replies.
        mixed_turns = [
            Turn(role="user", text="蓝鸟要拿吗？"),
            Turn(role="assistant", text="2 块直接拿下很赚！"),
        ]
        mixed_decision_text = build_decision_input_text(
            profile=profile,
            match_state=state,
            recent_turns=mixed_turns,
            last_reply_age_seconds=5.0,
            now_monotonic=100.0,
        )
        self.assertIn("玩家提问：蓝鸟要拿吗？", mixed_decision_text)
        self.assertIn("助手发言：2 块直接拿下很赚！", mixed_decision_text)

        ask_medium = build_user_ask_request(
            question_text="  接下来买壶铃还是刷新？  ",
            tier="medium",
            profile=profile,
            match_state=state,
            recent_turns=mixed_turns,
            jpeg_bytes=fake_jpeg,
            now_monotonic=100.0,
        )
        self.assertEqual(ask_medium.tier, "medium")
        self.assertIsNone(ask_medium.max_output_tokens)
        self.assertEqual(ask_medium.history, mixed_turns)
        self.assertEqual(ask_medium.images, [fake_jpeg])
        self.assertIn(USER_ASK_SYSTEM_PROMPT, ask_medium.instructions)
        self.assertIn("商店卡牌没有名字。", ask_medium.instructions)
        self.assertIn("接下来买壶铃还是刷新？", ask_medium.text)
        self.assertIn("第 1 天商店，15 金币", ask_medium.text)

        ask_fast = build_user_ask_request(
            question_text="这把能赢吗",
            tier="fast",
            profile=profile,
            match_state=state,
            recent_turns=(),
            jpeg_bytes=fake_jpeg,
        )
        self.assertEqual(ask_fast.max_output_tokens, FAST_REPLY_MAX_OUTPUT_TOKENS)

        ask_strong = build_user_ask_request(
            question_text="后期怎么转阵容",
            tier="strong",
            profile=profile,
            match_state=state,
            recent_turns=(),
            jpeg_bytes=fake_jpeg,
        )
        self.assertIsNone(ask_strong.max_output_tokens)

        with self.assertRaises(ValueError):
            build_user_ask_request(
                question_text="   ",
                tier="medium",
                profile=profile,
                match_state=state,
                recent_turns=(),
                jpeg_bytes=fake_jpeg,
            )
        with self.assertRaises(ValueError):
            build_user_ask_request(
                question_text="帮我看下装备",
                tier="utility",
                profile=profile,
                match_state=state,
                recent_turns=(),
                jpeg_bytes=fake_jpeg,
            )


class _FakeCaptureSource:
    """In-memory ``CaptureSource`` double for deterministic async session tests."""

    def __init__(self, *, fail_on_start: bool = False) -> None:
        self._fail_on_start = fail_on_start
        self._is_alive = False
        self._window_closed = False
        self.start_calls = 0
        self.stop_calls = 0
        self.frame: CapturedFrame | None = None

    @property
    def is_alive(self) -> bool:
        return self._is_alive

    @property
    def window_closed(self) -> bool:
        return self._window_closed

    async def start(self) -> None:
        self.start_calls += 1
        if self._fail_on_start:
            raise CaptureError("Simulated window not found.")
        self._is_alive = True

    async def stop(self) -> None:
        self.stop_calls += 1
        self._is_alive = False

    def close_window(self) -> None:
        self._window_closed = True

    def latest_frame(self) -> CapturedFrame | None:
        return self.frame

    async def recent_frames(self, seconds: float) -> list[EncodedFrame]:
        return []

    async def recent_mp4(self, seconds: float) -> ClipResult:
        raise NotImplementedError


class _ControllableStreamEngine:
    """Fake ``Engine`` whose stream can pause mid-reply for preemption tests."""

    def __init__(
        self,
        *,
        chunks: Sequence[str] = ("第一句", "继续说"),
        pause_after_first: asyncio.Event | None = None,
        first_chunk_emitted: asyncio.Event | None = None,
    ) -> None:
        self._chunks = list(chunks)
        self._pause_after_first = pause_after_first
        self._first_chunk_emitted = first_chunk_emitted
        self.aclose_calls = 0

    async def stream(self, request: EngineRequest) -> AsyncIterator[EngineEvent]:
        emitted: list[str] = []
        for index, chunk in enumerate(self._chunks):
            emitted.append(chunk)
            yield TextDelta(text=chunk)
            if index == 0 and self._first_chunk_emitted is not None:
                self._first_chunk_emitted.set()
            if index == 0 and self._pause_after_first is not None:
                await self._pause_after_first.wait()

        yield ReplyDone(
            result=ReplyResult(
                text="".join(emitted),
                model="fake-helium",
                ttft_s=0.05,
                total_s=0.10,
                input_tokens=100,
                output_tokens=20,
                reasoning_tokens=0,
            )
        )

    async def aclose(self) -> None:
        self.aclose_calls += 1


class TestWatchSessionLifecycleAndControls(unittest.IsolatedAsyncioTestCase):
    async def test_start_pause_resume_stop_and_multi_subscriber_fanout(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            capture = _FakeCaptureSource()
            engine = _ControllableStreamEngine()
            config = SessionConfig(
                game_name="The Bazaar",
                games_directory=Path(temporary_directory),
                interval_seconds=0.05,
            )
            session = WatchSession(
                capture, engine, config, owns_capture=True, owns_engine=True
            )

            events_one: list[SessionEvent] = []
            events_two: list[SessionEvent] = []

            async def collect(target: list[SessionEvent]) -> None:
                async for event in session.events():
                    target.append(event)

            sub_one = asyncio.create_task(collect(events_one))
            sub_two = asyncio.create_task(collect(events_two))
            await asyncio.sleep(0)  # Let both subscribers register before start().

            await session.start()
            self.assertIs(session.status, SessionStatus.RUNNING)
            self.assertEqual(capture.start_calls, 1)
            with self.assertRaises(RuntimeError):
                await session.start()

            # Pause keeps capture alive; resume switches back cleanly.
            session.pause()
            self.assertIs(session.status, SessionStatus.PAUSED)
            self.assertTrue(capture.is_alive)
            self.assertEqual(capture.stop_calls, 0)

            session.resume()
            self.assertIs(session.status, SessionStatus.RUNNING)

            # Stop is idempotent and closes both subscribers cleanly.
            await session.stop()
            await session.stop()
            await asyncio.gather(sub_one, sub_two)

            self.assertIs(session.status, SessionStatus.STOPPED)
            self.assertEqual(capture.stop_calls, 1)
            self.assertEqual(engine.aclose_calls, 1)

            statuses_one = [
                (event.status, event.reason)
                for event in events_one
                if isinstance(event, SessionStatusEvent)
            ]
            statuses_two = [
                (event.status, event.reason)
                for event in events_two
                if isinstance(event, SessionStatusEvent)
            ]
            expected_statuses = [
                (SessionStatus.RUNNING, "started"),
                (SessionStatus.PAUSED, "user_pause"),
                (SessionStatus.RUNNING, "user_resume"),
                (SessionStatus.STOPPING, "user_stop"),
                (SessionStatus.STOPPED, "user_stop"),
            ]
            self.assertEqual(statuses_one, expected_statuses)
            self.assertEqual(statuses_two, expected_statuses)

            # Subscribing after stop exits immediately instead of hanging.
            late_events: list[SessionEvent] = []
            async for event in session.events():
                late_events.append(event)
            self.assertEqual(late_events, [])

    async def test_stop_while_paused_wakes_immediately(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            capture = _FakeCaptureSource()
            engine = _ControllableStreamEngine()
            config = SessionConfig(
                games_directory=Path(temporary_directory),
                interval_seconds=60.0,
            )
            async with WatchSession(capture, engine, config) as session:
                session.pause()
                await asyncio.sleep(0.02)
                self.assertIs(session.status, SessionStatus.PAUSED)
            # Exiting async with must stop promptly without waiting 60s.
            self.assertIs(session.status, SessionStatus.STOPPED)
            self.assertEqual(capture.stop_calls, 1)

    async def test_window_closed_stops_session_gracefully(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            capture = _FakeCaptureSource()
            engine = _ControllableStreamEngine()
            config = SessionConfig(
                games_directory=Path(temporary_directory),
                interval_seconds=0.02,
            )
            session = WatchSession(capture, engine, config)
            collected: list[SessionEvent] = []

            async def drain() -> None:
                async for event in session.events():
                    collected.append(event)

            consumer = asyncio.create_task(drain())
            await asyncio.sleep(0)
            await session.start()
            capture.close_window()

            await asyncio.wait_for(consumer, timeout=1.0)
            self.assertIs(session.status, SessionStatus.STOPPED)
            self.assertEqual(capture.stop_calls, 1)
            self.assertTrue(
                any(
                    isinstance(event, SessionStatusEvent)
                    and event.status is SessionStatus.STOPPED
                    and event.reason == "window_closed"
                    for event in collected
                )
            )

    async def test_start_failure_closes_subscribers_and_reraises(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            capture = _FakeCaptureSource(fail_on_start=True)
            engine = _ControllableStreamEngine()
            session = WatchSession(
                capture,
                engine,
                SessionConfig(games_directory=Path(temporary_directory)),
                owns_engine=True,
            )
            collected: list[SessionEvent] = []

            async def drain() -> None:
                async for event in session.events():
                    collected.append(event)

            consumer = asyncio.create_task(drain())
            await asyncio.sleep(0)

            with self.assertRaises(CaptureError):
                await session.start()
            await asyncio.wait_for(consumer, timeout=1.0)
            self.assertIs(session.status, SessionStatus.STOPPED)
            self.assertEqual(engine.aclose_calls, 1)
            self.assertTrue(
                any(
                    isinstance(event, SessionStatusEvent)
                    and event.status is SessionStatus.STOPPED
                    and event.reason == "start_failed"
                    for event in collected
                )
            )

    async def test_cancel_reply_preempts_stream_and_keeps_history_clean(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            capture = _FakeCaptureSource()
            first_emitted = asyncio.Event()
            release_stream = asyncio.Event()
            engine = _ControllableStreamEngine(
                chunks=("摇钱树", "很适合第一天拿"),
                pause_after_first=release_stream,
                first_chunk_emitted=first_emitted,
            )
            session = WatchSession(
                capture,
                engine,
                SessionConfig(
                    game_name="The Bazaar",
                    games_directory=Path(temporary_directory),
                    interval_seconds=60.0,
                ),
            )

            collected: list[SessionEvent] = []

            async def drain() -> None:
                async for event in session.events():
                    collected.append(event)

            consumer = asyncio.create_task(drain())
            await asyncio.sleep(0)

            request = build_reply_request(
                route=ModelRoute.FAST_COMPANION,
                profile=session.profile,
                match_state=session.match_state,
                recent_turns=(),
                jpeg_bytes=b"\xff\xd8fake\xff\xd9",
            )
            reply_runner = asyncio.create_task(
                session._stream_reply(
                    route=ModelRoute.FAST_COMPANION,
                    frame_sequence=7,
                    request=request,
                )
            )

            await asyncio.wait_for(first_emitted.wait(), timeout=1.0)
            cancelled = await session.cancel_reply()
            self.assertTrue(cancelled)
            self.assertFalse(await session.cancel_reply())

            result, was_cancelled = await reply_runner
            self.assertIsNone(result)
            self.assertTrue(was_cancelled)

            snapshot = session.snapshot()
            self.assertEqual(snapshot.replies_cancelled, 1)
            self.assertEqual(snapshot.replies_completed, 0)
            self.assertEqual(snapshot.recent_turns, ())

            await session.stop()
            await consumer

            cancelled_events = [
                event for event in collected if isinstance(event, ReplyCancelledEvent)
            ]
            self.assertEqual(len(cancelled_events), 1)
            self.assertEqual(cancelled_events[0].partial_text, "摇钱树")

    async def test_completed_reply_updates_snapshot_and_history(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            capture = _FakeCaptureSource()
            engine = _ControllableStreamEngine(chunks=("买下", "蓝鸟！"))
            session = WatchSession(
                capture,
                engine,
                SessionConfig(
                    game_name="The Bazaar",
                    games_directory=Path(temporary_directory),
                    max_history_turns=2,
                ),
            )
            request = build_reply_request(
                route=ModelRoute.STRONG_ADVICE,
                profile=session.profile,
                match_state=session.match_state,
                recent_turns=(),
                jpeg_bytes=b"\xff\xd8fake\xff\xd9",
            )

            result, was_cancelled = await session._stream_reply(
                route=ModelRoute.STRONG_ADVICE,
                frame_sequence=10,
                request=request,
            )
            self.assertFalse(was_cancelled)
            assert result is not None
            self.assertEqual(result.text, "买下蓝鸟！")

            snapshot = session.snapshot()
            self.assertEqual(snapshot.replies_completed, 1)
            self.assertEqual(len(snapshot.recent_turns), 1)
            self.assertEqual(snapshot.recent_turns[0].text, "买下蓝鸟！")
            self.assertIsNotNone(snapshot.last_reply_age_seconds)
            self.assertEqual(snapshot.match_state["game_slug"], "the-bazaar")


def _make_captured_frame(
    sequence: int,
    *,
    color_bgr: tuple[int, int, int] | None = None,
) -> CapturedFrame:
    """Create a small valid BGR frame so real ``encode_jpeg`` runs fast offline.

    When ``color_bgr`` is omitted, varies luminance deterministically by
    ``sequence`` so multi-frame tests represent real visual changes across ticks.
    Pass an explicit ``color_bgr`` when testing static-screen motion skipping.
    """
    if color_bgr is None:
        base_value = ((sequence * 47) % 180) + 24
        color_bgr = (
            base_value,
            (base_value + 37) % 240,
            (base_value + 73) % 240,
        )
    image_bgr = np.full((32, 48, 3), color_bgr, dtype=np.uint8)
    return CapturedFrame(
        image_bgr=image_bgr,
        width=48,
        height=32,
        sequence=sequence,
        captured_at=float(sequence),
        wgc_timespan=sequence * 10_000_000,
    )


def _make_decision_payload(
    *,
    gameplay_active: float = 0.98,
    notable_event: float = 0.90,
    needs_state_update: float = 0.90,
    model_route: str = "fast_companion",
    model_route_confidence: float = 0.88,
    needs_video: float = 0.10,
    latency_seconds: float = 0.42,
) -> dict[str, Any]:
    """Build a dict response compatible with ``parse_decision_outcome``."""
    return {
        "answers": {
            "gameplay_active": {"noul": gameplay_active},
            "notable_event": {"noul": notable_event},
            "needs_state_update": {"noul": needs_state_update},
            "model_route": {
                "choice": model_route,
                "confidence": model_route_confidence,
            },
            "needs_video": {"noul": needs_video},
        },
        "latency_seconds": latency_seconds,
        "input_tokens": 950,
        "image_tokens": 527,
    }


class _ScriptedCaptureSource(_FakeCaptureSource):
    """Capture double that serves a deterministic sequence of frames or errors."""

    def __init__(
        self,
        steps: Sequence[CapturedFrame | None | Exception],
        *,
        close_when_exhausted: bool = False,
        die_when_exhausted: bool = False,
    ) -> None:
        super().__init__()
        self._steps = list(steps)
        self._step_index = 0
        self._close_when_exhausted = close_when_exhausted
        self._die_when_exhausted = die_when_exhausted
        self.latest_frame_calls = 0

    def latest_frame(self) -> CapturedFrame | None:
        self.latest_frame_calls += 1
        if self._step_index < len(self._steps):
            current = self._steps[self._step_index]
            self._step_index += 1
            if isinstance(current, Exception):
                raise current
            self.frame = current
            return current

        if self._close_when_exhausted:
            self._window_closed = True
        elif self._die_when_exhausted:
            self._is_alive = False
        return self.frame


@dataclass
class _StreamScriptItem:
    """One scripted ``Engine.stream()`` call behavior for offline tests."""

    chunks: tuple[str, ...] = ("ok",)
    error: Exception | None = None
    wait_event: asyncio.Event | None = None
    started_event: asyncio.Event | None = None
    delay_seconds: float = 0.0


class _ScriptedWatchEngine:
    """Offline fake engine implementing both ``Engine`` and ``DecisionCapable``."""

    def __init__(
        self,
        *,
        decisions: Sequence[dict[str, Any] | Exception] = (),
        reply_scripts: Sequence[_StreamScriptItem] = (),
        state_scripts: Sequence[_StreamScriptItem] = (),
    ) -> None:
        self._decisions = list(decisions)
        self._reply_scripts = list(reply_scripts)
        self._state_scripts = list(state_scripts)
        self.call_log: list[tuple[str, Any]] = []
        self.decision_requests: list[dict[str, Any]] = []
        self.stream_requests: list[EngineRequest] = []
        self.max_concurrent_calls = 0
        self._active_calls = 0
        self.aclose_calls = 0

    def _enter_call(self) -> None:
        self._active_calls += 1
        self.max_concurrent_calls = max(self.max_concurrent_calls, self._active_calls)

    def _exit_call(self) -> None:
        self._active_calls -= 1

    async def decide(
        self,
        *,
        text: str,
        questions: Mapping[str, Any],
        images: Sequence[bytes] = (),
        mime_type: str = "image/jpeg",
        resolution: str = "medium",
    ) -> dict[str, Any]:
        self._enter_call()
        try:
            self.call_log.append(("decide_start", resolution))
            self.decision_requests.append(
                {
                    "text": text,
                    "questions": questions,
                    "image_count": len(images),
                    "mime_type": mime_type,
                    "resolution": resolution,
                }
            )
            if self._decisions:
                next_decision = self._decisions.pop(0)
            else:
                next_decision = _make_decision_payload(
                    model_route="none_silent", needs_state_update=False
                )
            await asyncio.sleep(0)
            if isinstance(next_decision, Exception):
                self.call_log.append(("decide_error", type(next_decision).__name__))
                raise next_decision
            self.call_log.append(("decide_end", next_decision["answers"]["model_route"]["choice"]))
            return next_decision
        finally:
            self._exit_call()

    async def stream(self, request: EngineRequest) -> AsyncIterator[EngineEvent]:
        self._enter_call()
        self.stream_requests.append(request)
        self.call_log.append(("stream_start", request.tier))
        try:
            queue = (
                self._state_scripts
                if request.tier == "utility"
                else self._reply_scripts
            )
            script = queue.pop(0) if queue else _StreamScriptItem(chunks=("默认回复",))

            if script.delay_seconds > 0:
                await asyncio.sleep(script.delay_seconds)
            if script.error is not None and not script.chunks:
                if script.started_event is not None:
                    script.started_event.set()
                if script.wait_event is not None:
                    await script.wait_event.wait()
                raise script.error

            emitted: list[str] = []
            for index, chunk in enumerate(script.chunks):
                emitted.append(chunk)
                yield TextDelta(text=chunk)
                if index == 0 and script.started_event is not None:
                    script.started_event.set()
                if index == 0 and script.wait_event is not None:
                    await script.wait_event.wait()
                if index == 0 and script.error is not None:
                    raise script.error

            yield ReplyDone(
                result=ReplyResult(
                    text="".join(emitted),
                    model=f"fake-{request.tier}",
                    ttft_s=0.05,
                    total_s=0.12,
                    input_tokens=300,
                    output_tokens=25,
                    reasoning_tokens=0,
                )
            )
            self.call_log.append(("stream_end", request.tier))
        finally:
            self._exit_call()

    async def aclose(self) -> None:
        self.aclose_calls += 1


class _NoDecisionWatchEngine:
    """Offline fake ``Engine`` without ``decide()`` (models OpenAI compatibility)."""

    def __init__(
        self,
        *,
        reply_text: str = "手头金币很足，可以先看商店。",
        notes_text: str = "- 阶段：商店\n- 金币：15",
    ) -> None:
        self._reply_text = reply_text
        self._notes_text = notes_text
        self.tiers_called: list[str] = []
        self.aclose_calls = 0

    async def stream(self, request: EngineRequest) -> AsyncIterator[EngineEvent]:
        self.tiers_called.append(request.tier)
        text = self._notes_text if request.tier == "utility" else self._reply_text
        yield TextDelta(text=text)
        yield ReplyDone(
            result=ReplyResult(
                text=text,
                model=f"fake-openai-{request.tier}",
                ttft_s=0.04,
                total_s=0.09,
                input_tokens=250,
                output_tokens=18,
                reasoning_tokens=0,
            )
        )

    async def aclose(self) -> None:
        self.aclose_calls += 1


async def _collect_all_events(session: WatchSession) -> list[SessionEvent]:
    """Drain all events from ``session.events()`` until session stop."""
    collected: list[SessionEvent] = []
    async for event in session.events():
        collected.append(event)
    return collected


class TestWatchSessionEndToEndPipeline(unittest.IsolatedAsyncioTestCase):
    async def test_skips_none_and_duplicate_frames_without_calling_engine(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            frame_one = _make_captured_frame(1)
            capture = _ScriptedCaptureSource(
                [None, frame_one, frame_one],
                close_when_exhausted=True,
            )
            engine = _ScriptedWatchEngine(
                decisions=[
                    _make_decision_payload(
                        model_route="none_silent",
                        needs_state_update=False,
                    )
                ]
            )
            config = SessionConfig(
                game_name="The Bazaar",
                games_directory=Path(temporary_directory),
                interval_seconds=0.01,
                enable_state_updates=False,
            )
            session = WatchSession(capture, engine, config)
            consumer = asyncio.create_task(_collect_all_events(session))
            await asyncio.sleep(0)

            await session.start()
            events = await asyncio.wait_for(consumer, timeout=2.0)

            skipped_reasons = [
                (event.reason, event.frame_sequence)
                for event in events
                if isinstance(event, TickSkippedEvent)
            ]
            self.assertIn(("no_frame", None), skipped_reasons)
            self.assertIn(("same_frame", 1), skipped_reasons)
            self.assertEqual(len(engine.decision_requests), 1)
            self.assertEqual(len(engine.stream_requests), 0)

            snapshot = session.snapshot()
            self.assertEqual(snapshot.ticks_completed, 1)
            self.assertGreaterEqual(snapshot.ticks_skipped, 2)
            self.assertEqual(snapshot.last_frame_sequence, 1)

    async def test_gameplay_inactive_suppresses_llms_and_persists_structured_field(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            capture = _ScriptedCaptureSource(
                [_make_captured_frame(5), _make_captured_frame(6)],
                close_when_exhausted=True,
            )
            engine = _ScriptedWatchEngine(
                decisions=[
                    # High-confidence desktop overlay -> gameplay_active=False written & persisted.
                    _make_decision_payload(
                        gameplay_active=0.04,
                        needs_state_update=0.95,
                        model_route="strong_advice",
                    ),
                    # Low-confidence uncertain frame (0.55 < 0.70) -> rejected by min_confidence.
                    _make_decision_payload(
                        gameplay_active=0.55,
                        needs_state_update=0.05,
                        model_route="none_silent",
                    ),
                ]
            )
            config = SessionConfig(
                game_name="The Bazaar",
                games_directory=Path(temporary_directory),
                interval_seconds=0.01,
                decision_min_confidence=0.70,
                enable_state_updates=True,
            )
            session = WatchSession(capture, engine, config)
            consumer = asyncio.create_task(_collect_all_events(session))
            await asyncio.sleep(0)

            await session.start()
            events = await asyncio.wait_for(consumer, timeout=2.0)

            # Frame 5 was gameplay_active=False (suppressed reply & state update);
            # Frame 6 had gameplay_active=True (0.55 >= 0.5) so initial notes ran,
            # while structured_fields kept Frame 5's high-confidence False!
            gameplay_field = session.match_state.get_field("gameplay_active")
            self.assertIsNotNone(gameplay_field)
            assert gameplay_field is not None
            self.assertFalse(gameplay_field.value)
            self.assertIs(gameplay_field.source, StateSource.DECISION)
            self.assertEqual(gameplay_field.frame_sequence, 5)

            # No reply was emitted for the overlay frame (route was strong_advice on frame 5).
            reply_events = [
                event for event in events if isinstance(event, ReplyStartedEvent)
            ]
            self.assertEqual(reply_events, [])

            # Disk persistence wrote both current_state.md and current_state.json.
            self.assertTrue(session.profile.current_state_markdown_path.is_file())
            self.assertTrue(session.profile.current_state_json_path.is_file())
            saved_json = json.loads(
                session.profile.current_state_json_path.read_text(encoding="utf-8")
            )
            self.assertFalse(saved_json["structured_fields"]["gameplay_active"]["value"])

    async def test_routes_tiers_and_enforces_reply_cooldown(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            capture = _ScriptedCaptureSource(
                [
                    _make_captured_frame(1),
                    _make_captured_frame(2),
                    _make_captured_frame(3),
                    _make_captured_frame(4),
                ],
                close_when_exhausted=True,
            )
            engine = _ScriptedWatchEngine(
                decisions=[
                    _make_decision_payload(
                        model_route="none_silent", needs_state_update=0.10
                    ),
                    _make_decision_payload(
                        model_route="fast_companion", needs_state_update=0.10
                    ),
                    # Immediately next tick -> blocked by 60s cooldown!
                    _make_decision_payload(
                        model_route="strong_advice", needs_state_update=0.10
                    ),
                    # Still within cooldown unless we lower cooldown in a second run.
                    _make_decision_payload(
                        model_route="strong_advice", needs_state_update=0.10
                    ),
                ],
                reply_scripts=[_StreamScriptItem(chunks=("这波节奏很稳！",))],
            )
            config = SessionConfig(
                game_name="Dota 2",
                games_directory=Path(temporary_directory),
                interval_seconds=0.01,
                min_reply_interval_seconds=60.0,
                enable_state_updates=False,
            )
            session = WatchSession(capture, engine, config)
            consumer = asyncio.create_task(_collect_all_events(session))
            await asyncio.sleep(0)

            await session.start()
            events = await asyncio.wait_for(consumer, timeout=2.0)

            completed_replies = [
                event for event in events if isinstance(event, ReplyCompletedEvent)
            ]
            self.assertEqual(len(completed_replies), 1)
            self.assertIs(completed_replies[0].route, ModelRoute.FAST_COMPANION)
            self.assertEqual(completed_replies[0].tier, "fast")
            self.assertEqual(completed_replies[0].frame_sequence, 2)

            # Second run with zero cooldown verifies both fast and strong routes fire.
            capture_two = _ScriptedCaptureSource(
                [_make_captured_frame(10), _make_captured_frame(11)],
                close_when_exhausted=True,
            )
            engine_two = _ScriptedWatchEngine(
                decisions=[
                    _make_decision_payload(
                        model_route="fast_companion", needs_state_update=0.10
                    ),
                    _make_decision_payload(
                        model_route="strong_advice", needs_state_update=0.10
                    ),
                ],
                reply_scripts=[
                    _StreamScriptItem(chunks=("轻松聊一句。",)),
                    _StreamScriptItem(chunks=("建议立刻买下摇钱树。",)),
                ],
            )
            config_two = SessionConfig(
                game_name="Dota 2",
                games_directory=Path(temporary_directory),
                interval_seconds=0.01,
                min_reply_interval_seconds=0.0,
                enable_state_updates=False,
            )
            session_two = WatchSession(capture_two, engine_two, config_two)
            consumer_two = asyncio.create_task(_collect_all_events(session_two))
            await asyncio.sleep(0)

            await session_two.start()
            events_two = await asyncio.wait_for(consumer_two, timeout=2.0)

            completed_two = [
                (event.route, event.tier, event.result.text)
                for event in events_two
                if isinstance(event, ReplyCompletedEvent)
            ]
            self.assertEqual(
                completed_two,
                [
                    (ModelRoute.FAST_COMPANION, "fast", "轻松聊一句。"),
                    (ModelRoute.STRONG_ADVICE, "strong", "建议立刻买下摇钱树。"),
                ],
            )

    async def test_single_track_order_streams_reply_first_then_updates_state_before_next_tick(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            capture = _ScriptedCaptureSource(
                [_make_captured_frame(1), _make_captured_frame(2)],
                close_when_exhausted=True,
            )
            engine = _ScriptedWatchEngine(
                decisions=[
                    # Even if needs_state_update=False, empty notes_markdown triggers initial fill.
                    _make_decision_payload(
                        model_route="strong_advice", needs_state_update=0.10
                    ),
                    # Tick 2: notes already exist and needs_state_update=False -> no utility call.
                    _make_decision_payload(
                        model_route="none_silent", needs_state_update=0.10
                    ),
                ],
                reply_scripts=[_StreamScriptItem(chunks=("优先买", "摇钱树！"))],
                state_scripts=[
                    _StreamScriptItem(chunks=("- 当前阶段：第 1 天商店\n- 金币：15",))
                ],
            )
            config = SessionConfig(
                game_name="The Bazaar",
                games_directory=Path(temporary_directory),
                interval_seconds=0.01,
                min_reply_interval_seconds=0.0,
            )
            session = WatchSession(capture, engine, config)
            consumer = asyncio.create_task(_collect_all_events(session))
            await asyncio.sleep(0)

            await session.start()
            events = await asyncio.wait_for(consumer, timeout=2.0)

            # Strictly serial: never more than 1 model call in flight at once.
            self.assertEqual(engine.max_concurrent_calls, 1)
            self.assertEqual(
                engine.call_log,
                [
                    ("decide_start", "medium"),
                    ("decide_end", "strong_advice"),
                    ("stream_start", "strong"),
                    ("stream_end", "strong"),
                    ("stream_start", "utility"),
                    ("stream_end", "utility"),
                    ("decide_start", "medium"),
                    ("decide_end", "none_silent"),
                ],
            )

            # Verify event ordering: Decision -> ReplyStarted -> Phase(thinking) -> Phase(streaming_text) -> Deltas -> ReplyCompleted -> StateUpdated -> next Decision.
            event_sequence = [
                type(event).__name__
                for event in events
                if not isinstance(event, SessionStatusEvent)
            ]
            self.assertEqual(
                event_sequence,
                [
                    "DecisionEvent",
                    "ReplyStartedEvent",
                    "ReplyPhaseEvent",
                    "ReplyPhaseEvent",
                    "ReplyTextDeltaEvent",
                    "ReplyTextDeltaEvent",
                    "ReplyCompletedEvent",
                    "StateUpdatedEvent",
                    "DecisionEvent",
                ],
            )
            self.assertEqual(
                [
                    event.phase
                    for event in events
                    if type(event).__name__ == "ReplyPhaseEvent"
                ],
                ["thinking", "streaming_text"],
            )

            # Atomic state files exist with updated notes & structured gameplay_active=True.
            markdown_text = session.profile.current_state_markdown_path.read_text(
                encoding="utf-8"
            )
            self.assertIn("第 1 天商店", markdown_text)
            self.assertIn("Gameplay Active", markdown_text)
            json_data = json.loads(
                session.profile.current_state_json_path.read_text(encoding="utf-8")
            )
            self.assertEqual(json_data["notes"]["frame_sequence"], 1)
            self.assertEqual(session.snapshot().state_updates_completed, 1)

    async def test_cancel_reply_in_live_loop_skips_state_update_and_continues_next_tick(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            first_chunk_sent = asyncio.Event()
            never_release = asyncio.Event()
            capture = _ScriptedCaptureSource(
                [_make_captured_frame(1), _make_captured_frame(2)],
                close_when_exhausted=True,
            )
            engine = _ScriptedWatchEngine(
                decisions=[
                    _make_decision_payload(
                        model_route="fast_companion", needs_state_update=0.95
                    ),
                    _make_decision_payload(
                        model_route="fast_companion", needs_state_update=0.95
                    ),
                ],
                reply_scripts=[
                    _StreamScriptItem(
                        chunks=("刚说到一半", "后半句不该出现"),
                        started_event=first_chunk_sent,
                        wait_event=never_release,
                    ),
                    _StreamScriptItem(chunks=("下一拍正常回复。",)),
                ],
                state_scripts=[_StreamScriptItem(chunks=("- 第 2 帧局势笔记",))],
            )
            config = SessionConfig(
                game_name="The Bazaar",
                games_directory=Path(temporary_directory),
                interval_seconds=0.01,
                min_reply_interval_seconds=0.0,
            )
            session = WatchSession(capture, engine, config)
            consumer = asyncio.create_task(_collect_all_events(session))
            await asyncio.sleep(0)

            await session.start()
            await asyncio.wait_for(first_chunk_sent.wait(), timeout=1.0)
            self.assertTrue(await session.cancel_reply())

            events = await asyncio.wait_for(consumer, timeout=2.0)

            cancelled = [
                event for event in events if isinstance(event, ReplyCancelledEvent)
            ]
            completed = [
                event for event in events if isinstance(event, ReplyCompletedEvent)
            ]
            state_updates = [
                event for event in events if isinstance(event, StateUpdatedEvent)
            ]
            self.assertEqual(len(cancelled), 1)
            self.assertEqual(cancelled[0].partial_text, "刚说到一半")
            self.assertEqual(len(completed), 1)
            self.assertEqual(completed[0].frame_sequence, 2)
            # Tick 1 skipped state update because its reply was cancelled; Tick 2 ran it.
            self.assertEqual(len(state_updates), 1)
            self.assertEqual(state_updates[0].frame_sequence, 2)

            snapshot = session.snapshot()
            self.assertEqual(snapshot.replies_cancelled, 1)
            self.assertEqual(snapshot.replies_completed, 1)
            self.assertEqual(
                [turn.text for turn in snapshot.recent_turns],
                ["下一拍正常回复。"],
            )

    async def test_pause_halts_ticks_without_stopping_capture_and_resume_continues(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            capture = _FakeCaptureSource()
            capture.frame = _make_captured_frame(1)
            engine = _ScriptedWatchEngine(
                decisions=[
                    _make_decision_payload(
                        model_route="none_silent", needs_state_update=0.10
                    ),
                    _make_decision_payload(
                        model_route="none_silent", needs_state_update=0.10
                    ),
                ]
            )
            config = SessionConfig(
                game_name="The Bazaar",
                games_directory=Path(temporary_directory),
                interval_seconds=0.01,
                enable_state_updates=False,
            )
            session = WatchSession(capture, engine, config)
            await session.start()

            # Wait until frame 1 is processed.
            for _ in range(50):
                if session.snapshot().ticks_completed >= 1:
                    break
                await asyncio.sleep(0.01)
            self.assertEqual(session.snapshot().ticks_completed, 1)

            session.pause()
            await asyncio.sleep(0.03)
            capture.frame = _make_captured_frame(2)
            await asyncio.sleep(0.05)

            paused_snapshot = session.snapshot()
            self.assertIs(paused_snapshot.status, SessionStatus.PAUSED)
            self.assertTrue(capture.is_alive)
            self.assertEqual(capture.stop_calls, 0)
            self.assertEqual(paused_snapshot.ticks_completed, 1)
            self.assertEqual(paused_snapshot.last_frame_sequence, 1)

            session.resume()
            for _ in range(50):
                if session.snapshot().ticks_completed >= 2:
                    break
                await asyncio.sleep(0.01)

            resumed_snapshot = session.snapshot()
            self.assertIs(resumed_snapshot.status, SessionStatus.RUNNING)
            self.assertEqual(resumed_snapshot.ticks_completed, 2)
            self.assertEqual(resumed_snapshot.last_frame_sequence, 2)

            await session.stop()

    async def test_capture_death_stops_loop_with_capture_stopped_reason(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            capture = _ScriptedCaptureSource(
                [_make_captured_frame(1)],
                die_when_exhausted=True,
            )
            engine = _ScriptedWatchEngine(
                decisions=[
                    _make_decision_payload(
                        model_route="none_silent", needs_state_update=0.10
                    )
                ]
            )
            config = SessionConfig(
                games_directory=Path(temporary_directory),
                interval_seconds=0.01,
                enable_state_updates=False,
            )
            session = WatchSession(capture, engine, config)
            consumer = asyncio.create_task(_collect_all_events(session))
            await asyncio.sleep(0)

            await session.start()
            events = await asyncio.wait_for(consumer, timeout=2.0)

            self.assertTrue(
                any(
                    isinstance(event, SessionStatusEvent)
                    and event.status is SessionStatus.STOPPED
                    and event.reason == "capture_stopped"
                    for event in events
                )
            )

    async def test_recoverable_errors_across_stages_keep_loop_alive(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            capture = _ScriptedCaptureSource(
                [
                    CaptureError("Transient frame read glitch."),
                    _make_captured_frame(1),
                    _make_captured_frame(2),
                    _make_captured_frame(3),
                    _make_captured_frame(4),
                ],
                close_when_exhausted=True,
            )
            engine = _ScriptedWatchEngine(
                decisions=[
                    EngineError("Decision 503 overload."),
                    _make_decision_payload(
                        model_route="fast_companion", needs_state_update=0.90
                    ),
                    _make_decision_payload(
                        model_route="none_silent", needs_state_update=0.90
                    ),
                    _make_decision_payload(
                        model_route="fast_companion", needs_state_update=0.10
                    ),
                ],
                reply_scripts=[
                    _StreamScriptItem(
                        chunks=(), error=EngineError("Reply stream dropped.")
                    ),
                    _StreamScriptItem(chunks=("恢复正常了！",)),
                ],
                state_scripts=[
                    # Exceeds state_update_timeout_seconds -> TimeoutError handled gracefully.
                    _StreamScriptItem(chunks=("- 慢笔记",), delay_seconds=0.5),
                    _StreamScriptItem(chunks=("- 正常笔记",)),
                ],
            )
            config = SessionConfig(
                game_name="The Bazaar",
                games_directory=Path(temporary_directory),
                interval_seconds=0.01,
                min_reply_interval_seconds=0.0,
                min_state_update_interval_seconds=0.0,
                state_update_timeout_seconds=0.15,
            )
            session = WatchSession(capture, engine, config)
            consumer = asyncio.create_task(_collect_all_events(session))
            await asyncio.sleep(0)

            await session.start()
            events = await asyncio.wait_for(consumer, timeout=3.0)

            error_events = [
                event for event in events if isinstance(event, SessionErrorEvent)
            ]
            self.assertEqual(
                [event.stage for event in error_events],
                ["capture", "decision", "reply", "state_update"],
            )
            self.assertTrue(all(event.recoverable for event in error_events))
            self.assertTrue(all(event.message.strip() for event in error_events))

            # Loop survived all 4 errors and succeeded on frame 4.
            completed_replies = [
                event for event in events if isinstance(event, ReplyCompletedEvent)
            ]
            self.assertEqual(len(completed_replies), 1)
            self.assertEqual(completed_replies[0].result.text, "恢复正常了！")
            self.assertEqual(session.snapshot().errors_count, 4)
            self.assertEqual(session.snapshot().state_updates_completed, 1)

    async def test_fallback_when_engine_lacks_decide_method(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            capture = _ScriptedCaptureSource(
                [_make_captured_frame(1)],
                close_when_exhausted=True,
            )
            engine = _NoDecisionWatchEngine()
            config = SessionConfig(
                game_name="The Bazaar",
                games_directory=Path(temporary_directory),
                interval_seconds=0.01,
            )
            session = WatchSession(capture, engine, config)
            consumer = asyncio.create_task(_collect_all_events(session))
            await asyncio.sleep(0)

            await session.start()
            events = await asyncio.wait_for(consumer, timeout=2.0)

            decision_events = [
                event for event in events if isinstance(event, DecisionEvent)
            ]
            self.assertEqual(len(decision_events), 1)
            self.assertFalse(decision_events[0].outcome.used_decision_api)
            self.assertIs(
                decision_events[0].outcome.model_route, ModelRoute.FAST_COMPANION
            )
            self.assertEqual(engine.tiers_called, ["fast", "utility"])
            # Fallback must NOT write synthetic gameplay_active into structured_fields.
            self.assertIsNone(session.match_state.get_field("gameplay_active"))
            self.assertIn("商店", session.match_state.notes_markdown)

    async def test_dry_run_runs_decision_without_calling_reply_or_state_llms(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            capture = _ScriptedCaptureSource(
                [_make_captured_frame(1)],
                close_when_exhausted=True,
            )
            engine = _ScriptedWatchEngine(
                decisions=[
                    _make_decision_payload(
                        gameplay_active=0.97,
                        needs_state_update=0.95,
                        model_route="strong_advice",
                    )
                ]
            )
            config = SessionConfig(
                game_name="The Bazaar",
                games_directory=Path(temporary_directory),
                interval_seconds=0.01,
                enable_reply=False,
                enable_state_updates=False,
            )
            session = WatchSession(capture, engine, config)
            consumer = asyncio.create_task(_collect_all_events(session))
            await asyncio.sleep(0)

            await session.start()
            events = await asyncio.wait_for(consumer, timeout=2.0)

            self.assertEqual(len(engine.decision_requests), 1)
            self.assertEqual(len(engine.stream_requests), 0)
            self.assertTrue(any(isinstance(event, DecisionEvent) for event in events))
            self.assertFalse(
                any(
                    isinstance(event, (ReplyStartedEvent, StateUpdatedEvent))
                    for event in events
                )
            )
            gameplay_field = session.match_state.get_field("gameplay_active")
            self.assertIsNotNone(gameplay_field)
            assert gameplay_field is not None
            self.assertTrue(gameplay_field.value)

    async def test_stop_cancels_in_flight_state_update_and_isolates_reply_error(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            # Part A: stop() while utility state update is blocked wakes immediately.
            state_started = asyncio.Event()
            never_release = asyncio.Event()
            capture = _FakeCaptureSource()
            capture.frame = _make_captured_frame(1)
            engine = _ScriptedWatchEngine(
                decisions=[
                    _make_decision_payload(
                        model_route="none_silent", needs_state_update=0.99
                    )
                ],
                state_scripts=[
                    _StreamScriptItem(
                        chunks=("开头",),
                        started_event=state_started,
                        wait_event=never_release,
                    )
                ],
            )
            config = SessionConfig(
                games_directory=Path(temporary_directory),
                interval_seconds=60.0,
                state_update_timeout_seconds=60.0,
            )
            session = WatchSession(capture, engine, config, owns_engine=True)
            await session.start()
            await asyncio.wait_for(state_started.wait(), timeout=1.0)
            await asyncio.wait_for(session.stop(), timeout=1.0)
            self.assertIs(session.status, SessionStatus.STOPPED)
            self.assertEqual(capture.stop_calls, 1)
            self.assertEqual(engine.aclose_calls, 1)

            # Part B: cancel_reply() returns False instead of crashing stop()
            # when an engine stream raises EngineError while handling cancellation.
            failing_started = asyncio.Event()

            class _FailDuringCancelEngine:
                def __init__(self) -> None:
                    self.aclose_calls = 0

                async def stream(
                    self, request: EngineRequest
                ) -> AsyncIterator[EngineEvent]:
                    yield TextDelta(text="开头")
                    failing_started.set()
                    try:
                        await asyncio.Future()
                    except asyncio.CancelledError:
                        raise EngineError("Transport broke during cancel.")

                async def aclose(self) -> None:
                    self.aclose_calls += 1

            failing_engine = _FailDuringCancelEngine()
            capture_two = _FakeCaptureSource()
            capture_two.frame = _make_captured_frame(9)
            session_two = WatchSession(
                capture_two,
                failing_engine,
                SessionConfig(
                    games_directory=Path(temporary_directory),
                    interval_seconds=60.0,
                    enable_state_updates=False,
                ),
                owns_capture=True,
                owns_engine=True,
            )
            await session_two.start()
            await asyncio.wait_for(failing_started.wait(), timeout=1.0)

            # Calling stop() invokes cancel_reply(); EngineError during cancel
            # must be isolated so capture.stop() and engine.aclose() still run.
            await asyncio.wait_for(session_two.stop(), timeout=1.0)
            self.assertIs(session_two.status, SessionStatus.STOPPED)
            self.assertEqual(capture_two.stop_calls, 1)
            self.assertEqual(failing_engine.aclose_calls, 1)

    async def test_tactical_advice_route_dispatches_to_medium_tier(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            capture = _FakeCaptureSource()
            capture.frame = _make_captured_frame(12)
            engine = _ScriptedWatchEngine(
                decisions=[
                    _make_decision_payload(
                        model_route="tactical_advice",
                        model_route_confidence=0.88,
                        needs_state_update=0.10,
                    )
                ],
                reply_scripts=[
                    _StreamScriptItem(
                        chunks=("上路有一大波空线，", "顺手去收挺肥的。"),
                    )
                ],
            )
            session = WatchSession(
                capture,
                engine,
                SessionConfig(
                    game_name="Dota 2",
                    games_directory=Path(temporary_directory),
                    interval_seconds=60.0,
                    enable_state_updates=False,
                ),
            )

            collected: list[SessionEvent] = []

            async def _collect_until_reply_done() -> None:
                async for event in session.events():
                    collected.append(event)
                    if isinstance(event, ReplyCompletedEvent):
                        await session.stop()

            collector = asyncio.create_task(_collect_until_reply_done())
            await session.start()
            await asyncio.wait_for(collector, timeout=2.0)

            self.assertEqual(len(engine.stream_requests), 1)
            request = engine.stream_requests[0]
            self.assertEqual(request.tier, "medium")
            self.assertIsNone(request.max_output_tokens)
            self.assertIn(TACTICAL_ADVICE_SYSTEM_PROMPT_EN, request.instructions)

            started_events = [
                event for event in collected if isinstance(event, ReplyStartedEvent)
            ]
            completed_events = [
                event for event in collected if isinstance(event, ReplyCompletedEvent)
            ]
            self.assertEqual(len(started_events), 1)
            self.assertIs(started_events[0].route, ModelRoute.TACTICAL_ADVICE)
            self.assertEqual(started_events[0].tier, "medium")
            self.assertEqual(len(completed_events), 1)
            self.assertEqual(
                completed_events[0].result.text, "上路有一大波空线，顺手去收挺肥的。"
            )

    async def test_ask_preempts_proactive_reply_and_records_paired_turns(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            proactive_started = asyncio.Event()
            proactive_hold = asyncio.Event()
            capture = _FakeCaptureSource()
            capture.frame = _make_captured_frame(21)
            engine = _ScriptedWatchEngine(
                decisions=[
                    _make_decision_payload(
                        model_route="fast_companion",
                        model_route_confidence=0.92,
                        needs_state_update=0.95,
                    )
                ],
                reply_scripts=[
                    _StreamScriptItem(
                        chunks=("这波操作", "后面会被打断"),
                        started_event=proactive_started,
                        wait_event=proactive_hold,
                    ),
                    _StreamScriptItem(
                        chunks=("先出 BKB，", "对面控制太多了。"),
                    ),
                ],
            )
            session = WatchSession(
                capture,
                engine,
                SessionConfig(
                    game_name="Dota 2",
                    games_directory=Path(temporary_directory),
                    interval_seconds=60.0,
                    min_reply_interval_seconds=0.0,
                    enable_motion_gate=False,
                ),
            )
            collected: list[SessionEvent] = []

            async def drain() -> None:
                async for event in session.events():
                    collected.append(event)

            consumer = asyncio.create_task(drain())
            await asyncio.sleep(0)
            await session.start()
            await asyncio.wait_for(proactive_started.wait(), timeout=2.0)

            capture.frame = _make_captured_frame(22)
            outcome = await asyncio.wait_for(
                session.ask("现在先做 BKB 还是林肯？", tier="strong"),
                timeout=2.0,
            )

            self.assertEqual(outcome.question_id, 1)
            self.assertEqual(outcome.frame_sequence, 22)
            self.assertEqual(outcome.tier, "strong")
            self.assertFalse(outcome.cancelled)
            self.assertIsNotNone(outcome.result)
            assert outcome.result is not None
            self.assertEqual(outcome.result.text, "先出 BKB，对面控制太多了。")

            snapshot = session.snapshot()
            self.assertEqual(snapshot.replies_cancelled, 1)
            self.assertEqual(snapshot.replies_completed, 1)
            self.assertEqual(
                snapshot.recent_turns,
                (
                    Turn(role="user", text="现在先做 BKB 还是林肯？"),
                    Turn(role="assistant", text="先出 BKB，对面控制太多了。"),
                ),
            )

            await session.stop()
            await asyncio.wait_for(consumer, timeout=2.0)

            event_sequence = [
                type(event).__name__
                for event in collected
                if isinstance(
                    event,
                    (
                        ReplyCancelledEvent,
                        UserQuestionEvent,
                        ReplyStartedEvent,
                        ReplyCompletedEvent,
                    ),
                )
            ]
            self.assertEqual(
                event_sequence,
                [
                    "ReplyStartedEvent",
                    "ReplyCancelledEvent",
                    "UserQuestionEvent",
                    "ReplyStartedEvent",
                    "ReplyCompletedEvent",
                ],
            )
            user_question_event = next(
                event for event in collected if isinstance(event, UserQuestionEvent)
            )
            self.assertEqual(user_question_event.question_id, 1)
            self.assertEqual(user_question_event.frame_sequence, 22)
            self.assertEqual(user_question_event.tier, "strong")

            ask_started = [
                event for event in collected if isinstance(event, ReplyStartedEvent)
            ][1]
            self.assertIs(ask_started.origin, ReplyOrigin.USER_ASK)
            self.assertEqual(ask_started.question_id, 1)
            self.assertIs(ask_started.route, ModelRoute.STRONG_ADVICE)

            ask_completed = next(
                event for event in collected if isinstance(event, ReplyCompletedEvent)
            )
            self.assertIs(ask_completed.origin, ReplyOrigin.USER_ASK)
            self.assertEqual(ask_completed.question_id, 1)

    async def test_ask_preempts_in_flight_state_update_without_crashing_loop(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            state_started = asyncio.Event()
            state_hold = asyncio.Event()
            capture = _FakeCaptureSource()
            capture.frame = _make_captured_frame(30)
            engine = _ScriptedWatchEngine(
                decisions=[
                    _make_decision_payload(
                        model_route="none_silent", needs_state_update=0.99
                    ),
                    _make_decision_payload(
                        model_route="none_silent", needs_state_update=0.10
                    ),
                ],
                state_scripts=[
                    _StreamScriptItem(
                        chunks=("- 慢速更新",),
                        started_event=state_started,
                        wait_event=state_hold,
                    )
                ],
                reply_scripts=[
                    _StreamScriptItem(chunks=("先拿摇钱树！",)),
                ],
            )
            session = WatchSession(
                capture,
                engine,
                SessionConfig(
                    game_name="The Bazaar",
                    games_directory=Path(temporary_directory),
                    interval_seconds=0.02,
                    state_update_timeout_seconds=30.0,
                    enable_motion_gate=False,
                ),
            )
            await session.start()
            await asyncio.wait_for(state_started.wait(), timeout=2.0)

            outcome = await asyncio.wait_for(
                session.ask("摇钱树要不要买？", tier="fast"),
                timeout=2.0,
            )
            self.assertFalse(outcome.cancelled)
            self.assertIsNotNone(outcome.result)
            # Watch Loop stays RUNNING after state_task was preempted by ask().
            capture.frame = _make_captured_frame(31)
            await asyncio.sleep(0.08)
            self.assertIs(session.status, SessionStatus.RUNNING)
            self.assertGreaterEqual(session.snapshot().decisions_made, 2)
            await session.stop()

    async def test_ask_while_paused_cancellation_and_error_guards(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            ask_started = asyncio.Event()
            ask_hold = asyncio.Event()
            capture = _FakeCaptureSource()
            engine = _ScriptedWatchEngine(
                decisions=[],
                reply_scripts=[
                    _StreamScriptItem(chunks=("暂停时也能看图回答！",)),
                    _StreamScriptItem(
                        chunks=("前半句", "不会被写入历史"),
                        started_event=ask_started,
                        wait_event=ask_hold,
                    ),
                    _StreamScriptItem(
                        chunks=(),
                        error=EngineError("Upstream 503 during ask"),
                    ),
                ],
            )
            session = WatchSession(
                capture,
                engine,
                SessionConfig(
                    game_name="The Bazaar",
                    games_directory=Path(temporary_directory),
                    interval_seconds=60.0,
                    enable_motion_gate=False,
                    enable_state_updates=False,
                ),
            )

            # Asking while IDLE fails loudly.
            with self.assertRaises(RuntimeError):
                await session.ask("还没开始呢")

            # Start with no frame yet -> pause immediately.
            await session.start()
            session.pause()
            self.assertIs(session.status, SessionStatus.PAUSED)

            # Empty text or invalid tier raises ValueError.
            with self.assertRaises(ValueError):
                await session.ask("   ")
            with self.assertRaises(ValueError):
                await session.ask("看图", tier="utility")

            # No frame captured yet raises CaptureError without calling engine.
            with self.assertRaises(CaptureError):
                await session.ask("现在能买啥？")
            self.assertEqual(len(engine.stream_requests), 0)

            # With a live frame, asking while PAUSED succeeds cleanly.
            capture.frame = _make_captured_frame(40)
            paused_outcome = await session.ask("现在能买啥？", tier="medium")
            self.assertFalse(paused_outcome.cancelled)
            self.assertIsNotNone(paused_outcome.result)
            assert paused_outcome.result is not None
            self.assertEqual(paused_outcome.result.text, "暂停时也能看图回答！")
            self.assertEqual(len(session.snapshot().recent_turns), 2)

            # Cancelling an in-flight ask leaves NO dangling Turn(role="user").
            ask_task = asyncio.create_task(session.ask("会被打断的问题"))
            await asyncio.wait_for(ask_started.wait(), timeout=2.0)
            self.assertTrue(await session.cancel_reply())
            cancelled_outcome = await asyncio.wait_for(ask_task, timeout=2.0)
            self.assertTrue(cancelled_outcome.cancelled)
            self.assertIsNone(cancelled_outcome.result)
            self.assertEqual(
                session.snapshot().recent_turns,
                (
                    Turn(role="user", text="现在能买啥？"),
                    Turn(role="assistant", text="暂停时也能看图回答！"),
                ),
            )

            # EngineError records recoverable SessionErrorEvent(stage="user_ask") & re-raises.
            with self.assertRaises(EngineError):
                await session.ask("会报错的问题")
            self.assertEqual(session.snapshot().errors_count, 1)

            await session.stop()

    async def test_state_update_failure_applies_cooldown_backoff(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            clock_ref = [100.0]
            capture = _ScriptedCaptureSource(
                [
                    _make_captured_frame(1),
                    _make_captured_frame(2),
                    _make_captured_frame(3),
                ],
                close_when_exhausted=True,
            )
            engine = _ScriptedWatchEngine(
                decisions=[
                    _make_decision_payload(
                        model_route="none_silent", needs_state_update=0.95
                    ),
                    _make_decision_payload(
                        model_route="none_silent", needs_state_update=0.95
                    ),
                    _make_decision_payload(
                        model_route="none_silent", needs_state_update=0.95
                    ),
                ],
                state_scripts=[
                    _StreamScriptItem(
                        chunks=(),
                        error=EngineError(
                            "Gemini returned no text (finish reason: FinishReason.MAX_TOKENS)."
                        ),
                    ),
                    _StreamScriptItem(chunks=("- 冷却到期后成功刷新",)),
                ],
            )
            # Advance synthetic clock: +5s on frame 2 (inside 35s backoff -> skip),
            # +40s on frame 3 (past 35s backoff -> retry and succeed).
            original_latest_frame = capture.latest_frame

            def timed_latest_frame() -> CapturedFrame | None:
                frame = original_latest_frame()
                if frame is not None:
                    if frame.sequence == 2:
                        clock_ref[0] = 105.0
                    elif frame.sequence == 3:
                        clock_ref[0] = 145.0
                return frame

            capture.latest_frame = timed_latest_frame  # type: ignore[method-assign]

            config = SessionConfig(
                game_name="Dota 2",
                games_directory=Path(temporary_directory),
                interval_seconds=0.005,
                min_state_update_interval_seconds=35.0,
                enable_motion_gate=False,
            )
            session = WatchSession(
                capture,
                engine,
                config,
                monotonic_clock=lambda: clock_ref[0],
            )
            consumer = asyncio.create_task(_collect_all_events(session))
            await asyncio.sleep(0)

            await session.start()
            events = await asyncio.wait_for(consumer, timeout=2.0)

            # Frame 1 failed, Frame 2 backed off (zero utility call), Frame 3 succeeded!
            utility_calls = [
                request
                for request in engine.stream_requests
                if request.tier == "utility"
            ]
            self.assertEqual(len(utility_calls), 2)
            state_errors = [
                event
                for event in events
                if isinstance(event, SessionErrorEvent)
                and event.stage == "state_update"
            ]
            self.assertEqual(len(state_errors), 1)
            state_updates = [
                event for event in events if isinstance(event, StateUpdatedEvent)
            ]
            self.assertEqual(len(state_updates), 1)
            self.assertEqual(state_updates[0].frame_sequence, 3)


if __name__ == "__main__":
    unittest.main()
