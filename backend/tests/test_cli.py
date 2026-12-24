"""Offline unit tests and subprocess smoke tests for ``app.cli``."""

from __future__ import annotations

import asyncio
import io
import os
import subprocess
import sys
import tempfile
import unittest
from collections.abc import AsyncIterator
from pathlib import Path

from unittest.mock import patch

from app.capture.base import CapturedFrame, ClipResult, EncodedFrame
from app.cli import (
    TerminalRenderer,
    apply_settings_overrides,
    build_configs,
    build_parser,
    dispatch_key_command,
    setup_tts_consumer,
)
from app.config import Settings
from app.engines.base import EngineEvent, EngineRequest, ReplyDone, ReplyResult, TextDelta
from app.tts import TTSError, TTSStats
from app.session import (
    DecisionEvent,
    DecisionOutcome,
    ModelRoute,
    ReplyCancelledEvent,
    ReplyCompletedEvent,
    ReplyStartedEvent,
    ReplyTextDeltaEvent,
    SessionConfig,
    SessionErrorEvent,
    SessionStatus,
    SessionStatusEvent,
    StateUpdatedEvent,
    TickSkippedEvent,
    WatchSession,
)


class _DummyCaptureSource:
    def __init__(self) -> None:
        self._is_alive = False
        self._window_closed = False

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
        return None

    async def recent_frames(self, seconds: float) -> list[EncodedFrame]:
        return []

    async def recent_mp4(self, seconds: float) -> ClipResult:
        raise NotImplementedError


class _DummyEngine:
    async def stream(self, request: EngineRequest) -> AsyncIterator[EngineEvent]:
        yield TextDelta(text="测试")
        yield ReplyDone(
            result=ReplyResult(
                text="测试",
                model="fake-model",
                ttft_s=0.1,
                total_s=0.2,
                input_tokens=10,
                output_tokens=5,
                reasoning_tokens=0,
            )
        )

    async def aclose(self) -> None:
        pass


