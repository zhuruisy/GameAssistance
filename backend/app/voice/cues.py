"""In-memory synthesized audio cues for hands-free push-to-talk & hotkey feedback.

Generates ultra-short, soft sine-envelope 16-bit PCM tones using pure Python
``math.sin`` (zero external ``.wav`` asset files) and plays them asynchronously
via Windows WASAPI Shared output honoring the user's TTS volume and selected
output device.
"""

from __future__ import annotations

import math
import struct
import threading
import time
from typing import Literal

from app.tts.base import (
    DEFAULT_TTS_VOLUME,
    MAX_TTS_VOLUME,
    MIN_TTS_VOLUME,
    AudioSpec,
)

CueKind = Literal["ptt_start", "ptt_stop", "ptt_error", "hotkey_ack"]

DEFAULT_CUE_SAMPLE_RATE_HZ = 24000
_CUE_BASE_PEAK_AMPLITUDE = 5200.0  # Soft, pleasant level (~-16 dBFS at 1.0 volume)
_INT16_MIN = -32768
_INT16_MAX = 32767

_cue_playback_lock = threading.Lock()


def _clamp_cue_volume(volume: float) -> float:
    if (
        isinstance(volume, bool)
        or not isinstance(volume, (int, float))
        or not math.isfinite(volume)
    ):
        return DEFAULT_TTS_VOLUME
    return max(MIN_TTS_VOLUME, min(MAX_TTS_VOLUME, float(volume)))


def _render_glide_tone(
    *,
    start_frequency_hz: float,
    end_frequency_hz: float,
    duration_milliseconds: float,
    sample_rate_hz: int,
    peak_amplitude: float,
) -> list[int]:
    total_frames = max(1, int(round(sample_rate_hz * duration_milliseconds / 1000.0)))
    fade_frames = max(1, int(round(total_frames * 0.18)))
    samples: list[int] = []
    phase = 0.0
    two_pi = 2.0 * math.pi

    for frame_index in range(total_frames):
        progress = frame_index / max(1, total_frames - 1)
        frequency = start_frequency_hz + (end_frequency_hz - start_frequency_hz) * progress
        phase += two_pi * frequency / sample_rate_hz

        if frame_index < fade_frames:
            envelope = frame_index / float(fade_frames)
        elif frame_index >= total_frames - fade_frames:
            envelope = (total_frames - 1 - frame_index) / float(fade_frames)
        else:
            envelope = 1.0

        # Add a tiny soft second harmonic so the cue sounds warm rather than harsh.
        waveform = 0.85 * math.sin(phase) + 0.15 * math.sin(2.0 * phase)
        raw_value = int(round(waveform * envelope * peak_amplitude))
        samples.append(max(_INT16_MIN, min(_INT16_MAX, raw_value)))

    return samples


def _render_silence_frames(duration_milliseconds: float, sample_rate_hz: int) -> list[int]:
    total_frames = max(0, int(round(sample_rate_hz * duration_milliseconds / 1000.0)))
    return [0] * total_frames


