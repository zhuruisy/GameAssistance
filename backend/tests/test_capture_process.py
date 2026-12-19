"""Async lifecycle, IPC, and CLI tests for ``app.capture.process``."""

from __future__ import annotations

import asyncio
import io
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path
from typing import Any

import av
import numpy as np

from app.capture import (
    CaptureConfig,
    CaptureError,
    ClipResult,
    EncodedFrame,
    ProcessCapture,
    SharedFrameBuffer,
    VideoRingBuffer,
)
from app.capture.worker import _encode_bgr_to_jpeg, _handle_command, _safe_send

BACKEND_DIR = Path(__file__).resolve().parents[1]


def _synthetic_ready_worker(
    config: CaptureConfig,
    shared_memory_name: str,
    command_pipe: Any,
    stop_event: Any,
    window_closed_event: Any,
) -> None:
    """Spawned mock worker that writes real shared-memory/video frames and serves real IPC."""
    frame_buffer = SharedFrameBuffer.attach(
        shared_memory_name, max_side=config.frame_max_side
    )
    video_buffer = VideoRingBuffer(max_seconds=config.video_seconds, max_frames=32)
    started_at = time.monotonic()
    frames_written = 0

    try:
        for index in range(1, 4):
            image = np.full(
                (120, 160, 3), [index * 20, index * 30, index * 40], dtype=np.uint8
            )
            now = started_at + (index - 1) * 0.5
            frame_buffer.write(image, captured_at=now, wgc_timespan=index * 1000)
            jpeg_bytes, video_width, video_height = _encode_bgr_to_jpeg(
                image, max_side=config.video_max_side, quality=config.jpeg_quality
            )
            video_buffer.append(
                EncodedFrame(
                    jpeg_bytes=jpeg_bytes,
                    width=video_width,
                    height=video_height,
                    captured_at=now,
                    wgc_timespan=index * 1000,
                )
            )
            frames_written += 1

        _safe_send(
            command_pipe,
            ("ready", {"pid": os.getpid(), "width": 160, "height": 120, "sequence": 3}),
        )

        if config.window_name == "AUTO_CLOSE":
            time.sleep(0.05)
            window_closed_event.set()

        if config.window_name == "CRASH_AFTER_READY":
            time.sleep(0.05)
            os._exit(2)

        def get_stats() -> dict[str, Any]:
            video_stats = video_buffer.stats()
            return {
                "pid": os.getpid(),
                "uptime_seconds": time.monotonic() - started_at,
                "frames_captured": frames_written,
                "frames_skipped": 0,
                "last_sequence": frames_written,
                "frame_width": 160,
                "frame_height": 120,
                "window_closed": window_closed_event.is_set(),
                "video_frame_count": video_stats["frame_count"],
                "video_duration_seconds": video_stats["duration_seconds"],
                "video_total_bytes": video_stats["total_bytes"],
            }

        while not stop_event.is_set():
            if not command_pipe.poll(0.02):
                continue
            try:
                message = command_pipe.recv()
            except (BrokenPipeError, EOFError, OSError):
                break
            reply, should_stop = _handle_command(
                message, video_buffer=video_buffer, get_stats=get_stats
            )
            if not _safe_send(command_pipe, reply):
                break
            if should_stop:
                break
    finally:
        frame_buffer.close()
        try:
            command_pipe.close()
        except OSError:
            pass


def _synthetic_hanging_worker(
    config: CaptureConfig,
    shared_memory_name: str,
    command_pipe: Any,
    stop_event: Any,
    window_closed_event: Any,
) -> None:
    """Spawned mock worker that never sends ``ready`` (tests startup timeout)."""
    frame_buffer = SharedFrameBuffer.attach(
        shared_memory_name, max_side=config.frame_max_side
    )
    try:
        while not stop_event.is_set():
            time.sleep(0.05)
    finally:
        frame_buffer.close()
        try:
            command_pipe.close()
        except OSError:
            pass


