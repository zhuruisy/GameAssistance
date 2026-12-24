"""Offline unit tests for ``backend/app/voice/`` (isolation, audio, cues, recorder, STT)."""

from __future__ import annotations

import io
import json
import math
import struct
import subprocess
import sys
import threading
import time
import unittest
import wave
from types import SimpleNamespace
from typing import Any

from pydantic import SecretStr

from app.config import Settings
from app.voice import (
    DEFAULT_GEMINI_STT_MODEL,
    DEFAULT_OPENAI_STT_MODEL,
    DEFAULT_OPENROUTER_STT_MODEL,
    TranscriptionRequest,
    VoiceError,
    extract_custom_vocabulary_from_match_state,
)
from app.voice.cues import synthesize_cue_pcm
from app.voice.recorder import (
    SoundDeviceRecorder,
    compute_pcm_levels,
    encode_pcm_to_wav_bytes,
    list_audio_input_devices,
    resample_pcm_to_mono_16khz,
)
from app.voice.transcriber import (
    GeminiSpeechToTextProvider,
    OpenAISpeechToTextProvider,
    OpenRouterSpeechToTextProvider,
    create_speech_to_text_provider,
)


def _make_sine_pcm_int16(
    *,
    frequency_hz: float = 440.0,
    duration_seconds: float = 0.5,
    sample_rate_hz: int = 16000,
    channels: int = 1,
    amplitude: int = 12000,
) -> bytes:
    total_frames = int(round(sample_rate_hz * duration_seconds))
    samples: list[int] = []
    for frame_index in range(total_frames):
        value = int(
            round(
                amplitude
                * math.sin(2.0 * math.pi * frequency_hz * frame_index / sample_rate_hz)
            )
        )
        for _ in range(channels):
            samples.append(value)
    return struct.pack(f"<{len(samples)}h", *samples)


class TestVoicePackageIsolation(unittest.TestCase):
    def test_bare_import_app_voice_loads_zero_third_party_audio_or_sdk_libs(
        self,
    ) -> None:
        backend_root = __file__
        from pathlib import Path

        root = Path(backend_root).resolve().parents[1]
        probe_script = (
            "import json, sys, app.voice; "
            "print(json.dumps({"
            "'sounddevice': 'sounddevice' in sys.modules, "
            "'numpy': 'numpy' in sys.modules, "
            "'google': 'google' in sys.modules, "
            "'httpx2': 'httpx2' in sys.modules, "
            "'openai': 'openai' in sys.modules, "
            "'fastapi': 'fastapi' in sys.modules"
            "}))"
        )
        completed = subprocess.run(
            [sys.executable, "-c", probe_script],
            cwd=root,
            capture_output=True,
            text=True,
            check=True,
        )
        loaded_flags = json.loads(completed.stdout.strip())
        self.assertEqual(
            loaded_flags,
            {
                "sounddevice": False,
                "numpy": False,
                "google": False,
                "httpx2": False,
                "openai": False,
                "fastapi": False,
            },
        )


