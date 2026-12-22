"""Step 9a.2: Short-colloquial TTS speed, tone instructions, and fast backup benchmark.

Synthesizes 4 realistic 13-18 character watch-along lines across:
- ``bytedance-seed/seed-tts-3-0`` at speeds ``1.00``, ``1.12``, ``1.18``, and
  ``1.15`` with natural watch-along tone ``instructions``
- ``minimax/speech-2.8-turbo`` (``speed=1.12``)
- ``microsoft/mai-voice-2.1-flash`` (``speed=1.12``)

Tests native ``pcm`` streaming first (matching production ``OpenRouterSpeechProvider``)
with automatic ``mp3`` fallback if a backup model does not emit raw PCM, saves
browser-playable ``.wav`` files, and builds a self-contained ``index.html``
side-by-side listening sheet plus ``report.md`` in
``backend/captures/tts-vibe-<timestamp>/``.

Usage::

    uv --directory backend run python -m experiments.bench_tts_vibe --dry-run
    uv --directory backend run python -m experiments.bench_tts_vibe
"""

from __future__ import annotations

import argparse
import asyncio
import html
import io
import json
import statistics
import sys
import time
import wave
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import av
import httpx2
import numpy as np

from app.capture import CAPTURES_DIR
from app.config import Settings, load_settings
from app.tts.base import AudioSpec
from app.tts.openrouter import parse_pcm_content_type

OPENROUTER_SPEECH_URL = "https://openrouter.ai/api/v1/audio/speech"
OPENROUTER_SPEECH_MODELS_URL = "https://openrouter.ai/api/v1/audio/speech/models"


@dataclass(frozen=True)
class TTSVibeVariant:
    """One TTS model + voice + speed + instructions configuration."""

    variant_id: str
    label: str
    model_id: str
    voice: str | None
    speed: float
    instructions: str | None = None
    notes: str = ""


@dataclass(frozen=True)
class ColloquialLine:
    """One short spoken watch-along utterance."""

    line_id: str
    category: str
    text: str


@dataclass
class ClipMeasurement:
    """Measured streaming latency, duration, and output file for one clip."""

    variant_id: str
    line_id: str
    success: bool
    used_format: str
    ttfa_seconds: float | None
    total_seconds: float
    audio_duration_seconds: float
    realtime_factor: float
    sample_rate_hz: int
    wav_filename: str
    error_message: str = ""


COLLOQUIAL_LINES: list[ColloquialLine] = [
    ColloquialLine(
        line_id="01_hype",
        category="团战惊叹",
        text="哇，这波反杀也太帅了吧！",
    ),
    ColloquialLine(
        line_id="02_question",
        category="好奇搭话",
        text="咦，手里两千四，准备憋分身斧吗？",
    ),
    ColloquialLine(
        line_id="03_headsup",
        category="紧急提醒",
        text="哎哟小心，对面斧王刚买活了！",
    ),
    ColloquialLine(
        line_id="04_synergy",
        category="卡牌点拨",
        text="别急着刷呀，两块钱的蓝鸟刚好双倍！",
    ),
]

