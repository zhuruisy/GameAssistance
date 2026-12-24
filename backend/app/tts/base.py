"""Provider-agnostic contracts, audio specifications, and runtime stats for TTS.

This module uses the Python standard library only (zero HTTP client or audio
driver imports) so any provider (OpenRouter, future local TTS) and any audio
output backend (Windows ``sounddevice``, future browser streaming, offline test
fakes) can depend on one clean set of types.
"""

from __future__ import annotations

import math
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Literal, Protocol, get_args, runtime_checkable

AudioFormat = Literal["pcm", "mp3"]

DEFAULT_TTS_MODEL = "bytedance-seed/seed-tts-3-0"
DEFAULT_TTS_VOICE = "multi_female_kailangjiejie_v3_uranus_bigtts"
DEFAULT_TTS_SPEED = 1.12
DEFAULT_TTS_VOLUME = 1.0
DEFAULT_SAMPLE_RATE_HZ = 24000
DEFAULT_CHANNELS = 1
DEFAULT_SAMPLE_WIDTH_BYTES = 2
MIN_TTS_SPEED = 0.25
MAX_TTS_SPEED = 4.0
MIN_TTS_VOLUME = 0.0
MAX_TTS_VOLUME = 1.5

_VALID_AUDIO_FORMATS = frozenset(get_args(AudioFormat))


class TTSError(Exception):
    """A speech synthesis or playback failure safe to surface to the user."""


