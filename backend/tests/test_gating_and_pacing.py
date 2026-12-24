"""Offline unit tests for Step 9c gating, 4-route cascade, pacing presets, and video escalation."""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from collections.abc import AsyncIterator, Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np

from app.capture.base import CapturedFrame, CaptureError, ClipResult, EncodedFrame
from app.encode import encode_jpeg
from app.engines.base import (
    EngineEvent,
    EngineRequest,
    ReplyDone,
    ReplyResult,
    TextDelta,
)
from app.session import (
    PACING_PRESETS,
    DecisionEvent,
    DecisionOutcome,
    FrameMotionGate,
    ModelRoute,
    PacingMode,
    ReplyCompletedEvent,
    ReplyStartedEvent,
    SessionConfig,
    SessionEvent,
    StateUpdatedEvent,
    TickSkippedEvent,
    VideoEscalationMode,
    WatchSession,
    resolve_effective_route,
    should_update_match_notes,
)
from app.state import infer_default_pacing, load_game_profile, resolve_pacing_mode


def _solid_frame(
    sequence: int,
    bgr_color: tuple[int, int, int],
    *,
    captured_at: float | None = None,
) -> CapturedFrame:
    image_bgr = np.full((72, 128, 3), bgr_color, dtype=np.uint8)
    timestamp = float(sequence) if captured_at is None else captured_at
    return CapturedFrame(
        image_bgr=image_bgr,
        width=128,
        height=72,
        sequence=sequence,
        captured_at=timestamp,
        wgc_timespan=int(timestamp * 10_000_000),
    )


def _decision_outcome(
    *,
    gameplay_active: bool = True,
    notable_event: bool = True,
    needs_state_update: bool = False,
    needs_state_update_confidence: float = 0.85,
    model_route: ModelRoute = ModelRoute.STRONG_ADVICE,
    model_route_confidence: float = 0.90,
    needs_video: bool = False,
    needs_video_confidence: float = 0.90,
    used_decision_api: bool = True,
) -> DecisionOutcome:
    return DecisionOutcome(
        gameplay_active=gameplay_active,
        gameplay_active_confidence=0.98,
        notable_event=notable_event,
        notable_event_confidence=0.90,
        needs_state_update=needs_state_update,
        needs_state_update_confidence=needs_state_update_confidence,
        model_route=model_route,
        model_route_confidence=model_route_confidence,
        needs_video=needs_video,
        needs_video_confidence=needs_video_confidence,
        latency_seconds=0.45,
        input_tokens=900,
        image_tokens=527,
        used_decision_api=used_decision_api,
    )


class _EscalationCaptureSource:
    """Offline ``CaptureSource`` supporting scripted frames, ``recent_frames``, and ``recent_mp4``."""

    def __init__(
        self,
        frames: Sequence[CapturedFrame],
        *,
        recent_frames_list: Sequence[EncodedFrame] = (),
        clip_result: ClipResult | None = None,
        recent_frames_error: Exception | None = None,
        recent_mp4_error: Exception | None = None,
    ) -> None:
        self._frames = list(frames)
        self._index = 0
        self._recent_frames = list(recent_frames_list)
        self._clip_result = clip_result
        self._recent_frames_error = recent_frames_error
        self._recent_mp4_error = recent_mp4_error
        self._is_alive = False
        self._window_closed = False
        self.recent_frames_calls: list[float] = []
        self.recent_mp4_calls: list[float] = []

    @property
    def is_alive(self) -> bool:
        return self._is_alive

    @property
    def window_closed(self) -> bool:
        return self._window_closed

    async def start(self) -> None:
        self._is_alive = True

    async def stop(self) -> None:
        self._is_alive = False

    def latest_frame(self) -> CapturedFrame | None:
        if self._index < len(self._frames):
            frame = self._frames[self._index]
            self._index += 1
            return frame
        self._window_closed = True
        return self._frames[-1] if self._frames else None

    async def recent_frames(self, seconds: float) -> list[EncodedFrame]:
        self.recent_frames_calls.append(seconds)
        if self._recent_frames_error is not None:
            raise self._recent_frames_error
        return list(self._recent_frames)

    async def recent_mp4(self, seconds: float) -> ClipResult:
        self.recent_mp4_calls.append(seconds)
        if self._recent_mp4_error is not None:
            raise self._recent_mp4_error
        if self._clip_result is None:
            raise CaptureError("No clip available")
        return self._clip_result