DEFAULT_VARIANTS: list[TTSVibeVariant] = [
    TTSVibeVariant(
        variant_id="seed_100_base",
        label="Seed-TTS 3.0 · 1.00x · 无指令 [008基线]",
        model_id="bytedance-seed/seed-tts-3-0",
        voice="multi_female_kailangjiejie_v3_uranus_bigtts",
        speed=1.00,
        instructions=None,
        notes="昨晚 Dota 2 实局默认配置（开朗姐姐 v3）",
    ),
    TTSVibeVariant(
        variant_id="seed_112_plain",
        label="Seed-TTS 3.0 · 1.12x · 无指令",
        model_id="bytedance-seed/seed-tts-3-0",
        voice="multi_female_kailangjiejie_v3_uranus_bigtts",
        speed=1.12,
        instructions=None,
        notes="微提速 12%，保持原自然度同时收紧单句时长",
    ),
    TTSVibeVariant(
        variant_id="seed_118_plain",
        label="Seed-TTS 3.0 · 1.18x · 无指令",
        model_id="bytedance-seed/seed-tts-3-0",
        voice="multi_female_kailangjiejie_v3_uranus_bigtts",
        speed=1.18,
        instructions=None,
        notes="提速 18%，适合快节奏竞技短促蹦词",
    ),
    TTSVibeVariant(
        variant_id="seed_115_friend_inst",
        label="Seed-TTS 3.0 · 1.15x · 朋友随口搭话指令",
        model_id="bytedance-seed/seed-tts-3-0",
        voice="multi_female_kailangjiejie_v3_uranus_bigtts",
        speed=1.15,
        instructions="用自然轻快、像坐在旁边看朋友打游戏随口搭话的口吻，短促有灵气，不要播音朗读腔。",
        notes="1.15x + 去播音腔陪玩语气指令",
    ),
    TTSVibeVariant(
        variant_id="seed_115_sister_inst",
        label="Seed-TTS 3.0 · 1.15x · 俏皮妹妹看比赛指令",
        model_id="bytedance-seed/seed-tts-3-0",
        voice="multi_female_kailangjiejie_v3_uranus_bigtts",
        speed=1.15,
        instructions="像熟悉游戏的妹妹坐旁边看打游戏，语气鲜活俏皮、自然蹦词，情绪真实不夸张。",
        notes="1.15x + 俏皮妹妹人设语气指令",
    ),
    TTSVibeVariant(
        variant_id="minimax_turbo_112",
        label="MiniMax Speech 2.8 Turbo · 1.12x (female-shaonv)",
        model_id="minimax/speech-2.8-turbo",
        voice="female-shaonv",
        speed=1.12,
        instructions=None,
        notes="极速备选（~330ms 级 TTFA，少女音色）",
    ),
    TTSVibeVariant(
        variant_id="mai_flash_112",
        label="Microsoft MAI-Voice 2.1 Flash · 1.12x",
        model_id="microsoft/mai-voice-2.1-flash",
        voice=None,
        speed=1.12,
        instructions=None,
        notes="极速低价备选（~345ms 级 TTFA）",
    ),
]


def _configure_utf8_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def redact_secrets(message: str, settings: Settings) -> str:
    cleaned = message
    if settings.openrouter_api_key is not None:
        raw_value = settings.openrouter_api_key.get_secret_value()
        if raw_value and raw_value in cleaned:
            cleaned = cleaned.replace(raw_value, "[REDACTED]")
    return cleaned


