"""Independent text-to-speech (TTS) voice output layer.

Exports the pure standard-library contracts (``app.tts.base``), streaming
sentence chunker (``app.tts.chunker``), and lazy factories for the OpenRouter
PCM provider, Windows WASAPI Shared ``sounddevice`` player, and dual-coroutine
``SpeechConsumer`` so importing ``app.tts`` stays lightweight with zero network
or audio-driver side effects.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from app.tts.base import (
    DEFAULT_CHANNELS,
    DEFAULT_SAMPLE_RATE_HZ,
    DEFAULT_SAMPLE_WIDTH_BYTES,
    DEFAULT_TTS_MODEL,
    DEFAULT_TTS_VOICE,
    MAX_TTS_SPEED,
    MIN_TTS_SPEED,
    AudioFormat,
    AudioPlayer,
    AudioSpec,
    PcmAudioStream,
    SpeechProvider,
    TTSConfig,
    TTSError,
    TTSStats,
)
from app.tts.chunker import (
    DEFAULT_FIRST_CLAUSE_MIN_CHARS,
    DEFAULT_HARD_SPLIT_CHARS,
    DEFAULT_SOFT_SPLIT_CHARS,
    SentenceChunker,
    sanitize_text_for_speech,
)

if TYPE_CHECKING:
    from app.config import Settings
    from app.tts.consumer import SpeechConsumer


def create_tts_config(
    settings: Settings,
    *,
    model: str | None = None,
    voice: str | None = None,
    speed: float | None = None,
    instructions: str | None = None,
) -> TTSConfig:
    """Build an immutable ``TTSConfig`` from ``settings`` with optional CLI overrides."""
    return TTSConfig(
        model=model if model is not None else settings.tts_model,
        voice=voice if voice is not None else settings.tts_voice,
        response_format=settings.tts_format,
        speed=speed if speed is not None else settings.tts_speed,
        instructions=(
            instructions if instructions is not None else settings.tts_instructions
        ),
    )


def create_speech_provider(settings: Settings) -> SpeechProvider:
    """Lazily import and construct the OpenRouter streaming PCM speech provider."""
    from app.tts.openrouter import OpenRouterSpeechProvider

    return OpenRouterSpeechProvider.from_settings(settings)


def create_audio_player(
    *,
    fade_out_milliseconds: float = 5.0,
    pre_roll_milliseconds: float = 80.0,
    underrun_fade_milliseconds: float = 4.0,
    block_milliseconds: float = 20.0,
) -> AudioPlayer:
    """Lazily import and construct the Windows WASAPI Shared ``SoundDevicePlayer``."""
    from app.tts.player import SoundDevicePlayer

    return SoundDevicePlayer(
        fade_out_milliseconds=fade_out_milliseconds,
        pre_roll_milliseconds=pre_roll_milliseconds,
        underrun_fade_milliseconds=underrun_fade_milliseconds,
        block_milliseconds=block_milliseconds,
    )


def create_tts_consumer(
    settings: Settings,
    *,
    model: str | None = None,
    voice: str | None = None,
    speed: float | None = None,
    instructions: str | None = None,
    on_error: Callable[[str], None] | None = None,
) -> SpeechConsumer:
    """Lazily build a ``SpeechConsumer`` wired with OpenRouter + Windows WASAPI."""
    from app.tts.consumer import SpeechConsumer

    tts_config = create_tts_config(
        settings,
        model=model,
        voice=voice,
        speed=speed,
        instructions=instructions,
    )
    speech_provider = create_speech_provider(settings)
    audio_player = create_audio_player()
    return SpeechConsumer(
        speech_provider,
        audio_player,
        tts_config,
        owns_provider=True,
        owns_player=True,
        on_error=on_error,
    )


__all__ = [
    "AudioFormat",
    "AudioPlayer",
    "AudioSpec",
    "DEFAULT_CHANNELS",
    "DEFAULT_FIRST_CLAUSE_MIN_CHARS",
    "DEFAULT_HARD_SPLIT_CHARS",
    "DEFAULT_SAMPLE_RATE_HZ",
    "DEFAULT_SAMPLE_WIDTH_BYTES",
    "DEFAULT_SOFT_SPLIT_CHARS",
    "DEFAULT_TTS_MODEL",
    "DEFAULT_TTS_VOICE",
    "MAX_TTS_SPEED",
    "MIN_TTS_SPEED",
    "PcmAudioStream",
    "SentenceChunker",
    "SpeechProvider",
    "TTSConfig",
    "TTSError",
    "TTSStats",
    "create_audio_player",
    "create_speech_provider",
    "create_tts_config",
    "create_tts_consumer",
    "sanitize_text_for_speech",
]
