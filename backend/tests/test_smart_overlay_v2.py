"""Offline unit tests for Smart Overlay 2.0 (Cursor Window, Policies, OverlayDirector)."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any

import numpy as np

from app.agent.base import AgentRunRequest, ToolActivityEvent
from app.agent.router import (
    has_crosshair_intent,
    has_deictic_cursor_intent,
    has_overlay_correction_intent,
)
from app.api.controller import SessionController
from app.capture.base import CapturedFrame
from app.config import Settings
from app.engines.base import ReplyDone, ReplyResult, TextDelta
from app.overlay.cursor_tracker import (
    CursorSample,
    PttCursorSampler,
    analyze_cursor_trajectory,
    build_smart_cursor_bundle,
    is_center_locked_camera_cursor,
)
from app.overlay.director import (
    DEFAULT_PLAYBOOK_COMPLETE_HOLD_SECONDS,
    OverlayDirector,
)
from app.overlay.schemas import (
    CountdownTimerEntry,
    CountdownTimersCardPayload,
    GuidedOverlayPlaybook,
    GuidedPlaybookStepSpec,
    ItemRecommendationCardPayload,
    OverlayPlaybookStepProgress,
    OverlayScenePayload,
    RecommendedItemEntry,
    SpatialAnnotation,
    SpatialTextOverlay,
    TranslatedTextLine,
    infer_overlay_persistence_policy,
)
from app.voice.base import RecordedAudio, TranscriptionResult


def _solid_bgr_frame(
    *,
    sequence: int,
    bgr_color: tuple[int, int, int],
    width: int = 320,
    height: int = 180,
) -> CapturedFrame:
    image = np.empty((height, width, 3), dtype=np.uint8)
    image[:, :] = bgr_color
    return CapturedFrame(
        image_bgr=image,
        width=width,
        height=height,
        sequence=sequence,
        captured_at=float(sequence),
        wgc_timespan=sequence * 1_000_000,
    )


class _FakeChoiceAnswer:
    def __init__(self, choice: str, confidence: float) -> None:
        self.choice = choice
        self.confidence = confidence


class _FakeDecisionResult:
    def __init__(self, question_name: str, choice: str, confidence: float) -> None:
        self.answers = {question_name: _FakeChoiceAnswer(choice, confidence)}
        self.total_s = 0.05


class _FakeGroundingEngine:
    def __init__(self, box_2d: list[int]) -> None:
        self._box_2d = box_2d
        self.calls: list[dict[str, Any]] = []

    async def generate_json(self, request: Any, **_kwargs: Any) -> ReplyResult:
        self.calls.append({"text": request.text, "tier": request.tier})
        payload = {
            "annotations": [
                {
                    "label": "target",
                    "box_2d": self._box_2d,
                    "style": "pointer_arrow",
                }
            ]
        }
        return ReplyResult(
            text=json.dumps(payload, ensure_ascii=False),
            model="fake-grounder",
            ttft_s=0.05,
            total_s=0.05,
            input_tokens=10,
            output_tokens=10,
            reasoning_tokens=0,
        )

    async def stream(self, request: Any):
        reply = await self.generate_json(request)
        yield TextDelta(text=reply.text)
        yield ReplyDone(result=reply)

    async def aclose(self) -> None:
        pass


class _FakeCaptureSource:
    def __init__(self, frame: CapturedFrame) -> None:
        self.current_frame = frame
        self.stopped = False

    @property
    def is_alive(self) -> bool:
        return not self.stopped

    @property
    def window_closed(self) -> bool:
        return False

    async def start(self) -> None:
        pass

    async def stop(self) -> None:
        self.stopped = True

    def latest_frame(self) -> CapturedFrame | None:
        return self.current_frame

    async def recent_frames(self, _seconds: float):
        return []

    async def recent_mp4(self, _seconds: float):
        raise NotImplementedError

    def is_window_closed(self) -> bool:
        return False

    def wait_window_closed(self):
        return asyncio.Future()

    def stats(self) -> dict[str, Any]:
        return {}


class _FakeRecorder:
    def __init__(self) -> None:
        self._recording = False

    @property
    def is_recording(self) -> bool:
        return self._recording

    def start(self, **_kwargs: Any) -> str:
        self._recording = True
        return "Fake Mic"

    def stop(self) -> RecordedAudio:
        self._recording = False
        return RecordedAudio(
            wav_bytes=b"RIFF0000WAVEfmt ",
            duration_seconds=1.1,
            sample_rate_hz=16000,
            channels=1,
            rms_level=0.2,
            peak_level=0.5,
            device_name="Fake Mic",
        )

    def cancel(self) -> bool:
        was_recording = self._recording
        self._recording = False
        return was_recording

    def close(self) -> None:
        self._recording = False


class _FakeSttProvider:
    def __init__(self, transcript: str, delay_seconds: float = 0.08) -> None:
        self._transcript = transcript
        self._delay_seconds = delay_seconds

    async def transcribe(self, _request: Any) -> TranscriptionResult:
        await asyncio.sleep(self._delay_seconds)
        return TranscriptionResult(
            text=self._transcript,
            provider="gemini",
            model="gemini-3.5-transcribe",
            latency_seconds=self._delay_seconds,
        )

    async def aclose(self) -> None:
        pass


class _RecordingAgentBackend:
    def __init__(self, captured_requests: list[AgentRunRequest]) -> None:
        self._captured_requests = captured_requests

    async def stream(self, request: AgentRunRequest):
        self._captured_requests.append(request)
        yield TextDelta(text="That item is Black King Bar.")
        yield ReplyDone(
            result=ReplyResult(
                text="That item is Black King Bar.",
                model="gemini-4-helium",
                ttft_s=0.05,
                total_s=0.1,
                input_tokens=20,
                output_tokens=10,
                reasoning_tokens=0,
            )
        )

    async def aclose(self) -> None:
        pass


class TestOverlayLazyImport(unittest.TestCase):
    def test_import_app_overlay_loads_no_heavy_native_or_fastapi_modules(self) -> None:
        backend_dir = Path(__file__).resolve().parents[1]
        script = (
            "import sys, app.overlay; "
            "forbidden = ['fastapi', 'starlette', 'uvicorn', 'cv2', 'numpy']; "
            "loaded = [name for name in forbidden if name in sys.modules]; "
            "assert not loaded, f'Unexpected eager imports: {loaded}'; "
            "print('OK')"
        )
        completed = subprocess.run(
            [sys.executable, "-c", script],
            cwd=str(backend_dir),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, msg=completed.stderr or completed.stdout)
        self.assertEqual(completed.stdout.strip(), "OK")


class TestSmartCursorTracking(unittest.TestCase):
    def test_analyze_cursor_trajectory_handles_empty_single_multi_and_lasso(self) -> None:
        empty = analyze_cursor_trajectory(())
        self.assertEqual(empty.gesture_kind, "none")
        self.assertEqual(empty.dwell_targets, ())

        single = analyze_cursor_trajectory(
            (CursorSample(monotonic_seconds=1.0, normalized_x=0.4, normalized_y=0.6, frame_sequence=5),)
        )
        self.assertEqual(single.gesture_kind, "single_dwell")
        self.assertEqual(len(single.dwell_targets), 1)
        self.assertEqual(single.dwell_targets[0].point_yx, (600, 400))

        # Two distinct hovers (comparing two shop items).
        multi_samples = [
            CursorSample(0.00, 0.25, 0.30, 10),
            CursorSample(0.10, 0.252, 0.302, 10),
            CursorSample(0.22, 0.248, 0.299, 10),
            CursorSample(0.32, 0.50, 0.40, 11),
            CursorSample(0.45, 0.72, 0.60, 12),
            CursorSample(0.58, 0.721, 0.602, 12),
            CursorSample(0.72, 0.719, 0.598, 12),
        ]
        multi = analyze_cursor_trajectory(multi_samples)
        self.assertEqual(multi.gesture_kind, "multi_dwell")
        self.assertEqual(len(multi.dwell_targets), 2)
        self.assertEqual(multi.dwell_targets[0].target_index, 1)
        self.assertEqual(multi.dwell_targets[1].target_index, 2)
        self.assertLess(multi.dwell_targets[0].normalized_x, multi.dwell_targets[1].normalized_x)

        # Continuous circular lasso gesture with no dwell pause.
        angles = np.linspace(0.0, 2.0 * np.pi, num=16)
        lasso_samples = [
            CursorSample(
                monotonic_seconds=index * 0.06,
                normalized_x=float(0.50 + 0.12 * np.cos(angle)),
                normalized_y=float(0.50 + 0.12 * np.sin(angle)),
                frame_sequence=20,
            )
            for index, angle in enumerate(angles)
        ]
        lasso = analyze_cursor_trajectory(lasso_samples)
        self.assertEqual(lasso.gesture_kind, "region_lasso")
        self.assertIsNotNone(lasso.lasso_box_2d)

    def test_build_smart_cursor_bundle_preserves_source_frame_and_attaches_roi_crops(self) -> None:
        frame = _solid_bgr_frame(sequence=7, bgr_color=(40, 80, 120), width=640, height=360)
        original_snapshot = frame.image_bgr.copy()
        gesture = analyze_cursor_trajectory(
            (
                CursorSample(0.0, 0.30, 0.40, 7),
                CursorSample(0.25, 0.301, 0.401, 7),
                CursorSample(0.45, 0.75, 0.60, 7),
                CursorSample(0.75, 0.752, 0.599, 7),
            )
        )
        bundle = build_smart_cursor_bundle(
            gesture,
            keyframes_by_sequence={7: frame},
            fallback_frame=frame,
            max_side=640,
            jpeg_quality=85,
        )
        # Source frame must never be mutated with reticle lines.
        self.assertTrue(np.array_equal(frame.image_bgr, original_snapshot))
        self.assertTrue(np.array_equal(bundle.primary_frame_bgr, original_snapshot))
        # Full annotated frame + 2 zoomed 1:1 ROI crops.
        self.assertEqual(len(bundle.images_jpeg), 3)
        self.assertIn("鼠标指点上下文", bundle.prompt_context_zh)
        self.assertIn("[Smart Cursor]", bundle.prompt_context_en)


class TestOverlayPersistencePolicies(unittest.TestCase):
    def test_infer_overlay_persistence_policy_rules(self) -> None:
        translation_only = SpatialTextOverlay(
            overlay_id="tx-1",
            box_2d=(600, 100, 700, 300),
            placement="cover",
            lines=(TranslatedTextLine(text="Go Rosh"),),
        )
        self.assertEqual(
            infer_overlay_persistence_policy(None, text_overlays=(translation_only,)),
            ("ephemeral", 8),
        )

        timer_card = CountdownTimersCardPayload(
            title="Timers",
            timers=(
                CountdownTimerEntry(
                    timer_id="roshan",
                    label="Roshan",
                    duration_seconds=300,
                    started_at_epoch=1000.0,
                ),
            ),
        )
        self.assertEqual(
            infer_overlay_persistence_policy(timer_card),
            ("pinned_countdown", None),
        )

        item_card = ItemRecommendationCardPayload(
            title="Shop Buy",
            items=(RecommendedItemEntry(name="BKB"),),
        )
        self.assertEqual(
            infer_overlay_persistence_policy(item_card),
            ("reference_card", 22),
        )

        slot_annotation = SpatialAnnotation(
            annotation_id="slot-1",
            box_2d=(700, 600, 780, 680),
            label="Buy BKB",
        )
        self.assertEqual(
            infer_overlay_persistence_policy(item_card, annotations=(slot_annotation,)),
            ("scene_bound", 45),
        )

        playbook_step = OverlayPlaybookStepProgress(
            playbook_id="pb-1",
            title="Settings",
            step_index=1,
            total_steps=3,
            instruction="Open settings",
        )
        self.assertEqual(
            infer_overlay_persistence_policy(None, playbook_step=playbook_step),
            ("scene_bound", 90),
        )


class TestOverlayDirector(unittest.IsolatedAsyncioTestCase):
    async def test_scene_bound_watcher_keeps_open_then_dismisses_on_scene_change(self) -> None:
        frame_a = _solid_bgr_frame(sequence=1, bgr_color=(20, 20, 20))
        frame_b = _solid_bgr_frame(sequence=2, bgr_color=(220, 220, 220))
        current_frame = frame_a
        dismissed_reasons: list[str] = []
        decision_sequence = [
            _FakeDecisionResult("scene_relevance", "keep_showing", 0.90),
            _FakeDecisionResult("scene_relevance", "dismiss_now", 0.88),
        ]

        async def _fake_decide(**_kwargs: Any) -> _FakeDecisionResult:
            return decision_sequence.pop(0)

        with tempfile.TemporaryDirectory() as temp_dir:
            director = OverlayDirector(
                frame_provider=lambda: current_frame,
                decision_callable_provider=lambda: asyncio.sleep(0, result=_fake_decide),
                grounding_engine_provider=lambda: None,
                emit_scene_callback=lambda _scene: None,
                dismiss_callback=lambda reason: dismissed_reasons.append(reason),
                games_directory_provider=lambda: Path(temp_dir),
                language_provider=lambda: "en",
                poll_interval_seconds=0.05,
            )
            scene = OverlayScenePayload(
                reply_id=1,
                card=ItemRecommendationCardPayload(
                    title="Shop",
                    items=(RecommendedItemEntry(name="BKB"),),
                ),
                persistence_policy="scene_bound",
                auto_fade_seconds=45,
            )
            await director.watch_scene_bound(
                scene,
                initial_frame_bgr=frame_a.image_bgr,
                min_linger_seconds=0.0,
                max_duration_seconds=5.0,
                decide_cooldown_seconds=0.0,
            )
            # Trigger first scene change -> keep_showing must NOT dismiss.
            current_frame = frame_b
            await asyncio.sleep(0.16)
            self.assertEqual(dismissed_reasons, [])

            # Trigger second scene change -> dismiss_now MUST emit scene_changed.
            current_frame = _solid_bgr_frame(sequence=3, bgr_color=(15, 180, 45))
            await asyncio.sleep(0.18)
            self.assertEqual(dismissed_reasons, ["scene_changed"])
            await director.cancel_active_watcher()

    async def test_guided_playbook_advances_silently_and_completes_without_tts(self) -> None:
        frame_1 = _solid_bgr_frame(sequence=1, bgr_color=(10, 10, 10))
        frame_2 = _solid_bgr_frame(sequence=2, bgr_color=(120, 120, 120))
        frame_3 = _solid_bgr_frame(sequence=3, bgr_color=(240, 240, 240))
        current_frame = frame_1
        emitted_scenes: list[OverlayScenePayload] = []
        dismissed_reasons: list[str] = []
        grounder = _FakeGroundingEngine([200, 300, 280, 420])
        decision_results = [
            _FakeDecisionResult("playbook_transition", "advance_next_step", 0.91),
            _FakeDecisionResult("playbook_transition", "advance_next_step", 0.89),
            _FakeDecisionResult("playbook_transition", "complete_playbook", 0.92),
        ]

        async def _fake_decide(**_kwargs: Any) -> _FakeDecisionResult:
            return decision_results.pop(0)

        with tempfile.TemporaryDirectory() as temp_dir:
            director = OverlayDirector(
                frame_provider=lambda: current_frame,
                decision_callable_provider=lambda: asyncio.sleep(0, result=_fake_decide),
                grounding_engine_provider=lambda: grounder,
                emit_scene_callback=lambda scene: emitted_scenes.append(scene),
                dismiss_callback=lambda reason: dismissed_reasons.append(reason),
                games_directory_provider=lambda: Path(temp_dir),
                language_provider=lambda: "zh-CN",
                ui_settle_delay_seconds=0.0,
                complete_hold_seconds=0.05,
                poll_interval_seconds=0.05,
            )
            self.assertEqual(DEFAULT_PLAYBOOK_COMPLETE_HOLD_SECONDS, 7.0)
            playbook = GuidedOverlayPlaybook(
                playbook_id="pb-42",
                reply_id=42,
                game_slug="dota-2",
                title="开启快捷施法",
                steps=(
                    GuidedPlaybookStepSpec(
                        instruction="点击齿轮图标",
                        advance_when="打开了设置",
                        auto_locate_targets=("齿轮",),
                    ),
                    GuidedPlaybookStepSpec(
                        instruction="点击热键标签",
                        advance_when="打开了热键页",
                        auto_locate_targets=("热键",),
                    ),
                    GuidedPlaybookStepSpec(
                        instruction="勾选快捷施法",
                        advance_when="已勾选快捷施法",
                        annotations=(
                            SpatialAnnotation(
                                annotation_id="a-3",
                                box_2d=(400, 400, 460, 520),
                                label="勾选",
                            ),
                        ),
                    ),
                ),
                spoken_summary="先点齿轮，我一步步指给你。",
            )
            start_result = await director.start_playbook(
                playbook,
                initial_frame_bgr=frame_1.image_bgr,
                step_timeout_seconds=10.0,
                decide_cooldown_seconds=0.0,
            )
            self.assertTrue(start_result["ok"])
            self.assertEqual(len(emitted_scenes), 1)
            self.assertEqual(emitted_scenes[0].playbook_step.step_index, 1)

            current_frame = frame_2
            await asyncio.sleep(0.18)
            self.assertEqual(len(emitted_scenes), 2)
            self.assertEqual(emitted_scenes[1].playbook_step.step_index, 2)
            self.assertIsNone(emitted_scenes[1].spoken_summary)

            current_frame = frame_3
            await asyncio.sleep(0.18)
            self.assertEqual(len(emitted_scenes), 3)
            self.assertEqual(emitted_scenes[2].playbook_step.step_index, 3)

            # Final frame change triggers complete_playbook -> hold -> dismiss.
            current_frame = _solid_bgr_frame(sequence=4, bgr_color=(20, 200, 220))
            await asyncio.sleep(0.25)
            self.assertEqual(dismissed_reasons, ["playbook_completed"])
            await director.cancel_active_watcher()


class TestControllerPttSmartCursorWindow(unittest.IsolatedAsyncioTestCase):
    async def test_ptt_freezes_hover_frame_before_stt_delay_even_after_cursor_moves(self) -> None:
        hover_frame = _solid_bgr_frame(sequence=10, bgr_color=(50, 90, 130), width=640, height=360)
        away_frame = _solid_bgr_frame(sequence=99, bgr_color=(200, 40, 40), width=640, height=360)
        capture_source = _FakeCaptureSource(hover_frame)
        cursor_state = {"coords": (0.28, 0.72)}
        captured_requests: list[AgentRunRequest] = []
        recorder = _FakeRecorder()

        def _fake_settings() -> Settings:
            return Settings(
                _env_file=None,
                gemini_api_key="test-key",
                app_language="en",
            )

        with tempfile.TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            controller = SessionController(
                settings_loader=_fake_settings,
                capture_factory=lambda _config: capture_source,
                engine_factory=lambda _settings: _FakeGroundingEngine([100, 100, 200, 200]),
                audio_recorder_factory=lambda: recorder,
                stt_provider_factory=lambda _settings, **_kw: _FakeSttProvider(
                    "What is this item?", delay_seconds=0.12
                ),
                agent_backend_factory=lambda _settings, **_kw: _RecordingAgentBackend(
                    captured_requests
                ),
                cursor_provider=lambda: (cursor_state["coords"], 12345),
                games_directory=temp_path / "games",
                sessions_log_directory=temp_path / "sessions",
            )
            try:
                from app.api.schemas import SessionStartRequest

                await controller.start(
                    SessionStartRequest(
                        window_name="Dota 2",
                        enable_tts=False,
                        enable_session_log=False,
                        dry_run=True,
                    )
                )
                await controller.start_voice_ptt()
                await asyncio.sleep(0.24)

                # Stop PTT (freezes dwell window), then immediately yank mouse & change frame during STT.
                await controller.stop_voice_ptt()
                cursor_state["coords"] = (0.95, 0.05)
                capture_source.current_frame = away_frame

                await asyncio.sleep(0.35)
                self.assertEqual(len(captured_requests), 1)
                request = captured_requests[0]
                self.assertIn("[Smart Cursor]", request.dynamic_context)
                self.assertIn("[720, 280]", request.dynamic_context)
                self.assertNotIn("[720, 280]", request.instructions)
                # Annotated full-frame + zoomed ROI crop from the frozen hover window.
                self.assertGreaterEqual(len(request.images), 2)
            finally:
                await controller.shutdown()

    async def test_center_locked_camera_cursor_and_deictic_gating(self) -> None:
        self.assertTrue(has_deictic_cursor_intent("这个装备怎么样？"))
        self.assertTrue(has_deictic_cursor_intent("What is this item?"))
        self.assertFalse(has_deictic_cursor_intent("现在应该买什么装备？"))
        self.assertFalse(has_deictic_cursor_intent("这个时候该去打肉山吗？"))
        self.assertFalse(has_deictic_cursor_intent("这局阵容怎么出装？"))
        self.assertTrue(has_crosshair_intent("准星对着的是什么？"))
        self.assertTrue(has_crosshair_intent("What is under my crosshair?"))
        self.assertFalse(has_crosshair_intent("Where should I rotate next?"))

        center_samples = tuple(
            CursorSample(
                monotonic_seconds=index * 0.06,
                normalized_x=0.501 if index % 2 == 0 else 0.499,
                normalized_y=0.500,
                frame_sequence=10,
            )
            for index in range(6)
        )
        self.assertTrue(is_center_locked_camera_cursor(center_samples))
        self.assertEqual(analyze_cursor_trajectory(center_samples).gesture_kind, "none")
        self.assertEqual(
            analyze_cursor_trajectory(center_samples, allow_center_locked=True).gesture_kind,
            "single_dwell",
        )

        live_frame = _solid_bgr_frame(sequence=12, bgr_color=(50, 90, 130), width=640, height=360)
        capture_source = _FakeCaptureSource(live_frame)
        captured_requests: list[AgentRunRequest] = []

        def _fake_settings() -> Settings:
            return Settings(
                _env_file=None,
                gemini_api_key="test-key",
                app_language="zh-CN",
            )

        with tempfile.TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            controller = SessionController(
                settings_loader=_fake_settings,
                capture_factory=lambda _config: capture_source,
                engine_factory=lambda _settings: _FakeGroundingEngine([100, 100, 200, 200]),
                agent_backend_factory=lambda _settings, **_kw: _RecordingAgentBackend(
                    captured_requests
                ),
                cursor_provider=lambda: ((0.25, 0.70), 12345),
                games_directory=temp_path / "games",
                sessions_log_directory=temp_path / "sessions",
            )
            try:
                from app.api.schemas import ChatRequest, SessionStartRequest

                await controller.start(
                    SessionStartRequest(
                        window_name="Dota 2",
                        enable_tts=False,
                        enable_session_log=False,
                        dry_run=True,
                    )
                )
                await controller.chat(
                    ChatRequest(text="现在应该买什么装备？", mode="agent", speak_tts=False),
                    input_source="text",
                )
                self.assertEqual(len(captured_requests), 1)
                self.assertEqual(len(captured_requests[0].images), 1)
                self.assertNotIn("鼠标明确指向", captured_requests[0].dynamic_context)

                await controller.chat(
                    ChatRequest(text="这件装备怎么样？", mode="agent", speak_tts=False),
                    input_source="text",
                )
                self.assertEqual(len(captured_requests), 2)
                self.assertGreaterEqual(len(captured_requests[1].images), 2)
                self.assertIn("鼠标明确指向", captured_requests[1].dynamic_context)
                self.assertEqual(
                    captured_requests[0].instructions,
                    captured_requests[1].instructions,
                )
            finally:
                await controller.shutdown()

    async def test_early_spoken_summary_speaks_immediately_without_double_tts(self) -> None:
        from app.session.types import (
            ReplyCompletedEvent as SessionReplyCompletedEvent,
            ReplyTextDeltaEvent as SessionReplyTextDeltaEvent,
        )

        spoken_deltas: list[str] = []
        completed_calls: list[str] = []
        early_delta_seen_before_post_tool = {"seen": False}

        class _RecordingTtsConsumer:
            def __init__(self, *args: Any, on_speaking_changed: Any = None, **kwargs: Any) -> None:
                del args, kwargs
                self.is_muted = False
                self._on_speaking_changed = on_speaking_changed

            def warmup_player(self) -> None:
                pass

            def stats(self) -> Any:
                from app.tts.base import TTSStats

                return TTSStats(is_speaking=False, is_muted=self.is_muted)

            async def set_muted(self, muted: bool) -> None:
                self.is_muted = muted

            async def interrupt(self, **_kwargs: Any) -> bool:
                return False

            async def run(self, events: Any) -> None:
                async for event in events:
                    if isinstance(event, SessionReplyTextDeltaEvent):
                        spoken_deltas.append(event.text)
                    elif isinstance(event, SessionReplyCompletedEvent):
                        completed_calls.append(event.result.text)

            async def aclose(self) -> None:
                pass

        class _ToolFirstAgentBackend:
            async def stream(self, request: AgentRunRequest):
                overlay_tool = next(
                    tool for tool in request.tools if tool.name == "present_smart_overlay"
                )
                await overlay_tool.ainvoke(
                    {
                        "card_type": "tactical_quick",
                        "title": "Fight Call",
                        "bullets": [{"text": "Wait for BKB", "tone": "warning"}],
                        "spoken_summary": "先等黑皇杖再接团。",
                    }
                )
                # Give TTS loop a tick to confirm early spoken summary already arrived.
                await asyncio.sleep(0.02)
                early_delta_seen_before_post_tool["seen"] = (
                    "先等黑皇杖再接团。" in spoken_deltas
                )
                yield TextDelta(text="先等黑皇杖再接团。")
                yield ReplyDone(
                    result=ReplyResult(
                        text="先等黑皇杖再接团。",
                        model="gemini-4-helium",
                        ttft_s=0.05,
                        total_s=0.2,
                        input_tokens=20,
                        output_tokens=10,
                        reasoning_tokens=0,
                    )
                )

            async def aclose(self) -> None:
                pass

        def _fake_settings() -> Settings:
            return Settings(
                _env_file=None,
                gemini_api_key="test-key",
                openrouter_api_key="test-or-key",
                app_language="zh-CN",
            )

        with tempfile.TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            controller = SessionController(
                settings_loader=_fake_settings,
                capture_factory=lambda _config: _FakeCaptureSource(
                    _solid_bgr_frame(sequence=1, bgr_color=(30, 30, 30))
                ),
                engine_factory=lambda _settings: _FakeGroundingEngine([100, 100, 200, 200]),
                tts_consumer_factory=lambda settings, **kwargs: _RecordingTtsConsumer(
                    settings, **kwargs
                ),
                agent_backend_factory=lambda _settings, **_kw: _ToolFirstAgentBackend(),
                games_directory=temp_path / "games",
                sessions_log_directory=temp_path / "sessions",
            )
            try:
                from app.api.schemas import ChatRequest

                await controller.chat(
                    ChatRequest(text="这波能打吗？", mode="agent", speak_tts=True),
                    input_source="text",
                )
                await asyncio.sleep(0.05)
                self.assertTrue(early_delta_seen_before_post_tool["seen"])
                self.assertEqual(spoken_deltas, ["先等黑皇杖再接团。"])
                self.assertEqual(completed_calls, ["先等黑皇杖再接团。"])
            finally:
                await controller.shutdown()

    async def test_overlay_director_local_roi_gate_two_frame_and_busy_hold(self) -> None:
        base_image = np.full((180, 320, 3), 20, dtype=np.uint8)
        frame_base = CapturedFrame(
            image_bgr=base_image.copy(),
            width=320,
            height=180,
            sequence=1,
            captured_at=1.0,
            wgc_timespan=1_000_000,
        )
        # Change only the top-left corner (far outside bottom-right annotation ROI).
        outside_change_image = base_image.copy()
        outside_change_image[0:60, 0:100] = (240, 240, 240)
        frame_outside_change = CapturedFrame(
            image_bgr=outside_change_image,
            width=320,
            height=180,
            sequence=2,
            captured_at=2.0,
            wgc_timespan=2_000_000,
        )
        # Now change the annotated bottom-right ROI slot.
        inside_change_image = outside_change_image.copy()
        inside_change_image[125:175, 225:315] = (10, 230, 120)
        frame_inside_change = CapturedFrame(
            image_bgr=inside_change_image,
            width=320,
            height=180,
            sequence=3,
            captured_at=3.0,
            wgc_timespan=3_000_000,
        )

        current_frame = frame_base
        busy_flag = {"busy": True}
        decision_image_counts: list[int] = []
        dismissed_reasons: list[str] = []

        async def _fake_decide(**kwargs: Any) -> _FakeDecisionResult:
            decision_image_counts.append(len(kwargs.get("images") or ()))
            return _FakeDecisionResult("scene_relevance", "dismiss_now", 0.92)

        with tempfile.TemporaryDirectory() as temp_dir:
            director = OverlayDirector(
                frame_provider=lambda: current_frame,
                decision_callable_provider=lambda: asyncio.sleep(0, result=_fake_decide),
                grounding_engine_provider=lambda: None,
                emit_scene_callback=lambda _scene: None,
                dismiss_callback=lambda reason: dismissed_reasons.append(reason),
                games_directory_provider=lambda: Path(temp_dir),
                language_provider=lambda: "en",
                is_busy_callback=lambda: busy_flag["busy"],
                poll_interval_seconds=0.05,
            )
            scene = OverlayScenePayload(
                reply_id=10,
                annotations=(
                    SpatialAnnotation(
                        annotation_id="shop-slot",
                        box_2d=(720, 720, 960, 970),
                        label="Shop Item",
                    ),
                ),
                persistence_policy="scene_bound",
                auto_fade_seconds=45,
            )
            await director.watch_scene_bound(
                scene,
                initial_frame_bgr=frame_base.image_bgr,
                min_linger_seconds=0.0,
                max_duration_seconds=5.0,
                decide_cooldown_seconds=0.0,
            )

            # While busy, even ROI change must NOT evaluate dismissal.
            current_frame = frame_outside_change
            await asyncio.sleep(0.14)
            self.assertEqual(decision_image_counts, [])
            self.assertEqual(dismissed_reasons, [])

            # Once unbusy, motion strictly outside the annotated ROI must NOT trigger decide().
            busy_flag["busy"] = False
            await asyncio.sleep(0.14)
            self.assertEqual(decision_image_counts, [])
            self.assertEqual(dismissed_reasons, [])

            # Motion inside the annotated ROI triggers 2-frame (BEFORE, AFTER) evaluation and dismisses.
            current_frame = frame_inside_change
            await asyncio.sleep(0.18)
            self.assertEqual(decision_image_counts, [2])
            self.assertEqual(dismissed_reasons, ["scene_changed"])
            await director.cancel_active_watcher()


class TestSmartOverlayV22PrecisionAndCorrection(unittest.IsolatedAsyncioTestCase):
    async def test_zoomed_path_grounding_and_off_tab_phantom_drop(self) -> None:
        from app.overlay.scene_builder import (
            extract_grounded_boxes_with_engine,
            remap_crop_point_to_fullscreen,
            resolve_and_refine_paths_with_zoom,
        )

        # Point remap math check inside bottom-left minimap box [750, 0, 1000, 250].
        mapped = remap_crop_point_to_fullscreen((750, 0, 1000, 250), (500, 400))
        self.assertEqual(mapped, (875, 100))

        frame = np.full((720, 1280, 3), 30, dtype=np.uint8)

        # 1. Phantom box dropped when Stage 2 explicitly returns {"found": false}.
        class _PhantomDropEngine:
            def __init__(self) -> None:
                self.calls = 0

            async def generate_json(self, _request: Any, **_kwargs: Any) -> ReplyResult:
                self.calls += 1
                if self.calls == 1:
                    text = json.dumps(
                        {
                            "annotations": [
                                {
                                    "target": "幽鬼",
                                    "label": "幽鬼",
                                    "box_2d": [300, 300, 340, 340],
                                    "style": "pulse_ring",
                                    "tone": "recommend",
                                }
                            ]
                        },
                        ensure_ascii=False,
                    )
                else:
                    text = json.dumps({"found": False})
                return ReplyResult(
                    text=text,
                    model="fake-grounder",
                    ttft_s=0.01,
                    total_s=0.01,
                    input_tokens=10,
                    output_tokens=10,
                    reasoning_tokens=0,
                )

            async def stream(self, request: Any):
                reply = await self.generate_json(request)
                yield TextDelta(text=reply.text)
                yield ReplyDone(result=reply)

            async def aclose(self) -> None:
                pass

        dropped_results = await extract_grounded_boxes_with_engine(
            frame,
            ["幽鬼"],
            model_engine=_PhantomDropEngine(),
            enable_zoom_refinement=True,
        )
        self.assertEqual(dropped_results, [])

        # 2. Region hint + waypoint_targets runs 2-stage zoom grounding and strips extra keys.
        class _PathGroundEngine:
            def __init__(self) -> None:
                self.prompts: list[str] = []

            async def generate_json(self, request: Any, **_kwargs: Any) -> ReplyResult:
                self.prompts.append(request.text)
                if len(self.prompts) == 1:
                    payload = {"found": True, "box_2d": [780, 10, 990, 160]}
                else:
                    payload = {"found": True, "points": [[800, 200], [200, 800], [500, 100]]}
                return ReplyResult(
                    text=json.dumps(payload, ensure_ascii=False),
                    model="fake-grounder",
                    ttft_s=0.01,
                    total_s=0.01,
                    input_tokens=10,
                    output_tokens=10,
                    reasoning_tokens=0,
                )

            async def stream(self, request: Any):
                reply = await self.generate_json(request)
                yield TextDelta(text=reply.text)
                yield ReplyDone(result=reply)

            async def aclose(self) -> None:
                pass

        path_engine = _PathGroundEngine()
        resolved = await resolve_and_refine_paths_with_zoom(
            frame,
            [
                {
                    "path_id": "p1",
                    "region_hint": "左下角小地图",
                    "waypoint_targets": ["天辉塔", "夜魇塔", "肉山坑"],
                    "label": "路线",
                }
            ],
            model_engine=path_engine,
            previous_paths=[{"label": "路线", "points": [[920, 40], [880, 80]]}],
            user_correction_hint="没画到塔底下",
        )
        self.assertEqual(len(path_engine.prompts), 2)
        self.assertIn("上一轮", path_engine.prompts[1])
        self.assertEqual(len(resolved), 1)
        self.assertNotIn("region_hint", resolved[0])
        self.assertNotIn("waypoint_targets", resolved[0])
        self.assertEqual(len(resolved[0]["points"]), 3)
        for point_y, point_x in resolved[0]["points"]:
            self.assertGreaterEqual(point_y, 700)
            self.assertLessEqual(point_x, 260)

        # 3. With model_engine=None (IDLE), extra keys are stripped cleanly.
        stripped = await resolve_and_refine_paths_with_zoom(
            None,
            [
                {
                    "path_id": "p2",
                    "points": [[900, 50], [860, 90]],
                    "region_hint": "左下角小地图",
                    "waypoint_targets": ["A", "B"],
                }
            ],
            model_engine=None,
        )
        self.assertEqual(len(stripped), 1)
        self.assertNotIn("region_hint", stripped[0])
        self.assertNotIn("waypoint_targets", stripped[0])

    async def test_spatial_memory_keeps_path_coords_and_attaches_correction_echo(self) -> None:
        from app.api.schemas import ChatRequest, SessionStartRequest

        self.assertTrue(has_overlay_correction_intent("你看你这个路线没画到对面塔底下"))
        self.assertTrue(has_overlay_correction_intent("too short, missed the tower"))
        self.assertFalse(has_overlay_correction_intent("现在该出什么装备？"))

        live_frame = _solid_bgr_frame(sequence=20, bgr_color=(40, 60, 80), width=640, height=360)
        original_snapshot = live_frame.image_bgr.copy()
        captured_requests: list[AgentRunRequest] = []

        class _DrawThenCorrectAgent:
            def __init__(self) -> None:
                self.turn_number = 0

            async def stream(self, request: AgentRunRequest):
                captured_requests.append(request)
                self.turn_number += 1
                if self.turn_number == 1:
                    overlay_tool = next(
                        tool for tool in request.tools if tool.name == "present_smart_overlay"
                    )
                    await overlay_tool.ainvoke(
                        {
                            "card_type": None,
                            "paths": [
                                {
                                    "path_id": "r1",
                                    "points": [[920, 45], [885, 72]],
                                    "label": "塔下路线",
                                }
                            ],
                            "spoken_summary": "路线画好了。",
                        }
                    )
                yield TextDelta(text="路线画好了。")
                yield ReplyDone(
                    result=ReplyResult(
                        text="路线画好了。",
                        model="gemini-4-neon",
                        ttft_s=0.05,
                        total_s=0.1,
                        input_tokens=20,
                        output_tokens=10,
                        reasoning_tokens=0,
                    )
                )

            async def aclose(self) -> None:
                pass

        agent_singleton = _DrawThenCorrectAgent()

        def _fake_settings() -> Settings:
            return Settings(
                _env_file=None,
                gemini_api_key="test-key",
                app_language="zh-CN",
            )

        with tempfile.TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            controller = SessionController(
                settings_loader=_fake_settings,
                capture_factory=lambda _config: _FakeCaptureSource(live_frame),
                engine_factory=lambda _settings: _FakeGroundingEngine([100, 100, 200, 200]),
                agent_backend_factory=lambda _settings, **_kw: agent_singleton,
                games_directory=temp_path / "games",
                sessions_log_directory=temp_path / "sessions",
            )
            try:
                await controller.start(
                    SessionStartRequest(
                        window_name="Dota 2",
                        enable_tts=False,
                        enable_session_log=False,
                        dry_run=True,
                    )
                )
                await controller.chat(
                    ChatRequest(text="帮我画一条路线", mode="agent", speak_tts=False),
                    input_source="text",
                )
                footnote = controller._format_overlay_spatial_memory_footnote(1)
                self.assertIn("path:塔下路线@", footnote)
                self.assertIn("[920, 45]", footnote)

                await controller.chat(
                    ChatRequest(text="没画到对面塔底下", mode="agent", speak_tts=False),
                    input_source="text",
                )
                self.assertEqual(len(captured_requests), 2)
                self.assertGreaterEqual(len(captured_requests[1].images), 2)
                self.assertIn("上一轮 Overlay 视觉回显", captured_requests[1].dynamic_context)
                self.assertNotIn("上一轮 Overlay 视觉回显", captured_requests[1].instructions)
                self.assertEqual(
                    captured_requests[0].instructions,
                    captured_requests[1].instructions,
                )
                # Source capture frame must stay completely unmutated.
                self.assertTrue(np.array_equal(live_frame.image_bgr, original_snapshot))
            finally:
                await controller.shutdown()

    async def test_minimal_thinking_grounding_and_broadened_helium_routing(self) -> None:
        from unittest.mock import AsyncMock, MagicMock

        from app.agent.router import classify_agent_query_heuristic
        from app.engines.base import EngineRequest
        from app.engines.gemini import GeminiEngine
        from app.overlay.scene_builder import (
            extract_grounded_boxes_with_engine,
            refine_small_annotations_with_zoom,
            resolve_and_refine_paths_with_zoom,
        )

        # 1. All overlay coordinate-extraction requests set prefer_minimal_thinking=True.
        captured_requests: list[EngineRequest] = []

        class _RecordingJsonEngine:
            async def generate_json(self, request: EngineRequest, **_kwargs: Any) -> ReplyResult:
                captured_requests.append(request)
                if "小地图" in request.text or "边界" in request.instructions:
                    body = '{"found": true, "box_2d": [750, 0, 1000, 240]}'
                elif "航点" in request.text:
                    body = '{"found": true, "points": [[800, 120], [500, 320], [300, 480]]}'
                elif "局部放大图" in request.text:
                    body = '{"found": true, "box_2d": [450, 450, 620, 620], "label": "幽鬼"}'
                else:
                    body = '{"annotations": [{"target": "幽鬼", "label": "幽鬼", "box_2d": [400, 120, 450, 160], "style": "pulse_ring", "tone": "recommend"}]}'
                return ReplyResult(
                    text=body,
                    model="gemini-4-helium",
                    ttft_s=0.1,
                    total_s=0.2,
                    input_tokens=100,
                    output_tokens=20,
                    reasoning_tokens=0,
                )

            async def stream(self, request: EngineRequest):
                raise AssertionError("generate_json should be preferred")
                yield  # pragma: no cover

            async def aclose(self) -> None:
                pass

        frame = _solid_bgr_frame(sequence=25, bgr_color=(30, 50, 70), width=1280, height=720)
        recording_engine = _RecordingJsonEngine()

        await extract_grounded_boxes_with_engine(
            frame.image_bgr,
            ["幽鬼"],
            model_engine=recording_engine,
            grounding_tier="medium",
            enable_zoom_refinement=True,
        )
        await refine_small_annotations_with_zoom(
            frame.image_bgr,
            [{"annotation_id": "a1", "label": "幽鬼", "box_2d": [400, 120, 450, 160]}],
            model_engine=recording_engine,
            grounding_tier="medium",
        )
        await resolve_and_refine_paths_with_zoom(
            frame.image_bgr,
            [
                {
                    "path_id": "p-min",
                    "region_hint": "左下角小地图",
                    "waypoint_targets": ["天辉塔", "夜魇塔", "肉山坑"],
                    "label": "路线",
                }
            ],
            model_engine=recording_engine,
            grounding_tier="medium",
        )
        self.assertGreaterEqual(len(captured_requests), 5)
        self.assertTrue(all(req.prefer_minimal_thinking for req in captured_requests))

        # 2. GeminiEngine overrides thinking level to minimal_thinking_for(model).
        engine = GeminiEngine(
            "AIza-fake",
            medium_model="gemini-4-helium",
            strong_model="gemini-4-neon",
            medium_thinking="low",
            strong_thinking="low",
        )
        mock_response = MagicMock()
        mock_response.prompt_feedback = None
        mock_response.text = '{"ok": true}'
        mock_response.model_version = "gemini-4-helium"
        mock_response.candidates = []
        mock_response.usage_metadata = None
        mock_generate = AsyncMock(return_value=mock_response)
        engine._client = MagicMock()
        engine._client.aio.models.generate_content = mock_generate

        await engine.generate_json(
            EngineRequest(
                instructions="Return JSON.",
                text="Locate box.",
                tier="medium",
                prefer_minimal_thinking=True,
            )
        )
        from google.genai import types as genai_types

        helium_config = mock_generate.call_args.kwargs["config"]
        self.assertEqual(
            helium_config.thinking_config.thinking_level,
            genai_types.ThinkingLevel.MINIMAL,
        )

        await engine.generate_json(
            EngineRequest(
                instructions="Return JSON.",
                text="Locate box.",
                tier="strong",
                prefer_minimal_thinking=True,
            )
        )
        neon_config = mock_generate.call_args.kwargs["config"]
        self.assertEqual(
            neon_config.thinking_config.thinking_level,
            genai_types.ThinkingLevel.LOW,
        )

        # 3. Broadened heuristic routing keeps routine Q&A on Helium and deep/correction on Neon.
        self.assertEqual(
            classify_agent_query_heuristic("我现在下一件出什么装备好？"),
            ("light_execution", False),
        )
        self.assertEqual(
            classify_agent_query_heuristic("黑皇杖有什么效果？"),
            ("light_execution", False),
        )
        self.assertEqual(
            classify_agent_query_heuristic("帮我规划一下这波逆风刷野路线"),
            ("deep_planning", False),
        )
        self.assertEqual(
            classify_agent_query_heuristic("带我看看每个英雄的强度排行"),
            ("deep_planning", False),
        )
        self.assertEqual(
            classify_agent_query_heuristic("一步步教我怎么打开快捷施法"),
            ("deep_planning", True),
        )
        self.assertEqual(
            classify_agent_query_heuristic("我鼠标指的这个装备怎么合？"),
            ("deep_planning", True),
        )
        self.assertEqual(
            classify_agent_query_heuristic("highlight Phantom Lancer"),
            ("deep_planning", True),
        )
        self.assertEqual(
            classify_agent_query_heuristic("你看你这个路线没有到对面的塔底下"),
            ("deep_planning", True),
        )

    async def test_static_prefix_isolation_wiki_injection_and_block_history_trim(self) -> None:
        from app.agent.langchain_backend import build_langchain_messages
        from app.api.controller.helpers import trim_conversation_turns_in_blocks
        from app.api.schemas import ChatRequest, SessionStartRequest
        from app.engines.base import Turn

        live_frame = _solid_bgr_frame(sequence=30, bgr_color=(25, 45, 65), width=640, height=360)
        captured_requests: list[AgentRunRequest] = []

        def _fake_settings() -> Settings:
            return Settings(
                _env_file=None,
                gemini_api_key="test-key",
                app_language="zh-CN",
            )

        with tempfile.TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            dota_dir = temp_path / "games" / "dota-2"
            dota_dir.mkdir(parents=True, exist_ok=True)
            wiki_marker = "7.42a 核心系统：幻象物品效能默认 20%"
            (dota_dir / "wiki.md").write_text(f"## 核心规则\n- {wiki_marker}\n", encoding="utf-8")

            controller = SessionController(
                settings_loader=_fake_settings,
                capture_factory=lambda _config: _FakeCaptureSource(live_frame),
                engine_factory=lambda _settings: _FakeGroundingEngine([100, 100, 200, 200]),
                agent_backend_factory=lambda _settings, **_kw: _RecordingAgentBackend(
                    captured_requests
                ),
                games_directory=temp_path / "games",
                sessions_log_directory=temp_path / "sessions",
            )
            try:
                await controller.start(
                    SessionStartRequest(
                        window_name="Dota 2",
                        enable_tts=False,
                        enable_session_log=False,
                        dry_run=True,
                    )
                )
                # Turn 1: speak_tts=False, initial match state.
                await controller.chat(
                    ChatRequest(text="黑皇杖有什么效果？", mode="agent", speak_tts=False),
                    input_source="text",
                )
                # Mutate match state notes and flip speak_tts=True for Turn 2.
                assert controller._active_run is not None
                controller._active_run.session.match_state.update_notes(
                    "- 己方刚做出 BKB 和跳刀",
                    frame_sequence=31,
                )
                await controller.chat(
                    ChatRequest(text="下一件出什么好？", mode="agent", speak_tts=True),
                    input_source="text",
                )

                self.assertEqual(len(captured_requests), 2)
                # Static prefix must be byte-identical across turns even when notes/TTS toggle.
                self.assertEqual(
                    captured_requests[0].instructions,
                    captured_requests[1].instructions,
                )
                self.assertIn(wiki_marker, captured_requests[0].instructions)
                self.assertNotIn("语音播报风格提示", captured_requests[0].instructions)
                self.assertNotIn("己方刚做出 BKB 和跳刀", captured_requests[0].instructions)
                self.assertNotIn("updated ", captured_requests[0].instructions)

                self.assertIn("语音播报风格提示", captured_requests[1].dynamic_context)
                self.assertIn("己方刚做出 BKB 和跳刀", captured_requests[1].dynamic_context)
                self.assertIn("Updated ", captured_requests[1].dynamic_context)

                messages = build_langchain_messages(captured_requests[1])
                # History turns stay pure text without per-turn dynamic_context.
                self.assertEqual(len(messages), 3)
                for history_message in messages[:-1]:
                    self.assertNotIn("己方刚做出 BKB 和跳刀", str(history_message.content))
                tail_text = str(messages[-1].content)
                self.assertIn("己方刚做出 BKB 和跳刀", tail_text)
                self.assertIn("下一件出什么好？", tail_text)
            finally:
                await controller.shutdown()

        # Block-aligned history trim keeps history[0] stable across turns 1..8,
        # drops one block of 8 entries on turn 9 (to 10 items starting with user),
        # and keeps the new history[0] stable across turns 9..12.
        history: list[Turn] = []
        first_seen: list[str] = []
        for turn_index in range(1, 13):
            history.append(Turn(role="user", text=f"u{turn_index}"))
            history.append(Turn(role="assistant", text=f"a{turn_index}"))
            trim_conversation_turns_in_blocks(history, max_turns=16, trim_block_turns=8)
            first_seen.append(history[0].text)
            self.assertEqual(history[0].role, "user")

        self.assertEqual(first_seen[:8], ["u1"] * 8)
        self.assertEqual(len(history), 16)
        self.assertEqual(first_seen[8:], ["u5"] * 4)


if __name__ == "__main__":
    unittest.main()
