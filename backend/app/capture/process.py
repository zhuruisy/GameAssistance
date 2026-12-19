"""Parent-side controller for the independent capture worker process.

``ProcessCapture`` implements the :class:`app.capture.base.CaptureSource`
protocol using a spawned ``multiprocessing`` worker process:

- ``latest_frame()`` reads directly from OS shared memory (``SharedFrameBuffer``)
  synchronously with zero locks and sub-millisecond latency.
- ``recent_frames()``, ``recent_mp4()``, and ``stats()`` talk to the worker
  over a request/response ``multiprocessing.Pipe`` offloaded via
  ``asyncio.to_thread`` and serialized with an ``asyncio.Lock``.
- ``window_closed`` reads a dedicated cross-process ``multiprocessing.Event``
  so window closure is observed immediately without polling the Pipe.
"""

from __future__ import annotations

import asyncio
import math
import multiprocessing
import time
from collections.abc import Callable
from multiprocessing.connection import Connection
from types import TracebackType
from typing import Any, Self

from app.capture.base import (
    CaptureConfig,
    CapturedFrame,
    CaptureError,
    ClipResult,
    EncodedFrame,
)
from app.capture.buffers import SharedFrameBuffer
from app.capture.worker import run_capture_worker

DEFAULT_STARTUP_TIMEOUT_SECONDS = 5.0
DEFAULT_RPC_TIMEOUT_SECONDS = 5.0
DEFAULT_STOP_JOIN_TIMEOUT_SECONDS = 3.0
POLL_SLICE_SECONDS = 0.05


def _poll_reply(
    pipe_connection: Connection,
    worker_process: Any,
    timeout_seconds: float,
    *,
    context: str,
) -> tuple[str, Any]:
    """Wait synchronously for one reply tuple from the worker over ``pipe_connection``."""
    deadline = time.monotonic() + timeout_seconds
    while True:
        remaining_seconds = deadline - time.monotonic()
        if remaining_seconds <= 0:
            raise CaptureError(f"Timed out after {timeout_seconds:.1f}s {context}.")

        wait_seconds = min(POLL_SLICE_SECONDS, remaining_seconds)
        try:
            ready = pipe_connection.poll(wait_seconds)
        except (BrokenPipeError, EOFError, OSError) as error:
            raise CaptureError(
                f"Lost connection to capture worker while {context}: {error}"
            ) from error

        if ready:
            try:
                reply = pipe_connection.recv()
            except (BrokenPipeError, EOFError, OSError) as error:
                raise CaptureError(
                    f"Capture worker closed pipe while {context}: {error}"
                ) from error
            if (
                not isinstance(reply, tuple)
                or len(reply) != 2
                or not isinstance(reply[0], str)
            ):
                raise CaptureError(f"Malformed reply from capture worker: {reply!r}")
            return reply

        if not worker_process.is_alive():
            # Drain one final queued message in case the worker sent ("error", ...)
            # right before exiting.
            try:
                if pipe_connection.poll(0):
                    reply = pipe_connection.recv()
                    if (
                        isinstance(reply, tuple)
                        and len(reply) == 2
                        and isinstance(reply[0], str)
                    ):
                        return reply
            except (BrokenPipeError, EOFError, OSError):
                pass
            raise CaptureError(
                f"Capture worker exited unexpectedly while {context} "
                f"(exitcode={worker_process.exitcode})."
            )


def _pipe_rpc(
    pipe_connection: Connection,
    worker_process: Any,
    message: tuple[str, Any],
    timeout_seconds: float,
) -> tuple[str, Any]:
    """Send one RPC request over ``pipe_connection`` and wait for its matching reply."""
    command = message[0]
    try:
        pipe_connection.send(message)
    except (BrokenPipeError, EOFError, OSError) as error:
        raise CaptureError(
            f"Failed to send {command!r} to capture worker: {error}"
        ) from error
    return _poll_reply(
        pipe_connection,
        worker_process,
        timeout_seconds,
        context=f"waiting for {command!r} reply",
    )