def synthesize_cue_pcm(
    cue_kind: CueKind,
    *,
    sample_rate_hz: int = DEFAULT_CUE_SAMPLE_RATE_HZ,
    volume: float = DEFAULT_TTS_VOLUME,
) -> bytes:
    """Synthesize signed 16-bit mono PCM bytes for ``cue_kind``."""
    if sample_rate_hz <= 0:
        raise ValueError(f"sample_rate_hz must be positive (got {sample_rate_hz!r}).")
    effective_volume = _clamp_cue_volume(volume)
    peak_amplitude = _CUE_BASE_PEAK_AMPLITUDE * effective_volume

    if cue_kind == "ptt_start":
        # Gentle rising chirp: signals microphone opened.
        samples = _render_glide_tone(
            start_frequency_hz=520.0,
            end_frequency_hz=720.0,
            duration_milliseconds=65.0,
            sample_rate_hz=sample_rate_hz,
            peak_amplitude=peak_amplitude,
        )
    elif cue_kind == "ptt_stop":
        # Gentle falling chirp: signals recording stopped & transcribing.
        samples = _render_glide_tone(
            start_frequency_hz=680.0,
            end_frequency_hz=480.0,
            duration_milliseconds=60.0,
            sample_rate_hz=sample_rate_hz,
            peak_amplitude=peak_amplitude,
        )
    elif cue_kind == "ptt_error":
        # Soft double low blip: signals too-short tap, muted mic, or STT error.
        first_blip = _render_glide_tone(
            start_frequency_hz=370.0,
            end_frequency_hz=330.0,
            duration_milliseconds=55.0,
            sample_rate_hz=sample_rate_hz,
            peak_amplitude=peak_amplitude * 0.9,
        )
        gap = _render_silence_frames(40.0, sample_rate_hz)
        second_blip = _render_glide_tone(
            start_frequency_hz=330.0,
            end_frequency_hz=280.0,
            duration_milliseconds=65.0,
            sample_rate_hz=sample_rate_hz,
            peak_amplitude=peak_amplitude * 0.9,
        )
        samples = first_blip + gap + second_blip
    elif cue_kind == "hotkey_ack":
        # Ultra-short subtle confirmation tick for global Cancel / Mute / Pause hotkeys.
        samples = _render_glide_tone(
            start_frequency_hz=580.0,
            end_frequency_hz=640.0,
            duration_milliseconds=38.0,
            sample_rate_hz=sample_rate_hz,
            peak_amplitude=peak_amplitude * 0.72,
        )
    else:
        raise ValueError(f"Unsupported cue_kind: {cue_kind!r}.")

    if not samples:
        return b""
    return struct.pack(f"<{len(samples)}h", *samples)


def _play_cue_blocking(
    cue_kind: CueKind,
    *,
    volume: float,
    output_device_name: str | None,
) -> None:
    effective_volume = _clamp_cue_volume(volume)
    if effective_volume <= 0.0:
        return
    pcm_bytes = synthesize_cue_pcm(
        cue_kind,
        sample_rate_hz=DEFAULT_CUE_SAMPLE_RATE_HZ,
        volume=1.0,
    )
    if not pcm_bytes:
        return

    try:
        from app.tts.player import SoundDevicePlayer
    except Exception:
        return

    audio_spec = AudioSpec(
        sample_rate_hz=DEFAULT_CUE_SAMPLE_RATE_HZ,
        channels=1,
        sample_width_bytes=2,
    )

    with _cue_playback_lock:
        player = SoundDevicePlayer(
            initial_volume=effective_volume,
            output_device_name=output_device_name,
            pre_roll_milliseconds=0.0,
            fade_out_milliseconds=4.0,
            underrun_fade_milliseconds=2.0,
        )
        try:
            player.start(audio_spec)
            player.enqueue(pcm_bytes, generation_id=0)
            player.mark_utterance_complete(generation_id=0)
            duration_seconds = len(pcm_bytes) / float(audio_spec.bytes_per_second)
            deadline = time.monotonic() + duration_seconds + 0.14
            while player.is_playing() and time.monotonic() < deadline:
                time.sleep(0.015)
            # Let the final 20 ms hardware block drain cleanly before closing.
            time.sleep(0.025)
        except Exception:
            # Audio feedback is purely best-effort and must never break control paths.
            return
        finally:
            try:
                player.close()
            except Exception:
                pass


def play_cue_nonblocking(
    cue_kind: CueKind,
    *,
    volume: float = DEFAULT_TTS_VOLUME,
    output_device_name: str | None = None,
    enabled: bool = True,
) -> None:
    """Spawn a daemon thread to play ``cue_kind`` without blocking asyncio."""
    if not enabled:
        return
    if _clamp_cue_volume(volume) <= 0.0:
        return
    worker = threading.Thread(
        target=_play_cue_blocking,
        kwargs={
            "cue_kind": cue_kind,
            "volume": volume,
            "output_device_name": output_device_name,
        },
        name=f"voice-cue-{cue_kind}",
        daemon=True,
    )
    worker.start()


__all__ = [
    "CueKind",
    "DEFAULT_CUE_SAMPLE_RATE_HZ",
    "play_cue_nonblocking",
    "synthesize_cue_pcm",
]