def write_pcm16_wav(target_path: Path, pcm_bytes: bytes, *, sample_rate_hz: int, channels: int) -> float:
    """Write raw little-endian int16 PCM bytes to a standard RIFF WAV file."""
    frame_width = channels * 2
    usable_length = (len(pcm_bytes) // frame_width) * frame_width
    aligned_bytes = pcm_bytes[:usable_length]
    with wave.open(str(target_path), "wb") as wav_file:
        wav_file.setnchannels(channels)
        wav_file.setsampwidth(2)
        wav_file.setframerate(sample_rate_hz)
        wav_file.writeframes(aligned_bytes)
    frame_count = usable_length // frame_width
    return frame_count / float(sample_rate_hz) if sample_rate_hz > 0 else 0.0


def decode_encoded_audio_to_wav(target_path: Path, encoded_bytes: bytes) -> tuple[float, int]:
    """Decode compressed audio (e.g. MP3) to mono 16-bit WAV via PyAV."""
    pcm_chunks: list[np.ndarray] = []
    sample_rate_hz = 24000
    with av.open(io.BytesIO(encoded_bytes)) as container:
        resampler = av.AudioResampler(format="s16", layout="mono")
        for frame in container.decode(audio=0):
            if frame.sample_rate:
                sample_rate_hz = int(frame.sample_rate)
            for resampled_frame in resampler.resample(frame):
                array = resampled_frame.to_ndarray()
                pcm_chunks.append(array.reshape(-1))
        for flushed_frame in resampler.resample(None):
            pcm_chunks.append(flushed_frame.to_ndarray().reshape(-1))

    if not pcm_chunks:
        raise ValueError("Decoded zero audio frames from response.")
    joined = np.concatenate(pcm_chunks).astype("<i2", copy=False)
    duration_seconds = write_pcm16_wav(
        target_path,
        joined.tobytes(),
        sample_rate_hz=sample_rate_hz,
        channels=1,
    )
    return duration_seconds, sample_rate_hz


async def discover_default_mai_voice(http_client: httpx2.AsyncClient) -> str | None:
    """Look up a valid voice ID for microsoft/mai-voice-2.1-flash from OpenRouter catalog."""
    try:
        response = await http_client.get(OPENROUTER_SPEECH_MODELS_URL, timeout=12.0)
        response.raise_for_status()
        payload = response.json()
        entries = payload.get("models") or payload.get("data") or []
        for entry in entries:
            if str(entry.get("id", "")) == "microsoft/mai-voice-2.1-flash":
                voices = entry.get("voices") or entry.get("supported_voices") or []
                if voices:
                    first_voice = voices[0]
                    if isinstance(first_voice, dict):
                        return str(first_voice.get("id") or first_voice.get("name") or "")
                    return str(first_voice)
    except Exception:
        pass
    return "zh-CN-XiaoxiaoNeural"


async def synthesize_one_clip(
    http_client: httpx2.AsyncClient,
    api_key: str,
    variant: TTSVibeVariant,
    *,
    resolved_voice: str | None,
    text: str,
    requested_format: str,
    settings: Settings,
) -> tuple[bytes, str, str, float | None, float, str]:
    """Stream one TTS request; returns (audio_bytes, content_type, fmt, ttfa, total, err)."""
    payload: dict[str, Any] = {
        "model": variant.model_id,
        "input": text,
        "response_format": requested_format,
        "speed": variant.speed,
    }
    if resolved_voice:
        payload["voice"] = resolved_voice
    if variant.instructions:
        payload["instructions"] = variant.instructions

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://github.com/GameAssistance",
        "X-Title": "GameAssistance-Task009-TTSVibe",
    }

    raw_chunks: list[bytes] = []
    ttfa_seconds: float | None = None
    content_type = ""
    started_monotonic = time.perf_counter()

    try:
        async with http_client.stream(
            "POST",
            OPENROUTER_SPEECH_URL,
            headers=headers,
            json=payload,
            timeout=30.0,
        ) as response:
            content_type = response.headers.get("content-type", "")
            if response.status_code >= 400:
                error_body = (await response.aread()).decode("utf-8", errors="replace")[:240]
                if requested_format == "pcm":
                    return await synthesize_one_clip(
                        http_client,
                        api_key,
                        variant,
                        resolved_voice=resolved_voice,
                        text=text,
                        requested_format="mp3",
                        settings=settings,
                    )
                total_seconds = time.perf_counter() - started_monotonic
                return (
                    b"",
                    content_type,
                    requested_format,
                    None,
                    total_seconds,
                    redact_secrets(f"HTTP {response.status_code}: {error_body}", settings),
                )

            async for chunk_bytes in response.aiter_bytes(chunk_size=None):
                if not chunk_bytes:
                    continue
                if ttfa_seconds is None:
                    ttfa_seconds = time.perf_counter() - started_monotonic
                raw_chunks.append(chunk_bytes)
    except Exception as error:
        total_seconds = time.perf_counter() - started_monotonic
        return (
            b"",
            content_type,
            requested_format,
            ttfa_seconds,
            total_seconds,
            redact_secrets(f"{type(error).__name__}: {error}", settings),
        )

    total_seconds = time.perf_counter() - started_monotonic
    return (
        b"".join(raw_chunks),
        content_type,
        requested_format,
        ttfa_seconds,
        total_seconds,
        "",
    )


