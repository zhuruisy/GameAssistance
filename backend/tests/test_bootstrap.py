"""Offline unit and WatchSession integration tests for Match Bootstrap & HUD OCR."""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from collections.abc import AsyncIterator, Mapping, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import numpy as np

from app.capture.base import CapturedFrame, CaptureError, ClipResult, EncodedFrame
from app.engines.base import (
    EngineError,
    EngineEvent,
    EngineRequest,
    ReplyDone,
    ReplyResult,
    StructuredJsonCapable,
    TextDelta,
)
from app.engines.gemini import GeminiEngine
from app.session import (
    MATCH_BOOTSTRAP_JSON_SCHEMA,
    MatchBootstrapResult,
    SessionConfig,
    SessionEvent,
    StateUpdatedEvent,
    WatchSession,
    extract_json_object,
    run_match_bootstrap,
)
from app.state import (
    HudRegionSpec,
    MatchState,
    StateSource,
    load_game_profile,
    save_hud_regions_json,
)


def _make_frame(sequence: int) -> CapturedFrame:
    base = ((sequence * 53) % 180) + 30
    image_bgr = np.full((64, 96, 3), (base, (base + 40) % 240, 90), dtype=np.uint8)
    return CapturedFrame(
        image_bgr=image_bgr,
        width=96,
        height=64,
        sequence=sequence,
        captured_at=float(sequence),
        wgc_timespan=sequence * 10_000_000,
    )


def _make_decision_response(*, gameplay_active: float, route: str = "fast_companion") -> dict[str, Any]:
    return {
        "answers": {
            "gameplay_active": {"noul": gameplay_active},
            "notable_event": {"noul": 0.92 if gameplay_active > 0.5 else 0.1},
            "needs_state_update": {"noul": 0.10},
            "model_route": {"choice": route, "confidence": 0.90},
            "needs_video": {"noul": 0.05},
        },
        "latency_seconds": 0.25,
        "input_tokens": 600,
        "image_tokens": 527,
    }


class _FakeCapture:
    def __init__(self, frames: Sequence[CapturedFrame]) -> None:
        self._frames = list(frames)
        self._index = 0
        self._alive = False
        self._closed = False
        self._current: CapturedFrame | None = None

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
            self._current = self._frames[self._index]
            self._index += 1
        return self._current

    async def recent_frames(
        self, duration_seconds: float, *, max_frames: int | None = None
    ) -> list[EncodedFrame]:
        del duration_seconds, max_frames
        return []

    async def recent_mp4(self, duration_seconds: float) -> ClipResult:
        del duration_seconds
        raise CaptureError("Unused in test.")

    async def stats(self) -> dict[str, object]:
        return {"alive": self._alive}


class _BootstrapCapableWatchEngine:
    """Offline fake engine implementing ``Engine``, ``DecisionCapable``, and ``StructuredJsonCapable``."""

    def __init__(
        self,
        *,
        decisions: Sequence[dict[str, Any]],
        bootstrap_payloads: Sequence[dict[str, Any] | Exception],
        reply_text: str = "哇，开局视野控制真稳！",
    ) -> None:
        self._decisions = list(decisions)
        self._bootstrap_payloads = list(bootstrap_payloads)
        self._reply_text = reply_text
        self.call_order: list[str] = []
        self.bootstrap_requests: list[tuple[EngineRequest, Mapping[str, Any] | None]] = []
        self.stream_requests: list[EngineRequest] = []
        self.decision_texts: list[str] = []

    async def decide(
        self,
        *,
        text: str,
        questions: Mapping[str, Any],
        images: Sequence[bytes] = (),
        mime_type: str = "image/jpeg",
        resolution: str = "medium",
    ) -> dict[str, Any]:
        del questions, images, mime_type, resolution
        self.call_order.append("decide")
        self.decision_texts.append(text)
        if self._decisions:
            return self._decisions.pop(0)
        return _make_decision_response(gameplay_active=0.98, route="none_silent")

    async def stream(self, request: EngineRequest) -> AsyncIterator[EngineEvent]:
        self.call_order.append(f"stream:{request.tier}")
        self.stream_requests.append(request)
        yield TextDelta(text=self._reply_text)
        yield ReplyDone(
            result=ReplyResult(
                text=self._reply_text,
                model=f"fake-{request.tier}",
                ttft_s=0.05,
                total_s=0.10,
                input_tokens=400,
                output_tokens=20,
                reasoning_tokens=0,
            )
        )

    async def generate_json(
        self,
        request: EngineRequest,
        *,
        response_json_schema: Mapping[str, Any] | None = None,
    ) -> ReplyResult:
        self.call_order.append(f"generate_json:{request.tier}")
        self.bootstrap_requests.append((request, response_json_schema))
        if not self._bootstrap_payloads:
            raise EngineError("No scripted bootstrap payload left.")
        next_item = self._bootstrap_payloads.pop(0)
        if isinstance(next_item, Exception):
            raise next_item
        return ReplyResult(
            text=json.dumps(next_item, ensure_ascii=False),
            model="fake-gemini-4-neon",
            ttft_s=0.15,
            total_s=0.18,
            input_tokens=1200,
            output_tokens=110,
            reasoning_tokens=30,
        )

    async def aclose(self) -> None:
        return None


