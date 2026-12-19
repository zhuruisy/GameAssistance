"""Independent capture worker process for continuous dual-buffer capture.

This module runs inside a spawned ``multiprocessing`` child process so that
``windows-capture``, OpenCV resizing, and JPEG encoding stay completely
isolated from the main process's GIL and ``asyncio`` event loop.

Heavy native libraries (``cv2``, ``windows_capture``) are imported lazily
inside :func:`run_capture_worker` so importing this module in the parent
process stays lightweight and never loads Windows Graphics Capture DLLs.
"""

from __future__ import annotations

import math
import os
import signal
import threading
import time
from multiprocessing.connection import Connection
from typing import TYPE_CHECKING, Any, Protocol

from app.capture.base import CaptureConfig, CaptureError, EncodedFrame
from app.capture.buffers import SharedFrameBuffer, VideoRingBuffer

if TYPE_CHECKING:
    from collections.abc import Callable

    import numpy as np

# Poll intervals (seconds) for the worker startup wait and IPC command loop.
STARTUP_POLL_INTERVAL_SECONDS = 0.02
IPC_POLL_INTERVAL_SECONDS = 0.05


class _EventLike(Protocol):
    """Minimal subset of ``threading.Event`` / ``multiprocessing.Event``."""

    def is_set(self) -> bool: ...
    def set(self) -> None: ...


def _capture_interval_milliseconds(capture_fps: float) -> int:
    """Convert target ``capture_fps`` into ``WindowsCapture`` millisecond interval."""
    return max(1, round(1000.0 / capture_fps))


def _video_buffer_max_frames(config: CaptureConfig) -> int:
    """Compute a safe hard frame cap matching ``video_seconds * video_fps``."""
    return max(2, math.ceil(config.video_seconds * config.video_fps) + 4)


def _encode_bgr_to_jpeg(
    bgr_image: np.ndarray,
    *,
    max_side: int,
    quality: int,
) -> tuple[bytes, int, int]:
    """Optionally resize a BGR array to ``max_side`` and compress it to JPEG.

    Returns ``(jpeg_bytes, width, height)`` of the encoded image.
    """
    import cv2

    from app.encode import scaled_size

    height, width = int(bgr_image.shape[0]), int(bgr_image.shape[1])
    new_width, new_height = scaled_size(width, height, max_side)
    if (new_width, new_height) != (width, height):
        target_image = cv2.resize(
            bgr_image, (new_width, new_height), interpolation=cv2.INTER_AREA
        )
    else:
        target_image = bgr_image

    succeeded, encoded = cv2.imencode(
        ".jpg", target_image, [cv2.IMWRITE_JPEG_QUALITY, quality]
    )
    if not succeeded:
        raise RuntimeError("OpenCV could not encode the frame as JPEG.")
    return encoded.tobytes(), new_width, new_height


def _handle_command(
    message: Any,
    *,
    video_buffer: VideoRingBuffer,
    get_stats: Callable[[], dict[str, Any]],
) -> tuple[tuple[str, Any], bool]:
    """Process one IPC command tuple and return ``(reply, should_stop)``.

    All expected errors are returned as structured tuples instead of raising,
    keeping the worker alive until an explicit stop or parent disconnect.
    """
    if not isinstance(message, tuple) or len(message) != 2:
        return ("error", f"Malformed worker command: {message!r}"), False

    command, payload = message
    if not isinstance(command, str):
        return ("error", f"Invalid command name: {command!r}"), False

    if command == "stop":
        return ("stopped", {}), True

    if command == "stats":
        return ("stats", get_stats()), False

    if command == "get_frames":
        if not isinstance(payload, dict) or "seconds" not in payload:
            return ("error", "get_frames requires {'seconds': float}."), False
        try:
            seconds = float(payload["seconds"])
            frames = video_buffer.slice_seconds(seconds)
        except (TypeError, ValueError) as error:
            return ("error", str(error)), False
        return ("frames", frames), False

    if command == "get_mp4":
        if not isinstance(payload, dict) or "seconds" not in payload:
            return ("error", "get_mp4 requires {'seconds': float}."), False
        try:
            seconds = float(payload["seconds"])
            clip = video_buffer.export_mp4(seconds)
        except NotImplementedError as error:
            return ("not_implemented", str(error)), False
        except (CaptureError, TypeError, ValueError, RuntimeError) as error:
            return ("error", str(error)), False
        return ("mp4", clip), False

    return ("error", f"Unknown worker command: {command!r}"), False


