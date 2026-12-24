"""Windows WASAPI Shared microphone capture and in-memory 16 kHz mono WAV encoding.

Mirrors the device-selection and testability patterns in ``app.tts.player``:
- Pure PCM/WAV/RMS/resampling helpers are cleanly separated and 100% unit-testable
  without touching real microphone hardware.
- ``SoundDeviceRecorder`` opens ``sounddevice.RawInputStream`` in Windows WASAPI
  Shared Mode (``exclusive=False``, ``auto_convert=True``), gracefully falling
  back to the microphone's native sample rate/channels and downsampling in memory
  via ``numpy`` when a driver rejects 16 kHz mono directly.
- Zero temporary audio files are ever written to disk.
"""

from __future__ import annotations

import io
import math
import threading
import time
import wave
from collections.abc import Callable
from typing import Any

from app.voice.base import (
    DEFAULT_MAX_RECORDING_SECONDS,
    DEFAULT_RECORDING_CHANNELS,
    DEFAULT_RECORDING_SAMPLE_RATE_HZ,
    DEFAULT_RECORDING_SAMPLE_WIDTH_BYTES,
    AudioInputDevice,
    RecordedAudio,
    VoiceError,
)

DEFAULT_INPUT_BLOCK_MILLISECONDS = 40.0


def encode_pcm_to_wav_bytes(
    pcm_int16_mono: bytes,
    *,
    sample_rate_hz: int = DEFAULT_RECORDING_SAMPLE_RATE_HZ,
    channels: int = DEFAULT_RECORDING_CHANNELS,
) -> bytes:
    """Wrap raw signed 16-bit PCM bytes into a standard in-memory WAV container."""
    if sample_rate_hz <= 0:
        raise ValueError(f"sample_rate_hz must be positive (got {sample_rate_hz!r}).")
    if channels <= 0:
        raise ValueError(f"channels must be positive (got {channels!r}).")
    frame_bytes = channels * DEFAULT_RECORDING_SAMPLE_WIDTH_BYTES
    usable_length = len(pcm_int16_mono) - (len(pcm_int16_mono) % frame_bytes)
    aligned_pcm = pcm_int16_mono[:usable_length]

    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav_file:
        wav_file.setnchannels(channels)
        wav_file.setsampwidth(DEFAULT_RECORDING_SAMPLE_WIDTH_BYTES)
        wav_file.setframerate(sample_rate_hz)
        wav_file.writeframes(aligned_pcm)
    return buffer.getvalue()


def compute_pcm_levels(pcm_int16_bytes: bytes) -> tuple[float, float]:
    """Return normalized ``(rms_level, peak_level)`` in ``[0.0, 1.0]`` for int16 PCM."""
    usable_length = len(pcm_int16_bytes) - (
        len(pcm_int16_bytes) % DEFAULT_RECORDING_SAMPLE_WIDTH_BYTES
    )
    if usable_length <= 0:
        return 0.0, 0.0

    import numpy as np

    samples = np.frombuffer(
        pcm_int16_bytes,
        dtype="<i2",
        count=usable_length // DEFAULT_RECORDING_SAMPLE_WIDTH_BYTES,
    ).astype(np.float32)
    if samples.size == 0:
        return 0.0, 0.0

    normalized = samples / 32768.0
    rms_level = float(np.sqrt(np.mean(np.square(normalized))))
    peak_level = float(np.max(np.abs(normalized)))
    return min(1.0, max(0.0, rms_level)), min(1.0, max(0.0, peak_level))