class _RecordingDecisionEngine:
    """Offline engine implementing ``Engine`` + ``DecisionCapable`` for Step 9c tests."""

    def __init__(self, decisions: Sequence[dict[str, Any]]) -> None:
        self._decisions = list(decisions)
        self.decide_calls = 0
        self.stream_requests: list[EngineRequest] = []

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
        self.decide_calls += 1
        if self._decisions:
            return self._decisions.pop(0)
        return {
            "answers": {
                "gameplay_active": {"noul": 0.99},
                "notable_event": {"noul": 0.10},
                "needs_state_update": {"noul": 0.10},
                "model_route": {"choice": "none_silent", "confidence": 0.95},
                "needs_video": {"noul": 0.10},
            },
            "latency_seconds": 0.35,
            "input_tokens": 800,
            "image_tokens": 527,
        }

    async def stream(self, request: EngineRequest) -> AsyncIterator[EngineEvent]:
        self.stream_requests.append(request)
        reply_text = (
            "- 阶段：测试\n- 资产：测试\n- 转折：测试"
            if request.tier == "utility"
            else f"回复-{request.tier}"
        )
        yield TextDelta(text=reply_text)
        yield ReplyDone(
            result=ReplyResult(
                text=reply_text,
                model=f"fake-{request.tier}",
                ttft_s=0.1,
                total_s=0.2,
                input_tokens=500,
                output_tokens=20,
                reasoning_tokens=0,
            )
        )

    async def aclose(self) -> None:
        pass


def _raw_decision(
    *,
    model_route: str,
    model_route_confidence: float = 0.90,
    notable_event: float = 0.92,
    needs_state_update: float = 0.10,
    needs_video: float = 0.10,
) -> dict[str, Any]:
    return {
        "answers": {
            "gameplay_active": {"noul": 0.99},
            "notable_event": {"noul": notable_event},
            "needs_state_update": {"noul": needs_state_update},
            "model_route": {
                "choice": model_route,
                "confidence": model_route_confidence,
            },
            "needs_video": {"noul": needs_video},
        },
        "latency_seconds": 0.40,
        "input_tokens": 820,
        "image_tokens": 527,
    }


class TestPacingModeAndProfileJson(unittest.TestCase):
    def test_slug_inference_profile_json_override_and_malformed_fallback(self) -> None:
        self.assertIs(infer_default_pacing("Dota 2"), PacingMode.FAST)
        self.assertIs(infer_default_pacing("Counter-Strike 2"), PacingMode.FAST)
        self.assertIs(infer_default_pacing("The Bazaar"), PacingMode.STRATEGY)
        self.assertIs(infer_default_pacing("Hearthstone"), PacingMode.STRATEGY)
        self.assertIs(infer_default_pacing("Some Indie Game"), PacingMode.BALANCED)

        with tempfile.TemporaryDirectory() as temporary_directory:
            games_root = Path(temporary_directory)
            dota_dir = games_root / "dota-2"
            dota_dir.mkdir()
            (dota_dir / "profile.json").write_text(
                json.dumps(
                    {
                        "pacing": "strategy",
                        "tuning": {
                            "strong_route_min_confidence": 0.28,
                            "min_strong_reply_interval_seconds": 50.0,
                            "max_notes_chars": 300,
                        },
                    }
                ),
                encoding="utf-8",
            )
            profile = load_game_profile("Dota 2", games_directory=games_root)
            self.assertTrue(profile.has_custom_profile)
            self.assertIs(profile.pacing, PacingMode.STRATEGY)
            self.assertIs(resolve_pacing_mode("auto", profile), PacingMode.STRATEGY)
            self.assertIs(resolve_pacing_mode("fast", profile), PacingMode.FAST)
            self.assertEqual(
                profile.tuning_overrides_dict,
                {
                    "max_notes_chars": 300,
                    "min_strong_reply_interval_seconds": 50.0,
                    "strong_route_min_confidence": 0.28,
                },
            )

            # Malformed JSON or unknown pacing string falls back cleanly.
            broken_dir = games_root / "broken-game"
            broken_dir.mkdir()
            (broken_dir / "profile.json").write_text("{not valid json", encoding="utf-8")
            broken_profile = load_game_profile("Broken Game", games_directory=games_root)
            self.assertFalse(broken_profile.has_custom_profile)
            self.assertIsNone(broken_profile.pacing)
            self.assertIs(resolve_pacing_mode("auto", broken_profile), PacingMode.BALANCED)

    def test_session_config_for_pacing_populates_preset_and_accepts_overrides(self) -> None:
        fast_config = SessionConfig.for_pacing(PacingMode.FAST, game_name="dota-2")
        self.assertIs(fast_config.pacing_mode, PacingMode.FAST)
        self.assertEqual(
            fast_config.min_strong_reply_interval_seconds,
            PACING_PRESETS[PacingMode.FAST].min_strong_reply_interval_seconds,
        )
        self.assertEqual(fast_config.max_notes_chars, 260)

        custom = SessionConfig.for_pacing(
            "strategy",
            min_reply_interval_seconds=7.5,
            video_escalation_mode="mp4",
        )
        self.assertIs(custom.pacing_mode, PacingMode.STRATEGY)
        self.assertEqual(custom.min_reply_interval_seconds, 7.5)
        self.assertIs(custom.video_escalation_mode, VideoEscalationMode.MP4)


