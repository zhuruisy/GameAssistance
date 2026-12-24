"""PEP 562 lazy-loaded voice input package (microphone capture, cues, and STT).

Importing ``app.voice`` loads only pure-stdlib base symbols so startup, tests,
and modules that do not touch audio drivers pay zero import overhead for
``sounddevice``, ``numpy``, ``google-genai``, ``httpx2``, or ``openai``.
"""

from __future__ import annotations

from typing import Any

from app.voice.base import (
    DEFAULT_GEMINI_STT_MODEL,
    DEFAULT_MAX_RECORDING_SECONDS,
    DEFAULT_MIN_RECORDING_SECONDS,
    DEFAULT_OPENAI_STT_MODEL,
    DEFAULT_OPENROUTER_STT_MODEL,
    DEFAULT_RECORDING_CHANNELS,
    DEFAULT_RECORDING_SAMPLE_RATE_HZ,
    DEFAULT_RECORDING_SAMPLE_WIDTH_BYTES,
    DEFAULT_SILENCE_RMS_THRESHOLD,
    AudioInputDevice,
    AudioRecorder,
    RecordedAudio,
    SpeechToTextProvider,
    TranscriptionRequest,
    TranscriptionResult,
    VoiceError,
    VoiceInputSource,
    VoiceStatusState,
    VoiceSttProviderName,
    VoiceTriggerMode,
    extract_custom_vocabulary_from_match_state,
)

_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "CueKind": ("app.voice.cues", "CueKind"),
    "DEFAULT_CUE_SAMPLE_RATE_HZ": ("app.voice.cues", "DEFAULT_CUE_SAMPLE_RATE_HZ"),
    "play_cue_nonblocking": ("app.voice.cues", "play_cue_nonblocking"),
    "synthesize_cue_pcm": ("app.voice.cues", "synthesize_cue_pcm"),
    "SoundDeviceRecorder": ("app.voice.recorder", "SoundDeviceRecorder"),
    "compute_pcm_levels": ("app.voice.recorder", "compute_pcm_levels"),
    "encode_pcm_to_wav_bytes": ("app.voice.recorder", "encode_pcm_to_wav_bytes"),
    "list_audio_input_devices": ("app.voice.recorder", "list_audio_input_devices"),
    "resample_pcm_to_mono_16khz": ("app.voice.recorder", "resample_pcm_to_mono_16khz"),
    "GeminiSpeechToTextProvider": ("app.voice.transcriber", "GeminiSpeechToTextProvider"),
    "OpenAISpeechToTextProvider": ("app.voice.transcriber", "OpenAISpeechToTextProvider"),
    "OpenRouterSpeechToTextProvider": (
        "app.voice.transcriber",
        "OpenRouterSpeechToTextProvider",
    ),
    "create_speech_to_text_provider": (
        "app.voice.transcriber",
        "create_speech_to_text_provider",
    ),
}


def __getattr__(name: str) -> Any:
    target = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attribute_name = target
    module = __import__(module_name, fromlist=[attribute_name])
    return getattr(module, attribute_name)


__all__ = [
    "AudioInputDevice",
    "AudioRecorder",
    "CueKind",
    "DEFAULT_CUE_SAMPLE_RATE_HZ",
    "DEFAULT_GEMINI_STT_MODEL",
    "DEFAULT_MAX_RECORDING_SECONDS",
    "DEFAULT_MIN_RECORDING_SECONDS",
    "DEFAULT_OPENAI_STT_MODEL",
    "DEFAULT_OPENROUTER_STT_MODEL",
    "DEFAULT_RECORDING_CHANNELS",
    "DEFAULT_RECORDING_SAMPLE_RATE_HZ",
    "DEFAULT_RECORDING_SAMPLE_WIDTH_BYTES",
    "DEFAULT_SILENCE_RMS_THRESHOLD",
    "GeminiSpeechToTextProvider",
    "OpenAISpeechToTextProvider",
    "OpenRouterSpeechToTextProvider",
    "RecordedAudio",
    "SoundDeviceRecorder",
    "SpeechToTextProvider",
    "TranscriptionRequest",
    "TranscriptionResult",
    "VoiceError",
    "VoiceInputSource",
    "VoiceStatusState",
    "VoiceSttProviderName",
    "VoiceTriggerMode",
    "compute_pcm_levels",
    "create_speech_to_text_provider",
    "encode_pcm_to_wav_bytes",
    "extract_custom_vocabulary_from_match_state",
    "list_audio_input_devices",
    "play_cue_nonblocking",
    "resample_pcm_to_mono_16khz",
    "synthesize_cue_pcm",
]