def resample_pcm_to_mono_16khz(
    raw_pcm_bytes: bytes,
    *,
    source_sample_rate_hz: int,
    source_channels: int,
    target_sample_rate_hz: int = DEFAULT_RECORDING_SAMPLE_RATE_HZ,
) -> bytes:
    """Convert raw int16 PCM from any sample rate / channel count into 16 kHz mono int16."""
    if source_sample_rate_hz <= 0:
        raise ValueError(
            f"source_sample_rate_hz must be positive (got {source_sample_rate_hz!r})."
        )
    if source_channels <= 0:
        raise ValueError(
            f"source_channels must be positive (got {source_channels!r})."
        )
    if target_sample_rate_hz <= 0:
        raise ValueError(
            f"target_sample_rate_hz must be positive (got {target_sample_rate_hz!r})."
        )

    frame_bytes = source_channels * DEFAULT_RECORDING_SAMPLE_WIDTH_BYTES
    usable_length = len(raw_pcm_bytes) - (len(raw_pcm_bytes) % frame_bytes)
    if usable_length <= 0:
        return b""

    if source_channels == 1 and source_sample_rate_hz == target_sample_rate_hz:
        return bytes(raw_pcm_bytes[:usable_length])

    import numpy as np

    frame_count = usable_length // frame_bytes
    samples = np.frombuffer(
        raw_pcm_bytes,
        dtype="<i2",
        count=frame_count * source_channels,
    ).astype(np.float32)

    if source_channels > 1:
        mono = samples.reshape(frame_count, source_channels).mean(axis=1)
    else:
        mono = samples

    if source_sample_rate_hz != target_sample_rate_hz:
        target_frame_count = max(
            1,
            int(round(frame_count * target_sample_rate_hz / float(source_sample_rate_hz))),
        )
        source_positions = np.linspace(0.0, float(frame_count - 1), num=frame_count)
        target_positions = np.linspace(
            0.0, float(frame_count - 1), num=target_frame_count
        )
        mono = np.interp(target_positions, source_positions, mono)

    clipped = np.clip(np.rint(mono), -32768, 32767).astype("<i2")
    return clipped.tobytes()


def _find_wasapi_input_host_api(
    sounddevice_module: Any,
) -> tuple[int | None, int | None]:
    """Return ``(host_api_index, default_input_device_index)`` for Windows WASAPI."""
    try:
        host_apis = sounddevice_module.query_hostapis()
    except Exception:
        return None, None

    for host_api_index, host_api in enumerate(host_apis):
        name = str(host_api.get("name", ""))
        default_input_device = host_api.get("default_input_device", -1)
        if (
            "WASAPI" in name.upper()
            and isinstance(default_input_device, int)
            and default_input_device >= 0
        ):
            return host_api_index, default_input_device
    return None, None


def _match_input_device_index_by_name(
    sounddevice_module: Any,
    *,
    preferred_device_name: str,
    host_api_index: int | None,
) -> int | None:
    """Match an input device index by exact or case-insensitive name."""
    target_name = preferred_device_name.strip()
    if not target_name:
        return None
    try:
        devices = sounddevice_module.query_devices()
    except Exception:
        return None

    case_insensitive_match: int | None = None
    lowered_target = target_name.casefold()
    for device_index, device_info in enumerate(devices):
        if not isinstance(device_info, dict):
            continue
        max_inputs = device_info.get("max_input_channels", 0)
        if not isinstance(max_inputs, int) or max_inputs <= 0:
            continue
        if host_api_index is not None and device_info.get("hostapi") != host_api_index:
            continue
        candidate_name = str(device_info.get("name", "")).strip()
        if not candidate_name:
            continue
        if candidate_name == target_name:
            return device_index
        if (
            case_insensitive_match is None
            and candidate_name.casefold() == lowered_target
        ):
            case_insensitive_match = device_index
    return case_insensitive_match


def list_audio_input_devices(
    sounddevice_module: Any | None = None,
) -> list[AudioInputDevice]:
    """Enumerate available host microphone devices, preferring Windows WASAPI."""
    module = sounddevice_module
    if module is None:
        try:
            import sounddevice
        except Exception:
            return []
        module = sounddevice

    try:
        host_apis = list(module.query_hostapis())
        devices = list(module.query_devices())
    except Exception:
        return []

    wasapi_host_index, wasapi_default_device = _find_wasapi_input_host_api(module)
    target_host_index = wasapi_host_index
    default_device_index = wasapi_default_device

    if target_host_index is None:
        default_host = getattr(module, "default", None)
        default_host_api = getattr(default_host, "hostapi", None)
        if isinstance(default_host_api, int) and 0 <= default_host_api < len(host_apis):
            target_host_index = default_host_api
            candidate_default = host_apis[default_host_api].get(
                "default_input_device", -1
            )
            default_device_index = (
                candidate_default
                if isinstance(candidate_default, int) and candidate_default >= 0
                else None
            )

    host_api_name = (
        str(host_apis[target_host_index].get("name", "Default"))
        if target_host_index is not None and 0 <= target_host_index < len(host_apis)
        else "Default"
    )
    is_wasapi = "WASAPI" in host_api_name.upper()

    by_name: dict[str, AudioInputDevice] = {}
    for device_index, device_info in enumerate(devices):
        if not isinstance(device_info, dict):
            continue
        max_inputs = device_info.get("max_input_channels", 0)
        if not isinstance(max_inputs, int) or max_inputs <= 0:
            continue
        if (
            target_host_index is not None
            and device_info.get("hostapi") != target_host_index
        ):
            continue
        device_name = str(device_info.get("name", "")).strip()
        if not device_name:
            continue
        is_default = (
            default_device_index is not None and device_index == default_device_index
        )
        raw_rate = device_info.get("default_samplerate", 48000)
        sample_rate_hz = (
            int(round(raw_rate))
            if isinstance(raw_rate, (int, float)) and raw_rate > 0
            else 48000
        )
        existing = by_name.get(device_name)
        if existing is None or (is_default and not existing.is_default):
            by_name[device_name] = AudioInputDevice(
                name=device_name,
                host_api=host_api_name,
                is_default=is_default,
                is_wasapi=is_wasapi,
                default_sample_rate_hz=sample_rate_hz,
                max_input_channels=max_inputs,
            )

    return sorted(
        by_name.values(),
        key=lambda item: (not item.is_default, item.name.casefold()),
    )