class TestBootstrapHelpersAndGeminiGenerateJson(unittest.IsolatedAsyncioTestCase):
    def test_extract_json_object_handles_raw_and_fenced_json(self) -> None:
        self.assertEqual(
            extract_json_object('{"anchored_fields": []}'),
            {"anchored_fields": []},
        )
        fenced = 'Here is the result:\n```json\n{"anchored_fields": [{"field_name": "player_identity", "label": "主角", "value": "幽鬼", "confidence": 0.98}]}\n```'
        parsed = extract_json_object(fenced)
        self.assertEqual(parsed["anchored_fields"][0]["value"], "幽鬼")
        with self.assertRaises(ValueError):
            extract_json_object("no json at all")

    async def test_gemini_engine_generate_json_passes_mime_type_and_schema(self) -> None:
        fake_response = SimpleNamespace(
            text='{"anchored_fields": []}',
            prompt_feedback=None,
            candidates=[SimpleNamespace(finish_reason=None)],
            model_version="gemini-4-neon-001",
            usage_metadata=SimpleNamespace(
                prompt_token_count=1150,
                candidates_token_count=45,
                thoughts_token_count=20,
                cached_content_token_count=0,
                prompt_tokens_details=[],
            ),
        )
        fake_generate_content = AsyncMock(return_value=fake_response)
        fake_client = SimpleNamespace(
            aio=SimpleNamespace(
                models=SimpleNamespace(generate_content=fake_generate_content),
                aclose=AsyncMock(),
            )
        )

        with patch("app.engines.gemini.genai.Client", return_value=fake_client):
            engine = GeminiEngine("fake-test-key")
            self.assertIsInstance(engine, StructuredJsonCapable)
            request = EngineRequest(
                instructions="Return JSON.",
                text="Identify roster.",
                images=[b"\xff\xd8fake\xff\xd9"],
                tier="strong",
            )
            result = await engine.generate_json(
                request,
                response_json_schema=MATCH_BOOTSTRAP_JSON_SCHEMA,
            )

        self.assertEqual(result.text, '{"anchored_fields": []}')
        self.assertEqual(result.model, "gemini-4-neon-001")
        self.assertEqual(result.input_tokens, 1150)
        self.assertEqual(result.output_tokens, 65)
        self.assertEqual(result.reasoning_tokens, 20)

        call_kwargs = fake_generate_content.await_args.kwargs
        self.assertEqual(call_kwargs["model"], "gemini-4-neon")
        config = call_kwargs["config"]
        self.assertEqual(config.response_mime_type, "application/json")
        self.assertEqual(config.response_json_schema, MATCH_BOOTSTRAP_JSON_SCHEMA)

    async def test_run_match_bootstrap_parses_fields_and_clamps_values(self) -> None:
        fake_engine = _BootstrapCapableWatchEngine(
            decisions=[],
            bootstrap_payloads=[
                {
                    "anchored_fields": [
                        {
                            "field_name": "Player Identity",
                            "label": "玩家英雄",
                            "value": "幽鬼（天辉，绿血条）",
                            "confidence": 0.97,
                        },
                        {
                            "field_name": "allied_roster",
                            "label": "己方阵容",
                            "value": "幽鬼、全能骑士、莱恩、变体精灵、斯拉达",
                            "confidence": 0.94,
                        },
                    ],
                    "summary_note": "天辉后期双核阵容",
                }
            ],
        )
        with tempfile.TemporaryDirectory() as temporary_directory:
            profile = load_game_profile("Dota 2", games_directory=Path(temporary_directory))
            state = MatchState(game_slug=profile.game_slug)
            result = await run_match_bootstrap(
                profile=profile,
                match_state=state,
                jpeg_bytes=b"\xff\xd8fake\xff\xd9",
                model_engine=fake_engine,
            )
            self.assertIsInstance(result, MatchBootstrapResult)
            self.assertEqual(len(result.anchored_fields), 2)
            self.assertEqual(result.anchored_fields[0].field_name, "player_identity")
            self.assertEqual(result.summary_note, "天辉后期双核阵容")


