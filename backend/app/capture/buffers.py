"""In-memory frame and video buffers for continuous window capture.

This module provides the two memory buffers behind ``CaptureSource``:

- ``SharedFrameBuffer`` — a fixed-size, lock-free multi-slot BGR ring buffer
  backed by ``multiprocessing.shared_memory.SharedMemory`` and protected by a
  per-slot Seqlock sequence counter.
- ``VideoRingBuffer`` — a worker-private bounded ``collections.deque`` of
  compressed ``EncodedFrame`` snapshots guarded by a lightweight
  ``threading.Lock`` for O(1) memory accounting and microsecond slicing.

``SharedFrameBuffer`` binary layout (little-endian, all 8-byte fields 8-byte
aligned, every slot 16-byte aligned)::

    Offset 0..16: Global Header (16 B)
        +0..4    latest_slot    uint32 (0xFFFFFFFF means no frame written yet)
        +4..16   reserved       12 B

    Slot i (offset = 16 + i * slot_stride):
        Slot Header (48 B):
            +0..8    sequence       uint64 (odd = writing, even = complete; frame_number = sequence // 2)
            +8..12   width          uint32
            +12..16  height         uint32
            +16..20  payload_bytes  uint32
            +20..24  padding        4 B (aligns float64 to +24)
            +24..32  captured_at    float64 (time.monotonic() seconds)
            +32..40  wgc_timespan   int64   (WGC 100-ns ticks)
            +40..48  reserved       8 B
        Pixel Payload (max_side * max_side * 3 B, padded up to 16-byte stride):
            contiguous uint8 BGR bytes of shape (height, width, 3)
"""

import math
import struct
import threading
from collections import deque
from multiprocessing.shared_memory import SharedMemory
from types import TracebackType
from typing import Self

import numpy as np

from app.capture.base import CapturedFrame, CaptureError, ClipResult, EncodedFrame

DEFAULT_MAX_SIDE = 1280
DEFAULT_SLOTS = 3
NO_SLOT = 0xFFFFFFFF

DEFAULT_VIDEO_SECONDS = 15.0
DEFAULT_VIDEO_MAX_FRAMES = 64

GLOBAL_HEADER_SIZE = 16
GLOBAL_SLOT_STRUCT = struct.Struct("<I")

SLOT_HEADER_SIZE = 48
SEQUENCE_STRUCT = struct.Struct("<Q")
METADATA_STRUCT = struct.Struct("<III4xdq")


def _align_up_16(size: int) -> int:
    return (size + 15) & ~15


