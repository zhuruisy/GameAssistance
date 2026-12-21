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

from app.capture.base import CapturedFrame, ClipResult, EncodedFrame
from app.cli import (
    TerminalRenderer,
    build_configs,
    build_parser,
    dispatch_key_command,
)
from app.engines.base import EngineEvent, EngineRequest, ReplyDone, ReplyResult, TextDelta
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
        self.assertEqual(session_config.interval_seconds, 5.0)
        self.assertEqual(session_config.min_reply_interval_seconds, 12.0)
        self.assertTrue(session_config.enable_decision)
        self.assertTrue(session_config.enable_reply)
        self.assertTrue(session_config.enable_state_updates)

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
        renderer.render_event(DecisionEvent(4, outcome, 102.0))
        renderer.render_event(
            ReplyStartedEvent(1, ModelRoute.FAST_COMPANION, "fast", 4, 102.1)
        )
        renderer.render_event(ReplyTextDeltaEvent(1, "买下"))
        renderer.render_event(ReplyTextDeltaEvent(1, "摇钱树很赚！"))
        renderer.render_event(
            ReplyCompletedEvent(1, ModelRoute.FAST_COMPANION, "fast", 4, result, 103.9)
        )
        renderer.render_event(
            StateUpdatedEvent(
                4, "- 商店 15 金币", Path("current_state.md"), 1.35, 980, 42, 105.2
            )
        )
        renderer.render_event(
            ReplyStartedEvent(2, ModelRoute.STRONG_ADVICE, "strong", 5, 106.0)
        )
        renderer.render_event(ReplyTextDeltaEvent(2, "刚说一半"))
        renderer.render_event(ReplyCancelledEvent(2, "刚说一半", 106.5))
        renderer.render_event(SessionErrorEvent("decision", "503 overload", True, 107.0))

        output = buffer.getvalue()
        self.assertIn("[状态] 运行中 (started)", output)
        self.assertIn("[跳过] reason=same_frame", output)
        self.assertIn("[决策 #4]", output)
        self.assertIn("[陪玩/fast] 买下摇钱树很赚！", output)
        self.assertIn("ttft=1.45s", output)
        self.assertIn("[状态已更新 #4]", output)
        self.assertIn("刚说一半 [已打断]", output)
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