class TestFrameMotionGate(unittest.TestCase):
    def test_first_frame_low_motion_cumulative_drift_heartbeat_and_reset(self) -> None:
        gate = FrameMotionGate(
            pixel_delta_threshold=12,
            min_changed_pixel_ratio=0.025,
            max_motion_skip_seconds=30.0,
        )
        base = np.full((72, 128, 3), 80, dtype=np.uint8)

        # First frame always passes.
        first = gate.evaluate(base, now_monotonic=100.0)
        self.assertTrue(first.should_evaluate)
        self.assertEqual(first.reason, "first_frame")

        # Identical frame 5s later is skipped.
        identical = gate.evaluate(base.copy(), now_monotonic=105.0)
        self.assertFalse(identical.should_evaluate)
        self.assertEqual(identical.reason, "low_motion")
        self.assertEqual(identical.changed_pixel_ratio, 0.0)

        # Tiny localized particle shimmer (~1% area) stays under 2.5% threshold.
        shimmer = base.copy()
        shimmer[0:8, 0:10] = 220
        shimmer_result = gate.evaluate(shimmer, now_monotonic=110.0)
        self.assertFalse(shimmer_result.should_evaluate)
        self.assertEqual(shimmer_result.reason, "low_motion")

        # Reference stayed pinned to t=100.0, so gradual drift (+5, +10, +15)
        # crosses pixel_delta_threshold=12 on the 3rd step instead of sneaking under.
        drift_small = np.full((72, 128, 3), 85, dtype=np.uint8)
        self.assertFalse(gate.evaluate(drift_small, now_monotonic=115.0).should_evaluate)
        drift_crossed = np.full((72, 128, 3), 96, dtype=np.uint8)
        crossed = gate.evaluate(drift_crossed, now_monotonic=120.0)
        self.assertTrue(crossed.should_evaluate)
        self.assertEqual(crossed.reason, "motion_detected")
        self.assertGreaterEqual(crossed.changed_pixel_ratio, 0.99)

        # Static screen held for >= 30s triggers heartbeat refresh.
        self.assertFalse(gate.evaluate(drift_crossed.copy(), now_monotonic=145.0).should_evaluate)
        heartbeat = gate.evaluate(drift_crossed.copy(), now_monotonic=150.0)
        self.assertTrue(heartbeat.should_evaluate)
        self.assertEqual(heartbeat.reason, "heartbeat_refresh")

        # Reset makes the immediate next frame pass even if unchanged.
        gate.reset()
        after_reset = gate.evaluate(drift_crossed.copy(), now_monotonic=151.0)
        self.assertTrue(after_reset.should_evaluate)
        self.assertEqual(after_reset.reason, "first_frame")

    def test_accepts_bgra_and_grayscale_frames(self) -> None:
        gate = FrameMotionGate()
        bgra = np.full((36, 64, 4), 100, dtype=np.uint8)
        gray = np.full((36, 64), 150, dtype=np.uint8)
        self.assertTrue(gate.evaluate(bgra, now_monotonic=1.0).should_evaluate)
        self.assertTrue(gate.evaluate(gray, now_monotonic=2.0).should_evaluate)