class TestVoiceAudioHelpersAndCues(unittest.TestCase):
    def test_encode_wav_levels_and_48khz_stereo_resampling(self) -> None:
        # Silence produces near-zero levels.
        silence_pcm = b"\x00\x00" * 1600
        rms_zero, peak_zero = compute_pcm_levels(silence_pcm)
        self.assertEqual(rms_zero, 0.0)
        self.assertEqual(peak_zero, 0.0)

        # 48 kHz stereo 0.5 s sine -> 16 kHz mono ~8000 frames (~16000 bytes).
        stereo_48k = _make_sine_pcm_int16(
            frequency_hz=440.0,
            duration_seconds=0.5,
            sample_rate_hz=48000,
            channels=2,
            amplitude=16384,
        )
        mono_16k = resample_pcm_to_mono_16khz(
            stereo_48k,
            source_sample_rate_hz=48000,
            source_channels=2,
            target_sample_rate_hz=16000,
        )
        self.assertEqual(len(mono_16k), 8000 * 2)
        rms_level, peak_level = compute_pcm_levels(mono_16k)
        self.assertGreater(rms_level, 0.25)
        self.assertGreater(peak_level, 0.45)

        wav_bytes = encode_pcm_to_wav_bytes(mono_16k, sample_rate_hz=16000, channels=1)
        with wave.open(io.BytesIO(wav_bytes), "rb") as wav_file:
            self.assertEqual(wav_file.getnchannels(), 1)
            self.assertEqual(wav_file.getsampwidth(), 2)
            self.assertEqual(wav_file.getframerate(), 16000)
            self.assertEqual(wav_file.getnframes(), 8000)

    def test_synthesize_cue_pcm_supports_all_kinds_and_zero_volume(self) -> None:
        for cue_kind in ("ptt_start", "ptt_stop", "ptt_error", "hotkey_ack"):
            pcm_bytes = synthesize_cue_pcm(cue_kind, volume=0.8)  # type: ignore[arg-type]
            self.assertGreater(len(pcm_bytes), 100)
            self.assertEqual(len(pcm_bytes) % 2, 0)
            rms_level, _ = compute_pcm_levels(pcm_bytes)
            self.assertGreater(rms_level, 0.01)

        muted_pcm = synthesize_cue_pcm("ptt_start", volume=0.0)
        self.assertEqual(compute_pcm_levels(muted_pcm), (0.0, 0.0))

        with self.assertRaises(ValueError):
            synthesize_cue_pcm("unknown_cue")  # type: ignore[arg-type]

    def test_extract_custom_vocabulary_from_match_state(self) -> None:
        match_state = {
            "structured_fields": {
                "player_identity": {"value": "冥魂大帝 / Wraith King"},
                "allied_roster": {"value": "冥魂大帝、拉比克、马尔斯、宙斯、巫医"},
                "enemy_roster": {"value": ["幽鬼", "卡尔", "BKB", "12345"]},
                "gold": {"value": 3450},
                "gameplay_active": {"value": True},
                "long_sentence": {
                    "value": "这是一段非常长而且不应该进入词表的完整战术分析段落超过三十六个字符"
                },
            }
        }
        terms = extract_custom_vocabulary_from_match_state(
            game_slug="dota-2",
            target_label="Dota 2",
            match_state=match_state,
            max_terms=20,
        )
        self.assertIn("Dota 2", terms)
        self.assertIn("冥魂大帝", terms)
        self.assertIn("Wraith King", terms)
        self.assertIn("幽鬼", terms)
        self.assertIn("BKB", terms)
        self.assertNotIn("12345", terms)
        self.assertEqual(terms.count("冥魂大帝"), 1)


class _FakeWasapiSettings:
    def __init__(self, *, exclusive: bool = False, auto_convert: bool = True) -> None:
        self.exclusive = exclusive
        self.auto_convert = auto_convert