class TestProcessCapture(unittest.IsolatedAsyncioTestCase):
    """End-to-end tests for ``ProcessCapture`` across spawned Windows processes."""

    def test_1_package_import_stays_lightweight(self) -> None:
        """Importing ``app.capture`` (including ProcessCapture) loads no native capture/AI libs."""
        code = (
            "import sys; "
            "from app.capture import ProcessCapture, CaptureConfig; "
            "forbidden = ('windows_capture', 'cv2', 'av', 'fastapi', 'google.genai', 'openai'); "
            "loaded = [module for module in forbidden if module in sys.modules]; "
            "assert not loaded, f'Unexpected eager imports: {loaded}'"
        )
        completed = subprocess.run(
            [sys.executable, "-c", code],
            cwd=str(BACKEND_DIR),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(
            completed.returncode,
            0,
            msg=f"stderr={completed.stderr!r}, stdout={completed.stdout!r}",
        )

    async def test_2_missing_window_raises_capture_error_cleanly(self) -> None:
        """Real worker reports missing window quickly and leaves zero orphan processes."""
        config = CaptureConfig(
            window_name="__GameAssistance_NoSuchWindow_9F4C2A__",
            frame_max_side=256,
        )
        capture_session = ProcessCapture(config)
        with self.assertRaises(CaptureError):
            await capture_session.start(startup_timeout_seconds=5.0)

        self.assertFalse(capture_session.is_alive)
        self.assertIsNone(capture_session.pid)
        self.assertIsNone(capture_session.latest_frame())
        self.assertFalse(capture_session.window_closed)
        await capture_session.stop()  # idempotent

    async def test_3_full_lifecycle_concurrent_rpc_and_shutdown(self) -> None:
        """Verify shared-memory read, Pipe RPC, asyncio.Lock serialization, and clean stop."""
        config = CaptureConfig(window_name="SYNTHETIC_OK", frame_max_side=256)
        async with ProcessCapture(
            config, _worker_target=_synthetic_ready_worker
        ) as capture_session:
            self.assertTrue(capture_session.is_alive)
            self.assertIsInstance(capture_session.pid, int)
            self.assertFalse(capture_session.window_closed)

            with self.assertRaises(CaptureError):
                await capture_session.start()

            frame = capture_session.latest_frame()
            self.assertIsNotNone(frame)
            assert frame is not None
            self.assertEqual((frame.width, frame.height, frame.sequence), (160, 120, 3))
            self.assertEqual(tuple(frame.image_bgr[0, 0]), (60, 90, 120))

            results = await asyncio.gather(
                capture_session.stats(),
                capture_session.recent_frames(5.0),
                capture_session.stats(),
                capture_session.recent_frames(5.0),
                capture_session.stats(),
                capture_session.recent_frames(5.0),
            )
            for index, item in enumerate(results):
                if index % 2 == 0:
                    self.assertEqual(item["frames_captured"], 3)
                    self.assertEqual(item["video_frame_count"], 3)
                    self.assertGreater(item["shared_memory_bytes"], 0)
                else:
                    self.assertEqual(len(item), 3)
                    self.assertEqual(
                        [encoded.wgc_timespan for encoded in item], [1000, 2000, 3000]
                    )

            # Step 6c: recent_mp4 exports a real decodable H.264 clip over Pipe.
            clip = await capture_session.recent_mp4(5.0)
            self.assertIsInstance(clip, ClipResult)
            self.assertEqual(clip.frame_count, 3)
            self.assertEqual((clip.width, clip.height), (160, 120))
            self.assertAlmostEqual(clip.duration_seconds, 1.0, places=3)
            with av.open(io.BytesIO(clip.mp4_bytes), format="mp4") as container:
                decoded = list(container.decode(video=0))
                self.assertEqual(len(decoded), 3)
            self.assertTrue(capture_session.is_alive)

            with self.assertRaises(ValueError):
                await capture_session.recent_frames(float("nan"))
            with self.assertRaises(CaptureError):
                await capture_session.recent_mp4(0.0)

        self.assertFalse(capture_session.is_alive)
        self.assertIsNone(capture_session.pid)
        self.assertIsNone(capture_session.latest_frame())
        await capture_session.stop()  # idempotent

    async def test_4_window_closed_event_and_post_close_inspection(self) -> None:
        """window_closed flips immediately via Event while final frames stay readable."""
        config = CaptureConfig(window_name="AUTO_CLOSE", frame_max_side=256)
        capture_session = ProcessCapture(config, _worker_target=_synthetic_ready_worker)
        await capture_session.start()
        try:
            deadline = time.monotonic() + 2.0
            while not capture_session.window_closed and time.monotonic() < deadline:
                await asyncio.sleep(0.02)

            self.assertTrue(capture_session.window_closed)
            self.assertTrue(capture_session.is_alive)

            final_frames = await capture_session.recent_frames(10.0)
            self.assertEqual(len(final_frames), 3)
            final_latest = capture_session.latest_frame()
            self.assertIsNotNone(final_latest)
        finally:
            await capture_session.stop()

        self.assertTrue(capture_session.window_closed)
        self.assertFalse(capture_session.is_alive)

    async def test_5_startup_timeout_cleans_up_worker_and_shared_memory(self) -> None:
        """Stalled startup times out with CaptureError and leaves no orphan worker."""
        config = CaptureConfig(window_name="HANG_FOREVER", frame_max_side=256)
        capture_session = ProcessCapture(
            config, _worker_target=_synthetic_hanging_worker
        )
        started_at = time.monotonic()
        with self.assertRaises(CaptureError) as error_context:
            await capture_session.start(startup_timeout_seconds=0.4)
        elapsed_seconds = time.monotonic() - started_at

        self.assertIn("Timed out", str(error_context.exception))
        self.assertLess(elapsed_seconds, 5.0)
        self.assertFalse(capture_session.is_alive)
        self.assertIsNone(capture_session.pid)

    async def test_6_unexpected_worker_crash_surfaces_capture_error(self) -> None:
        """Abrupt worker crash is detected cleanly on subsequent RPCs."""
        config = CaptureConfig(window_name="CRASH_AFTER_READY", frame_max_side=256)
        capture_session = ProcessCapture(config, _worker_target=_synthetic_ready_worker)
        await capture_session.start()
        try:
            deadline = time.monotonic() + 2.0
            while capture_session.is_alive and time.monotonic() < deadline:
                await asyncio.sleep(0.02)
            self.assertFalse(capture_session.is_alive)

            with self.assertRaises(CaptureError):
                await capture_session.stats()
        finally:
            await capture_session.stop()

        self.assertFalse(capture_session.is_alive)

    def test_7_cli_watch_missing_window_exits_cleanly(self) -> None:
        """CLI --watch reports a clean user-facing error for a nonexistent window."""
        completed = subprocess.run(
            [
                sys.executable,
                "-m",
                "app.capture",
                "--watch",
                "__GameAssistance_NoSuchWindow_9F4C2A__",
                "--duration",
                "2",
                "--startup-timeout",
                "3",
            ],
            cwd=str(BACKEND_DIR),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(completed.returncode, 1)
        self.assertIn("Capture error:", completed.stderr)
        self.assertNotIn("Traceback (most recent call last)", completed.stderr)


if __name__ == "__main__":
    unittest.main()