class TestCliArgumentsAndConfigs(unittest.TestCase):
    def test_default_arguments_and_slug_inference(self) -> None:
        parser = build_parser()
        arguments = parser.parse_args(["The Bazaar"])
        capture_config, session_config = build_configs(arguments)

        self.assertEqual(capture_config.window_name, "The Bazaar")
        self.assertIsNone(capture_config.window_hwnd)
        self.assertEqual(capture_config.capture_fps, 4.0)
        self.assertEqual(capture_config.frame_max_side, 1280)

        self.assertEqual(session_config.game_name, "the-bazaar")
        self.assertEqual(session_config.pacing_mode, "strategy")
        self.assertEqual(session_config.interval_seconds, 5.0)
        self.assertEqual(session_config.min_reply_interval_seconds, 12.0)
        self.assertTrue(session_config.enable_motion_gate)
        self.assertEqual(session_config.video_escalation_mode, "dual_frame")
        self.assertTrue(session_config.enable_decision)
        self.assertTrue(session_config.enable_reply)
        self.assertTrue(session_config.enable_state_updates)

        dota_arguments = parser.parse_args(["Dota 2"])
        _, dota_session = build_configs(dota_arguments)
        self.assertEqual(dota_session.pacing_mode, "fast")
        self.assertEqual(dota_session.min_reply_interval_seconds, 18.0)
        self.assertEqual(dota_session.min_tactical_reply_interval_seconds, 75.0)
        self.assertEqual(dota_session.min_strong_reply_interval_seconds, 90.0)
        self.assertEqual(dota_session.tactical_route_min_confidence, 0.58)
        self.assertEqual(dota_session.max_notes_chars, 260)

        custom_pacing_args = parser.parse_args(
            [
                "Dota 2",
                "--pacing",
                "balanced",
                "--video-mode",
                "mp4",
                "--no-motion-gate",
                "--strong-cooldown",
                "45",
                "--strong-min-conf",
                "0.30",
                "--tactical-min-conf",
                "0.46",
                "--fast-min-conf",
                "0.65",
                "--motion-ratio",
                "0.04",
            ]
        )
        _, custom_pacing_session = build_configs(custom_pacing_args)
        self.assertEqual(custom_pacing_session.pacing_mode, "balanced")
        self.assertEqual(custom_pacing_session.video_escalation_mode, "mp4")
        self.assertFalse(custom_pacing_session.enable_motion_gate)
        self.assertEqual(custom_pacing_session.min_strong_reply_interval_seconds, 45.0)
        self.assertEqual(custom_pacing_session.strong_route_min_confidence, 0.30)
        self.assertEqual(custom_pacing_session.tactical_route_min_confidence, 0.46)
        self.assertEqual(custom_pacing_session.fast_route_min_confidence, 0.65)
        self.assertEqual(custom_pacing_session.motion_min_changed_pixel_ratio, 0.04)

    def test_dry_run_and_diagnostic_toggles(self) -> None:
        parser = build_parser()
        arguments = parser.parse_args(
            [
                "--hwnd",
                "12345",
                "--game",
                "Dota 2",
                "--interval",
                "3.5",
                "--cooldown",
                "8.0",
                "--fps",
                "2.0",
                "--max-side",
                "1024",
                "--dry-run",
                "--no-decision",
                "--engine",
                "openai",
                "--verbose",
            ]
        )
        capture_config, session_config = build_configs(arguments)

        self.assertIsNone(capture_config.window_name)
        self.assertEqual(capture_config.window_hwnd, 12345)
        self.assertEqual(capture_config.capture_fps, 2.0)
        self.assertEqual(capture_config.frame_max_side, 1024)

        self.assertEqual(session_config.game_name, "dota-2")
        self.assertEqual(session_config.interval_seconds, 3.5)
        self.assertEqual(session_config.min_reply_interval_seconds, 8.0)
        self.assertEqual(session_config.jpeg_max_side, 1024)
        self.assertFalse(session_config.enable_decision)
        self.assertFalse(session_config.enable_reply)
        self.assertFalse(session_config.enable_state_updates)
        self.assertEqual(arguments.engine, "openai")

    def test_rejects_missing_or_both_window_targets(self) -> None:
        parser = build_parser()
        with self.assertRaises(ValueError):
            build_configs(parser.parse_args([]))
        with self.assertRaises(ValueError):
            build_configs(parser.parse_args(["Dota 2", "--hwnd", "12345"]))

    def test_tts_cli_flags_parsing(self) -> None:
        parser = build_parser()
        default_arguments = parser.parse_args(["The Bazaar"])
        self.assertFalse(default_arguments.no_tts)
        self.assertIsNone(default_arguments.tts_voice)
        self.assertIsNone(default_arguments.tts_speed)

        custom_arguments = parser.parse_args(
            [
                "The Bazaar",
                "--no-tts",
                "--tts-voice",
                "custom_voice",
                "--tts-speed",
                "1.25",
            ]
        )
        self.assertTrue(custom_arguments.no_tts)
        self.assertEqual(custom_arguments.tts_voice, "custom_voice")
        self.assertAlmostEqual(custom_arguments.tts_speed, 1.25)

    def test_openrouter_and_tier_model_cli_overrides(self) -> None:
        parser = build_parser()
        with patch.dict(os.environ, {}, clear=True):
            base_settings = Settings(_env_file=None)

        or_args = parser.parse_args(
            [
                "Dota 2",
                "--engine",
                "openrouter",
                "--fast-model",
                "deepseek/deepseek-v4.1-flash",
                "--strong-model",
                "qwen/qwen3-vl-235b-a22b-instruct",
            ]
        )
        or_settings = apply_settings_overrides(base_settings, or_args)
        self.assertEqual(or_settings.engine, "openrouter")
        self.assertEqual(or_settings.openrouter_model, "deepseek/deepseek-v4.1-flash")
        self.assertEqual(
            or_settings.openrouter_strong_model, "qwen/qwen3-vl-235b-a22b-instruct"
        )

        hybrid_args = parser.parse_args(
            ["Dota 2", "--fast-model", "qwen/qwen4-35b-a3b"]
        )
        hybrid_settings = apply_settings_overrides(base_settings, hybrid_args)
        self.assertEqual(hybrid_settings.engine, "gemini")
        self.assertEqual(hybrid_settings.gemini_model, "qwen/qwen4-35b-a3b")