class _FakeRawInputStream:
    def __init__(
        self,
        *,
        callback: Any,
        samplerate: int,
        channels: int,
        payload_chunks: list[bytes],
    ) -> None:
        self.callback = callback
        self.samplerate = samplerate
        self.channels = channels
        self._payload_chunks = list(payload_chunks)
        self.started = False
        self.stopped = False
        self.closed = False

    def start(self) -> None:
        self.started = True
        for chunk in self._payload_chunks:
            self.callback(chunk, len(chunk) // (2 * self.channels), None, None)

    def stop(self) -> None:
        self.stopped = True

    def close(self) -> None:
        self.closed = True


class _FakeSoundDeviceModule:
    WasapiSettings = _FakeWasapiSettings

    def __init__(
        self,
        *,
        reject_16khz: bool = False,
        payload_chunks: list[bytes] | None = None,
    ) -> None:
        self.reject_16khz = reject_16khz
        self.payload_chunks = payload_chunks or []
        self.open_attempts: list[dict[str, Any]] = []
        self.default = SimpleNamespace(hostapi=1)

    def query_hostapis(self) -> list[dict[str, Any]]:
        return [
            {"name": "MME", "default_input_device": 0},
            {"name": "Windows WASAPI", "default_input_device": 1},
        ]

    def query_devices(
        self,
        device: int | None = None,
        kind: str | None = None,
    ) -> Any:
        devices = [
            {
                "name": "MME Mic",
                "hostapi": 0,
                "max_input_channels": 2,
                "default_samplerate": 44100.0,
            },
            {
                "name": "USB Gaming Mic",
                "hostapi": 1,
                "max_input_channels": 2,
                "default_samplerate": 48000.0,
            },
            {
                "name": "Webcam Mic",
                "hostapi": 1,
                "max_input_channels": 1,
                "default_samplerate": 48000.0,
            },
            {
                "name": "USB Gaming Mic",
                "hostapi": 1,
                "max_input_channels": 2,
                "default_samplerate": 48000.0,
            },
        ]
        if device is not None:
            return devices[device]
        if kind == "input":
            return devices[1]
        return devices

    def RawInputStream(self, **kwargs: Any) -> _FakeRawInputStream:
        self.open_attempts.append(dict(kwargs))
        if self.reject_16khz and kwargs.get("samplerate") == 16000:
            raise RuntimeError("Invalid sample rate 16000")
        return _FakeRawInputStream(
            callback=kwargs["callback"],
            samplerate=kwargs["samplerate"],
            channels=kwargs["channels"],
            payload_chunks=self.payload_chunks,
        )


class TestSoundDeviceRecorderOffline(unittest.TestCase):
    def test_list_audio_input_devices_prefers_wasapi_and_deduplicates(self) -> None:
        fake_sd = _FakeSoundDeviceModule()
        devices = list_audio_input_devices(sounddevice_module=fake_sd)
        self.assertEqual([item.name for item in devices], ["USB Gaming Mic", "Webcam Mic"])
        self.assertTrue(devices[0].is_default)
        self.assertTrue(devices[0].is_wasapi)
        self.assertEqual(devices[0].default_sample_rate_hz, 48000)

    def test_recorder_falls_back_to_native_rate_resamples_and_supports_cancel(
        self,
    ) -> None:
        native_pcm = _make_sine_pcm_int16(
            duration_seconds=0.5,
            sample_rate_hz=48000,
            channels=1,
            amplitude=14000,
        )
        fake_sd = _FakeSoundDeviceModule(
            reject_16khz=True,
            payload_chunks=[native_pcm],
        )
        recorder = SoundDeviceRecorder(sounddevice_module=fake_sd)
        device_name = recorder.start(input_device_name="Webcam Mic")
        self.assertEqual(device_name, "Webcam Mic")
        self.assertTrue(recorder.is_recording)
        self.assertEqual(fake_sd.open_attempts[0]["samplerate"], 16000)
        self.assertEqual(fake_sd.open_attempts[1]["samplerate"], 48000)

        recorded = recorder.stop()
        self.assertIsNotNone(recorded)
        assert recorded is not None
        self.assertFalse(recorder.is_recording)
        self.assertEqual(recorded.sample_rate_hz, 16000)
        self.assertEqual(recorded.channels, 1)
        self.assertAlmostEqual(recorded.duration_seconds, 0.5, delta=0.05)
        self.assertGreater(recorded.rms_level, 0.2)

        # Cancel discards audio cleanly.
        recorder.start()
        self.assertTrue(recorder.cancel())
        self.assertFalse(recorder.is_recording)
        self.assertIsNone(recorder.stop())

    def test_recorder_max_duration_callback_fires(self) -> None:
        fake_sd = _FakeSoundDeviceModule(payload_chunks=[])
        recorder = SoundDeviceRecorder(sounddevice_module=fake_sd)
        fired = threading.Event()
        recorder.start(
            max_duration_seconds=0.05,
            on_max_duration_reached=fired.set,
        )
        try:
            self.assertTrue(fired.wait(timeout=1.0))
        finally:
            recorder.cancel()


class TestSpeechToTextProviders(unittest.IsolatedAsyncioTestCase):
    async def test_gemini_dedicated_transcribe_passes_smart_mode_and_vocab(
        self,
    ) -> None:
        captured_calls: list[dict[str, Any]] = []

        class _FakeInteractions:
            async def create(self, **kwargs: Any) -> Any:
                captured_calls.append(kwargs)
                return SimpleNamespace(
                    output_text="  对面幽鬼出BKB了吗？ \n",
                    errors=None,
                )

        fake_client = SimpleNamespace(
            aio=SimpleNamespace(interactions=_FakeInteractions())
        )
        provider = GeminiSpeechToTextProvider(
            api_key="AIzaFakeGeminiSecret1234",
            model=DEFAULT_GEMINI_STT_MODEL,
            client=fake_client,
        )
        wav_bytes = encode_pcm_to_wav_bytes(_make_sine_pcm_int16(duration_seconds=0.3))
        result = await provider.transcribe(
            TranscriptionRequest(
                wav_bytes=wav_bytes,
                custom_vocabulary=("Dota 2", "幽鬼", "BKB"),
            )
        )
        self.assertEqual(result.text, "对面幽鬼出BKB了吗？")
        self.assertEqual(result.provider, "gemini")
        self.assertEqual(result.model, DEFAULT_GEMINI_STT_MODEL)
        self.assertEqual(len(captured_calls), 1)
        call = captured_calls[0]
        self.assertEqual(call["model"], DEFAULT_GEMINI_STT_MODEL)
        self.assertEqual(call["input"][0]["type"], "audio")
        self.assertEqual(call["input"][0]["mime_type"], "audio/wav")
        self.assertEqual(
            call["generation_config"]["transcription_config"]["mode"], "smart"
        )
        self.assertEqual(
            call["generation_config"]["transcription_config"]["custom_vocabulary"],
            ["Dota 2", "幽鬼", "BKB"],
        )

    async def test_openrouter_stt_success_and_secret_redaction(self) -> None:
        secret = "sk-or-v1-stt-secret-9999"

        class _FakeHttpResponse:
            def __init__(self, status_code: int, body: Any, text: str = "") -> None:
                self.status_code = status_code
                self._body = body
                self.text = text

            def json(self) -> Any:
                return self._body

        class _FakeHttpClient:
            def __init__(self, response: _FakeHttpResponse) -> None:
                self._response = response
                self.calls: list[dict[str, Any]] = []

            async def post(self, url: str, **kwargs: Any) -> _FakeHttpResponse:
                self.calls.append({"url": url, **kwargs})
                return self._response

        wav_bytes = encode_pcm_to_wav_bytes(_make_sine_pcm_int16(duration_seconds=0.3))
        ok_http = _FakeHttpClient(_FakeHttpResponse(200, {"text": "这波能打吗？"}))
        provider = OpenRouterSpeechToTextProvider(
            api_key=secret,
            http_client=ok_http,
        )
        result = await provider.transcribe(
            TranscriptionRequest(wav_bytes=wav_bytes, custom_vocabulary=("Dota 2",))
        )
        self.assertEqual(result.text, "这波能打吗？")
        self.assertEqual(result.provider, "openrouter")
        self.assertEqual(result.model, DEFAULT_OPENROUTER_STT_MODEL)
        self.assertEqual(ok_http.calls[0]["data"]["prompt"], "Dota 2")

        err_http = _FakeHttpClient(
            _FakeHttpResponse(401, {}, text=f"Invalid token {secret}")
        )
        err_provider = OpenRouterSpeechToTextProvider(
            api_key=secret,
            http_client=err_http,
        )
        with self.assertRaises(VoiceError) as caught:
            await err_provider.transcribe(TranscriptionRequest(wav_bytes=wav_bytes))
        self.assertNotIn(secret, str(caught.exception))
        self.assertIn("[REDACTED]", str(caught.exception))

    async def test_openai_stt_and_auto_factory_precedence(self) -> None:
        secret = "sk-openai-stt-secret-7777"

        class _FakeTranscriptions:
            async def create(self, **kwargs: Any) -> Any:
                self.last_kwargs = kwargs
                return SimpleNamespace(text="先出 BKB")

        fake_transcriptions = _FakeTranscriptions()
        fake_openai = SimpleNamespace(
            audio=SimpleNamespace(transcriptions=fake_transcriptions)
        )
        provider = OpenAISpeechToTextProvider(api_key=secret, client=fake_openai)
        wav_bytes = encode_pcm_to_wav_bytes(_make_sine_pcm_int16(duration_seconds=0.3))
        result = await provider.transcribe(TranscriptionRequest(wav_bytes=wav_bytes))
        self.assertEqual(result.text, "先出 BKB")
        self.assertEqual(result.provider, "openai")
        self.assertEqual(result.model, DEFAULT_OPENAI_STT_MODEL)

        # Factory auto precedence: gemini > openrouter > openai.
        s_all = Settings(
            _env_file=None,
            gemini_api_key=SecretStr("AIzaG"),
            openrouter_api_key=SecretStr("sk-or"),
            openai_api_key=SecretStr("sk-oa"),
        )
        self.assertEqual(create_speech_to_text_provider(s_all).provider_name, "gemini")

        s_or = Settings(
            _env_file=None,
            openrouter_api_key=SecretStr("sk-or"),
            openai_api_key=SecretStr("sk-oa"),
        )
        self.assertEqual(
            create_speech_to_text_provider(s_or).provider_name, "openrouter"
        )

        s_oa = Settings(_env_file=None, openai_api_key=SecretStr("sk-oa"))
        self.assertEqual(create_speech_to_text_provider(s_oa).provider_name, "openai")

        s_none = Settings(_env_file=None)
        with self.assertRaises(VoiceError):
            create_speech_to_text_provider(s_none)


if __name__ == "__main__":
    unittest.main()
