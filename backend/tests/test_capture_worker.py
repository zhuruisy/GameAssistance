"""Unit and spawned-process tests for ``app.capture.worker``."""

from __future__ import annotations

import multiprocessing
import subprocess
import sys
import unittest
from pathlib import Path

import cv2
import numpy as np

from app.capture.base import CaptureConfig, ClipResult, EncodedFrame
from app.capture.buffers import SharedFrameBuffer, VideoRingBuffer
from app.capture.worker import (
    _capture_interval_milliseconds,
    _encode_bgr_to_jpeg,
    _handle_command,
    _video_buffer_max_frames,
    run_capture_worker,
)

BACKEND_DIR = Path(__file__).resolve().parents[1]


class TestWorkerHelpers(unittest.TestCase):
    """Verify pure helper functions and lazy-import hygiene in ``worker.py``."""

    def test_1_lazy_import_does_not_load_heavy_deps(self) -> None:
        """Importing ``app.capture.worker`` must not load windows_capture/cv2/AI SDKs."""
        code = (
            "import sys; "
            "import app.capture.worker; "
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

    def test_2_interval_and_video_cap_helpers(self) -> None:
        """Verify FPS-to-ms conversion and video ring buffer frame-cap sizing."""
        self.assertEqual(_capture_interval_milliseconds(4.0), 250)
        self.assertEqual(_capture_interval_milliseconds(2.0), 500)
        self.assertEqual(_capture_interval_milliseconds(60.0), 17)
        self.assertEqual(_capture_interval_milliseconds(10_000.0), 1)

        default_config = CaptureConfig(window_name="Dummy")
        self.assertEqual(_video_buffer_max_frames(default_config), 34)

        high_rate_config = CaptureConfig(
            window_name="Dummy", video_seconds=30.0, video_fps=4.0
        )
        self.assertEqual(_video_buffer_max_frames(high_rate_config), 124)

    def test_3_encode_bgr_to_jpeg_with_and_without_resize(self) -> None:
        """Encoding produces valid decodable JPEG bytes with expected dimensions."""
        small_bgr = np.full((180, 320, 3), [20, 120, 220], dtype=np.uint8)
        jpeg_small, width_1, height_1 = _encode_bgr_to_jpeg(
            small_bgr, max_side=1280, quality=80
        )
        self.assertEqual((width_1, height_1), (320, 180))
        self.assertTrue(jpeg_small.startswith(b"\xff\xd8\xff"))
        decoded_1 = cv2.imdecode(
            np.frombuffer(jpeg_small, dtype=np.uint8), cv2.IMREAD_COLOR
        )
        self.assertIsNotNone(decoded_1)
        assert decoded_1 is not None
        self.assertEqual(decoded_1.shape, (180, 320, 3))

        large_bgr = np.full((1080, 1920, 3), [50, 100, 150], dtype=np.uint8)
        jpeg_large, width_2, height_2 = _encode_bgr_to_jpeg(
            large_bgr, max_side=1280, quality=80
        )
        self.assertEqual((width_2, height_2), (1280, 720))
        decoded_2 = cv2.imdecode(
            np.frombuffer(jpeg_large, dtype=np.uint8), cv2.IMREAD_COLOR
        )
        self.assertIsNotNone(decoded_2)
        assert decoded_2 is not None
        self.assertEqual(decoded_2.shape, (720, 1280, 3))

    def test_4_handle_command_dispatch_and_error_isolation(self) -> None:
        """IPC dispatcher handles all commands cleanly and never raises on bad input."""
        video_buffer = VideoRingBuffer(max_seconds=15.0, max_frames=32)
        jpeg_1, width_1, height_1 = _encode_bgr_to_jpeg(
            np.full((120, 160, 3), 40, dtype=np.uint8), max_side=1280, quality=80
        )
        jpeg_2, width_2, height_2 = _encode_bgr_to_jpeg(
            np.full((120, 160, 3), 180, dtype=np.uint8), max_side=1280, quality=80
        )
        frame_1 = EncodedFrame(jpeg_1, width_1, height_1, 10.0, 100)
        frame_2 = EncodedFrame(jpeg_2, width_2, height_2, 14.0, 200)
        video_buffer.append(frame_1)
        video_buffer.append(frame_2)

        def get_stats() -> dict[str, int]:
            return {"frames_captured": 2, "video_frame_count": len(video_buffer)}

        reply, should_stop = _handle_command(
            ("stats", {}), video_buffer=video_buffer, get_stats=get_stats
        )
        self.assertFalse(should_stop)
        self.assertEqual(
            reply, ("stats", {"frames_captured": 2, "video_frame_count": 2})
        )

        reply, should_stop = _handle_command(
            ("get_frames", {"seconds": 2.0}),
            video_buffer=video_buffer,
            get_stats=get_stats,
        )
        self.assertFalse(should_stop)
        self.assertEqual(reply, ("frames", [frame_2]))

        reply, should_stop = _handle_command(
            ("get_mp4", {"seconds": 5.0}),
            video_buffer=video_buffer,
            get_stats=get_stats,
        )
        self.assertFalse(should_stop)
        self.assertEqual(reply[0], "mp4")
        self.assertIsInstance(reply[1], ClipResult)
        self.assertEqual(reply[1].frame_count, 2)

        reply, should_stop = _handle_command(
            ("get_mp4", {"seconds": 0.0}),
            video_buffer=video_buffer,
            get_stats=get_stats,
        )
        self.assertFalse(should_stop)
        self.assertEqual(reply[0], "error")

        for bad_message in (
            "not-a-tuple",
            (123, {}),
            ("unknown_command", {}),
            ("get_frames", {}),
            ("get_frames", {"seconds": "not-a-number"}),
            ("get_frames", {"seconds": float("nan")}),
            ("get_mp4", {}),
        ):
            reply, should_stop = _handle_command(
                bad_message, video_buffer=video_buffer, get_stats=get_stats
            )
            self.assertFalse(should_stop)
            self.assertEqual(reply[0], "error", msg=f"bad_message={bad_message!r}")

        reply, should_stop = _handle_command(
            ("stop", {}), video_buffer=video_buffer, get_stats=get_stats
        )
        self.assertTrue(should_stop)
        self.assertEqual(reply, ("stopped", {}))


class TestSpawnedCaptureWorker(unittest.TestCase):
    """End-to-end Windows ``spawn`` tests for ``run_capture_worker`` failure paths."""

    def test_1_nonexistent_window_reports_error_and_exits_cleanly(self) -> None:
        """Missing target window yields an ('error', ...) handshake and exitcode 0."""
        process_context = multiprocessing.get_context("spawn")
        parent_pipe, child_pipe = process_context.Pipe(duplex=True)
        stop_event = process_context.Event()
        window_closed_event = process_context.Event()
        config = CaptureConfig(
            window_name="__GameAssistance_NoSuchWindow_9F4C2A__",
            frame_max_side=256,
        )

        with SharedFrameBuffer.create(max_side=256, slots=3) as frame_buffer:
            worker_process = process_context.Process(
                target=run_capture_worker,
                args=(
                    config,
                    frame_buffer.name,
                    child_pipe,
                    stop_event,
                    window_closed_event,
                ),
                daemon=True,
            )
            worker_process.start()
            child_pipe.close()
            try:
                self.assertTrue(
                    parent_pipe.poll(10.0),
                    "Worker did not reply to startup handshake within 10s.",
                )
                kind, detail = parent_pipe.recv()
                self.assertEqual(kind, "error")
                self.assertIsInstance(detail, str)
                self.assertTrue(len(detail) > 0)

                worker_process.join(timeout=10.0)
                self.assertFalse(worker_process.is_alive())
                self.assertEqual(worker_process.exitcode, 0)
                self.assertFalse(window_closed_event.is_set())
            finally:
                parent_pipe.close()
                if worker_process.is_alive():
                    worker_process.terminate()
                    worker_process.join(timeout=5.0)

    def test_2_missing_shared_memory_reports_error_and_exits_cleanly(self) -> None:
        """Invalid shared-memory name reports ('error', ...) cleanly without crashing."""
        process_context = multiprocessing.get_context("spawn")
        parent_pipe, child_pipe = process_context.Pipe(duplex=True)
        stop_event = process_context.Event()
        window_closed_event = process_context.Event()
        config = CaptureConfig(
            window_name="__GameAssistance_NoSuchWindow_9F4C2A__",
            frame_max_side=256,
        )

        worker_process = process_context.Process(
            target=run_capture_worker,
            args=(
                config,
                "nonexistent_gameassistance_worker_shared_memory_segment",
                child_pipe,
                stop_event,
                window_closed_event,
            ),
            daemon=True,
        )
        worker_process.start()
        child_pipe.close()
        try:
            self.assertTrue(parent_pipe.poll(10.0))
            kind, detail = parent_pipe.recv()
            self.assertEqual(kind, "error")
            self.assertIn("Failed to attach", detail)

            worker_process.join(timeout=10.0)
            self.assertFalse(worker_process.is_alive())
            self.assertEqual(worker_process.exitcode, 0)
        finally:
            parent_pipe.close()
            if worker_process.is_alive():
                worker_process.terminate()
                worker_process.join(timeout=5.0)


if __name__ == "__main__":
    unittest.main()