class SharedFrameBuffer:
    """Single-writer, lock-free multi-slot BGR frame buffer in shared memory.

    The parent process calls :meth:`create` (owning lifecycle cleanup via
    :meth:`close` and :meth:`unlink`) and reads frames with
    :meth:`read_latest`. The capture worker process calls :meth:`attach`
    (calling only :meth:`close` on exit) and writes frames with :meth:`write`.

    No ``memoryview`` or ``numpy.ndarray`` pointing into ``SharedMemory.buf``
    is ever stored on the instance or returned to callers, so :meth:`close`
    never fails with ``BufferError: cannot close exported pointers exist``.
    """

    def __init__(
        self,
        shared_memory: SharedMemory,
        *,
        max_side: int,
        slots: int,
        owner: bool,
    ) -> None:
        self._shared_memory = shared_memory
        self._shared_memory_name = shared_memory.name
        self._max_side = max_side
        self._slots = slots
        self._owner = owner

        self._slot_payload_bytes = max_side * max_side * 3
        self._slot_stride = _align_up_16(
            SLOT_HEADER_SIZE + self._slot_payload_bytes
        )
        self._total_bytes = GLOBAL_HEADER_SIZE + slots * self._slot_stride

        # Writer-side state (single writer only).
        self._last_written_slot = -1
        self._next_sequence = 1

        self._closed = False
        self._unlinked = False

    @classmethod
    def buffer_size(
        cls,
        max_side: int = DEFAULT_MAX_SIDE,
        slots: int = DEFAULT_SLOTS,
    ) -> int:
        """Return the minimum shared-memory byte size for ``(max_side, slots)``."""
        cls._validate_geometry(max_side=max_side, slots=slots)
        slot_payload_bytes = max_side * max_side * 3
        slot_stride = _align_up_16(SLOT_HEADER_SIZE + slot_payload_bytes)
        return GLOBAL_HEADER_SIZE + slots * slot_stride

    @classmethod
    def create(
        cls,
        max_side: int = DEFAULT_MAX_SIDE,
        slots: int = DEFAULT_SLOTS,
    ) -> Self:
        """Allocate a new shared-memory ring buffer owned by the caller."""
        total_bytes = cls.buffer_size(max_side=max_side, slots=slots)
        try:
            shared_memory = SharedMemory(create=True, size=total_bytes)
        except OSError as error:
            raise CaptureError(
                f"Failed to create shared frame buffer ({total_bytes} bytes): {error}"
            ) from error

        try:
            instance = cls(shared_memory, max_side=max_side, slots=slots, owner=True)
            memory_view = instance._require_memory_view()
            GLOBAL_SLOT_STRUCT.pack_into(memory_view, 0, NO_SLOT)
            for slot_index in range(slots):
                SEQUENCE_STRUCT.pack_into(
                    memory_view, instance._slot_offset(slot_index), 0
                )
            return instance
        except Exception:
            shared_memory.close()
            try:
                shared_memory.unlink()
            except FileNotFoundError:
                pass
            raise

    @classmethod
    def attach(
        cls,
        name: str,
        max_side: int = DEFAULT_MAX_SIDE,
        slots: int = DEFAULT_SLOTS,
    ) -> Self:
        """Attach to an existing shared-memory ring buffer created by another process."""
        if not name or not name.strip():
            raise ValueError("Shared memory name must not be empty.")
        expected_bytes = cls.buffer_size(max_side=max_side, slots=slots)

        try:
            shared_memory = SharedMemory(name=name, create=False)
        except (FileNotFoundError, OSError) as error:
            raise CaptureError(
                f"Failed to attach to shared frame buffer {name!r}: {error}"
            ) from error

        # Windows rounds SharedMemory allocations up to 4 KB page multiples,
        # so shared_memory.size may legitimately be larger than expected_bytes.
        if shared_memory.size < expected_bytes:
            actual_size = shared_memory.size
            shared_memory.close()
            raise CaptureError(
                f"Shared frame buffer {name!r} is too small: "
                f"got {actual_size} bytes, expected at least {expected_bytes} bytes."
            )

        return cls(shared_memory, max_side=max_side, slots=slots, owner=False)

    @staticmethod
    def _validate_geometry(*, max_side: int, slots: int) -> None:
        if max_side <= 0:
            raise ValueError("max_side must be positive.")
        if slots < 2:
            raise ValueError("slots must be at least 2.")

    @property
    def name(self) -> str:
        """OS shared-memory segment name to pass to a worker process."""
        return self._shared_memory_name

    @property
    def max_side(self) -> int:
        return self._max_side

    @property
    def slots(self) -> int:
        return self._slots

    @property
    def slot_payload_bytes(self) -> int:
        return self._slot_payload_bytes

    @property
    def slot_stride(self) -> int:
        return self._slot_stride

    @property
    def total_bytes(self) -> int:
        """Logical byte size of the header plus all slots."""
        return self._total_bytes

    @property
    def is_closed(self) -> bool:
        return self._closed

    def _slot_offset(self, slot_index: int) -> int:
        return GLOBAL_HEADER_SIZE + slot_index * self._slot_stride

    def _require_memory_view(self) -> memoryview:
        if self._closed or self._shared_memory.buf is None:
            raise CaptureError("SharedFrameBuffer is closed.")
        return self._shared_memory.buf

    def write(
        self,
        bgr_image: np.ndarray,
        captured_at: float,
        wgc_timespan: int,
    ) -> int:
        """Write one scaled BGR frame into the next slot and publish it.

        Returns the monotonically increasing 1-based frame sequence number.
        """
        memory_view = self._require_memory_view()

        if bgr_image.ndim != 3 or bgr_image.shape[2] != 3:
            raise ValueError(
                f"Expected BGR array with shape (H, W, 3), got {bgr_image.shape}."
            )
        if bgr_image.dtype != np.uint8:
            raise ValueError(
                f"Expected uint8 BGR array, got dtype {bgr_image.dtype}."
            )

        height, width = int(bgr_image.shape[0]), int(bgr_image.shape[1])
        if height <= 0 or width <= 0:
            raise ValueError(
                f"Frame dimensions must be positive, got {width}x{height}."
            )
        if height > self._max_side or width > self._max_side:
            raise ValueError(
                f"Frame {width}x{height} exceeds max_side={self._max_side}."
            )

        contiguous_image = np.ascontiguousarray(bgr_image)
        payload_bytes = contiguous_image.nbytes
        if payload_bytes > self._slot_payload_bytes:
            raise ValueError(
                f"Frame payload ({payload_bytes} bytes) exceeds slot capacity "
                f"({self._slot_payload_bytes} bytes)."
            )

        frame_sequence = self._next_sequence
        odd_sequence = 2 * frame_sequence - 1
        even_sequence = 2 * frame_sequence
        target_slot = (self._last_written_slot + 1) % self._slots
        slot_offset = self._slot_offset(target_slot)
        payload_start = slot_offset + SLOT_HEADER_SIZE

        # Seqlock write protocol:
        # 1. Mark slot as in-progress with an odd sequence number.
        SEQUENCE_STRUCT.pack_into(memory_view, slot_offset, odd_sequence)

        # 2. Write metadata and pixel payload into the slot.
        METADATA_STRUCT.pack_into(
            memory_view,
            slot_offset + 8,
            width,
            height,
            payload_bytes,
            captured_at,
            wgc_timespan,
        )
        with memoryview(contiguous_image).cast("B") as source_bytes:
            memory_view[payload_start : payload_start + payload_bytes] = source_bytes

        # 3. Mark slot complete with an even sequence number.
        SEQUENCE_STRUCT.pack_into(memory_view, slot_offset, even_sequence)

        # 4. Publish the completed slot index to readers.
        GLOBAL_SLOT_STRUCT.pack_into(memory_view, 0, target_slot)

        self._last_written_slot = target_slot
        self._next_sequence = frame_sequence + 1
        return frame_sequence

    def read_latest(self, max_retries: int = 5) -> CapturedFrame | None:
        """Read the newest complete frame without locking.

        Returns an owned ``CapturedFrame`` copy detached from shared memory, or
        ``None`` if no frame has been published yet (or all retries raced with
        an active writer).
        """
        memory_view = self._require_memory_view()
        if max_retries < 1:
            raise ValueError("max_retries must be at least 1.")

        for _ in range(max_retries):
            (slot_index,) = GLOBAL_SLOT_STRUCT.unpack_from(memory_view, 0)
            if slot_index == NO_SLOT:
                return None
            if slot_index >= self._slots:
                continue

            slot_offset = self._slot_offset(slot_index)
            (sequence_before,) = SEQUENCE_STRUCT.unpack_from(memory_view, slot_offset)
            if sequence_before == 0 or (sequence_before & 1):
                continue

            width, height, payload_bytes, captured_at, wgc_timespan = (
                METADATA_STRUCT.unpack_from(memory_view, slot_offset + 8)
            )
            if (
                width == 0
                or height == 0
                or width > self._max_side
                or height > self._max_side
                or payload_bytes != width * height * 3
                or payload_bytes > self._slot_payload_bytes
            ):
                continue

            payload_start = slot_offset + SLOT_HEADER_SIZE
            image_bgr = np.empty((height, width, 3), dtype=np.uint8)
            with (
                memory_view[payload_start : payload_start + payload_bytes] as source_bytes,
                memoryview(image_bgr).cast("B") as destination_bytes,
            ):
                destination_bytes[:] = source_bytes

            (sequence_after,) = SEQUENCE_STRUCT.unpack_from(memory_view, slot_offset)
            if sequence_before == sequence_after:
                return CapturedFrame(
                    image_bgr=image_bgr,
                    width=width,
                    height=height,
                    sequence=sequence_before // 2,
                    captured_at=captured_at,
                    wgc_timespan=wgc_timespan,
                )

        return None

    def close(self) -> None:
        """Close this process's handle to the shared memory (idempotent)."""
        if self._closed:
            return
        self._shared_memory.close()
        self._closed = True

    def unlink(self) -> None:
        """Request OS removal of the shared memory segment (idempotent)."""
        if self._unlinked:
            return
        try:
            self._shared_memory.unlink()
        except FileNotFoundError:
            pass
        self._unlinked = True

    def __enter__(self) -> Self:
        self._require_memory_view()
        return self

    def __exit__(
        self,
        exception_type: type[BaseException] | None,
        exception_value: BaseException | None,
        exception_traceback: TracebackType | None,
    ) -> None:
        try:
            self.close()
        finally:
            if self._owner:
                self.unlink()


