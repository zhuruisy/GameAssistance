"""Pure-Python lock-protected PCM ring queue with pre-roll and micro-fades."""

from __future__ import annotations

import math
import struct
import threading
from collections import deque
from typing import Any

from app.tts.base import (
    DEFAULT_TTS_VOLUME,
    MAX_TTS_VOLUME,
    MIN_TTS_VOLUME,
    AudioSpec,
)

DEFAULT_FADE_OUT_MILLISECONDS = 5.0
DEFAULT_PRE_ROLL_MILLISECONDS = 80.0
DEFAULT_UNDERRUN_FADE_MILLISECONDS = 4.0
DEFAULT_VOLUME_RAMP_MILLISECONDS = 15.0
DEFAULT_BLOCK_MILLISECONDS = 20.0
_INT16_MIN = -32768
_INT16_MAX = 32767


def _validate_volume(value: float, *, parameter_name: str = "volume") -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or not (MIN_TTS_VOLUME <= value <= MAX_TTS_VOLUME)
    ):
        raise ValueError(
            f"{parameter_name} must be a finite number between {MIN_TTS_VOLUME} and "
            f"{MAX_TTS_VOLUME} (got {value!r})."
        )
    return float(value)


def _validate_non_negative_finite(value: float, *, parameter_name: str) -> None:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value < 0
    ):
        raise ValueError(
            f"{parameter_name} must be finite and non-negative (got {value!r})."
        )


def _validate_positive_finite(value: float, *, parameter_name: str) -> None:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value <= 0
    ):
        raise ValueError(
            f"{parameter_name} must be finite and positive (got {value!r})."
        )