class TestCliRendererAndKeyCommands(unittest.IsolatedAsyncioTestCase):
    def test_renderer_formats_streaming_replies_and_verbose_events(self) -> None:
        buffer = io.StringIO()
        renderer = TerminalRenderer(verbose=True, dry_run=False, stream=buffer)

        outcome = DecisionOutcome(
            gameplay_active=True,
            gameplay_active_confidence=0.98,
            notable_event=True,
            notable_event_confidence=0.91,
            needs_state_update=True,
            needs_state_update_confidence=0.87,
            model_route=ModelRoute.FAST_COMPANION,
            model_route_confidence=0.84,
            needs_video=False,
            needs_video_confidence=0.90,
            latency_seconds=0.52,
            input_tokens=1100,
            image_tokens=527,
        )
        result = ReplyResult(
            text="买下摇钱树很赚！",
            model="gemini-4-helium",
            ttft_s=1.45,
            total_s=1.80,
            input_tokens=1200,
            output_tokens=30,
            reasoning_tokens=8,
        )

        renderer.render_event(SessionStatusEvent(SessionStatus.RUNNING, "started", 100.0))
        renderer.render_event(TickSkippedEvent("same_frame", 3, 101.0))
        renderer.render_event(
            DecisionEvent(
                4,
                outcome,
                102.0,
                effective_route=ModelRoute.FAST_COMPANION,
                route_reason="approved",
            )
        )
        downgraded_outcome = DecisionOutcome(
            gameplay_active=True,
            gameplay_active_confidence=0.98,
            notable_event=True,
            notable_event_confidence=0.90,
            needs_state_update=False,
            needs_state_update_confidence=0.80,
            model_route=ModelRoute.STRONG_ADVICE,
            model_route_confidence=0.62,
            needs_video=False,
            needs_video_confidence=0.90,
            latency_seconds=0.48,
            input_tokens=900,
            image_tokens=527,
        )
        renderer.render_event(
            DecisionEvent(
                5,
                downgraded_outcome,
                102.5,
                effective_route=ModelRoute.FAST_COMPANION,
                route_reason="downgraded_strong_confidence",
            )
        )
        renderer.render_event(
            ReplyStartedEvent(1, ModelRoute.FAST_COMPANION, "fast", 4, 102.1)
        )
        renderer.render_event(ReplyTextDeltaEvent(1, "买下"))
        renderer.render_event(ReplyTextDeltaEvent(1, "摇钱树很赚！"))
        renderer.render_event(
            ReplyCompletedEvent(
                1,
                ModelRoute.FAST_COMPANION,
                "fast",
                4,
                result,
                103.9,
                scene_age_at_start_seconds=0.60,
                scene_to_first_text_seconds=2.05,
                scene_to_done_seconds=2.40,
            )
        )
        renderer.render_event(
            StateUpdatedEvent(
                4, "- 商店 15 金币", Path("current_state.md"), 1.35, 980, 42, 105.2
            )
        )
        renderer.render_event(
            ReplyStartedEvent(2, ModelRoute.TACTICAL_ADVICE, "medium", 5, 105.5)
        )
        renderer.render_event(ReplyTextDeltaEvent(2, "下路有空线可以去收。"))
        renderer.render_event(
            ReplyCompletedEvent(2, ModelRoute.TACTICAL_ADVICE, "medium", 5, result, 105.8)
        )
        renderer.render_event(
            ReplyStartedEvent(3, ModelRoute.STRONG_ADVICE, "strong", 6, 106.0)
        )
        renderer.render_event(ReplyTextDeltaEvent(3, "刚说一半"))
        renderer.render_event(ReplyCancelledEvent(3, "刚说一半", 106.5))
        renderer.render_event(SessionErrorEvent("decision", "503 overload", True, 107.0))

        output = buffer.getvalue()
        self.assertIn("[状态] 运行中 (started)", output)
        self.assertIn("[跳过] reason=same_frame", output)
        self.assertIn("[决策 #4]", output)
        self.assertIn(
            "route=strong_advice(0.62)->fast_companion(downgraded_strong_confidence)",
            output,
        )
        self.assertIn("[陪玩/fast] 买下摇钱树很赚！", output)
        self.assertIn("[建议/medium] 下路有空线可以去收。", output)
        self.assertIn("[教练/strong] 刚说一半 [已打断]", output)
        self.assertIn("event=#4", output)
        self.assertIn("scene_ttft=2.05s", output)
        self.assertIn("scene_total=2.40s", output)
        self.assertIn("ttft=1.45s", output)
        self.assertIn("[状态已更新 #4]", output)
        self.assertIn("[错误:decision] 503 overload", output)

    async def test_key_commands_support_half_and_full_width_and_quit(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            capture = _DummyCaptureSource()
            engine = _DummyEngine()
            session = WatchSession(
                capture,
                engine,
                SessionConfig(
                    game_name="The Bazaar",
                    games_directory=Path(temporary_directory),
                    interval_seconds=60.0,
                ),
            )
            buffer = io.StringIO()
            renderer = TerminalRenderer(stream=buffer)

            await session.start()
            try:
                # Half-width '[' pauses; full-width '【' resumes.
                self.assertFalse(await dispatch_key_command("[", session, renderer))
                self.assertIs(session.status, SessionStatus.PAUSED)

                self.assertFalse(await dispatch_key_command("【", session, renderer))
                self.assertIs(session.status, SessionStatus.RUNNING)

                # Cancel when no reply is active prints a clean notice without crashing.
                self.assertFalse(await dispatch_key_command("]", session, renderer))
                self.assertFalse(await dispatch_key_command("】", session, renderer))
                self.assertIn("当前没有正在输出的回复", buffer.getvalue())

                # Snapshot works with both '\' and Chinese IME '、'.
                self.assertFalse(await dispatch_key_command("\\", session, renderer))
                self.assertFalse(await dispatch_key_command("、", session, renderer))
                self.assertIn("Session Snapshot (the-bazaar)", buffer.getvalue())

                # Ordinary letters (like game/chat keys) are completely ignored.
                for ignored_key in ("p", "c", "s", "q", "w", "a", "d"):
                    self.assertFalse(
                        await dispatch_key_command(ignored_key, session, renderer)
                    )
                self.assertIs(session.status, SessionStatus.RUNNING)

                # Esc requests clean quit.
                self.assertTrue(await dispatch_key_command("\x1b", session, renderer))
                self.assertIs(session.status, SessionStatus.STOPPED)
            finally:
                await session.stop()

    async def test_tts_interrupt_and_mute_key_commands_and_summary(self) -> None:
        class _FakeSpeechConsumer:
            def __init__(self) -> None:
                self.interrupt_reasons: list[str] = []
                self.interrupt_return = True
                self.muted = False

            async def interrupt(self, *, reason: str = "user_interrupt") -> bool:
                self.interrupt_reasons.append(reason)
                return self.interrupt_return

            async def toggle_mute(self) -> bool:
                self.muted = not self.muted
                return self.muted

        with tempfile.TemporaryDirectory() as temporary_directory:
            session = WatchSession(
                _DummyCaptureSource(),
                _DummyEngine(),
                SessionConfig(
                    game_name="The Bazaar",
                    games_directory=Path(temporary_directory),
                    interval_seconds=60.0,
                ),
            )
            buffer = io.StringIO()
            renderer = TerminalRenderer(stream=buffer)
            fake_tts = _FakeSpeechConsumer()

            await session.start()
            try:
                # Even when session has no active LLM stream (cancel_reply -> False),
                # pressing ']' still interrupts TTS audio tail and prints [语音已打断].
                self.assertFalse(
                    await dispatch_key_command(
                        "]", session, renderer, speech_consumer=fake_tts  # type: ignore[arg-type]
                    )
                )
                self.assertEqual(fake_tts.interrupt_reasons, ["user_cancel"])
                self.assertIn("[语音已打断]", buffer.getvalue())

                # When neither session nor TTS is active, print unified idle notice.
                fake_tts.interrupt_return = False
                self.assertFalse(
                    await dispatch_key_command(
                        "】", session, renderer, speech_consumer=fake_tts  # type: ignore[arg-type]
                    )
                )
                self.assertIn("当前没有正在输出的回复或语音", buffer.getvalue())

                # Pressing 'm' and 'M' toggles mute cleanly.
                self.assertFalse(
                    await dispatch_key_command(
                        "m", session, renderer, speech_consumer=fake_tts  # type: ignore[arg-type]
                    )
                )
                self.assertTrue(fake_tts.muted)
                self.assertIn("[语音已静音]", buffer.getvalue())

                self.assertFalse(
                    await dispatch_key_command(
                        "M", session, renderer, speech_consumer=fake_tts  # type: ignore[arg-type]
                    )
                )
                self.assertFalse(fake_tts.muted)
                self.assertIn("[语音已恢复]", buffer.getvalue())

                # Summary renders TTS counters when tts_stats is provided.
                renderer.print_summary(
                    session.snapshot(),
                    tts_stats=TTSStats(
                        sentences_synthesized=4,
                        interrupts_count=1,
                        errors_count=0,
                        last_ttfa_seconds=0.68,
                    ),
                )
                self.assertIn("tts_sent=4 tts_int=1 tts_err=0 tts_ttfa=0.68s", buffer.getvalue())
            finally:
                await session.stop()

    async def test_setup_tts_consumer_graceful_fallbacks(self) -> None:
        parser = build_parser()
        buffer = io.StringIO()
        renderer = TerminalRenderer(stream=buffer)

        with patch.dict(os.environ, {}, clear=True):
            settings_no_key = Settings(_env_file=None)

        # Missing OPENROUTER_API_KEY gracefully falls back to text-only with notice.
        consumer, label = await setup_tts_consumer(
            parser.parse_args(["The Bazaar"]),
            settings_no_key,
            renderer,
        )
        self.assertIsNone(consumer)
        self.assertIn("未配置 Key", label)
        self.assertIn("未配置 OPENROUTER_API_KEY", buffer.getvalue())

        # --no-tts explicitly disables voice without warning.
        consumer_disabled, label_disabled = await setup_tts_consumer(
            parser.parse_args(["The Bazaar", "--no-tts"]),
            settings_no_key,
            renderer,
        )
        self.assertIsNone(consumer_disabled)
        self.assertIn("--no-tts", label_disabled)

        # Audio device open failure falls back gracefully to text-only and closes consumer.
        class _BrokenWarmupConsumer:
            def __init__(self) -> None:
                self.closed = False

            def warmup_player(self) -> None:
                raise TTSError("no speaker detected")

            async def aclose(self) -> None:
                self.closed = True

        broken_consumer = _BrokenWarmupConsumer()
        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "sk-or-test"}, clear=True):
            settings_with_key = Settings(_env_file=None)
        with patch("app.cli.create_tts_consumer", return_value=broken_consumer):
            fallback_consumer, fallback_label = await setup_tts_consumer(
                parser.parse_args(["The Bazaar"]),
                settings_with_key,
                renderer,
            )
        self.assertIsNone(fallback_consumer)
        self.assertTrue(broken_consumer.closed)
        self.assertIn("音频设备不可用", fallback_label)
        self.assertIn("no speaker detected", buffer.getvalue())