def _stop_worker_sync(
    worker_process: Any | None,
    pipe_connection: Connection | None,
    stop_event: Any | None,
    join_timeout_seconds: float,
) -> None:
    """Stop the worker process gracefully with terminate/kill fallback."""
    if stop_event is not None:
        try:
            stop_event.set()
        except OSError:
            pass

    if (
        worker_process is not None
        and worker_process.is_alive()
        and pipe_connection is not None
    ):
        try:
            pipe_connection.send(("stop", {}))
        except (BrokenPipeError, EOFError, OSError):
            pass

    if worker_process is not None and worker_process.pid is not None:
        try:
            worker_process.join(timeout=join_timeout_seconds)
            if worker_process.is_alive():
                worker_process.terminate()
                worker_process.join(timeout=2.0)
            if worker_process.is_alive():
                worker_process.kill()
                worker_process.join(timeout=1.0)
        finally:
            try:
                worker_process.close()
            except (OSError, ValueError):
                pass
    elif worker_process is not None:
        try:
            worker_process.close()
        except (OSError, ValueError):
            pass

    if pipe_connection is not None:
        try:
            pipe_connection.close()
        except OSError:
            pass


class ProcessCapture:
    """Continuous dual-buffer capture backed by an independent worker process.

    Implements :class:`app.capture.base.CaptureSource` and supports
    ``async with ProcessCapture(config) as capture_session:``.
    """

    def __init__(
        self,
        config: CaptureConfig,
        *,
        rpc_timeout_seconds: float = DEFAULT_RPC_TIMEOUT_SECONDS,
        stop_join_timeout_seconds: float = DEFAULT_STOP_JOIN_TIMEOUT_SECONDS,
        _worker_target: Callable[..., None] = run_capture_worker,
    ) -> None:
        if not math.isfinite(rpc_timeout_seconds) or rpc_timeout_seconds <= 0:
            raise ValueError("rpc_timeout_seconds must be finite and positive.")
        if (
            not math.isfinite(stop_join_timeout_seconds)
            or stop_join_timeout_seconds <= 0
        ):
            raise ValueError("stop_join_timeout_seconds must be finite and positive.")

        self._config = config
        self._rpc_timeout_seconds = float(rpc_timeout_seconds)
        self._stop_join_timeout_seconds = float(stop_join_timeout_seconds)
        self._worker_target = _worker_target

        self._frame_buffer: SharedFrameBuffer | None = None
        self._worker_process: Any | None = None
        self._command_pipe: Connection | None = None
        self._stop_event: Any | None = None
        self._window_closed_event: Any | None = None
        self._window_closed_latched = False
        self._worker_pid: int | None = None
        self._rpc_lock = asyncio.Lock()

    @property
    def config(self) -> CaptureConfig:
        """Configuration used for this capture session."""
        return self._config

    @property
    def pid(self) -> int | None:
        """OS process ID of the capture worker, or ``None`` if not running."""
        if self._worker_process is None or not self._worker_process.is_alive():
            return None
        return self._worker_pid

    @property
    def is_alive(self) -> bool:
        """Whether the capture worker process is currently running."""
        return self._worker_process is not None and bool(self._worker_process.is_alive())

    @property
    def window_closed(self) -> bool:
        """Whether the target window has closed since capture started."""
        if self._window_closed_latched:
            return True
        if (
            self._window_closed_event is not None
            and self._window_closed_event.is_set()
        ):
            self._window_closed_latched = True
            return True
        return False

    async def start(
        self,
        startup_timeout_seconds: float = DEFAULT_STARTUP_TIMEOUT_SECONDS,
    ) -> None:
        """Spawn the worker process and wait until the first frame is ready."""
        if not math.isfinite(startup_timeout_seconds) or startup_timeout_seconds <= 0:
            raise ValueError("startup_timeout_seconds must be finite and positive.")
        if self.is_alive:
            raise CaptureError("ProcessCapture is already running.")

        # Clean up any leftover handles from a previously crashed worker.
        if (
            self._frame_buffer is not None
            or self._worker_process is not None
            or self._command_pipe is not None
        ):
            await self.stop()

        self._window_closed_latched = False
        frame_buffer = SharedFrameBuffer.create(max_side=self._config.frame_max_side)
        process_context = multiprocessing.get_context("spawn")
        parent_pipe, child_pipe = process_context.Pipe(duplex=True)
        stop_event = process_context.Event()
        window_closed_event = process_context.Event()

        worker_process = process_context.Process(
            target=self._worker_target,
            args=(
                self._config,
                frame_buffer.name,
                child_pipe,
                stop_event,
                window_closed_event,
            ),
            name="capture-worker",
            daemon=True,
        )

        self._frame_buffer = frame_buffer
        self._command_pipe = parent_pipe
        self._stop_event = stop_event
        self._window_closed_event = window_closed_event
        self._worker_process = worker_process

        try:
            try:
                worker_process.start()
            finally:
                # Parent must close its copy of the child's pipe end immediately
                # so EOF is detected reliably if the worker exits.
                child_pipe.close()

            self._worker_pid = worker_process.pid
            kind, payload = await asyncio.to_thread(
                _poll_reply,
                parent_pipe,
                worker_process,
                startup_timeout_seconds,
                context="waiting for worker startup handshake",
            )
            if kind == "ready":
                if isinstance(payload, dict) and isinstance(payload.get("pid"), int):
                    self._worker_pid = payload["pid"]
                return
            if kind == "error":
                raise CaptureError(str(payload))
            raise CaptureError(f"Unexpected startup handshake from worker: {kind!r}")
        except BaseException:
            await self.stop()
            raise

    async def stop(self) -> None:
        """Stop the worker process and release Pipe and SharedMemory (idempotent)."""
        if (
            self._window_closed_event is not None
            and self._window_closed_event.is_set()
        ):
            self._window_closed_latched = True

        worker_process = self._worker_process
        command_pipe = self._command_pipe
        stop_event = self._stop_event
        frame_buffer = self._frame_buffer

        self._worker_process = None
        self._command_pipe = None
        self._stop_event = None
        self._window_closed_event = None
        self._frame_buffer = None
        self._worker_pid = None

        try:
            if (
                worker_process is not None
                or command_pipe is not None
                or stop_event is not None
            ):
                await asyncio.to_thread(
                    _stop_worker_sync,
                    worker_process,
                    command_pipe,
                    stop_event,
                    self._stop_join_timeout_seconds,
                )
        finally:
            # Close and unlink SharedMemory only after the worker process has exited.
            if frame_buffer is not None:
                try:
                    frame_buffer.close()
                finally:
                    frame_buffer.unlink()

    def latest_frame(self) -> CapturedFrame | None:
        """Read the newest frame directly from shared memory without locking."""
        frame_buffer = self._frame_buffer
        if frame_buffer is None or frame_buffer.is_closed:
            return None
        return frame_buffer.read_latest()

    async def _rpc(
        self,
        command: str,
        payload: dict[str, Any],
        *,
        expected_kind: str,
        timeout_seconds: float | None = None,
    ) -> Any:
        """Execute one serialized request/response call against the worker."""
        rpc_timeout = (
            self._rpc_timeout_seconds if timeout_seconds is None else timeout_seconds
        )
        async with self._rpc_lock:
            worker_process = self._worker_process
            command_pipe = self._command_pipe
            if (
                worker_process is None
                or command_pipe is None
                or not worker_process.is_alive()
            ):
                raise CaptureError("Capture worker is not running.")

            kind, reply_payload = await asyncio.to_thread(
                _pipe_rpc,
                command_pipe,
                worker_process,
                (command, payload),
                rpc_timeout,
            )

        if kind == expected_kind:
            return reply_payload
        if kind == "not_implemented":
            raise NotImplementedError(str(reply_payload))
        if kind == "error":
            raise CaptureError(str(reply_payload))
        raise CaptureError(
            f"Unexpected reply {kind!r} for worker command {command!r}."
        )

    async def recent_frames(self, seconds: float) -> list[EncodedFrame]:
        """Return compressed frames from the last ``seconds`` of the video buffer."""
        if math.isnan(seconds):
            raise ValueError("seconds must not be NaN.")
        frames = await self._rpc(
            "get_frames",
            {"seconds": float(seconds)},
            expected_kind="frames",
        )
        return list(frames)

    async def recent_mp4(self, seconds: float) -> ClipResult:
        """Mux the last ``seconds`` of the video buffer into an in-memory MP4 clip."""
        if math.isnan(seconds):
            raise ValueError("seconds must not be NaN.")
        clip = await self._rpc(
            "get_mp4",
            {"seconds": float(seconds)},
            expected_kind="mp4",
            timeout_seconds=max(self._rpc_timeout_seconds, 15.0),
        )
        return clip

    async def stats(self) -> dict[str, Any]:
        """Fetch live diagnostics from the worker (PID, FPS, video buffer size)."""
        worker_stats = await self._rpc("stats", {}, expected_kind="stats")
        if isinstance(worker_stats, dict) and self._frame_buffer is not None:
            worker_stats = dict(worker_stats)
            worker_stats["shared_memory_bytes"] = self._frame_buffer.total_bytes
        return worker_stats

    async def __aenter__(self) -> Self:
        await self.start()
        return self

    async def __aexit__(
        self,
        exception_type: type[BaseException] | None,
        exception_value: BaseException | None,
        exception_traceback: TracebackType | None,
    ) -> None:
        await self.stop()
