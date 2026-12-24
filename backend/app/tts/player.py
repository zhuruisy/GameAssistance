"""Thread-safe PCM ring queue and persistent Windows WASAPI Shared audio player.

Separates pure Python buffer/pointer/fade-out math (``PcmRingQueue``, zero audio
driver imports and 100% unit-testable offline) from the thin ``sounddevice``
wrapper (``SoundDevicePlayer``) that drives a persistent PortAudio
``RawOutputStream`` in Windows WASAPI Shared Mode (``exclusive=False``,
``auto_convert=True``) so game audio is never muted and sample rates resample
transparently to any headset.
"""

from __future__ import annotations

import math
import struct
import threading
from collections import deque
from typing import Any

from app.tts.base import AudioSpec, TTSError

DEFAULT_FADE_OUT_MILLISECONDS = 5.0
DEFAULT_PRE_ROLL_MILLISECONDS = 80.0
DEFAULT_UNDERRUN_FADE_MILLISECONDS = 4.0
DEFAULT_BLOCK_MILLISECONDS = 20.0
_INT16_MIN = -32768
_INT16_MAX = 32767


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

        self._lock = threading.Lock()
        self._chunks: deque[bytes] = deque()
        self._read_offset: int = 0
        self._buffered_bytes: int = 0
        self._current_generation_id: int = initial_generation_id
        self._is_buffering: bool = self._pre_roll_bytes > 0
        self._utterance_complete: bool = False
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


def _resolve_wasapi_shared_settings(
    sounddevice_module: Any,
) -> tuple[int | None, Any | None]:
    """Return ``(device_index, WasapiSettings(exclusive=False, auto_convert=True))`` if available."""
    wasapi_settings_class = getattr(sounddevice_module, "WasapiSettings", None)
    if wasapi_settings_class is None:
        return None, None
    try:
        host_apis = sounddevice_module.query_hostapis()
    except Exception:
        return None, None

    for host_api in host_apis:
        name = str(host_api.get("name", ""))
        default_output_device = host_api.get("default_output_device", -1)
        if "WASAPI" in name.upper() and isinstance(default_output_device, int) and default_output_device >= 0:
            try:
                return default_output_device, wasapi_settings_class(
                    exclusive=False,
                    auto_convert=True,
                )
            except Exception:
                return None, None
    return None, None


