"""Standalone CLI smoke test for OpenRouter PCM streaming + Windows playback.

Run from the repository root:

    uv --directory backend run python -m app.tts "哇，这波操作太秀了！先别急着重掷，直接拿下蓝鸟很稳。"
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import sys
import time

from app.config import load_settings
from app.tts import (
    TTSError,
    create_audio_player,
    create_speech_provider,
    create_tts_config,
    sanitize_text_for_speech,
)
from app.tts.openrouter import OpenRouterSpeechProvider
from app.tts.player import SoundDevicePlayer


def _configure_utf8_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.tts",
        description="Synthesize one spoken line via OpenRouter PCM and play it locally.",
    )
    parser.add_argument(
        "text",
        help="Spoken text to synthesize and play through local speakers.",
    )
    parser.add_argument(
        "--model",
        default=None,
        help="Override TTS_MODEL from .env / defaults.",
    )
    parser.add_argument(
        "--voice",
        default=None,
        help="Override TTS_VOICE from .env / defaults.",
    )
    parser.add_argument(
        "--speed",
        type=float,
        default=None,
        help="Override TTS_SPEED (0.25 to 4.0).",
    )
    parser.add_argument(
        "--instructions",
        default=None,
        help="Optional speaking style instructions.",
    )
    return parser


async def _run_smoke(arguments: argparse.Namespace) -> int:
    cleaned_text = sanitize_text_for_speech(arguments.text)
    if not cleaned_text:
        print("Input contains no speakable text.", file=sys.stderr)
        return 2

    settings = load_settings()
    try:
        config = create_tts_config(
            settings,
            model=arguments.model,
            voice=arguments.voice,
            speed=arguments.speed,
            instructions=arguments.instructions,
        )
    except ValueError as error:
        print(f"Invalid TTS configuration: {error}", file=sys.stderr)
        return 2

    provider = create_speech_provider(settings)
    player = create_audio_player()

    try:
        print(
            f"[TTS] model={config.model} voice={config.voice} "
            f"format={config.response_format} speed={config.speed}"
        )
        print(f"[TTS] text={cleaned_text}")

        started_at = time.perf_counter()
        pcm_stream = await provider.synthesize_stream(cleaned_text, config)
        headers_ready_seconds = time.perf_counter() - started_at

        audio_spec = pcm_stream.audio_spec
        raw_content_type = (
            provider.last_content_type
            if isinstance(provider, OpenRouterSpeechProvider)
            else None
        )
        print(
            f"[TTS] headers_ready={headers_ready_seconds * 1000:.0f} ms | "
            f"Content-Type={raw_content_type!r}"
        )
        print(
            f"[TTS] AudioSpec: {audio_spec.sample_rate_hz} Hz, "
            f"{audio_spec.channels} ch, {audio_spec.sample_width_bytes * 8}-bit "
            f"({audio_spec.bytes_per_second} B/s)"
        )

        player.start(audio_spec)
        if isinstance(player, SoundDevicePlayer):
            mode_label = "WASAPI Shared (auto_convert)" if player.used_wasapi_shared else "Default Host API"
            print(f"[TTS] output={player.device_name or 'default'} | mode={mode_label}")

        first_chunk_seconds: float | None = None
        chunk_count = 0
        total_bytes = 0

        async with contextlib.aclosing(pcm_stream.chunks):
            async for chunk_bytes in pcm_stream.chunks:
                if first_chunk_seconds is None:
                    first_chunk_seconds = time.perf_counter() - started_at
                chunk_count += 1
                total_bytes += len(chunk_bytes)
                player.enqueue(chunk_bytes, generation_id=0)

        download_seconds = time.perf_counter() - started_at
        audio_duration_seconds = total_bytes / audio_spec.bytes_per_second
        rtf = (
            download_seconds / audio_duration_seconds
            if audio_duration_seconds > 0
            else 0.0
        )
        ttfa_text = (
            f"{first_chunk_seconds * 1000:.0f} ms"
            if first_chunk_seconds is not None
            else "n/a"
        )
        print(
            f"[TTS] TTFA={ttfa_text} | download={download_seconds:.2f} s | "
            f"chunks={chunk_count} | bytes={total_bytes} | "
            f"audio={audio_duration_seconds:.2f} s | RTF={rtf:.2f}x"
        )

        while player.is_playing():
            await asyncio.sleep(0.02)
        # Allow the final PortAudio hardware block (~20 ms) to finish flushing to speakers.
        await asyncio.sleep(0.06)
        return 0
    except (KeyboardInterrupt, asyncio.CancelledError):
        player.clear(new_generation_id=1)
        try:
            await asyncio.sleep(0.03)
        except (KeyboardInterrupt, asyncio.CancelledError):
            pass
        print("\n[TTS] Interrupted.", file=sys.stderr)
        return 130
    except TTSError as error:
        print(f"[TTS Error] {error}", file=sys.stderr)
        return 1
    finally:
        player.close()
        await provider.aclose()


def main(argv: list[str] | None = None) -> int:
    _configure_utf8_console()
    parser = build_parser()
    arguments = parser.parse_args(argv)
    try:
        return asyncio.run(_run_smoke(arguments))
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