class TestFourRouteCascadeAndNotesGate(unittest.TestCase):
    def test_four_route_confidence_and_cooldown_cascade(self) -> None:
        fast_config = SessionConfig.for_pacing(
            PacingMode.FAST,
            strong_route_min_confidence=0.84,
            tactical_route_min_confidence=0.70,
            fast_route_min_confidence=0.56,
        )

        # High confidence strong_advice passes directly to STRONG_ADVICE.
        approved_strong = resolve_effective_route(
            _decision_outcome(model_route=ModelRoute.STRONG_ADVICE, model_route_confidence=0.90),
            config=fast_config,
            last_reply_age_seconds=None,
            last_tactical_reply_age_seconds=None,
            last_strong_reply_age_seconds=None,
        )
        self.assertIs(approved_strong.effective_route, ModelRoute.STRONG_ADVICE)
        self.assertFalse(approved_strong.was_downgraded)
        self.assertEqual(approved_strong.reason, "approved")

        # Confidence 0.74 (< 0.84, >= 0.70) downgrades 1 step -> TACTICAL_ADVICE (Helium).
        one_step = resolve_effective_route(
            _decision_outcome(model_route=ModelRoute.STRONG_ADVICE, model_route_confidence=0.74),
            config=fast_config,
            last_reply_age_seconds=30.0,
            last_tactical_reply_age_seconds=80.0,
            last_strong_reply_age_seconds=120.0,
        )
        self.assertIs(one_step.effective_route, ModelRoute.TACTICAL_ADVICE)
        self.assertTrue(one_step.was_downgraded)
        self.assertEqual(one_step.reason, "downgraded_strong_confidence")

        # Confidence 0.62 (< 0.84 and < 0.70, >= 0.56) cascades 2 steps -> FAST_COMPANION.
        two_steps = resolve_effective_route(
            _decision_outcome(model_route=ModelRoute.STRONG_ADVICE, model_route_confidence=0.62),
            config=fast_config,
            last_reply_age_seconds=30.0,
            last_tactical_reply_age_seconds=80.0,
            last_strong_reply_age_seconds=120.0,
        )
        self.assertIs(two_steps.effective_route, ModelRoute.FAST_COMPANION)
        self.assertTrue(two_steps.was_downgraded)

        # Confidence 0.42 (< 0.56) is silenced completely.
        silenced = resolve_effective_route(
            _decision_outcome(model_route=ModelRoute.STRONG_ADVICE, model_route_confidence=0.42),
            config=fast_config,
            last_reply_age_seconds=30.0,
            last_tactical_reply_age_seconds=80.0,
            last_strong_reply_age_seconds=120.0,
        )
        self.assertIs(silenced.effective_route, ModelRoute.NONE_SILENT)
        self.assertEqual(silenced.reason, "low_fast_confidence")

        # Strong cooldown active (40s < 90s) -> downgrades to TACTICAL_ADVICE.
        strong_cd = resolve_effective_route(
            _decision_outcome(model_route=ModelRoute.STRONG_ADVICE, model_route_confidence=0.92),
            config=fast_config,
            last_reply_age_seconds=40.0,
            last_tactical_reply_age_seconds=None,
            last_strong_reply_age_seconds=40.0,
        )
        self.assertIs(strong_cd.effective_route, ModelRoute.TACTICAL_ADVICE)
        self.assertTrue(strong_cd.was_downgraded)
        self.assertEqual(strong_cd.reason, "downgraded_strong_cooldown")

        # Both strong (40s < 90s) and tactical (20s < 35s) cooldowns active -> FAST_COMPANION.
        both_cd = resolve_effective_route(
            _decision_outcome(model_route=ModelRoute.STRONG_ADVICE, model_route_confidence=0.92),
            config=fast_config,
            last_reply_age_seconds=20.0,
            last_tactical_reply_age_seconds=20.0,
            last_strong_reply_age_seconds=40.0,
        )
        self.assertIs(both_cd.effective_route, ModelRoute.FAST_COMPANION)
        self.assertTrue(both_cd.was_downgraded)

        # notable_event=False blocks moderate confidence (< 0.85) but allows >= 0.85 override.
        no_notable = resolve_effective_route(
            _decision_outcome(
                notable_event=False,
                model_route=ModelRoute.FAST_COMPANION,
                model_route_confidence=0.72,
            ),
            config=fast_config,
            last_reply_age_seconds=None,
            last_tactical_reply_age_seconds=None,
            last_strong_reply_age_seconds=None,
        )
        self.assertIs(no_notable.effective_route, ModelRoute.NONE_SILENT)
        self.assertEqual(no_notable.reason, "low_notable_event")

        high_override = resolve_effective_route(
            _decision_outcome(
                notable_event=False,
                model_route=ModelRoute.FAST_COMPANION,
                model_route_confidence=0.90,
            ),
            config=fast_config,
            last_reply_age_seconds=None,
            last_tactical_reply_age_seconds=None,
            last_strong_reply_age_seconds=None,
        )
        self.assertIs(high_override.effective_route, ModelRoute.FAST_COMPANION)

    def test_cumulative_four_way_probabilities_prevent_split_starvation(self) -> None:
        from app.session.prompts import parse_decision_outcome

        # Real 4-way split: strong=0.28, tactical=0.38, fast=0.24, silent=0.10.
        # In STRATEGY mode (strong>=0.32, tactical>=0.45, fast>=0.60):
        # P(strong)=0.28 < 0.32 -> downgrades to tactical;
        # P(strong+tactical)=0.66 >= 0.45 -> APPROVED as TACTICAL_ADVICE (Helium) instead of silenced!
        raw_split = {
            "answers": {
                "gameplay_active": {"noul": 0.99},
                "notable_event": {"noul": 0.90},
                "needs_state_update": {"noul": 0.20},
                "model_route": {
                    "choice": "strong_advice",
                    "confidence": 0.28,
                    "probabilities": {
                        "strong_advice": 0.28,
                        "tactical_advice": 0.38,
                        "fast_companion": 0.24,
                        "none_silent": 0.10,
                    },
                },
                "needs_video": {"noul": 0.10},
            }
        }
        outcome = parse_decision_outcome(raw_split)
        self.assertAlmostEqual(
            outcome.cumulative_route_confidence(ModelRoute.STRONG_ADVICE), 0.28
        )
        self.assertAlmostEqual(
            outcome.cumulative_route_confidence(ModelRoute.TACTICAL_ADVICE), 0.66
        )
        self.assertAlmostEqual(
            outcome.cumulative_route_confidence(ModelRoute.FAST_COMPANION), 0.90
        )

        strategy_config = SessionConfig.for_pacing(PacingMode.STRATEGY)
        resolved = resolve_effective_route(
            outcome,
            config=strategy_config,
            last_reply_age_seconds=None,
            last_tactical_reply_age_seconds=None,
            last_strong_reply_age_seconds=None,
        )
        self.assertIs(resolved.effective_route, ModelRoute.TACTICAL_ADVICE)
        self.assertTrue(resolved_strong_downgrade := resolved.was_downgraded)
        self.assertTrue(resolved_strong_downgrade)
        self.assertEqual(resolved.reason, "downgraded_strong_confidence")

        # When P(strong)=0.36 >= 0.32 in STRATEGY mode, Neon is approved cleanly.
        strong_outcome = parse_decision_outcome(
            {
                "answers": {
                    **raw_split["answers"],
                    "model_route": {
                        "choice": "strong_advice",
                        "confidence": 0.36,
                        "probabilities": {
                            "strong_advice": 0.36,
                            "tactical_advice": 0.34,
                            "fast_companion": 0.20,
                            "none_silent": 0.10,
                        },
                    },
                }
            }
        )
        resolved_strong = resolve_effective_route(
            strong_outcome,
            config=strategy_config,
            last_reply_age_seconds=None,
            last_tactical_reply_age_seconds=None,
            last_strong_reply_age_seconds=None,
        )
        self.assertIs(resolved_strong.effective_route, ModelRoute.STRONG_ADVICE)
        self.assertFalse(resolved_strong.was_downgraded)

        # In FAST mode (Dota 2): tactical=0.40 + strong=0.06 = 0.46 (< 0.50),
        # while P(speak)=0.82 (>= 0.72) -> downgrades cleanly to FAST_COMPANION.
        dota_split = parse_decision_outcome(
            {
                "answers": {
                    **raw_split["answers"],
                    "model_route": {
                        "choice": "tactical_advice",
                        "confidence": 0.40,
                        "probabilities": {
                            "strong_advice": 0.06,
                            "tactical_advice": 0.40,
                            "fast_companion": 0.36,
                            "none_silent": 0.18,
                        },
                    },
                }
            }
        )
        fast_config = SessionConfig.for_pacing(PacingMode.FAST)
        resolved_dota = resolve_effective_route(
            dota_split,
            config=fast_config,
            last_reply_age_seconds=None,
            last_tactical_reply_age_seconds=None,
            last_strong_reply_age_seconds=None,
        )
        self.assertIs(resolved_dota.effective_route, ModelRoute.FAST_COMPANION)
        self.assertTrue(resolved_dota.was_downgraded)
        self.assertEqual(resolved_dota.reason, "downgraded_tactical_confidence")

        # Plurality split rescue: silent=0.25 wins top-1? Wait: strong=0.29 + tactical=0.30 = 0.59 (>= 0.58)
        # while silent=0.31 wins plurality alone, total speak=0.73 (>= 0.72) -> rescued to TACTICAL_ADVICE.
        plurality_silent_split = parse_decision_outcome(
            {
                "answers": {
                    **raw_split["answers"],
                    "model_route": {
                        "choice": "none_silent",
                        "confidence": 0.27,
                        "probabilities": {
                            "none_silent": 0.27,
                            "tactical_advice": 0.30,
                            "strong_advice": 0.29,
                            "fast_companion": 0.14,
                        },
                    },
                }
            }
        )
        rescued = resolve_effective_route(
            plurality_silent_split,
            config=fast_config,
            last_reply_age_seconds=None,
            last_tactical_reply_age_seconds=None,
            last_strong_reply_age_seconds=None,
        )
        self.assertIs(rescued.effective_route, ModelRoute.TACTICAL_ADVICE)
        self.assertEqual(rescued.reason, "promoted_split_majority")

        # Lower advice mass (0.51 < 0.58) with total speak 0.73 (>= 0.72) now favors pure FAST_COMPANION.
        companion_favored_split = parse_decision_outcome(
            {
                "answers": {
                    **raw_split["answers"],
                    "model_route": {
                        "choice": "none_silent",
                        "confidence": 0.27,
                        "probabilities": {
                            "none_silent": 0.27,
                            "tactical_advice": 0.26,
                            "strong_advice": 0.25,
                            "fast_companion": 0.22,
                        },
                    },
                }
            }
        )
        rescued_companion = resolve_effective_route(
            companion_favored_split,
            config=fast_config,
            last_reply_age_seconds=None,
            last_tactical_reply_age_seconds=None,
            last_strong_reply_age_seconds=None,
        )
        self.assertIs(rescued_companion.effective_route, ModelRoute.FAST_COMPANION)
        self.assertEqual(rescued_companion.reason, "downgraded_tactical_confidence")

    def test_state_update_confidence_and_rate_limit(self) -> None:
        config = SessionConfig.for_pacing(PacingMode.FAST)
        # Empty notes always initialize immediately even if needs_state_update=False.
        self.assertTrue(
            should_update_match_notes(
                _decision_outcome(needs_state_update=False),
                config=config,
                has_existing_notes=False,
                last_state_update_age_seconds=None,
            )
        )
        # Low confidence blocked once notes exist.
        self.assertFalse(
            should_update_match_notes(
                _decision_outcome(needs_state_update=True, needs_state_update_confidence=0.60),
                config=config,
                has_existing_notes=True,
                last_state_update_age_seconds=100.0,
            )
        )
        # Cooldown (< 45s) blocked once notes exist.
        self.assertFalse(
            should_update_match_notes(
                _decision_outcome(needs_state_update=True, needs_state_update_confidence=0.90),
                config=config,
                has_existing_notes=True,
                last_state_update_age_seconds=20.0,
            )
        )
        # High confidence + elapsed interval allowed.
        self.assertTrue(
            should_update_match_notes(
                _decision_outcome(needs_state_update=True, needs_state_update_confidence=0.90),
                config=config,
                has_existing_notes=True,
                last_state_update_age_seconds=50.0,
            )
        )