def _resolve_wasapi_input_device(
    sounddevice_module: Any,
    *,
    preferred_device_name: str | None,
) -> tuple[int | None, Any | None, str | None, int, int]:
    """Resolve ``(device_index, WasapiSettings, device_name, native_rate, native_channels)``."""
    wasapi_settings_class = getattr(sounddevice_module, "WasapiSettings", None)
    wasapi_host_index, default_input_device = _find_wasapi_input_host_api(
        sounddevice_module
    )

    selected_device: int | None = None
    extra_settings: Any | None = None

    if wasapi_host_index is not None and default_input_device is not None:
        selected_device = default_input_device
        if preferred_device_name:
            matched_device = _match_input_device_index_by_name(
                sounddevice_module,
                preferred_device_name=preferred_device_name,
                host_api_index=wasapi_host_index,
            )
            if matched_device is not None:
                selected_device = matched_device
        if wasapi_settings_class is not None:
            try:
                extra_settings = wasapi_settings_class(
                    exclusive=False,
                    auto_convert=True,
                )
            except Exception:
                extra_settings = None
    elif preferred_device_name:
        selected_device = _match_input_device_index_by_name(
            sounddevice_module,
            preferred_device_name=preferred_device_name,
            host_api_index=None,
        )

    device_name: str | None = preferred_device_name
    native_rate_hz = 48000
    native_channels = 1
    try:
        device_info = (
            sounddevice_module.query_devices(selected_device, kind="input")
            if selected_device is not None
            else sounddevice_module.query_devices(kind="input")
        )
        if isinstance(device_info, dict):
            queried_name = str(device_info.get("name", "")).strip()
            if queried_name:
                device_name = queried_name
            raw_rate = device_info.get("default_samplerate")
            if isinstance(raw_rate, (int, float)) and raw_rate > 0:
                native_rate_hz = int(round(raw_rate))
            raw_channels = device_info.get("max_input_channels")
            if isinstance(raw_channels, int) and raw_channels > 0:
                native_channels = min(2, raw_channels)
    except Exception:
        pass

    return (
        selected_device,
        extra_settings,
        device_name,
        native_rate_hz,
        native_channels,
    )


