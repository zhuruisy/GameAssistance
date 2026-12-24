"""Pure-stdlib data types, protocols, and vocabulary helpers for voice input.

This module intentionally imports zero third-party audio or AI SDK libraries so
it can be imported cheaply by configuration, events, and offline unit tests.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Literal, Protocol, runtime_checkable

VoiceStatusState = Literal["idle", "recording", "transcribing", "error"]
VoiceTriggerMode = Literal["hold", "toggle"]
VoiceSttProviderName = Literal["auto", "gemini", "openrouter", "openai"]
VoiceInputSource = Literal["text", "voice"]

DEFAULT_RECORDING_SAMPLE_RATE_HZ = 16000
DEFAULT_RECORDING_CHANNELS = 1
DEFAULT_RECORDING_SAMPLE_WIDTH_BYTES = 2
DEFAULT_MIN_RECORDING_SECONDS = 0.25
DEFAULT_MAX_RECORDING_SECONDS = 25.0
DEFAULT_SILENCE_RMS_THRESHOLD = 0.004

DEFAULT_GEMINI_STT_MODEL = "gemini-3.5-transcribe"
DEFAULT_OPENROUTER_STT_MODEL = "openai/gpt-4o-mini-transcribe"
DEFAULT_OPENAI_STT_MODEL = "gpt-4o-mini-transcribe"

_VOCAB_SPLIT_PATTERN = re.compile(r"[,，、;；/|\\\n\t()（）\[\]【】{}<>:：]+")
_VOCAB_EDGE_PUNCTUATION = " .!?'\"`~-*_+=#@&^%$·。！？“”‘’"


class VoiceError(Exception):
    """Raised when microphone capture or speech-to-text transcription fails."""


@dataclass(frozen=True)
class AudioInputDevice:
    """Metadata describing one available host audio input (microphone) device."""

    name: str
    host_api: str
    is_default: bool
    is_wasapi: bool
    default_sample_rate_hz: int = 48000
    max_input_channels: int = 1

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("AudioInputDevice.name must be a non-empty string.")
        if not isinstance(self.host_api, str) or not self.host_api.strip():
            raise ValueError("AudioInputDevice.host_api must be a non-empty string.")


@dataclass(frozen=True)
class RecordedAudio:
    """Completed in-memory microphone recording encoded as 16-bit mono WAV."""

    wav_bytes: bytes
    duration_seconds: float
    sample_rate_hz: int
    channels: int
    rms_level: float
    peak_level: float
    device_name: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.wav_bytes, (bytes, bytearray)):
            raise TypeError("RecordedAudio.wav_bytes must be bytes.")
        if (
            isinstance(self.duration_seconds, bool)
            or not isinstance(self.duration_seconds, (int, float))
            or not math.isfinite(self.duration_seconds)
            or self.duration_seconds < 0.0
        ):
            raise ValueError(
                f"duration_seconds must be finite and non-negative (got {self.duration_seconds!r})."
            )
        if (
            isinstance(self.rms_level, bool)
            or not isinstance(self.rms_level, (int, float))
            or not math.isfinite(self.rms_level)
            or self.rms_level < 0.0
        ):
            raise ValueError(
                f"rms_level must be finite and non-negative (got {self.rms_level!r})."
            )
        if (
            isinstance(self.peak_level, bool)
            or not isinstance(self.peak_level, (int, float))
            or not math.isfinite(self.peak_level)
            or self.peak_level < 0.0
        ):
            raise ValueError(
                f"peak_level must be finite and non-negative (got {self.peak_level!r})."
            )


@dataclass(frozen=True)
class TranscriptionRequest:
    """Stateless speech-to-text request sent to one ``SpeechToTextProvider``."""

    wav_bytes: bytes
    mime_type: str = "audio/wav"
    custom_vocabulary: tuple[str, ...] = ()
    language_codes: tuple[str, ...] = ()
    prompt_hint: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.wav_bytes, (bytes, bytearray)) or not self.wav_bytes:
            raise ValueError("TranscriptionRequest.wav_bytes must be non-empty bytes.")
        if not isinstance(self.mime_type, str) or not self.mime_type.strip():
            raise ValueError("TranscriptionRequest.mime_type must be a non-empty string.")


@dataclass(frozen=True)
class TranscriptionResult:
    """Cleaned speech-to-text output returned by one ``SpeechToTextProvider``."""

    text: str
    provider: str
    model: str
    latency_seconds: float

    def __post_init__(self) -> None:
        if (
            isinstance(self.latency_seconds, bool)
            or not isinstance(self.latency_seconds, (int, float))
            or not math.isfinite(self.latency_seconds)
            or self.latency_seconds < 0.0
        ):
            raise ValueError(
                f"latency_seconds must be finite and non-negative (got {self.latency_seconds!r})."
            )


@runtime_checkable
class AudioRecorder(Protocol):
    """Minimal contract for push-to-talk in-memory microphone capture."""

    @property
    def is_recording(self) -> bool: ...

    @property
    def active_device_name(self) -> str | None: ...

    def start(
        self,
        *,
        input_device_name: str | None = None,
        max_duration_seconds: float = DEFAULT_MAX_RECORDING_SECONDS,
        on_max_duration_reached: Callable[[], None] | None = None,
    ) -> str | None:
        """Start capturing microphone audio; return the resolved device name."""
        ...

    def stop(self) -> RecordedAudio | None:
        """Stop capturing and return the recorded in-memory WAV, or ``None`` if idle."""
        ...

    def cancel(self) -> bool:
        """Abort recording immediately and discard buffered PCM; return ``True`` if active."""
        ...

    def close(self) -> None:
        """Release any open OS audio capture handles."""
        ...


@runtime_checkable
class SpeechToTextProvider(Protocol):
    """Swappable async speech-to-text provider contract."""

    @property
    def provider_name(self) -> str: ...

    @property
    def model_name(self) -> str: ...

    async def transcribe(
        self,
        request: TranscriptionRequest,
    ) -> TranscriptionResult:
        """Convert spoken audio bytes into clean text."""
        ...

    async def aclose(self) -> None:
        """Release underlying HTTP or SDK connections."""
        ...


def _add_vocab_candidate(
    raw_term: str,
    *,
    seen_folded: set[str],
    output_terms: list[str],
    max_terms: int,
) -> None:
    if len(output_terms) >= max_terms:
        return
    cleaned = raw_term.strip().strip(_VOCAB_EDGE_PUNCTUATION)
    if not cleaned:
        return
    # Skip overly long sentences or pure numbers that hurt ASR biasing.
    if len(cleaned) < 2 or len(cleaned) > 36:
        return
    if cleaned.isdigit():
        return
    folded = cleaned.casefold()
    if folded in seen_folded:
        return
    seen_folded.add(folded)
    output_terms.append(cleaned)


def extract_custom_vocabulary_from_match_state(
    *,
    game_slug: str | None = None,
    target_label: str | None = None,
    match_state: Mapping[str, Any] | None = None,
    max_terms: int = 80,
) -> tuple[str, ...]:
    """Extract up to ``max_terms`` domain terms from active game and ``MatchState``.

    Designed for Gemini 3.5 Transcribe's ``custom_vocabulary`` biasing (optimal
    under 100 concise terms): harvests the game name, window title tokens, and
    high-value ``structured_fields`` values (such as locked 5v5 hero rosters,
    player identity, items, and roles) while rejecting numeric HUD counters and
    long prose sentences.
    """
    if max_terms <= 0:
        return ()

    seen_folded: set[str] = set()
    output_terms: list[str] = []

    if isinstance(target_label, str) and target_label.strip():
        _add_vocab_candidate(
            target_label,
            seen_folded=seen_folded,
            output_terms=output_terms,
            max_terms=max_terms,
        )
        for piece in _VOCAB_SPLIT_PATTERN.split(target_label):
            _add_vocab_candidate(
                piece,
                seen_folded=seen_folded,
                output_terms=output_terms,
                max_terms=max_terms,
            )

    if isinstance(game_slug, str) and game_slug.strip():
        readable_slug = game_slug.replace("-", " ").replace("_", " ").strip()
        _add_vocab_candidate(
            readable_slug,
            seen_folded=seen_folded,
            output_terms=output_terms,
            max_terms=max_terms,
        )

    if isinstance(match_state, Mapping):
        structured_fields = match_state.get("structured_fields")
        if isinstance(structured_fields, Mapping):
            for field_entry in structured_fields.values():
                if len(output_terms) >= max_terms:
                    break
                if not isinstance(field_entry, Mapping):
                    continue
                raw_value = field_entry.get("value")
                if isinstance(raw_value, bool) or raw_value is None:
                    continue
                if isinstance(raw_value, (int, float)):
                    continue
                if isinstance(raw_value, str):
                    for piece in _VOCAB_SPLIT_PATTERN.split(raw_value):
                        _add_vocab_candidate(
                            piece,
                            seen_folded=seen_folded,
                            output_terms=output_terms,
                            max_terms=max_terms,
                        )
                elif isinstance(raw_value, (list, tuple)):
                    for element in raw_value:
                        if isinstance(element, str):
                            for piece in _VOCAB_SPLIT_PATTERN.split(element):
                                _add_vocab_candidate(
                                    piece,
                                    seen_folded=seen_folded,
                                    output_terms=output_terms,
                                    max_terms=max_terms,
                                )

    return tuple(output_terms[:max_terms])


__all__ = [
    "AudioInputDevice",
    "AudioRecorder",
    "DEFAULT_GEMINI_STT_MODEL",
    "DEFAULT_MAX_RECORDING_SECONDS",
    "DEFAULT_MIN_RECORDING_SECONDS",
    "DEFAULT_OPENAI_STT_MODEL",
    "DEFAULT_OPENROUTER_STT_MODEL",
    "DEFAULT_RECORDING_CHANNELS",
    "DEFAULT_RECORDING_SAMPLE_RATE_HZ",
    "DEFAULT_RECORDING_SAMPLE_WIDTH_BYTES",
    "DEFAULT_SILENCE_RMS_THRESHOLD",
    "RecordedAudio",
    "SpeechToTextProvider",
    "TranscriptionRequest",
    "TranscriptionResult",
    "VoiceError",
    "VoiceInputSource",
    "VoiceStatusState",
    "VoiceSttProviderName",
    "VoiceTriggerMode",
    "extract_custom_vocabulary_from_match_state",
]