def _validate_int_bounds(
    value: int,
    *,
    parameter_name: str,
    minimum: int,
    maximum: int | None = None,
) -> None:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{parameter_name} must be an integer (got {value!r}).")
    if value < minimum or (maximum is not None and value > maximum):
        if maximum is None:
            raise ValueError(
                f"{parameter_name} must be at least {minimum} (got {value!r})."
            )
        raise ValueError(
            f"{parameter_name} must be between {minimum} and {maximum} (got {value!r})."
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


def _validate_non_empty_string(value: str, *, parameter_name: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(
            f"{parameter_name} must be a non-empty string (got {value!r})."
        )


@dataclass(frozen=True)
class AudioSpec:
    """Linear PCM audio format specification (signed little-endian by default)."""

    sample_rate_hz: int = DEFAULT_SAMPLE_RATE_HZ
    channels: int = DEFAULT_CHANNELS
    sample_width_bytes: int = DEFAULT_SAMPLE_WIDTH_BYTES

    def __post_init__(self) -> None:
        _validate_int_bounds(
            self.sample_rate_hz, parameter_name="sample_rate_hz", minimum=1
        )
        _validate_int_bounds(
            self.channels, parameter_name="channels", minimum=1
        )
        _validate_int_bounds(
            self.sample_width_bytes, parameter_name="sample_width_bytes", minimum=1
        )

    @property
    def frame_bytes(self) -> int:
        """Byte size of one multi-channel PCM frame (``channels * sample_width_bytes``)."""
        return self.channels * self.sample_width_bytes

    @property
    def bytes_per_second(self) -> int:
        """PCM byte throughput per second (``sample_rate_hz * frame_bytes``)."""
        return self.sample_rate_hz * self.frame_bytes


@dataclass(frozen=True)
class AudioOutputDevice:
    """One host audio output device selectable for TTS playback."""

    name: str
    host_api: str
    is_default: bool = False
    is_wasapi: bool = False


@dataclass(frozen=True)
class TTSConfig:
    """Immutable configuration for speech synthesis and playback coordination."""

    model: str = DEFAULT_TTS_MODEL
    voice: str = DEFAULT_TTS_VOICE
    response_format: AudioFormat = "pcm"
    speed: float = DEFAULT_TTS_SPEED
    volume: float = DEFAULT_TTS_VOLUME
    output_device: str | None = None
    instructions: str | None = None
    sample_rate_hz: int = DEFAULT_SAMPLE_RATE_HZ
    channels: int = DEFAULT_CHANNELS
    connect_timeout_seconds: float = 10.0
    read_timeout_seconds: float = 30.0
    sentence_queue_maxsize: int = 32
    max_buffered_seconds: float = 30.0
    interrupt_on_new_reply: bool = True

    def __post_init__(self) -> None:
        _validate_non_empty_string(self.model, parameter_name="model")
        _validate_non_empty_string(self.voice, parameter_name="voice")
        if self.response_format not in _VALID_AUDIO_FORMATS:
            raise ValueError(
                f"response_format must be one of {sorted(_VALID_AUDIO_FORMATS)} "
                f"(got {self.response_format!r})."
            )
        if (
            isinstance(self.speed, bool)
            or not isinstance(self.speed, (int, float))
            or not math.isfinite(self.speed)
            or not (MIN_TTS_SPEED <= self.speed <= MAX_TTS_SPEED)
        ):
            raise ValueError(
                f"speed must be a finite number between {MIN_TTS_SPEED} and "
                f"{MAX_TTS_SPEED} (got {self.speed!r})."
            )
        if (
            isinstance(self.volume, bool)
            or not isinstance(self.volume, (int, float))
            or not math.isfinite(self.volume)
            or not (MIN_TTS_VOLUME <= self.volume <= MAX_TTS_VOLUME)
        ):
            raise ValueError(
                f"volume must be a finite number between {MIN_TTS_VOLUME} and "
                f"{MAX_TTS_VOLUME} (got {self.volume!r})."
            )
        object.__setattr__(self, "volume", float(self.volume))
        if self.output_device is not None:
            if not isinstance(self.output_device, str):
                raise ValueError(
                    "output_device must be a string or None "
                    f"(got {self.output_device!r})."
                )
            stripped_device = self.output_device.strip()
            object.__setattr__(
                self,
                "output_device",
                stripped_device if stripped_device else None,
            )
        if self.instructions is not None:
            if not isinstance(self.instructions, str):
                raise ValueError(
                    f"instructions must be a string or None (got {self.instructions!r})."
                )
            stripped_instructions = self.instructions.strip()
            object.__setattr__(
                self,
                "instructions",
                stripped_instructions if stripped_instructions else None,
            )
        _validate_int_bounds(
            self.sample_rate_hz, parameter_name="sample_rate_hz", minimum=1
        )
        _validate_int_bounds(
            self.channels, parameter_name="channels", minimum=1
        )
        _validate_positive_finite(
            self.connect_timeout_seconds, parameter_name="connect_timeout_seconds"
        )
        _validate_positive_finite(
            self.read_timeout_seconds, parameter_name="read_timeout_seconds"
        )
        _validate_int_bounds(
            self.sentence_queue_maxsize,
            parameter_name="sentence_queue_maxsize",
            minimum=1,
        )
        _validate_positive_finite(
            self.max_buffered_seconds, parameter_name="max_buffered_seconds"
        )
        if not isinstance(self.interrupt_on_new_reply, bool):
            raise ValueError(
                "interrupt_on_new_reply must be a bool "
                f"(got {self.interrupt_on_new_reply!r})."
            )

    @property
    def fallback_audio_spec(self) -> AudioSpec:
        """Default ``AudioSpec`` used when a provider omits audio header parameters."""
        return AudioSpec(
            sample_rate_hz=self.sample_rate_hz,
            channels=self.channels,
        )


@dataclass(frozen=True)
class PcmAudioStream:
    """Resolved linear PCM format paired with its async stream of aligned byte chunks."""

    audio_spec: AudioSpec
    chunks: AsyncIterator[bytes]


@dataclass(frozen=True)
class TTSStats:
    """Immutable snapshot of live TTS pipeline counters and playback state."""

    sentences_enqueued: int = 0
    sentences_synthesized: int = 0
    sentences_cancelled: int = 0
    interrupts_count: int = 0
    errors_count: int = 0
    bytes_played: int = 0
    last_ttfa_seconds: float | None = None
    is_speaking: bool = False
    is_muted: bool = False

    def __post_init__(self) -> None:
        _validate_int_bounds(
            self.sentences_enqueued, parameter_name="sentences_enqueued", minimum=0
        )
        _validate_int_bounds(
            self.sentences_synthesized,
            parameter_name="sentences_synthesized",
            minimum=0,
        )
        _validate_int_bounds(
            self.sentences_cancelled, parameter_name="sentences_cancelled", minimum=0
        )
        _validate_int_bounds(
            self.interrupts_count, parameter_name="interrupts_count", minimum=0
        )
        _validate_int_bounds(
            self.errors_count, parameter_name="errors_count", minimum=0
        )
        _validate_int_bounds(
            self.bytes_played, parameter_name="bytes_played", minimum=0
        )
        if self.last_ttfa_seconds is not None:
            _validate_non_negative_finite(
                self.last_ttfa_seconds, parameter_name="last_ttfa_seconds"
            )
        if not isinstance(self.is_speaking, bool):
            raise ValueError(
                f"is_speaking must be a bool (got {self.is_speaking!r})."
            )
        if not isinstance(self.is_muted, bool):
            raise ValueError(
                f"is_muted must be a bool (got {self.is_muted!r})."
            )


@runtime_checkable
class SpeechProvider(Protocol):
    """Async text-to-speech synthesis provider yielding aligned linear PCM bytes."""

    async def synthesize_stream(
        self, text: str, config: TTSConfig
    ) -> PcmAudioStream:
        """Open a synthesis request and return its resolved PCM spec and chunk stream."""
        ...

    async def aclose(self) -> None:
        """Close underlying network pools or provider resources."""
        ...


@runtime_checkable
class AudioPlayer(Protocol):
    """Non-blocking PCM audio sink with generation-gated instant cancellation."""

    def start(self, audio_spec: AudioSpec) -> None:
        """Ensure the audio output stream is open for ``audio_spec``."""
        ...

    def enqueue(self, pcm_bytes: bytes, *, generation_id: int) -> bool:
        """Queue PCM bytes if ``generation_id`` matches the active generation."""
        ...

    def clear(self, *, new_generation_id: int) -> None:
        """Advance to ``new_generation_id``, drop queued audio, and silence smoothly."""
        ...

    def is_playing(self) -> bool:
        """Return ``True`` while buffered audio or fade-out frames remain."""
        ...

    def buffered_seconds(self) -> float:
        """Approximate duration of unplayed PCM currently queued in seconds."""
        ...

    def close(self) -> None:
        """Stop playback and release audio device resources (idempotent)."""
        ...