class TestCliSubprocessSmoke(unittest.TestCase):
    def test_help_flag_exits_cleanly(self) -> None:
        completed = subprocess.run(
            [sys.executable, "-m", "app.cli", "--help"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, msg=completed.stderr)
        self.assertIn("python -m app.cli", completed.stdout)
        self.assertIn("--dry-run", completed.stdout)
        self.assertIn("--verbose", completed.stdout)
        self.assertIn("--engine", completed.stdout)
        self.assertIn("--no-tts", completed.stdout)
        self.assertIn("--tts-voice", completed.stdout)
        self.assertIn("--tts-speed", completed.stdout)

    def test_missing_window_exits_cleanly_without_traceback(self) -> None:
        test_env = os.environ.copy()
        # Provide a placeholder key only if absent so the test reaches ProcessCapture
        # without ever reading or modifying the repository's real .env file.
        test_env.setdefault("GEMINI_API_KEY", "dummy-smoke-test-key")
        completed = subprocess.run(
            [
                sys.executable,
                "-m",
                "app.cli",
                "__GameAssistance_NoSuchWindow_CLI_9F4C2A__",
                "--dry-run",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=test_env,
            timeout=15,
            check=False,
        )
        self.assertEqual(completed.returncode, 1)
        self.assertIn("Error:", completed.stderr)
        self.assertNotIn("Traceback", completed.stderr)


if __name__ == "__main__":
    unittest.main()