def build_listening_html(
    *,
    timestamp_label: str,
    variants: list[TTSVibeVariant],
    lines: list[ColloquialLine],
    measurements: list[ClipMeasurement],
) -> str:
    """Build a self-contained dark/light friendly HTML listening comparison matrix."""
    lookup = {(m.variant_id, m.line_id): m for m in measurements}

    header_cells = "".join(
        f"<th class='p-3 text-left border-b border-slate-700'>"
        f"<div class='font-semibold text-slate-100'>{html.escape(line.category)}</div>"
        f"<div class='text-xs text-slate-400 mt-0.5'>「{html.escape(line.text)}」({len(line.text)}字)</div>"
        f"</th>"
        for line in lines
    )

    body_rows: list[str] = []
    for variant in variants:
        variant_runs = [
            m for m in measurements if m.variant_id == variant.variant_id and m.success
        ]
        ttfas = [m.ttfa_seconds for m in variant_runs if m.ttfa_seconds is not None]
        median_ttfa = f"{statistics.median(ttfas) * 1000:.0f} ms" if ttfas else "—"
        avg_duration = (
            f"{statistics.mean(m.audio_duration_seconds for m in variant_runs):.2f} s"
            if variant_runs
            else "—"
        )
        fmt_badge = variant_runs[0].used_format.upper() if variant_runs else "ERR"

        row_cells = [
            f"<td class='p-3 border-b border-slate-800 align-top min-w-[240px]'>"
            f"<div class='font-semibold text-sky-300'>{html.escape(variant.label)}</div>"
            f"<div class='text-xs text-slate-400 mt-1'>{html.escape(variant.notes)}</div>"
            f"<div class='text-xs font-mono text-emerald-400 mt-1.5'>"
            f"中位 TTFA: {median_ttfa} · 均长: {avg_duration} · 格式: {fmt_badge}"
            f"</div>"
            + (
                f"<div class='text-xs text-amber-300/90 mt-1'>指令: {html.escape(variant.instructions)}</div>"
                if variant.instructions
                else ""
            )
            + "</td>"
        ]

        for line in lines:
            clip = lookup.get((variant.variant_id, line.line_id))
            if clip is None or not clip.success:
                err_text = html.escape(clip.error_message if clip else "missing")
                row_cells.append(
                    f"<td class='p-3 border-b border-slate-800 text-xs text-rose-400'>{err_text}</td>"
                )
            else:
                ttfa_ms = (
                    f"{clip.ttfa_seconds * 1000:.0f} ms"
                    if clip.ttfa_seconds is not None
                    else "n/a"
                )
                row_cells.append(
                    f"<td class='p-3 border-b border-slate-800 align-top'>"
                    f"<audio controls preload='none' src='{html.escape(clip.wav_filename)}' class='w-56 h-9'></audio>"
                    f"<div class='text-xs font-mono text-slate-400 mt-1'>"
                    f"TTFA {ttfa_ms} · 播音 {clip.audio_duration_seconds:.2f}s · RTF {clip.realtime_factor:.2f}x"
                    f"</div></td>"
                )
        body_rows.append("<tr>" + "".join(row_cells) + "</tr>")

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <title>Task 009 Step 9a.2 — 短口语 TTS 语速与语气试听对比 ({html.escape(timestamp_label)})</title>
  <script src="https://cdn.tailwindcss.com"></script>
</head>
<body class="bg-slate-950 text-slate-100 p-6 antialiased">
  <div class="max-w-7xl mx-auto space-y-4">
    <div>
      <h1 class="text-xl font-bold">Task 009 Step 9a.2 — 真人短口语 TTS 语速 / 语气 / 极速备选试听表</h1>
      <p class="text-sm text-slate-400 mt-1">生成时间：{html.escape(timestamp_label)} · 点击任意音频条对比 1.0x vs 1.12x vs 1.18x 与陪玩语气指令的听感差异。</p>
    </div>
    <div class="overflow-x-auto rounded-lg border border-slate-800 bg-slate-900/70">
      <table class="w-full text-sm border-collapse">
        <thead class="bg-slate-900">
          <tr>
            <th class="p-3 text-left border-b border-slate-700">配置（型号 · 语速 · 语气）</th>
            {header_cells}
          </tr>
        </thead>
        <tbody>
          {''.join(body_rows)}
        </tbody>
      </table>
    </div>
  </div>