class TestWatchSessionStep9cEndToEnd(unittest.IsolatedAsyncioTestCase):
    async def test_l0_motion_gate_skips_identical_frames_before_decision_api(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            capture = _EscalationCaptureSource(
                [
                    _solid_frame(1, (60, 60, 60)),
                    _solid_frame(2, (60, 60, 60)),  # static -> skipped by L0
                    _solid_frame(3, (60, 60, 60)),  # static -> skipped by L0
                    _solid_frame(4, (180, 180, 180)),  # big change -> evaluated
                ]
            )
            engine = _RecordingDecisionEngine(
                [
                    _raw_decision(model_route="none_silent"),
                    _raw_decision(model_route="none_silent"),
                ]
            )
            session = WatchSession(
                capture,
                engine,
                SessionConfig(
                    games_directory=Path(temporary_directory),
                    interval_seconds=0.005,
                    enable_state_updates=False,
                    max_motion_skip_seconds=60.0,
                ),
            )
            events: list[SessionEvent] = []

            async def collect() -> None:
                async for event in session.events():
                    events.append(event)

            collector = asyncio.create_task(collect())
            await asyncio.sleep(0)
            await session.start()
            await asyncio.wait_for(collector, timeout=2.0)

            self.assertEqual(engine.decide_calls, 2)
            motion_skips = [
                event
                for event in events
                if isinstance(event, TickSkippedEvent) and event.reason == "low_motion"
            ]
            self.assertEqual([event.frame_sequence for event in motion_skips], [2, 3])
            snapshot = session.snapshot()
            self.assertEqual(snapshot.motion_ticks_skipped, 2)
            self.assertEqual(snapshot.decisions_made, 2)

    async def test_cascade_downgrade_per_tier_cooldowns_and_state_rate_limit(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            capture = _EscalationCaptureSource(
                [
                    _solid_frame(1, (30, 30, 30)),
                    _solid_frame(2, (110, 110, 110)),
                    _solid_frame(3, (200, 200, 200)),
                ]
            )
            engine = _RecordingDecisionEngine(
                [
                    # Tick 1: strong_advice(0.92) -> fires strong + initializes notes.
                    _raw_decision(
                        model_route="strong_advice",
                        model_route_confidence=0.92,
                        needs_state_update=0.95,
                    ),
                    # Tick 2: strong_advice(0.92) during 60s strong cooldown -> downgrades to medium;
                    # state update blocked by 60s state cooldown.
                    _raw_decision(
                        model_route="strong_advice",
                        model_route_confidence=0.92,
                        needs_state_update=0.95,
                    ),
                    # Tick 3: strong_advice(0.92) while strong + tactical cooldowns active -> fast!
                    _raw_decision(
                        model_route="strong_advice",
                        model_route_confidence=0.92,
                        needs_state_update=0.95,
                    ),
                ]
            )
            config = SessionConfig(
                game_name="Dota 2",
                games_directory=Path(temporary_directory),
                interval_seconds=0.005,
                min_reply_interval_seconds=0.0,
                min_tactical_reply_interval_seconds=60.0,
                min_strong_reply_interval_seconds=60.0,
                min_state_update_interval_seconds=60.0,
            )
            session = WatchSession(capture, engine, config)
            events: list[SessionEvent] = []

            async def collect() -> None:
                async for event in session.events():
                    events.append(event)

            collector = asyncio.create_task(collect())
            await asyncio.sleep(0)
            await session.start()
            await asyncio.wait_for(collector, timeout=2.0)

            started = [e for e in events if isinstance(e, ReplyStartedEvent)]
            self.assertEqual(
                [(e.route, e.tier) for e in started],
                [
                    (ModelRoute.STRONG_ADVICE, "strong"),
                    (ModelRoute.TACTICAL_ADVICE, "medium"),
                    (ModelRoute.FAST_COMPANION, "fast"),
                ],
            )
            decision_events = [e for e in events if isinstance(e, DecisionEvent)]
            self.assertEqual(
                decision_events[1].effective_route, ModelRoute.TACTICAL_ADVICE
            )
            self.assertEqual(
                decision_events[1].route_reason, "downgraded_strong_cooldown"
            )
            state_events = [e for e in events if isinstance(e, StateUpdatedEvent)]
            self.assertEqual(len(state_events), 1)
            snapshot = session.snapshot()
            self.assertEqual(snapshot.routes_downgraded, 2)
            self.assertEqual(snapshot.state_updates_completed, 1)

    async def test_dual_frame_and_mp4_video_escalation_and_fallback(self) -> None:
        prior_jpeg = encode_jpeg(np.full((32, 48, 3), 20, dtype=np.uint8))

        with tempfile.TemporaryDirectory() as temporary_directory:
            # Case A: DUAL_FRAME attaches [prior_jpeg, current_jpeg] + temporal note.
            capture_dual = _EscalationCaptureSource(
                [_solid_frame(10, (180, 180, 180), captured_at=20.0)],
                recent_frames_list=[
                    EncodedFrame(
                        jpeg_bytes=prior_jpeg,
                        width=48,
                        height=32,
                        captured_at=14.8,
                        wgc_timespan=148_000_000,
                    )
                ],
            )
            engine_dual = _RecordingDecisionEngine(
                [_raw_decision(model_route="fast_companion", needs_video=0.92)]
            )
            session_dual = WatchSession(
                capture_dual,
                engine_dual,
                SessionConfig(
                    games_directory=Path(temporary_directory),
                    interval_seconds=0.005,
                    enable_state_updates=False,
                    video_escalation_mode=VideoEscalationMode.DUAL_FRAME,
                ),
            )
            await session_dual.start()
            async for _ in session_dual.events():
                pass

            self.assertEqual(len(engine_dual.stream_requests), 1)
            dual_request = engine_dual.stream_requests[0]
            self.assertEqual(len(dual_request.images), 2)
            self.assertEqual(dual_request.images[0], prior_jpeg)
            self.assertEqual(dual_request.mime_type, "image/jpeg")
            self.assertIn("5.2s ago", dual_request.text)
            self.assertEqual(session_dual.snapshot().video_escalations, 1)

            # Case B: MP4 mode attaches [mp4_bytes] with video/mp4 MIME type.
            fake_mp4 = b"\x00\x00\x00\x18ftypmp42fake"
            capture_mp4 = _EscalationCaptureSource(
                [_solid_frame(11, (190, 190, 190), captured_at=25.0)],
                clip_result=ClipResult(
                    mp4_bytes=fake_mp4,
                    duration_seconds=5.5,
                    frame_count=12,
                    width=1280,
                    height=720,
                    fps=2.0,
                ),
            )
            engine_mp4 = _RecordingDecisionEngine(
                [_raw_decision(model_route="fast_companion", needs_video=0.95)]
            )
            session_mp4 = WatchSession(
                capture_mp4,
                engine_mp4,
                SessionConfig(
                    games_directory=Path(temporary_directory),
                    interval_seconds=0.005,
                    enable_state_updates=False,
                    video_escalation_mode=VideoEscalationMode.MP4,
                ),
            )
            await session_mp4.start()
            async for _ in session_mp4.events():
                pass

            mp4_request = engine_mp4.stream_requests[0]
            self.assertEqual(mp4_request.images, [fake_mp4])
            self.assertEqual(mp4_request.mime_type, "video/mp4")
            self.assertIn("5.5-second gameplay clip", mp4_request.text)
            self.assertEqual(session_mp4.snapshot().video_escalations, 1)

            # Case C: CaptureError during escalation degrades silently to single JPEG.
            capture_fail = _EscalationCaptureSource(
                [_solid_frame(12, (200, 200, 200), captured_at=30.0)],
                recent_frames_error=CaptureError("ring buffer empty"),
            )
            engine_fail = _RecordingDecisionEngine(
                [_raw_decision(model_route="fast_companion", needs_video=0.95)]
            )
            session_fail = WatchSession(
                capture_fail,
                engine_fail,
                SessionConfig(
                    games_directory=Path(temporary_directory),
                    interval_seconds=0.005,
                    enable_state_updates=False,
                    video_escalation_mode=VideoEscalationMode.DUAL_FRAME,
                ),
            )
            await session_fail.start()
            async for _ in session_fail.events():
                pass

            fallback_request = engine_fail.stream_requests[0]
            self.assertEqual(len(fallback_request.images), 1)
            self.assertEqual(fallback_request.mime_type, "image/jpeg")
            self.assertEqual(session_fail.snapshot().video_escalations, 0)
            self.assertEqual(session_fail.snapshot().errors_count, 0)

            # Case D: Thinking coach routes (TACTICAL_ADVICE) stay single-frame by default
            # (video_escalation_fast_only=True) to prevent dual-frame thinking spikes.
            capture_tactical = _EscalationCaptureSource(
                [_solid_frame(13, (210, 210, 210), captured_at=40.0)],
                recent_frames_list=[
                    EncodedFrame(
                        jpeg_bytes=prior_jpeg,
                        width=48,
                        height=32,
                        captured_at=35.0,
                        wgc_timespan=35_000_000,
                    )
                ],
            )
            engine_tactical = _RecordingDecisionEngine(
                [
                    _raw_decision(
                        model_route="tactical_advice",
                        model_route_confidence=0.85,
                        needs_video=0.95,
                    )
                ]
            )
            session_tactical = WatchSession(
                capture_tactical,
                engine_tactical,
                SessionConfig(
                    games_directory=Path(temporary_directory),
                    interval_seconds=0.005,
                    enable_state_updates=False,
                    video_escalation_mode=VideoEscalationMode.DUAL_FRAME,
                ),
            )
            await session_tactical.start()
            async for _ in session_tactical.events():
                pass

            tactical_request = engine_tactical.stream_requests[0]
            self.assertEqual(len(tactical_request.images), 1)
            self.assertEqual(tactical_request.mime_type, "image/jpeg")
            self.assertEqual(session_tactical.snapshot().video_escalations, 0)

    async def test_injected_monotonic_clock_drives_cooldowns_deterministically(
        self,
    ) -> None:
        current_time = 1000.0

        def virtual_clock() -> float:
            return current_time

        class _SteppingCaptureSource(_EscalationCaptureSource):
            def latest_frame(self) -> CapturedFrame | None:
                nonlocal current_time
                frame = super().latest_frame()
                if frame is not None:
                    current_time = frame.captured_at
                return frame

        with tempfile.TemporaryDirectory() as temporary_directory:
            capture_source = _SteppingCaptureSource(
                [
                    _solid_frame(1, (10, 10, 10), captured_at=1000.0),
                    _solid_frame(2, (120, 120, 120), captured_at=1005.0),
                    _solid_frame(3, (230, 230, 230), captured_at=1020.0),
                ]
            )
            model_engine = _RecordingDecisionEngine(
                [
                    _raw_decision(
                        model_route="fast_companion", model_route_confidence=0.90
                    ),
                    _raw_decision(
                        model_route="fast_companion", model_route_confidence=0.90
                    ),
                    _raw_decision(
                        model_route="fast_companion", model_route_confidence=0.90
                    ),
                ]
            )
            session = WatchSession(
                capture_source,
                model_engine,
                SessionConfig.for_pacing(
                    PacingMode.FAST,
                    games_directory=Path(temporary_directory),
                    interval_seconds=0.005,
                    enable_state_updates=False,
                    min_reply_interval_seconds=16.0,
                ),
                monotonic_clock=virtual_clock,
            )

            decision_events: list[DecisionEvent] = []
            await session.start()
            async for event in session.events():
                if isinstance(event, DecisionEvent):
                    decision_events.append(event)

            # Frame 1 (t=1000s) speaks; Frame 2 (t=1005s, +5s < 16s) blocked by cooldown;
            # Frame 3 (t=1020s, +20s >= 16s) speaks again despite ~15ms real wall time.
            self.assertEqual(len(decision_events), 3)
            self.assertIs(decision_events[0].effective_route, ModelRoute.FAST_COMPANION)
            self.assertIs(decision_events[1].effective_route, ModelRoute.NONE_SILENT)
            self.assertEqual(decision_events[1].route_reason, "global_cooldown")
            self.assertIs(decision_events[2].effective_route, ModelRoute.FAST_COMPANION)
            self.assertEqual(session.snapshot().replies_completed, 2)


if __name__ == "__main__":
    unittest.main()