def _safe_send(pipe_connection: Connection, message: tuple[str, Any]) -> bool:
    """Send a reply over ``pipe_connection``, returning False if parent closed it."""
    try:
        pipe_connection.send(message)
        return True
    except (BrokenPipeError, EOFError, OSError):
        return False


def run_capture_worker(
    config: CaptureConfig,
    shared_memory_name: str,
    command_pipe: Connection,
    stop_event: _EventLike,
    window_closed_event: _EventLike,
) -> None:
    """Entry point for the independent capture worker process.

    Protocol on ``command_pipe``:
    - Startup handshake (worker -> parent): ``("ready", info_dict)`` once the
      first frame has been written to shared memory, or ``("error", reason)``
      if startup fails before the first frame arrives.
    - Request/response loop (parent -> worker -> parent):
      ``("get_frames", {"seconds": ...})`` -> ``("frames", list[EncodedFrame])``
      ``("get_mp4", {"seconds": ...})``    -> ``("mp4", ClipResult)`` or
                                              ``("not_implemented", message)``
      ``("stats", {})``                    -> ``("stats", dict)``
      ``("stop", {})``                     -> ``("stopped", {})`` and exit.

    When the target window closes, ``window_closed_event`` is set immediately
    and the worker stays alive to serve final ``get_frames`` / ``stats``
    requests until ``stop_event`` or ``("stop", {})`` arrives.
    """
    # Let the parent process own Ctrl+C handling and drive graceful shutdown.
    try:
        signal.signal(signal.SIGINT, signal.SIG_IGN)
    except (ValueError, OSError):
        pass

    # Lazy-import native libraries inside the worker process only.
    import cv2
    from windows_capture import Frame, InternalCaptureControl, WindowsCapture

    from app.encode import scaled_size

    # Prevent OpenCV from spawning thread bursts that compete with the game.
    cv2.setNumThreads(1)

    frame_buffer: SharedFrameBuffer | None = None
    capture_control: Any = None

    try:
        frame_buffer = SharedFrameBuffer.attach(
            shared_memory_name,
            max_side=config.frame_max_side,
        )
        video_buffer = VideoRingBuffer(
            max_seconds=config.video_seconds,
            max_frames=_video_buffer_max_frames(config),
        )

        video_interval = 1.0 / config.video_fps
        last_video_at = float("-inf")
        started_at = time.monotonic()

        first_frame_event = threading.Event()
        state_lock = threading.Lock()
        frames_captured = 0
        frames_skipped = 0
        last_frame_sequence = 0
        last_frame_size = (0, 0)
        last_frame_at: float | None = None
        callback_error: str | None = None

        capture = WindowsCapture(
            cursor_capture=config.cursor_capture,
            draw_border=config.draw_border,
            minimum_update_interval=_capture_interval_milliseconds(config.capture_fps),
            window_name=config.window_name,
            window_hwnd=config.window_hwnd,
        )

        @capture.event
        def on_frame_arrived(
            frame: Frame, capture_control_inner: InternalCaptureControl
        ) -> None:
            nonlocal last_video_at
            nonlocal frames_captured
            nonlocal frames_skipped
            nonlocal last_frame_sequence
            nonlocal last_frame_size
            nonlocal last_frame_at
            nonlocal callback_error

            if stop_event.is_set():
                capture_control_inner.stop()
                return

            if frame.width <= 0 or frame.height <= 0:
                with state_lock:
                    frames_skipped += 1
                return

            try:
                now = time.monotonic()
                raw_bgr = cv2.cvtColor(frame.frame_buffer, cv2.COLOR_BGRA2BGR)
                frame_width, frame_height = scaled_size(
                    frame.width, frame.height, config.frame_max_side
                )
                if (frame_width, frame_height) != (frame.width, frame.height):
                    frame_bgr = cv2.resize(
                        raw_bgr,
                        (frame_width, frame_height),
                        interpolation=cv2.INTER_AREA,
                    )
                else:
                    frame_bgr = raw_bgr

                assert frame_buffer is not None
                sequence = frame_buffer.write(
                    frame_bgr,
                    captured_at=now,
                    wgc_timespan=frame.timespan,
                )

                if now - last_video_at >= video_interval:
                    # Reuse already-scaled BGR whenever video_max_side <= frame_max_side
                    # to avoid resizing the full window frame twice.
                    video_source = (
                        raw_bgr
                        if config.video_max_side > config.frame_max_side
                        else frame_bgr
                    )
                    jpeg_bytes, video_width, video_height = _encode_bgr_to_jpeg(
                        video_source,
                        max_side=config.video_max_side,
                        quality=config.jpeg_quality,
                    )
                    video_buffer.append(
                        EncodedFrame(
                            jpeg_bytes=jpeg_bytes,
                            width=video_width,
                            height=video_height,
                            captured_at=now,
                            wgc_timespan=frame.timespan,
                        )
                    )
                    last_video_at = now

                with state_lock:
                    frames_captured += 1
                    last_frame_sequence = sequence
                    last_frame_size = (frame_width, frame_height)
                    last_frame_at = now

                if not first_frame_event.is_set():
                    first_frame_event.set()
            except Exception as error:
                with state_lock:
                    if callback_error is None:
                        callback_error = f"{type(error).__name__}: {error}"
                first_frame_event.set()
                capture_control_inner.stop()

        @capture.event
        def on_closed() -> None:
            window_closed_event.set()

        capture_control = capture.start_free_threaded()

        # Wait until the first frame lands, the window closes, capture ends,
        # or the parent cancels startup.
        while not first_frame_event.is_set():
            if stop_event.is_set():
                return
            if window_closed_event.is_set() and not first_frame_event.is_set():
                _safe_send(
                    command_pipe,
                    ("error", "Target window closed before the first frame arrived."),
                )
                return
            if capture_control.is_finished() and not first_frame_event.is_set():
                _safe_send(
                    command_pipe,
                    ("error", "Capture stopped before the first frame arrived."),
                )
                return
            try:
                if command_pipe.poll(STARTUP_POLL_INTERVAL_SECONDS):
                    message = command_pipe.recv()
                    if (
                        isinstance(message, tuple)
                        and len(message) == 2
                        and message[0] == "stop"
                    ):
                        _safe_send(command_pipe, ("stopped", {}))
                        return
            except (BrokenPipeError, EOFError, OSError):
                return

        with state_lock:
            startup_error = callback_error
            first_width, first_height = last_frame_size
            first_sequence = last_frame_sequence

        if startup_error is not None:
            _safe_send(
                command_pipe,
                ("error", f"Capture callback failed on first frame: {startup_error}"),
            )
            return

        if not _safe_send(
            command_pipe,
            (
                "ready",
                {
                    "pid": os.getpid(),
                    "width": first_width,
                    "height": first_height,
                    "sequence": first_sequence,
                },
            ),
        ):
            return

        def get_stats() -> dict[str, Any]:
            with state_lock:
                captured = frames_captured
                skipped = frames_skipped
                current_sequence = last_frame_sequence
                current_width, current_height = last_frame_size
                last_at = last_frame_at
                current_callback_error = callback_error

            video_stats = video_buffer.stats()
            return {
                "pid": os.getpid(),
                "uptime_seconds": time.monotonic() - started_at,
                "frames_captured": captured,
                "frames_skipped": skipped,
                "last_sequence": current_sequence,
                "frame_width": current_width,
                "frame_height": current_height,
                "last_frame_at": last_at,
                "window_closed": window_closed_event.is_set(),
                "capture_finished": bool(capture_control.is_finished()),
                "callback_error": current_callback_error,
                "video_frame_count": video_stats["frame_count"],
                "video_duration_seconds": video_stats["duration_seconds"],
                "video_total_bytes": video_stats["total_bytes"],
            }

        # Main IPC loop: keep running even after window_closed_event so the
        # parent can inspect final frames/stats before calling stop().
        while not stop_event.is_set():
            try:
                has_message = command_pipe.poll(IPC_POLL_INTERVAL_SECONDS)
            except (BrokenPipeError, EOFError, OSError):
                break

            if not has_message:
                continue

            try:
                message = command_pipe.recv()
            except (BrokenPipeError, EOFError, OSError):
                break

            reply, should_stop = _handle_command(
                message,
                video_buffer=video_buffer,
                get_stats=get_stats,
            )
            if not _safe_send(command_pipe, reply):
                break
            if should_stop:
                break
    except Exception as error:
        _safe_send(command_pipe, ("error", f"{type(error).__name__}: {error}"))
    finally:
        # Stop the Rust capture thread FIRST so on_frame_arrived can never race
        # with SharedFrameBuffer.close().
        stop_event.set()
        if capture_control is not None:
            try:
                if not capture_control.is_finished():
                    capture_control.stop()
            except Exception:
                pass
        if frame_buffer is not None:
            frame_buffer.close()
        try:
            command_pipe.close()
        except OSError:
            pass
