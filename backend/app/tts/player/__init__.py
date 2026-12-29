"""Thread-safe PCM ring queue and persistent Windows WASAPI Shared audio player.

Separates pure Python buffer/pointer/fade-out math (``PcmRingQueue``, zero audio
driver imports and 100% unit-testable offline) from the thin ``sounddevice``
wrapper (``SoundDevicePlayer``) that drives a persistent PortAudio
``RawOutputStream`` in Windows WASAPI Shared Mode (``exclusive=False``,
``auto_convert=True``) so game audio is never muted and sample rates resample
transparently to any headset.
"""

from __future__ import annotations

from app.tts.player.devices import list_audio_output_devices
from app.tts.player.ring_queue import (
    DEFAULT_BLOCK_MILLISECONDS,
    DEFAULT_FADE_OUT_MILLISECONDS,
    DEFAULT_PRE_ROLL_MILLISECONDS,
    DEFAULT_UNDERRUN_FADE_MILLISECONDS,
    DEFAULT_VOLUME_RAMP_MILLISECONDS,
    PcmRingQueue,
)
from app.tts.player.stream_player import SoundDevicePlayer

__all__ = [
    "DEFAULT_BLOCK_MILLISECONDS",
    "DEFAULT_FADE_OUT_MILLISECONDS",
    "DEFAULT_PRE_ROLL_MILLISECONDS",
    "DEFAULT_UNDERRUN_FADE_MILLISECONDS",
    "DEFAULT_VOLUME_RAMP_MILLISECONDS",
    "PcmRingQueue",
    "SoundDevicePlayer",
    "list_audio_output_devices",
]