class PcmRingQueue:
    """Lock-protected PCM chunk queue with pre-roll jitter buffering and micro-fades.

    Designed to bridge an asyncio producer (calling ``enqueue`` /
    ``mark_utterance_complete`` / ``clear``) and PortAudio's real-time C
    callback thread (calling ``read_into``). Only signed 16-bit little-endian
    PCM (``sample_width_bytes == 2``) is accepted.
    """

    def __init__(
        self,
        audio_spec: AudioSpec,
        *,
        initial_generation_id: int = 0,
        initial_volume: float = DEFAULT_TTS_VOLUME,
        volume_ramp_milliseconds: float = DEFAULT_VOLUME_RAMP_MILLISECONDS,
        fade_out_milliseconds: float = DEFAULT_FADE_OUT_MILLISECONDS,
        pre_roll_milliseconds: float = DEFAULT_PRE_ROLL_MILLISECONDS,
        underrun_fade_milliseconds: float = DEFAULT_UNDERRUN_FADE_MILLISECONDS,
    ) -> None:
        if audio_spec.sample_width_bytes != 2:
            raise ValueError(
                "PcmRingQueue supports 16-bit signed PCM only "
                f"(got sample_width_bytes={audio_spec.sample_width_bytes!r})."
            )
        if isinstance(initial_generation_id, bool) or not isinstance(
            initial_generation_id, int
        ):
            raise ValueError(
                "initial_generation_id must be an integer "
                f"(got {initial_generation_id!r})."
            )
        validated_volume = _validate_volume(
            initial_volume, parameter_name="initial_volume"
        )
        _validate_non_negative_finite(
            volume_ramp_milliseconds, parameter_name="volume_ramp_milliseconds"
        )
        _validate_non_negative_finite(
            fade_out_milliseconds, parameter_name="fade_out_milliseconds"
        )
        _validate_non_negative_finite(
            pre_roll_milliseconds, parameter_name="pre_roll_milliseconds"
        )
        _validate_non_negative_finite(
            underrun_fade_milliseconds, parameter_name="underrun_fade_milliseconds"
        )

        self._audio_spec = audio_spec
        self._channels = audio_spec.channels
        self._frame_bytes = audio_spec.frame_bytes
        self._frame_struct = struct.Struct(f"<{audio_spec.channels}h")
        self._fade_out_frames = int(
            round(audio_spec.sample_rate_hz * fade_out_milliseconds / 1000.0)
        )
        self._pre_roll_frames = int(
            round(audio_spec.sample_rate_hz * pre_roll_milliseconds / 1000.0)
        )
        self._pre_roll_bytes = self._pre_roll_frames * self._frame_bytes
        self._underrun_fade_frames = int(
            round(audio_spec.sample_rate_hz * underrun_fade_milliseconds / 1000.0)
        )
        self._volume_ramp_frames = int(
            round(audio_spec.sample_rate_hz * volume_ramp_milliseconds / 1000.0)
        )

        self._lock = threading.Lock()
        self._chunks: deque[bytes] = deque()
        self._read_offset: int = 0
        self._buffered_bytes: int = 0
        self._current_generation_id: int = initial_generation_id
        self._is_buffering: bool = self._pre_roll_bytes > 0
        self._utterance_complete: bool = False
        self._current_volume: float = validated_volume
        self._target_volume: float = validated_volume
        self._volume_ramp_start_volume: float = validated_volume
        self._volume_ramp_total_frames: int = 0
        self._volume_ramp_remaining_frames: int = 0
        self._fade_remaining_frames: int = 0
        self._fade_total_frames: int = 0
        self._fade_start_samples: tuple[int, ...] = (0,) * self._channels
        self._fade_in_remaining_frames: int = 0
        self._fade_in_total_frames: int = 0
        self._last_samples: tuple[int, ...] = (0,) * self._channels
        self._total_bytes_played: int = 0
        self._underrun_count: int = 0

    @property
    def audio_spec(self) -> AudioSpec:
        return self._audio_spec

    @property
    def fade_out_frames(self) -> int:
        return self._fade_out_frames

    @property
    def pre_roll_bytes(self) -> int:
        return self._pre_roll_bytes

    @property
    def underrun_fade_frames(self) -> int:
        return self._underrun_fade_frames

    @property
    def is_buffering(self) -> bool:
        with self._lock:
            return self._is_buffering

    @property
    def underrun_count(self) -> int:
        with self._lock:
            return self._underrun_count

    @property
    def current_generation_id(self) -> int:
        with self._lock:
            return self._current_generation_id

    @property
    def buffered_bytes(self) -> int:
        with self._lock:
            return self._buffered_bytes

    @property
    def read_offset(self) -> int:
        with self._lock:
            return self._read_offset

    @property
    def total_bytes_played(self) -> int:
        with self._lock:
            return self._total_bytes_played

    @property
    def volume(self) -> float:
        with self._lock:
            return self._target_volume

    def set_volume(self, volume: float) -> None:
        """Update playback gain smoothly over ~15 ms to avoid zipper noise."""
        validated_volume = _validate_volume(volume)
        with self._lock:
            if validated_volume == self._target_volume:
                return
            self._volume_ramp_start_volume = self._current_volume
            self._target_volume = validated_volume
            if self._volume_ramp_frames > 0:
                self._volume_ramp_total_frames = self._volume_ramp_frames
                self._volume_ramp_remaining_frames = self._volume_ramp_frames
            else:
                self._current_volume = validated_volume
                self._volume_ramp_total_frames = 0
                self._volume_ramp_remaining_frames = 0

    def enqueue(self, pcm_bytes: bytes, *, generation_id: int) -> bool:
        """Append frame-aligned PCM bytes if ``generation_id`` matches the active generation."""
        if len(pcm_bytes) % self._frame_bytes != 0:
            raise ValueError(
                f"pcm_bytes length ({len(pcm_bytes)}) must be a multiple of "
                f"frame_bytes ({self._frame_bytes})."
            )
        with self._lock:
            if generation_id != self._current_generation_id:
                return False
            if not pcm_bytes:
                return True
            chunk_copy = bytes(pcm_bytes)
            self._chunks.append(chunk_copy)
            self._buffered_bytes += len(chunk_copy)
            self._utterance_complete = False
            return True

    def mark_utterance_complete(self, *, generation_id: int) -> bool:
        """Flush buffered audio below the pre-roll threshold once a clause finishes streaming."""
        with self._lock:
            if generation_id != self._current_generation_id:
                return False
            if self._buffered_bytes > 0:
                self._utterance_complete = True
                self._is_buffering = False
            else:
                self._utterance_complete = False
                self._is_buffering = self._pre_roll_bytes > 0
            return True

    def clear(self, *, new_generation_id: int) -> None:
        """Switch to ``new_generation_id``, drop queued chunks, and arm fade-out if audible."""
        if isinstance(new_generation_id, bool) or not isinstance(new_generation_id, int):
            raise ValueError(
                f"new_generation_id must be an integer (got {new_generation_id!r})."
            )
        with self._lock:
            self._current_generation_id = new_generation_id
            self._chunks.clear()
            self._read_offset = 0
            self._buffered_bytes = 0
            self._utterance_complete = False
            self._is_buffering = self._pre_roll_bytes > 0
            self._fade_in_remaining_frames = 0
            self._fade_in_total_frames = 0
            if self._fade_out_frames > 0 and any(
                sample != 0 for sample in self._last_samples
            ):
                self._fade_start_samples = self._last_samples
                self._fade_total_frames = self._fade_out_frames
                self._fade_remaining_frames = self._fade_out_frames
            else:
                self._fade_remaining_frames = 0
                self._fade_total_frames = 0
                self._last_samples = (0,) * self._channels

    def _render_fade_out_unlocked(
        self,
        target: memoryview,
        write_offset: int,
        total_bytes: int,
    ) -> int:
        """Write pending linear fade-out frames into ``target``; return updated offset."""
        if self._fade_remaining_frames <= 0 or write_offset >= total_bytes:
            return write_offset
        available_frames = (total_bytes - write_offset) // self._frame_bytes
        frames_to_fade = min(self._fade_remaining_frames, available_frames)
        for step_index in range(frames_to_fade):
            remaining_after = self._fade_remaining_frames - 1 - step_index
            gain = remaining_after / self._fade_total_frames
            ramped_samples = tuple(
                max(
                    _INT16_MIN,
                    min(_INT16_MAX, int(round(sample * gain))),
                )
                for sample in self._fade_start_samples
            )
            self._frame_struct.pack_into(target, write_offset, *ramped_samples)
            write_offset += self._frame_bytes
            self._last_samples = ramped_samples

        self._fade_remaining_frames -= frames_to_fade
        if self._fade_remaining_frames == 0:
            self._fade_total_frames = 0
            self._last_samples = (0,) * self._channels
        return write_offset

    def _apply_volume_gain_unlocked(
        self,
        target: memoryview,
        start_offset: int,
        copied_bytes: int,
    ) -> None:
        """Scale newly copied PCM bytes with smooth per-frame gain ramping."""
        if copied_bytes < self._frame_bytes:
            return
        if (
            self._volume_ramp_remaining_frames <= 0
            and self._current_volume == 1.0
            and self._target_volume == 1.0
        ):
            # Unity gain fast path: bytes were copied verbatim with zero math overhead.
            return

        copied_frames = copied_bytes // self._frame_bytes
        cursor = start_offset
        last_scaled_samples = self._last_samples
        for _ in range(copied_frames):
            if self._volume_ramp_remaining_frames > 0:
                completed_steps = (
                    self._volume_ramp_total_frames
                    - self._volume_ramp_remaining_frames
                    + 1
                )
                progress = completed_steps / self._volume_ramp_total_frames
                gain = (
                    self._volume_ramp_start_volume
                    + (self._target_volume - self._volume_ramp_start_volume) * progress
                )
                self._volume_ramp_remaining_frames -= 1
                self._current_volume = (
                    self._target_volume
                    if self._volume_ramp_remaining_frames == 0
                    else gain
                )
                if self._volume_ramp_remaining_frames == 0:
                    self._volume_ramp_total_frames = 0
            else:
                gain = self._current_volume

            raw_samples = self._frame_struct.unpack_from(target, cursor)
            if gain == 0.0:
                scaled_samples = (0,) * self._channels
            else:
                scaled_samples = tuple(
                    max(
                        _INT16_MIN,
                        min(_INT16_MAX, int(round(sample * gain))),
                    )
                    for sample in raw_samples
                )
            self._frame_struct.pack_into(target, cursor, *scaled_samples)
            cursor += self._frame_bytes
            last_scaled_samples = scaled_samples

        self._last_samples = last_scaled_samples

    def _apply_fade_in_unlocked(
        self,
        target: memoryview,
        start_offset: int,
        copied_bytes: int,
    ) -> None:
        """Apply a linear fade-in ramp to newly copied PCM bytes after underrun recovery."""
        if self._fade_in_remaining_frames <= 0 or copied_bytes < self._frame_bytes:
            return
        copied_frames = copied_bytes // self._frame_bytes
        frames_to_ramp = min(self._fade_in_remaining_frames, copied_frames)
        cursor = start_offset
        for step_index in range(frames_to_ramp):
            completed_steps = (
                self._fade_in_total_frames
                - self._fade_in_remaining_frames
                + step_index
                + 1
            )
            gain = completed_steps / self._fade_in_total_frames
            raw_samples = self._frame_struct.unpack_from(target, cursor)
            ramped_samples = tuple(
                max(
                    _INT16_MIN,
                    min(_INT16_MAX, int(round(sample * gain))),
                )
                for sample in raw_samples
            )
            self._frame_struct.pack_into(target, cursor, *ramped_samples)
            cursor += self._frame_bytes
            if cursor == start_offset + copied_bytes:
                self._last_samples = ramped_samples

        self._fade_in_remaining_frames -= frames_to_ramp
        if self._fade_in_remaining_frames == 0:
            self._fade_in_total_frames = 0

    def is_playing(self) -> bool:
        """Return ``True`` while queued PCM bytes or active fade-out frames remain."""
        with self._lock:
            return self._buffered_bytes > 0 or self._fade_remaining_frames > 0

    def buffered_seconds(self) -> float:
        """Approximate unplayed duration queued in seconds."""
        with self._lock:
            return self._buffered_bytes / self._audio_spec.bytes_per_second

    def read_into(
        self,
        destination: Any,
        expected_bytes: int | None = None,
    ) -> int:
        """Fill ``destination`` with fade-out ramp, pre-rolled PCM, and smooth underrun silence.

        Intended to run inside PortAudio's real-time audio callback thread:
        performs no I/O and holds ``self._lock`` only for fast slice copies.
        Returns the number of queued PCM bytes copied (excluding fade/silence).
        """
        target = memoryview(destination).cast("B")
        try:
            total_bytes = len(target) if expected_bytes is None else expected_bytes
            if total_bytes < 0 or total_bytes > len(target):
                raise ValueError(
                    f"expected_bytes ({total_bytes}) out of bounds for destination ({len(target)})."
                )
            if total_bytes % self._frame_bytes != 0:
                raise ValueError(
                    f"expected_bytes ({total_bytes}) must be a multiple of "
                    f"frame_bytes ({self._frame_bytes})."
                )
            if total_bytes == 0:
                return 0

            write_offset = 0
            bytes_from_queue = 0

            with self._lock:
                # Phase 1: Linear ramp-down to zero after clear() or prior underrun.
                write_offset = self._render_fade_out_unlocked(
                    target, write_offset, total_bytes
                )

                # Pre-roll jitter gate: hold output silent until enough PCM is buffered
                # (or mark_utterance_complete() signals that a short clause ended).
                if write_offset < total_bytes and self._is_buffering:
                    if (
                        self._buffered_bytes >= self._pre_roll_bytes
                        or (self._utterance_complete and self._buffered_bytes > 0)
                    ):
                        self._is_buffering = False
                    else:
                        silence_bytes = total_bytes - write_offset
                        target[write_offset:total_bytes] = b"\x00" * silence_bytes
                        self._last_samples = (0,) * self._channels
                        return 0

                # Phase 2: Copy queued PCM sequentially across chunk boundaries.
                while write_offset < total_bytes and self._chunks:
                    front_chunk = self._chunks[0]
                    available_bytes = len(front_chunk) - self._read_offset
                    remaining_bytes = total_bytes - write_offset
                    copy_bytes = min(available_bytes, remaining_bytes)
                    slice_end = self._read_offset + copy_bytes
                    copy_start_offset = write_offset

                    target[write_offset : write_offset + copy_bytes] = front_chunk[
                        self._read_offset : slice_end
                    ]
                    write_offset += copy_bytes
                    self._read_offset = slice_end
                    self._buffered_bytes -= copy_bytes
                    self._total_bytes_played += copy_bytes
                    bytes_from_queue += copy_bytes

                    if copy_bytes >= self._frame_bytes:
                        self._last_samples = self._frame_struct.unpack_from(
                            front_chunk,
                            slice_end - self._frame_bytes,
                        )
                    self._apply_volume_gain_unlocked(
                        target, copy_start_offset, copy_bytes
                    )
                    if self._fade_in_remaining_frames > 0:
                        self._apply_fade_in_unlocked(
                            target, copy_start_offset, copy_bytes
                        )

                    if self._read_offset >= len(front_chunk):
                        self._chunks.popleft()
                        self._read_offset = 0

                # Phase 3: Smoothly handle underrun or end-of-utterance silence tail.
                if write_offset < total_bytes:
                    was_mid_utterance_underrun = (
                        bytes_from_queue > 0 and not self._utterance_complete
                    )
                    if was_mid_utterance_underrun:
                        self._underrun_count += 1
                        self._is_buffering = self._pre_roll_bytes > 0
                        if self._underrun_fade_frames > 0:
                            self._fade_in_total_frames = self._underrun_fade_frames
                            self._fade_in_remaining_frames = self._underrun_fade_frames
                    elif bytes_from_queue > 0 or self._utterance_complete:
                        self._utterance_complete = False
                        self._is_buffering = self._pre_roll_bytes > 0

                    if self._underrun_fade_frames > 0 and any(
                        sample != 0 for sample in self._last_samples
                    ):
                        self._fade_start_samples = self._last_samples
                        self._fade_total_frames = self._underrun_fade_frames
                        self._fade_remaining_frames = self._underrun_fade_frames
                        write_offset = self._render_fade_out_unlocked(
                            target, write_offset, total_bytes
                        )

                    if write_offset < total_bytes:
                        silence_bytes = total_bytes - write_offset
                        target[write_offset:total_bytes] = b"\x00" * silence_bytes
                        if self._fade_remaining_frames == 0:
                            self._last_samples = (0,) * self._channels

            return bytes_from_queue
        finally:
            target.release()