class VideoRingBuffer:
    """Thread-safe rolling buffer of compressed JPEG frames in worker-private RAM.

    Frames are pushed by the capture thread via :meth:`append` and read on
    demand by the worker's IPC loop via :meth:`slice_seconds` and
    :meth:`stats`. Because ``EncodedFrame`` is immutable, :meth:`slice_seconds`
    returns a fast shallow list copy under a microsecond lock without blocking
    frame capture.
    """

    def __init__(
        self,
        max_seconds: float = DEFAULT_VIDEO_SECONDS,
        max_frames: int = DEFAULT_VIDEO_MAX_FRAMES,
    ) -> None:
        if not math.isfinite(max_seconds) or max_seconds <= 0:
            raise ValueError("max_seconds must be finite and positive.")
        if max_frames < 1:
            raise ValueError("max_frames must be at least 1.")

        self._max_seconds = float(max_seconds)
        self._max_frames = int(max_frames)
        self._frames: deque[EncodedFrame] = deque()
        self._total_bytes = 0
        self._lock = threading.Lock()

    @property
    def max_seconds(self) -> float:
        """Maximum rolling time window retained in seconds."""
        return self._max_seconds

    @property
    def max_frames(self) -> int:
        """Hard upper bound on the number of frames retained."""
        return self._max_frames

    def __len__(self) -> int:
        with self._lock:
            return len(self._frames)

    def append(self, frame: EncodedFrame) -> None:
        """Append one compressed frame and evict frames outside the window or cap.

        At least the newest frame is always retained, even after a large time
        jump. Raises ``ValueError`` if ``frame.captured_at`` is non-finite or
        moves backwards relative to the newest buffered frame.
        """
        if not math.isfinite(frame.captured_at):
            raise ValueError("frame.captured_at must be finite.")

        with self._lock:
            if self._frames and frame.captured_at < self._frames[-1].captured_at:
                raise ValueError(
                    f"frame.captured_at ({frame.captured_at}) cannot be earlier "
                    f"than latest frame ({self._frames[-1].captured_at})."
                )

            self._frames.append(frame)
            self._total_bytes += len(frame.jpeg_bytes)

            cutoff = frame.captured_at - self._max_seconds
            while len(self._frames) > 1 and (
                len(self._frames) > self._max_frames
                or self._frames[0].captured_at < cutoff
            ):
                evicted = self._frames.popleft()
                self._total_bytes -= len(evicted.jpeg_bytes)

    def slice_seconds(self, seconds: float) -> list[EncodedFrame]:
        """Return frames from the last ``seconds`` anchored to the newest frame.

        Anchoring to ``latest.captured_at - seconds`` (rather than
        ``time.monotonic()``) ensures a static window that stops producing DWM
        frames still yields its recent history.
        """
        if math.isnan(seconds):
            raise ValueError("seconds must not be NaN.")
        if seconds <= 0:
            return []

        with self._lock:
            if not self._frames:
                return []
            cutoff = self._frames[-1].captured_at - seconds
            return [frame for frame in self._frames if frame.captured_at >= cutoff]

    def stats(self) -> dict[str, int | float]:
        """Return O(1) snapshot of frame count, time span, and JPEG bytes in RAM."""
        with self._lock:
            frame_count = len(self._frames)
            duration_seconds = (
                self._frames[-1].captured_at - self._frames[0].captured_at
                if frame_count >= 2
                else 0.0
            )
            return {
                "frame_count": frame_count,
                "duration_seconds": duration_seconds,
                "total_bytes": self._total_bytes,
            }

    def clear(self) -> None:
        """Remove all buffered frames and reset the byte counter."""
        with self._lock:
            self._frames.clear()
            self._total_bytes = 0

    def export_mp4(self, seconds: float) -> ClipResult:
        """Mux the last ``seconds`` of buffered frames into an in-memory MP4 clip.

        Snapshots the requested frames under the microsecond lock, then runs
        all JPEG decoding and H.264 encoding completely outside the lock into
        an ``io.BytesIO`` buffer (zero disk I/O). Real variable-frame-rate
        timing is preserved via millisecond PTS values derived from each
        frame's ``captured_at`` timestamp.
        """
        frames = self.slice_seconds(seconds)
        if not frames:
            raise CaptureError("No buffered frames available to export as MP4.")

        # Lazy-import heavy media libraries only when an MP4 clip is requested.
        import io
        from fractions import Fraction

        import av
        import cv2

        def _even_dimension(dimension: int) -> int:
            # H.264 yuv420p requires even width and height >= 2.
            return max(2, dimension + (dimension & 1))

        output_width = _even_dimension(frames[-1].width)
        output_height = _even_dimension(frames[-1].height)

        span_seconds = frames[-1].captured_at - frames[0].captured_at
        if len(frames) >= 2 and span_seconds > 0:
            effective_fps = (len(frames) - 1) / span_seconds
        else:
            effective_fps = 2.0

        stream_rate = max(1, min(60, round(effective_fps)))
        millisecond_time_base = Fraction(1, 1000)

        memory_stream = io.BytesIO()
        with av.open(memory_stream, mode="w", format="mp4") as container:
            video_stream = container.add_stream(
                "libx264",
                rate=stream_rate,
                options={
                    "preset": "ultrafast",
                    "tune": "zerolatency",
                    "crf": "28",
                    "threads": "1",
                },
            )
            video_stream.codec_context.width = output_width
            video_stream.codec_context.height = output_height
            video_stream.codec_context.pix_fmt = "yuv420p"
            video_stream.codec_context.time_base = millisecond_time_base
            video_stream.time_base = millisecond_time_base

            first_timestamp = frames[0].captured_at
            previous_pts: int | None = None

            for encoded_frame in frames:
                decoded_image = cv2.imdecode(
                    np.frombuffer(encoded_frame.jpeg_bytes, dtype=np.uint8),
                    cv2.IMREAD_COLOR,
                )
                if decoded_image is None:
                    raise CaptureError(
                        "Failed to decode a buffered JPEG frame during MP4 export."
                    )

                decoded_height, decoded_width = decoded_image.shape[:2]
                if (decoded_width, decoded_height) == (output_width, output_height):
                    aligned_image = decoded_image
                elif (
                    decoded_width <= output_width <= decoded_width + 1
                    and decoded_height <= output_height <= decoded_height + 1
                ):
                    aligned_image = cv2.copyMakeBorder(
                        decoded_image,
                        top=0,
                        bottom=output_height - decoded_height,
                        left=0,
                        right=output_width - decoded_width,
                        borderType=cv2.BORDER_REPLICATE,
                    )
                else:
                    aligned_image = cv2.resize(
                        decoded_image,
                        (output_width, output_height),
                        interpolation=cv2.INTER_AREA,
                    )

                video_frame = av.VideoFrame.from_ndarray(
                    aligned_image, format="bgr24"
                )
                raw_pts = round((encoded_frame.captured_at - first_timestamp) * 1000.0)
                pts_milliseconds = (
                    raw_pts
                    if previous_pts is None
                    else max(previous_pts + 1, raw_pts)
                )
                previous_pts = pts_milliseconds
                video_frame.pts = pts_milliseconds
                video_frame.time_base = millisecond_time_base

                for packet in video_stream.encode(video_frame):
                    container.mux(packet)

            # Flush any buffered packets from libx264 before closing the container.
            for packet in video_stream.encode():
                container.mux(packet)

        duration_seconds = (
            span_seconds
            if len(frames) >= 2 and span_seconds > 0
            else 1.0 / stream_rate
        )
        return ClipResult(
            mp4_bytes=memory_stream.getvalue(),
            duration_seconds=duration_seconds,
            frame_count=len(frames),
            width=output_width,
            height=output_height,
            fps=effective_fps,
        )
