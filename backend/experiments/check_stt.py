"""Live smoke check for Gemini 3.5 Transcribe (inline WAV + smart mode + custom_vocabulary).

Usage:
    uv --directory backend run python -m experiments.check_stt
    uv --directory backend run python -m experiments.check_stt --wav path/to/clip.wav
    uv --directory backend run python -m experiments.check_stt --text "对面幽鬼出BKB了吗，我先出A杖还是林肯？"
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import io
import sys
import time
import wave
from pathlib import Path

from app.config import load_settings
from app.tts import create_speech_provider, create_tts_config

DEFAULT_SAMPLE_TEXT = "嗯，对面幽鬼出 BKB 了吗？我现在先出 A 杖还是林肯？"
DEFAULT_VOCABULARY = ["Dota 2", "幽鬼", "BKB", "A杖", "林肯", "肉山"]


def _pcm_to_wav_bytes(
    pcm_bytes: bytes,
    *,
    sample_rate_hz: int,
    channels: int,
    sample_width_bytes: int,
) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav_file:
        wav_file.setnchannels(channels)
        wav_file.setsampwidth(sample_width_bytes)
        wav_file.setframerate(sample_rate_hz)
        wav_file.writeframes(pcm_bytes)
    return buffer.getvalue()


async def _synthesize_sample_wav(text: str) -> tuple[bytes, float]:
    settings = load_settings()
    tts_config = create_tts_config(settings)
    provider = create_speech_provider(settings)
    try:
        pcm_stream = await provider.synthesize_stream(text, tts_config)
        chunks: list[bytes] = []
        async for chunk in pcm_stream.chunks:
            chunks.append(chunk)
        pcm_bytes = b"".join(chunks)
        audio_spec = pcm_stream.audio_spec
        duration_seconds = len(pcm_bytes) / float(audio_spec.bytes_per_second)
        wav_bytes = _pcm_to_wav_bytes(
            pcm_bytes,
            sample_rate_hz=audio_spec.sample_rate_hz,
            channels=audio_spec.channels,
            sample_width_bytes=audio_spec.sample_width_bytes,
        )
        return wav_bytes, duration_seconds
    finally:
        await provider.aclose()


async def _run_smoke(args: argparse.Namespace) -> int:
    settings = load_settings()
    if settings.gemini_api_key is None or not settings.gemini_api_key.get_secret_value().strip():
        print("GEMINI_API_KEY is not configured.", file=sys.stderr)
        return 1

    if args.wav:
        wav_path = Path(args.wav)
        wav_bytes = wav_path.read_bytes()
        with wave.open(io.BytesIO(wav_bytes), "rb") as wav_file:
            duration_seconds = wav_file.getnframes() / float(wav_file.getframerate())
        print(f"Loaded WAV {wav_path} ({len(wav_bytes)} bytes, {duration_seconds:.2f}s)")
    else:
        print(f"Synthesizing test speech via TTS: {args.text!r}")
        wav_bytes, duration_seconds = await _synthesize_sample_wav(args.text)
        print(f"Synthesized WAV: {len(wav_bytes)} bytes, {duration_seconds:.2f}s")

    from google import genai

    client = genai.Client(
        api_key=settings.gemini_api_key.get_secret_value(),
        http_options={"api_version": "v1beta"},
    )
    encoded_audio = base64.b64encode(wav_bytes).decode("ascii")

    started_at = time.perf_counter()
    try:
        interaction = await client.aio.interactions.create(
            model=args.model,
            input=[
                {
                    "type": "audio",
                    "data": encoded_audio,
                    "mime_type": "audio/wav",
                }
            ],
            generation_config={
                "transcription_config": {
                    "mode": "smart",
                    "custom_vocabulary": DEFAULT_VOCABULARY,
                }
            },
        )
    finally:
        await client.aio.aclose()

    latency_seconds = time.perf_counter() - started_at
    print(f"Model: {args.model}")
    print(f"Status: {getattr(interaction, 'status', None)}")
    print(f"Latency: {latency_seconds:.3f}s")
    print(f"Output text: {getattr(interaction, 'output_text', None)!r}")
    print(f"Usage: {getattr(interaction, 'usage', None)}")
    print(f"Errors: {getattr(interaction, 'errors', None)}")
    return 0


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Smoke-test Gemini 3.5 Transcribe inline WAV.")
    parser.add_argument("--wav", default=None, help="Optional local WAV file path.")
    parser.add_argument("--text", default=DEFAULT_SAMPLE_TEXT, help="Text to synthesize if --wav is omitted.")
    parser.add_argument("--model", default="gemini-3.5-transcribe", help="Gemini transcribe model ID.")
    return asyncio.run(_run_smoke(parser.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