class SoundDevicePlayer:
    """Persistent PortAudio ``RawOutputStream`` player using Windows WASAPI Shared Mode."""

    def __init__(
        self,
        *,
        fade_out_milliseconds: float = DEFAULT_FADE_OUT_MILLISECONDS,
        pre_roll_milliseconds: float = DEFAULT_PRE_ROLL_MILLISECONDS,
        underrun_fade_milliseconds: float = DEFAULT_UNDERRUN_FADE_MILLISECONDS,
        block_milliseconds: float = DEFAULT_BLOCK_MILLISECONDS,
        sounddevice_module: Any | None = None,
    ) -> None:
        _validate_non_negative_finite(
            fade_out_milliseconds, parameter_name="fade_out_milliseconds"
        )
        _validate_non_negative_finite(
            pre_roll_milliseconds, parameter_name="pre_roll_milliseconds"
        )
        _validate_non_negative_finite(
            underrun_fade_milliseconds, parameter_name="underrun_fade_milliseconds"
        )
        _validate_positive_finite(
            block_milliseconds, parameter_name="block_milliseconds"
        )
        self._fade_out_milliseconds = fade_out_milliseconds
        self._pre_roll_milliseconds = pre_roll_milliseconds
        self._underrun_fade_milliseconds = underrun_fade_milliseconds
        self._block_milliseconds = block_milliseconds
        self._sounddevice_module = sounddevice_module

        self._lifecycle_lock = threading.Lock()
        self._ring_queue: PcmRingQueue | None = None
        self._stream: Any | None = None
        self._audio_spec: AudioSpec | None = None
        self._pending_generation_id: int = 0
        self._used_wasapi_shared: bool = False
        self._device_name: str | None = None
        self._callback_status_count: int = 0

    @property
    def audio_spec(self) -> AudioSpec | None:
        with self._lifecycle_lock:
            return self._audio_spec

    @property
    def used_wasapi_shared(self) -> bool:
        with self._lifecycle_lock:
            return self._used_wasapi_shared

    @property
    def device_name(self) -> str | None:
        with self._lifecycle_lock:
            return self._device_name

    @property
    def total_bytes_played(self) -> int:
        with self._lifecycle_lock:
            return self._ring_queue.total_bytes_played if self._ring_queue is not None else 0

    @property
    def callback_status_count(self) -> int:
        return self._callback_status_count

    def _load_sounddevice(self) -> Any:
        if self._sounddevice_module is not None:
            return self._sounddevice_module
        try:
            import sounddevice
        except Exception as error:
            raise TTSError(f"Failed to import sounddevice: {error}") from error
        self._sounddevice_module = sounddevice
        return sounddevice

    def _close_stream_unlocked(self) -> None:
        stream = self._stream
        self._stream = None
        self._audio_spec = None
        self._used_wasapi_shared = False
        self._device_name = None
        if stream is not None:
            try:
                stream.stop()
            except Exception:
                pass
            try:
                stream.close()
            except Exception:
                pass

    def start(self, audio_spec: AudioSpec) -> None:
        """Open (or keep open) a persistent WASAPI Shared output stream for ``audio_spec``."""
        with self._lifecycle_lock:
            if self._stream is not None and self._audio_spec == audio_spec:
                return

            generation_id = (
                self._ring_queue.current_generation_id
                if self._ring_queue is not None
                else self._pending_generation_id
            )
            self._close_stream_unlocked()

            ring_queue = PcmRingQueue(
                audio_spec,
                initial_generation_id=generation_id,
                fade_out_milliseconds=self._fade_out_milliseconds,
                pre_roll_milliseconds=self._pre_roll_milliseconds,
                underrun_fade_milliseconds=self._underrun_fade_milliseconds,
            )
            sounddevice_module = self._load_sounddevice()
            block_frames = max(
                1,
                int(round(audio_spec.sample_rate_hz * self._block_milliseconds / 1000.0)),
            )
            frame_bytes = audio_spec.frame_bytes

            def _audio_callback(
                outdata: Any,
                frames: int,
                time_info: Any,
                status: Any,
            ) -> None:
                del time_info
                if status:
                    self._callback_status_count += 1
                ring_queue.read_into(outdata, frames * frame_bytes)

            wasapi_device, wasapi_settings = _resolve_wasapi_shared_settings(
                sounddevice_module
            )
            stream: Any | None = None
            used_wasapi_shared = False
            selected_device: int | None = None
            open_error: Exception | None = None

            if wasapi_settings is not None:
                try:
                    stream = sounddevice_module.RawOutputStream(
                        samplerate=audio_spec.sample_rate_hz,
                        blocksize=block_frames,
                        device=wasapi_device,
                        channels=audio_spec.channels,
                        dtype="int16",
                        latency="low",
                        callback=_audio_callback,
                        extra_settings=wasapi_settings,
                    )
                    stream.start()
                    used_wasapi_shared = True
                    selected_device = wasapi_device
                except Exception as error:
                    open_error = error
                    if stream is not None:
                        try:
                            stream.close()
                        except Exception:
                            pass
                        stream = None

            if stream is None:
                try:
                    stream = sounddevice_module.RawOutputStream(
                        samplerate=audio_spec.sample_rate_hz,
                        blocksize=block_frames,
                        channels=audio_spec.channels,
                        dtype="int16",
                        latency="low",
                        callback=_audio_callback,
                    )
                    stream.start()
                except Exception as fallback_error:
                    if stream is not None:
                        try:
                            stream.close()
                        except Exception:
                            pass
                    detail = (
                        f"{fallback_error} (WASAPI Shared attempt: {open_error})"
                        if open_error is not None
                        else str(fallback_error)
                    )
                    raise TTSError(f"Failed to open audio output stream: {detail}") from fallback_error

            device_name: str | None = None
            try:
                device_info = sounddevice_module.query_devices(
                    selected_device, kind="output"
                )
                if isinstance(device_info, dict) and "name" in device_info:
                    device_name = str(device_info["name"])
            except Exception:
                device_name = None

            self._ring_queue = ring_queue
            self._stream = stream
            self._audio_spec = audio_spec
            self._used_wasapi_shared = used_wasapi_shared
            self._device_name = device_name

    def enqueue(self, pcm_bytes: bytes, *, generation_id: int) -> bool:
        """Push frame-aligned PCM bytes into the active stream's ring queue."""
        with self._lifecycle_lock:
            ring_queue = self._ring_queue
        if ring_queue is None:
            raise TTSError("AudioPlayer.start(audio_spec) must be called before enqueue().")
        return ring_queue.enqueue(pcm_bytes, generation_id=generation_id)

    def mark_utterance_complete(self, *, generation_id: int) -> bool:
        """Release pre-roll buffering for any short clause tail once streaming finishes."""
        with self._lifecycle_lock:
            ring_queue = self._ring_queue
        if ring_queue is None:
            return False
        return ring_queue.mark_utterance_complete(generation_id=generation_id)

    def clear(self, *, new_generation_id: int) -> None:
        """Immediately advance generation, drop queued audio, and arm smooth fade-out."""
        with self._lifecycle_lock:
            self._pending_generation_id = new_generation_id
            ring_queue = self._ring_queue
        if ring_queue is not None:
            ring_queue.clear(new_generation_id=new_generation_id)

    def is_playing(self) -> bool:
        """Return ``True`` while queued audio or fade-out frames remain."""
        with self._lifecycle_lock:
            ring_queue = self._ring_queue
        return ring_queue.is_playing() if ring_queue is not None else False

    def buffered_seconds(self) -> float:
        """Approximate duration of unplayed PCM queued in seconds."""
        with self._lifecycle_lock:
            ring_queue = self._ring_queue
        return ring_queue.buffered_seconds() if ring_queue is not None else 0.0

    def close(self) -> None:
        """Stop playback and release the PortAudio stream cleanly (idempotent)."""
        with self._lifecycle_lock:
            if self._ring_queue is not None:
                self._ring_queue.clear(
                    new_generation_id=self._ring_queue.current_generation_id + 1
                )
            self._close_stream_unlocked()
            self._ring_queue = None
