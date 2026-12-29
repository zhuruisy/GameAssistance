"""Persistent PortAudio RawOutputStream player using Windows WASAPI Shared Mode."""

from __future__ import annotations

import threading
from typing import Any

from app.tts.base import DEFAULT_TTS_VOLUME, AudioSpec, TTSError
from app.tts.player.devices import (
    _match_device_index_by_name,
    _resolve_wasapi_shared_settings,
)
from app.tts.player.ring_queue import (
    DEFAULT_BLOCK_MILLISECONDS,
    DEFAULT_FADE_OUT_MILLISECONDS,
    DEFAULT_PRE_ROLL_MILLISECONDS,
    DEFAULT_UNDERRUN_FADE_MILLISECONDS,
    DEFAULT_VOLUME_RAMP_MILLISECONDS,
    PcmRingQueue,
    _validate_non_negative_finite,
    _validate_positive_finite,
    _validate_volume,
)


class SoundDevicePlayer:
    """Persistent PortAudio ``RawOutputStream`` player using Windows WASAPI Shared Mode."""

    def __init__(
        self,
        *,
        initial_volume: float = DEFAULT_TTS_VOLUME,
        output_device_name: str | None = None,
        volume_ramp_milliseconds: float = DEFAULT_VOLUME_RAMP_MILLISECONDS,
        fade_out_milliseconds: float = DEFAULT_FADE_OUT_MILLISECONDS,
        pre_roll_milliseconds: float = DEFAULT_PRE_ROLL_MILLISECONDS,
        underrun_fade_milliseconds: float = DEFAULT_UNDERRUN_FADE_MILLISECONDS,
        block_milliseconds: float = DEFAULT_BLOCK_MILLISECONDS,
        sounddevice_module: Any | None = None,
    ) -> None:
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
        _validate_positive_finite(
            block_milliseconds, parameter_name="block_milliseconds"
        )
        normalized_device_name = (
            output_device_name.strip()
            if isinstance(output_device_name, str) and output_device_name.strip()
            else None
        )
        self._volume = validated_volume
        self._output_device_name = normalized_device_name
        self._volume_ramp_milliseconds = volume_ramp_milliseconds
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
    def volume(self) -> float:
        with self._lifecycle_lock:
            return self._volume

    @property
    def output_device_name(self) -> str | None:
        with self._lifecycle_lock:
            return self._output_device_name

    def set_volume(self, volume: float) -> None:
        """Update playback gain immediately on both active and future output streams."""
        validated_volume = _validate_volume(volume)
        with self._lifecycle_lock:
            self._volume = validated_volume
            ring_queue = self._ring_queue
        if ring_queue is not None:
            ring_queue.set_volume(validated_volume)

    def set_output_device(self, device_name: str | None) -> None:
        """Select a preferred output device by name; takes effect on next ``start()``."""
        normalized = (
            device_name.strip()
            if isinstance(device_name, str) and device_name.strip()
            else None
        )
        with self._lifecycle_lock:
            if normalized == self._output_device_name:
                return
            self._output_device_name = normalized
            if self._ring_queue is not None:
                self._pending_generation_id = self._ring_queue.current_generation_id
            self._close_stream_unlocked()
            self._ring_queue = None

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
                initial_volume=self._volume,
                volume_ramp_milliseconds=self._volume_ramp_milliseconds,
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
                sounddevice_module,
                preferred_device_name=self._output_device_name,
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
                fallback_device = (
                    _match_device_index_by_name(
                        sounddevice_module,
                        preferred_device_name=self._output_device_name,
                        host_api_index=None,
                    )
                    if self._output_device_name
                    else None
                )
                fallback_kwargs: dict[str, Any] = {
                    "samplerate": audio_spec.sample_rate_hz,
                    "blocksize": block_frames,
                    "channels": audio_spec.channels,
                    "dtype": "int16",
                    "latency": "low",
                    "callback": _audio_callback,
                }
                if fallback_device is not None:
                    fallback_kwargs["device"] = fallback_device
                try:
                    stream = sounddevice_module.RawOutputStream(**fallback_kwargs)
                    stream.start()
                    selected_device = fallback_device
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