</body>
</html>
"""


def build_markdown_summary(
    *,
    timestamp_label: str,
    output_dir: Path,
    variants: list[TTSVibeVariant],
    measurements: list[ClipMeasurement],
) -> str:
    """Build Markdown latency & audio duration comparison table."""
    lines = [
        f"# Task 009 Step 9a.2 — Short-Colloquial TTS Speed & Tone Benchmark ({timestamp_label})",
        "",
        f"- Listening player: `{output_dir / 'index.html'}`",
        f"- Utterances tested: {len(COLLOQUIAL_LINES)} (13–18 Chinese chars each)",
        "",
        "| Variant | Format | OK | Median TTFA | Avg Audio Duration | Avg Synth Time | Avg RTF |",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    for variant in variants:
        runs = [m for m in measurements if m.variant_id == variant.variant_id and m.success]
        total = sum(1 for m in measurements if m.variant_id == variant.variant_id)
        if not runs:
            lines.append(f"| {variant.label} | — | 0/{total} | — | — | — | — |")
            continue
        ttfas = [m.ttfa_seconds for m in runs if m.ttfa_seconds is not None]
        med_ttfa = statistics.median(ttfas) if ttfas else 0.0
        avg_dur = statistics.mean(m.audio_duration_seconds for m in runs)
        avg_tot = statistics.mean(m.total_seconds for m in runs)
        avg_rtf = statistics.mean(m.realtime_factor for m in runs)
        fmt = runs[0].used_format
        lines.append(
            f"| **{variant.label}** | `{fmt}` | {len(runs)}/{total} "
            f"| **{med_ttfa:.3f}s** | {avg_dur:.2f}s | {avg_tot:.2f}s | {avg_rtf:.2f}x |"
        )
    return "\n".join(lines) + "\n"


async def run_tts_benchmark(*, dry_run: bool) -> int:
    settings = load_settings()
    if dry_run:
        print(f"Variants ({len(DEFAULT_VARIANTS)}) × Lines ({len(COLLOQUIAL_LINES)}):")
        for variant in DEFAULT_VARIANTS:
            print(f"  - {variant.variant_id}: {variant.label}")
        return 0

    if settings.openrouter_api_key is None:
        print("OPENROUTER_API_KEY is missing in .env.", file=sys.stderr)
        return 1
    api_key = settings.openrouter_api_key.get_secret_value()

    timestamp_slug = datetime.now().strftime("%Y%m%d-%H%M%S")
    output_dir = CAPTURES_DIR / f"tts-vibe-{timestamp_slug}"
    output_dir.mkdir(parents=True, exist_ok=True)

    measurements: list[ClipMeasurement] = []
    warmed_models: set[str] = set()

    async with httpx2.AsyncClient(
        limits=httpx2.Limits(max_keepalive_connections=6, max_connections=10),
    ) as http_client:
        mai_default_voice = await discover_default_mai_voice(http_client)

        for variant in DEFAULT_VARIANTS:
            resolved_voice = (
                mai_default_voice
                if variant.model_id == "microsoft/mai-voice-2.1-flash" and not variant.voice
                else variant.voice
            )
            print(f"\nSynthesizing {variant.label} (voice={resolved_voice})...", flush=True)

            if variant.model_id not in warmed_models:
                await synthesize_one_clip(
                    http_client,
                    api_key,
                    variant,
                    resolved_voice=resolved_voice,
                    text="准备好了！",
                    requested_format="pcm",
                    settings=settings,
                )
                warmed_models.add(variant.model_id)

            for line in COLLOQUIAL_LINES:
                (
                    audio_bytes,
                    content_type,
                    used_format,
                    ttfa_seconds,
                    total_seconds,
                    error_message,
                ) = await synthesize_one_clip(
                    http_client,
                    api_key,
                    variant,
                    resolved_voice=resolved_voice,
                    text=line.text,
                    requested_format="pcm",
                    settings=settings,
                )

                wav_filename = f"{variant.variant_id}__{line.line_id}.wav"
                wav_path = output_dir / wav_filename

                if error_message or not audio_bytes:
                    measurements.append(
                        ClipMeasurement(
                            variant_id=variant.variant_id,
                            line_id=line.line_id,
                            success=False,
                            used_format=used_format,
                            ttfa_seconds=ttfa_seconds,
                            total_seconds=total_seconds,
                            audio_duration_seconds=0.0,
                            realtime_factor=0.0,
                            sample_rate_hz=0,
                            wav_filename="",
                            error_message=error_message or "Empty audio payload",
                        )
                    )
                    print(f"  ✗ {line.line_id}: {error_message}", flush=True)
                    continue

                try:
                    lowered_ct = content_type.lower()
                    if used_format == "pcm" and ("pcm" in lowered_ct or "raw" in lowered_ct or "octet-stream" in lowered_ct or not lowered_ct):
                        audio_spec = parse_pcm_content_type(
                            content_type or "audio/pcm;rate=24000;channels=1",
                            fallback_spec=AudioSpec(),
                        )
                        duration_seconds = write_pcm16_wav(
                            wav_path,
                            audio_bytes,
                            sample_rate_hz=audio_spec.sample_rate_hz,
                            channels=audio_spec.channels,
                        )
                        sample_rate_hz = audio_spec.sample_rate_hz
                        effective_format = "pcm"
                    else:
                        duration_seconds, sample_rate_hz = decode_encoded_audio_to_wav(
                            wav_path, audio_bytes
                        )
                        effective_format = "mp3/decoded"
                except Exception as decode_error:
                    try:
                        duration_seconds, sample_rate_hz = decode_encoded_audio_to_wav(
                            wav_path, audio_bytes
                        )
                        effective_format = "decoded"
                    except Exception:
                        measurements.append(
                            ClipMeasurement(
                                variant_id=variant.variant_id,
                                line_id=line.line_id,
                                success=False,
                                used_format=used_format,
                                ttfa_seconds=ttfa_seconds,
                                total_seconds=total_seconds,
                                audio_duration_seconds=0.0,
                                realtime_factor=0.0,
                                sample_rate_hz=0,
                                wav_filename="",
                                error_message=f"DecodeError: {decode_error}",
                            )
                        )
                        print(f"  ✗ {line.line_id}: DecodeError {decode_error}", flush=True)
                        continue

                rtf = total_seconds / duration_seconds if duration_seconds > 0 else 0.0
                measurements.append(
                    ClipMeasurement(
                        variant_id=variant.variant_id,
                        line_id=line.line_id,
                        success=True,
                        used_format=effective_format,
                        ttfa_seconds=ttfa_seconds,
                        total_seconds=total_seconds,
                        audio_duration_seconds=duration_seconds,
                        realtime_factor=rtf,
                        sample_rate_hz=sample_rate_hz,
                        wav_filename=wav_filename,
                    )
                )
                ttfa_label = f"{ttfa_seconds:.3f}s" if ttfa_seconds is not None else "n/a"
                print(
                    f"  ✓ {line.line_id:<14} fmt={effective_format:<8} TTFA={ttfa_label} "
                    f"audio={duration_seconds:.2f}s synth={total_seconds:.2f}s (RTF {rtf:.2f}x)",
                    flush=True,
                )

    html_path = output_dir / "index.html"
    report_path = output_dir / "report.md"
    json_path = output_dir / "metrics.json"

    html_path.write_text(
        build_listening_html(
            timestamp_label=timestamp_slug,
            variants=DEFAULT_VARIANTS,
            lines=COLLOQUIAL_LINES,
            measurements=measurements,
        ),
        encoding="utf-8",
    )
    report_path.write_text(
        build_markdown_summary(
            timestamp_label=timestamp_slug,
            output_dir=output_dir,
            variants=DEFAULT_VARIANTS,
            measurements=measurements,
        ),
        encoding="utf-8",
    )
    json_path.write_text(
        json.dumps([asdict(m) for m in measurements], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print(f"\nSaved HTML listening player: {html_path}")
    print(f"Saved Markdown report:       {report_path}")
    return 0


def main() -> int:
    _configure_utf8_console()
    parser = argparse.ArgumentParser(
        description="Synthesize short colloquial TTS clips across speed & instructions variants."
    )
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    return asyncio.run(run_tts_benchmark(dry_run=args.dry_run))


if __name__ == "__main__":
    raise SystemExit(main())