class TestWatchSessionBootstrapAndOcrIntegration(unittest.IsolatedAsyncioTestCase):
    async def test_auto_bootstrap_locks_roster_after_reply_and_resists_lower_sources(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            games_root = Path(temporary_directory)
            # Pre-seed one HUD OCR region so OCR + Match Bootstrap run together.
            save_hud_regions_json(
                games_root / "dota-2" / "hud_regions.json",
                game_slug="dota-2",
                regions=[
                    HudRegionSpec(
                        field_name="gold",
                        label="金币",
                        normalized_box=(0.1, 0.1, 0.9, 0.9),
                        extraction_regex=r"\d+",
                        value_type="int",
                    )
                ],
            )
            ocr_values = iter([([["1106", 0.99]], [0.003]), ([["1420", 0.99]], [0.003])])

            def fake_ocr(crop: np.ndarray, **kwargs: Any) -> Any:
                del crop, kwargs
                return next(ocr_values)

            capture = _FakeCapture([_make_frame(1), _make_frame(2), _make_frame(3)])
            engine = _BootstrapCapableWatchEngine(
                decisions=[
                    # Tick 1: lobby -> must NOT auto-bootstrap
                    _make_decision_response(gameplay_active=0.05, route="none_silent"),
                    # Tick 2: first real gameplay tick -> reply FIRST, then auto-bootstrap once
                    _make_decision_response(gameplay_active=0.96, route="fast_companion"),
                    # Tick 3: already bootstrapped -> must NOT run bootstrap again
                    _make_decision_response(gameplay_active=0.98, route="none_silent"),
                ],
                bootstrap_payloads=[
                    {
                        "anchored_fields": [
                            {
                                "field_name": "player_identity",
                                "label": "玩家英雄",
                                "value": "幽鬼（天辉，绿血条）",
                                "confidence": 0.96,
                            },
                            {
                                "field_name": "allied_roster",
                                "label": "己方阵容",
                                "value": "幽鬼、全能骑士、莱恩、水人、大鱼人",
                                "confidence": 0.95,
                            },
                            {
                                # Low confidence -> filtered out by bootstrap_min_field_confidence=0.75
                                "field_name": "uncertain_field",
                                "label": "不确定项",
                                "value": "未知",
                                "confidence": 0.40,
                            },
                        ]
                    },
                    {
                        # Used by explicit force=True re-bootstrap
                        "anchored_fields": [
                            {
                                "field_name": "player_identity",
                                "label": "玩家英雄",
                                "value": "幽鬼（天辉，25级成型）",
                                "confidence": 0.99,
                            }
                        ]
                    },
                ],
            )
            now_value = 100.0

            def fake_clock() -> float:
                return now_value

            config = SessionConfig(
                game_name="Dota 2",
                games_directory=games_root,
                enable_motion_gate=False,
                min_reply_interval_seconds=0.0,
                enable_state_updates=True,
                enable_match_bootstrap=True,
                enable_hud_ocr=True,
            )
            session = WatchSession(
                capture,
                engine,
                config,
                monotonic_clock=fake_clock,
                ocr_callable=fake_ocr,
            )
            collected: list[SessionEvent] = []

            async def drain() -> None:
                async for event in session.events():
                    collected.append(event)

            consumer = asyncio.create_task(drain())
            await asyncio.sleep(0)
            await capture.start()

            # Tick 1 (lobby): OCR updates gold=1106, but bootstrap does NOT trigger.
            await session._run_one_tick()
            self.assertFalse(session.snapshot().bootstrap_completed)
            self.assertEqual(len(engine.bootstrap_requests), 0)
            gold_field = session.match_state.get_field("gold")
            assert gold_field is not None
            self.assertEqual(gold_field.value, 1106)
            self.assertIs(gold_field.source, StateSource.OCR)
            # Decision input on tick 1 already saw the fresh OCR gold value!
            self.assertIn("1106", engine.decision_texts[0])

            # Tick 2 (active gameplay): reply runs FIRST, then bootstrap locks roster,
            # then initial utility notes writer immediately sees the locked roster!
            now_value = 110.0
            await session._run_one_tick()
            self.assertTrue(session.snapshot().bootstrap_completed)
            self.assertEqual(len(engine.bootstrap_requests), 1)
            self.assertEqual(
                engine.call_order,
                [
                    "decide",
                    "decide",
                    "stream:fast",
                    "generate_json:strong",
                    "stream:utility",
                ],
            )
            utility_request = next(
                req for req in engine.stream_requests if req.tier == "utility"
            )
            self.assertIn("幽鬼（天辉，绿血条）", utility_request.text)

            identity = session.match_state.get_field("player_identity")
            assert identity is not None
            self.assertEqual(identity.value, "幽鬼（天辉，绿血条）")
            self.assertIs(identity.source, StateSource.BOOTSTRAP)
            self.assertIsNone(session.match_state.get_field("uncertain_field"))

            # Lower-priority sources (VISION / DECISION / OCR) cannot overwrite BOOTSTRAP!
            self.assertFalse(
                session.match_state.set_field(
                    "player_identity",
                    "莱恩",
                    source=StateSource.OCR,
                    frame_sequence=3,
                    confidence=0.99,
                )
            )
            self.assertEqual(
                session.match_state.get_field("player_identity").value,  # type: ignore[union-attr]
                "幽鬼（天辉，绿血条）",
            )

            # Tick 3: already bootstrapped -> no second generate_json call.
            now_value = 120.0
            await session._run_one_tick()
            self.assertEqual(len(engine.bootstrap_requests), 1)

            # Explicit force=True re-bootstrap updates the anchor cleanly.
            forced_result = await session.bootstrap_match(force=True)
            self.assertIsNotNone(forced_result)
            self.assertEqual(len(engine.bootstrap_requests), 2)
            self.assertEqual(
                session.match_state.get_field("player_identity").value,  # type: ignore[union-attr]
                "幽鬼（天辉，25级成型）",
            )

            # StateUpdatedEvent carries full structured match_state for live UI updates.
            state_events = [
                event for event in collected if isinstance(event, StateUpdatedEvent)
            ]
            self.assertGreaterEqual(len(state_events), 2)
            self.assertIsNotNone(state_events[-1].match_state)
            assert state_events[-1].match_state is not None
            self.assertIn(
                "player_identity",
                state_events[-1].match_state["structured_fields"],
            )

            await session.stop()
            await consumer

    async def test_reload_profile_activates_newly_written_hud_regions(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            games_root = Path(temporary_directory)
            capture = _FakeCapture([_make_frame(1)])
            engine = _BootstrapCapableWatchEngine(decisions=[], bootstrap_payloads=[])
            session = WatchSession(
                capture,
                engine,
                SessionConfig(game_name="The Bazaar", games_directory=games_root),
            )
            self.assertFalse(session.profile.has_hud_regions)
            self.assertIsNone(session._hud_ocr_runtime)

            save_hud_regions_json(
                games_root / "the-bazaar" / "hud_regions.json",
                game_slug="the-bazaar",
                regions=[
                    HudRegionSpec(
                        field_name="hp",
                        label="血量",
                        normalized_box=(0.45, 0.72, 0.54, 0.78),
                        extraction_regex=r"\d+",
                        value_type="int",
                    )
                ],
            )
            reloaded = session.reload_profile()
            self.assertTrue(reloaded.has_hud_regions)
            self.assertEqual(len(reloaded.hud_regions), 1)
            self.assertIsNotNone(session._hud_ocr_runtime)
            await session.stop()


if __name__ == "__main__":
    unittest.main()