class SoundDeviceRecorder:
    """Thread-safe push-to-talk microphone recorder backed by ``sounddevice``."""

    def __init__(
        self,
        *,
        target_sample_rate_hz: int = DEFAULT_RECORDING_SAMPLE_RATE_HZ,
        block_milliseconds: float = DEFAULT_INPUT_BLOCK_MILLISECONDS,
        sounddevice_module: Any | None = None,
    ) -> None:
        if target_sample_rate_hz <= 0:
            raise ValueError(
                f"target_sample_rate_hz must be positive (got {target_sample_rate_hz!r})."
            )
        if (
            isinstance(block_milliseconds, bool)
            or not isinstance(block_milliseconds, (int, float))
            or not math.isfinite(block_milliseconds)
            or block_milliseconds <= 0
        ):
            raise ValueError(
                f"block_milliseconds must be finite and positive (got {block_milliseconds!r})."
            )

        self._target_sample_rate_hz = target_sample_rate_hz
        self._block_milliseconds = float(block_milliseconds)
        self._sounddevice_module = sounddevice_module

        # Separate lifecycle lock (never acquired by PortAudio's audio_callback)
        # from the fast chunks lock (never held across stream.start/stop/close)
        # so real WASAPI callbacks and synchronous fakes can never deadlock.
        self._lifecycle_lock = threading.Lock()
        self._chunks_lock = threading.Lock()
        self._stream: Any | None = None
        self._chunks: list[bytes] = []
        self._recording = False
        self._started_monotonic: float = 0.0
        self._capture_sample_rate_hz: int = target_sample_rate_hz
        self._capture_channels: int = DEFAULT_RECORDING_CHANNELS
        self._active_device_name: str | None = None
        self._max_duration_timer: threading.Timer | None = None
        self._session_token: int = 0

    @property
    def is_recording(self) -> bool:
        with self._chunks_lock:
            return self._recording

    @property
    def active_device_name(self) -> str | None:
        with self._chunks_lock:
            return self._active_device_name

    def _get_sounddevice(self) -> Any:
        if self._sounddevice_module is not None:
            return self._sounddevice_module
        try:
            import sounddevice
        except Exception as error:
            raise VoiceError(f"无法加载 sounddevice 音频库：{error}") from None
        return sounddevice

    def _open_input_stream(
        self,
        sounddevice_module: Any,
        *,
        device_index: int | None,
        extra_settings: Any | None,
        native_rate_hz: int,
        native_channels: int,
        callback: Callable[[Any, int, Any, Any], None],
    ) -> tuple[Any, int, int]:
        """Try opening 16 kHz mono WASAPI first, falling back to native rate/channels."""
        attempts: list[tuple[int | None, int, int, Any | None]] = [
            (
                device_index,
                self._target_sample_rate_hz,
                DEFAULT_RECORDING_CHANNELS,
                extra_settings,
            ),
            (
                device_index,
                native_rate_hz,
                DEFAULT_RECORDING_CHANNELS,
                extra_settings,
            ),
        ]
        if native_channels > 1:
            attempts.append(
                (device_index, native_rate_hz, native_channels, extra_settings)
            )
        # Final fallback without WASAPI extra_settings / explicit device index.
        attempts.append((None, self._target_sample_rate_hz, 1, None))
        attempts.append((None, native_rate_hz, native_channels, None))

        seen_attempts: set[tuple[int | None, int, int, bool]] = set()
        last_error: Exception | None = None

        for candidate_device, rate_hz, channels, candidate_extra in attempts:
            dedup_key = (
                candidate_device,
                rate_hz,
                channels,
                candidate_extra is not None,
            )
            if dedup_key in seen_attempts:
                continue
            seen_attempts.add(dedup_key)
            blocksize = max(
                64,
                int(round(rate_hz * self._block_milliseconds / 1000.0)),
            )
            kwargs: dict[str, Any] = {
                "samplerate": rate_hz,
                "blocksize": blocksize,
                "channels": channels,
                "dtype": "int16",
                "callback": callback,
            }
            if candidate_device is not None:
                kwargs["device"] = candidate_device
            if candidate_extra is not None:
                kwargs["extra_settings"] = candidate_extra

            try:
                stream = sounddevice_module.RawInputStream(**kwargs)
                stream.start()
                return stream, rate_hz, channels
            except Exception as error:
                last_error = error
                continue

        raise VoiceError(
            "无法打开麦克风录音流，请检查系统麦克风权限与输入设备设置"
            + (f"：{last_error}" if last_error is not None else "。")
        )

    def _close_stream_lifecycle_locked(self) -> None:
        """Stop and close any active PortAudio stream (caller holds ``_lifecycle_lock`` only)."""
        timer = self._max_duration_timer
        self._max_duration_timer = None
        if timer is not None:
            timer.cancel()

        stream = self._stream
        self._stream = None
        if stream is not None:
            try:
                stream.stop()
            except Exception:
                pass
            try:
                stream.close()
            except Exception:
                pass

    def start(
        self,
        *,
        input_device_name: str | None = None,
        max_duration_seconds: float = DEFAULT_MAX_RECORDING_SECONDS,
        on_max_duration_reached: Callable[[], None] | None = None,
    ) -> str | None:
        """Start capturing microphone audio into memory."""
        if (
            isinstance(max_duration_seconds, bool)
            or not isinstance(max_duration_seconds, (int, float))
            or not math.isfinite(max_duration_seconds)
            or max_duration_seconds <= 0
        ):
            raise ValueError(
                f"max_duration_seconds must be finite and positive (got {max_duration_seconds!r})."
            )

        normalized_device_name = (
            input_device_name.strip()
            if isinstance(input_device_name, str) and input_device_name.strip()
            else None
        )
        sounddevice_module = self._get_sounddevice()

        with self._lifecycle_lock:
            with self._chunks_lock:
                self._recording = False
                self._session_token += 1
            self._close_stream_lifecycle_locked()

            (
                device_index,
                extra_settings,
                resolved_device_name,
                native_rate_hz,
                native_channels,
            ) = _resolve_wasapi_input_device(
                sounddevice_module,
                preferred_device_name=normalized_device_name,
            )

            with self._chunks_lock:
                self._chunks.clear()
                self._session_token += 1
                current_token = self._session_token
                self._active_device_name = resolved_device_name
                self._started_monotonic = time.monotonic()
                self._recording = True

            def audio_callback(
                input_data: Any,
                _frame_count: int,
                _time_info: Any,
                _status: Any,
            ) -> None:
                chunk_bytes = bytes(input_data)
                if not chunk_bytes:
                    return
                with self._chunks_lock:
                    if self._recording and self._session_token == current_token:
                        self._chunks.append(chunk_bytes)

            try:
                stream, opened_rate_hz, opened_channels = self._open_input_stream(
                    sounddevice_module,
                    device_index=device_index,
                    extra_settings=extra_settings,
                    native_rate_hz=native_rate_hz,
                    native_channels=native_channels,
                    callback=audio_callback,
                )
            except BaseException:
                with self._chunks_lock:
                    self._recording = False
                    self._session_token += 1
                    self._chunks.clear()
                raise

            self._stream = stream
            self._capture_sample_rate_hz = opened_rate_hz
            self._capture_channels = opened_channels

            if on_max_duration_reached is not None:
                def _fire_max_duration() -> None:
                    with self._chunks_lock:
                        still_same = (
                            self._recording
                            and self._session_token == current_token
                        )
                    if still_same:
                        on_max_duration_reached()

                timer = threading.Timer(max_duration_seconds, _fire_max_duration)
                timer.daemon = True
                timer.name = "voice-max-duration"
                timer.start()
                self._max_duration_timer = timer

            return resolved_device_name

    def stop(self) -> RecordedAudio | None:
        """Stop capturing and return the recorded 16 kHz mono WAV in memory."""
        with self._lifecycle_lock:
            with self._chunks_lock:
                if not self._recording:
                    return None
                self._recording = False
                self._session_token += 1

            self._close_stream_lifecycle_locked()

            with self._chunks_lock:
                raw_pcm_bytes = b"".join(self._chunks)
                self._chunks.clear()
                device_name = self._active_device_name
                elapsed_seconds = max(0.0, time.monotonic() - self._started_monotonic)

            capture_rate_hz = self._capture_sample_rate_hz
            capture_channels = self._capture_channels

        mono_16khz_pcm = resample_pcm_to_mono_16khz(
            raw_pcm_bytes,
            source_sample_rate_hz=capture_rate_hz,
            source_channels=capture_channels,
            target_sample_rate_hz=self._target_sample_rate_hz,
        )
        rms_level, peak_level = compute_pcm_levels(mono_16khz_pcm)
        wav_bytes = encode_pcm_to_wav_bytes(
            mono_16khz_pcm,
            sample_rate_hz=self._target_sample_rate_hz,
            channels=DEFAULT_RECORDING_CHANNELS,
        )
        frame_bytes = DEFAULT_RECORDING_CHANNELS * DEFAULT_RECORDING_SAMPLE_WIDTH_BYTES
        audio_duration_seconds = (
            len(mono_16khz_pcm) / float(self._target_sample_rate_hz * frame_bytes)
            if mono_16khz_pcm
            else 0.0
        )
        effective_duration_seconds = (
            audio_duration_seconds if audio_duration_seconds > 0.0 else elapsed_seconds
        )
        return RecordedAudio(
            wav_bytes=wav_bytes,
            duration_seconds=round(effective_duration_seconds, 3),
            sample_rate_hz=self._target_sample_rate_hz,
            channels=DEFAULT_RECORDING_CHANNELS,
            rms_level=round(rms_level, 5),
            peak_level=round(peak_level, 5),
            device_name=device_name,
        )

    def cancel(self) -> bool:
        """Abort recording immediately and discard buffered PCM."""
        with self._lifecycle_lock:
            with self._chunks_lock:
                was_recording = self._recording
                self._recording = False
                self._session_token += 1
            self._close_stream_lifecycle_locked()
            with self._chunks_lock:
                self._chunks.clear()
            return was_recording

    def close(self) -> None:
        """Release any open OS audio capture handles."""
        self.cancel()


__all__ = [
    "DEFAULT_INPUT_BLOCK_MILLISECONDS",
    "SoundDeviceRecorder",
    "compute_pcm_levels",
    "encode_pcm_to_wav_bytes",
    "list_audio_input_devices",
    "resample_pcm_to_mono_16khz",
]
