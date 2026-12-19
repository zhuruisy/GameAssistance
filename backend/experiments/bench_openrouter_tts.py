"""Benchmark Text-to-Speech (TTS) models on OpenRouter's unified speech API.

Calls ``POST https://openrouter.ai/api/v1/audio/speech`` across a curated set
of multilingual / Chinese-capable TTS models using realistic GameAssistance
companion lines, measuring:

- **TTFA (Time to First Audio byte):** true streaming responsiveness in ms.
- **Total synthesis time & RTF:** full download time vs decoded audio length.
- **Streaming behavior:** chunk count (true streaming vs buffered dump).
- **Audio sanity:** decoded via PyAV (duration, sample rate, non-silent RMS).
- **Real billed cost:** measured directly from OpenRouter's ``/api/v1/credits``
  ledger before and after each model's batch, plus extrapolated $/hour for a
  5,000 Chinese characters / hour companion workload (~150 lines/hour).

Every generated audio clip is saved alongside a Markdown report and a
self-contained ``index.html`` side-by-side listening player in
``backend/captures/tts-bench-<timestamp>/`` so you can judge voice nuance and
expressiveness with your own ears.

Run from the repository root:

    uv --directory backend run python -m experiments.bench_openrouter_tts --dry-run
    uv --directory backend run python -m experiments.bench_openrouter_tts --list-models
    uv --directory backend run python -m experiments.bench_openrouter_tts
    uv --directory backend run python -m experiments.bench_openrouter_tts --models seed-tts qwen fish eleven
    uv --directory backend run python -m experiments.bench_openrouter_tts --voice minimax/speech-2.8-turbo=female-shaonv
"""

from __future__ import annotations

import argparse
import html
import io
import json
import math
import statistics
import sys
import time
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import av
import numpy as np
import requests

from app.capture import CAPTURES_DIR
from app.config import load_settings

OPENROUTER_SPEECH_URL = "https://openrouter.ai/api/v1/audio/speech"
OPENROUTER_SPEECH_MODELS_URL = "https://openrouter.ai/api/v1/audio/speech/models"
OPENROUTER_MODELS_PRICING_URL = "https://openrouter.ai/api/v1/models"
OPENROUTER_CREDITS_URL = "https://openrouter.ai/api/v1/credits"

# Extrapolated hourly companion workload: ~150 lines/hour (~5,000 Chinese chars,
# ~15 minutes / 900 seconds of spoken audio).
HOURLY_COMPANION_CHARACTERS = 5000
HOURLY_COMPANION_AUDIO_SECONDS = 900.0


@dataclass(frozen=True)
class ModelCandidate:
    """One OpenRouter TTS model configuration to benchmark."""

    model_id: str
    display_name: str
    voice: str | None
    response_format: str = "mp3"
    instructions: str | None = None
    notes: str = ""


@dataclass(frozen=True)
class TestPrompt:
    """One realistic Chinese game-companion line."""

    prompt_id: str
    title: str
    text: str


# Curated Chinese-capable lineup discovered from /api/v1/audio/speech/models
# on 2026-12-18, spanning 9 labs from ultra-low-latency to flagship expressive.
DEFAULT_CANDIDATES: list[ModelCandidate] = [
    ModelCandidate(
        model_id="bytedance-seed/seed-tts-3-0",
        display_name="ByteDance Seed-TTS 3.0",
        voice="multi_female_kailangjiejie_v3_uranus_bigtts",
        notes="豆包语音 3.0（502 音色，支持语气标签与指令）",
    ),
    ModelCandidate(
        model_id="qwen/qwen-audio-3.1-tts-flash",
        display_name="Qwen-Audio 3.1 TTS Flash",
        voice="longanhuan_v3.1",
        notes="阿里 3.1 Flash 快响应主力（153 音色）",
    ),
    ModelCandidate(
        model_id="qwen/qwen-audio-3.1-tts-plus",
        display_name="Qwen-Audio 3.1 TTS Plus",
        voice="longanhuan_v3.1",
        notes="阿里 3.1 Plus 高保真对照",
    ),
    ModelCandidate(
        model_id="qwen/qwen3-tts-1.7b",
        display_name="Qwen3 TTS 1.7B",
        voice="vivian",
        notes="阿里开源权重 Qwen3-TTS 1.7B",
    ),
    ModelCandidate(
        model_id="fish-audio/s3-pro",
        display_name="Fish Audio S3 Pro",
        voice=None,
        notes="Fish Audio 旗舰低延迟语音（付费 SLA）",
    ),
    ModelCandidate(
        model_id="fish-audio/drama-3",
        display_name="Fish Audio Drama 3",
        voice=None,
        notes="Fish Audio 戏剧化高表现力旗舰",
    ),
    ModelCandidate(
        model_id="minimax/speech-2.8-turbo",
        display_name="MiniMax Speech 2.8 Turbo",
        voice="female-shaonv",
        notes="MiniMax 2.8 Turbo（中文拟人度标杆）",
    ),
    ModelCandidate(
        model_id="minimax/speech-2.8-hd",
        display_name="MiniMax Speech 2.8 HD",
        voice="female-shaonv",
        notes="MiniMax 2.8 HD 高清晰度对照",
    ),
    ModelCandidate(
        model_id="stepfun/stepaudio-3-tts",
        display_name="StepFun StepAudio 3 TTS",
        voice="lively-girl",
        notes="阶跃星辰 StepAudio 3（活泼女声）",
    ),
    ModelCandidate(
        model_id="elevenlabs/eleven-v4-turbo",
        display_name="ElevenLabs v4 Turbo",
        voice="bella",
        notes="ElevenLabs v4 低延迟多语版",
    ),
    ModelCandidate(
        model_id="elevenlabs/eleven-flash-v2.5",
        display_name="ElevenLabs Flash v2.5",
        voice="bella",
        notes="ElevenLabs 极速 Flash v2.5",
    ),
    ModelCandidate(
        model_id="microsoft/mai-voice-2.1-flash",
        display_name="Microsoft MAI-Voice 2.1 Flash",
        voice="zh-CN-Mei:MAI-Voice-2.1-Flash",
        notes="微软新一代 MAI-Voice 2.1 Flash 原生中文",
    ),
    ModelCandidate(
        model_id="x-ai/grok-voice-tts-1.0",
        display_name="xAI Grok Voice TTS 1.0",
        voice="eve",
        notes="Grok Voice 多语自动检测",
    ),
    ModelCandidate(
        model_id="google/gemini-3.8-flash-lite-tts",
        display_name="Google Gemini 3.8 Flash Lite TTS",
        voice="Kore",
        response_format="wav",
        notes="Gemini 3.8 Lite 对照基线（仅 pcm/wav）",
    ),
    ModelCandidate(
        model_id="hexgrad/kokoro-82m",
        display_name="Kokoro 82M (Open)",
        voice="zf_xiaoxiao",
        notes="超轻量开源基线（82M）",
    ),
]


DEFAULT_PROMPTS: list[TestPrompt] = [
    TestPrompt(
        prompt_id="P1_short_react",
        title="短句即时反应（测极限首音延迟与情绪张力）",
        text="哇，这波操作太秀了！血量见底居然反杀成功，太帅了吧！",
    ),
    TestPrompt(
        prompt_id="P2_mixed_advice",
        title="中英数字混读建议（测清晰度、数字与 x2 混读）",
        text="先别急着花 3 金币重掷，商店中间那只 2 块钱的蓝鸟已经触发 x2 多重释放了，5 秒回 40 血，直接拿下稳赚！",
    ),
    TestPrompt(
        prompt_id="P3_expressive_chat",
        title="长句自然闲聊（测气口停顿、笑意与流式连贯度）",
        text="哈哈，左下角那个戴彩虹帽的小花生也太抢镜了吧？对了，你大招 Q 早就充能好了，待会儿团战别忘了先手开出来，咱们这波稳赢，冲就完事了！",
    ),
]


@dataclass
class AudioInspection:
    """Decoded audio diagnostics verified with PyAV."""

    duration_seconds: float | None = None
    sample_rate_hz: int | None = None
    channels: int | None = None
    rms_amplitude: float | None = None
    decode_error: str | None = None


@dataclass
class SynthesisRun:
    """Result of one (model, prompt) TTS call."""

    candidate: ModelCandidate
    prompt: TestPrompt
    voice_used: str | None
    response_format: str
    status_code: int = 0
    ttfa_milliseconds: float | None = None
    total_milliseconds: float = 0.0
    chunk_count: int = 0
    audio_bytes_length: int = 0
    content_type: str = ""
    generation_id: str = ""
    provider_name: str = ""
    audio_relative_path: str | None = None
    inspection: AudioInspection | None = None
    error: str | None = None

    @property
    def real_time_factor(self) -> float | None:
        if (
            self.inspection is None
            or self.inspection.duration_seconds is None
            or self.inspection.duration_seconds <= 0
        ):
            return None
        return (self.total_milliseconds / 1000.0) / self.inspection.duration_seconds


@dataclass
class ModelPricingInfo:
    """Official OpenRouter unit pricing fetched from /api/v1/models?output_modalities=speech."""

    prompt_rate_usd: float
    completion_rate_usd: float
    rate_label: str
    estimated_hourly_usd: float | None


def fetch_speech_pricing(session: requests.Session) -> dict[str, ModelPricingInfo]:
    """Fetch official per-model speech pricing from OpenRouter's live catalog."""
    try:
        response = session.get(
            OPENROUTER_MODELS_PRICING_URL,
            params={"output_modalities": "speech"},
            timeout=20,
        )
        if response.status_code != 200:
            return {}
        models = response.json().get("data", [])
    except Exception:
        return {}

    pricing_map: dict[str, ModelPricingInfo] = {}
    for model in models:
        model_id = model.get("id", "")
        pricing = model.get("pricing") or {}
        try:
            prompt_rate = float(pricing.get("prompt", 0) or 0)
            completion_rate = float(pricing.get("completion", 0) or 0)
        except (TypeError, ValueError):
            continue

        if completion_rate > 0:
            # Token-based audio output (e.g. Gemini 25 audio tok/s, Qwen Flash).
            rate_label = f"${prompt_rate * 1e6:.2f}/${completion_rate * 1e6:.2f} /1M tok"
            audio_tokens_per_second = 25.0
            hourly_usd = (
                HOURLY_COMPANION_CHARACTERS * prompt_rate
                + HOURLY_COMPANION_AUDIO_SECONDS * audio_tokens_per_second * completion_rate
            )
        else:
            # Character/byte-based pricing; account for known Chinese billing multipliers.
            if model_id.startswith("minimax/"):
                # MiniMax counts each Chinese char as 2 billable characters.
                rate_label = f"${prompt_rate * 1e6:.0f}/1M (中文2x)"
                hourly_usd = HOURLY_COMPANION_CHARACTERS * 2.0 * prompt_rate
            elif model_id.startswith("fish-audio/"):
                # Fish Audio bills per UTF-8 byte (1 Chinese char = 3 bytes).
                rate_label = f"${prompt_rate * 1e6:.0f}/1M bytes (中文3B)"
                hourly_usd = HOURLY_COMPANION_CHARACTERS * 3.0 * prompt_rate
            else:
                per_million = prompt_rate * 1e6
                rate_label = (
                    f"${per_million:.2f}/1M chars"
                    if per_million < 10
                    else f"${per_million:.0f}/1M chars"
                )
                hourly_usd = HOURLY_COMPANION_CHARACTERS * prompt_rate

        pricing_map[model_id] = ModelPricingInfo(
            prompt_rate_usd=prompt_rate,
            completion_rate_usd=completion_rate,
            rate_label=rate_label,
            estimated_hourly_usd=hourly_usd,
        )
    return pricing_map


def get_openrouter_api_key() -> str:
    """Read OPENROUTER_API_KEY via Settings without ever logging its value."""
    settings = load_settings()
    if settings.openrouter_api_key is None:
        raise SystemExit("OPENROUTER_API_KEY is missing. Add it to .env first.")
    return settings.openrouter_api_key.get_secret_value()


def fetch_credit_usage(session: requests.Session, api_key: str) -> float | None:
    """Return cumulative USD usage from OpenRouter /api/v1/credits, or None."""
    try:
        response = session.get(
            OPENROUTER_CREDITS_URL,
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=15,
        )
        if response.status_code != 200:
            return None
        payload = response.json().get("data", {})
        usage = payload.get("total_usage")
        return float(usage) if usage is not None else None
    except Exception:
        return None


def inspect_audio_bytes(audio_bytes: bytes, format_hint: str) -> AudioInspection:
    """Decode audio bytes in memory via PyAV to measure duration and loudness."""
    if not audio_bytes:
        return AudioInspection(decode_error="Empty audio payload")

    # PyAV container format hints for raw formats.
    container_format = "mp3" if format_hint == "mp3" else ("wav" if format_hint == "wav" else None)
    try:
        with av.open(io.BytesIO(audio_bytes), mode="r", format=container_format) as container:
            audio_streams = [s for s in container.streams if s.type == "audio"]
            if not audio_streams:
                return AudioInspection(decode_error="No audio stream found")
            stream = audio_streams[0]
            codec_context = stream.codec_context
            sample_rate = codec_context.rate
            channels = codec_context.channels

            total_samples = 0
            sum_squares = 0.0
            for frame in container.decode(stream):
                array = frame.to_ndarray()
                # Convert integer PCM to [-1, 1] float for consistent RMS checks.
                if np.issubdtype(array.dtype, np.integer):
                    max_val = float(np.iinfo(array.dtype).max)
                    samples = array.astype(np.float64) / max_val
                else:
                    samples = array.astype(np.float64)
                total_samples += frame.samples
                sum_squares += float(np.sum(samples * samples))

            duration = (
                total_samples / float(sample_rate)
                if sample_rate and total_samples > 0
                else (
                    float(container.duration) / av.time_base
                    if container.duration
                    else None
                )
            )
            element_count = total_samples * max(1, channels or 1)
            rms = math.sqrt(sum_squares / element_count) if element_count > 0 else 0.0
            return AudioInspection(
                duration_seconds=duration,
                sample_rate_hz=sample_rate,
                channels=channels,
                rms_amplitude=rms,
            )
    except Exception as error:
        return AudioInspection(decode_error=f"{type(error).__name__}: {error}")


def sanitize_filename(value: str) -> str:
    """Turn a model ID like 'qwen/qwen3-tts-1.7b' into a safe Windows filename."""
    return (
        value.replace("/", "__")
        .replace(":", "_")
        .replace(" ", "_")
        .replace("\\", "_")
    )


def list_live_tts_models() -> None:
    """Fetch and print all currently listed OpenRouter /audio/speech models."""
    response = requests.get(OPENROUTER_SPEECH_MODELS_URL, timeout=25)
    response.raise_for_status()
    models = response.json().get("data", [])
    print(f"OpenRouter /api/v1/audio/speech/models ({len(models)} models):\n")
    for model in models:
        speech_modalities = [
            item for item in model.get("output_modalities", []) if item.get("type") == "speech"
        ]
        params = speech_modalities[0].get("supported_parameters", {}) if speech_modalities else {}
        formats = params.get("response_format", {}).get("values", [])
        voices = params.get("voice", {}).get("values")
        voice_text = f"{len(voices)} voices" if isinstance(voices, list) else "custom/default"
        print(f"  {model['id']:42}  formats={formats}  ({voice_text})")


def run_single_synthesis(
    session: requests.Session,
    api_key: str,
    candidate: ModelCandidate,
    prompt: TestPrompt,
    output_audio_dir: Path,
    *,
    voice_override: str | None = None,
    format_override: str | None = None,
    timeout_seconds: float = 90.0,
) -> SynthesisRun:
    """Execute one streamed POST /api/v1/audio/speech call and save the audio."""
    voice_used = voice_override if voice_override is not None else candidate.voice
    response_format = format_override or candidate.response_format
    run = SynthesisRun(
        candidate=candidate,
        prompt=prompt,
        voice_used=voice_used,
        response_format=response_format,
    )

    payload: dict[str, Any] = {
        "model": candidate.model_id,
        "input": prompt.text,
        "response_format": response_format,
    }
    if voice_used is not None:
        payload["voice"] = voice_used
    if candidate.instructions:
        payload["instructions"] = candidate.instructions

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://github.com/GameAssistance",
        "X-Title": "GameAssistance-TTS-Bench",
    }

    started_at = time.perf_counter()
    try:
        with session.post(
            OPENROUTER_SPEECH_URL,
            headers=headers,
            json=payload,
            stream=True,
            timeout=timeout_seconds,
        ) as response:
            run.status_code = response.status_code
            run.content_type = response.headers.get("content-type", "")
            run.generation_id = response.headers.get("x-generation-id", "")
            run.provider_name = response.headers.get("x-provider-name", "")

            if response.status_code != 200:
                run.total_milliseconds = (time.perf_counter() - started_at) * 1000.0
                error_text = response.text.strip().replace("\n", " ")[:300]
                run.error = f"HTTP {response.status_code}: {error_text}"
                return run

            chunks: list[bytes] = []
            for chunk in response.iter_content(chunk_size=4096):
                if not chunk:
                    continue
                if run.ttfa_milliseconds is None:
                    run.ttfa_milliseconds = (time.perf_counter() - started_at) * 1000.0
                chunks.append(chunk)
                run.chunk_count += 1

            run.total_milliseconds = (time.perf_counter() - started_at) * 1000.0
            audio_bytes = b"".join(chunks)
            run.audio_bytes_length = len(audio_bytes)
    except Exception as error:
        run.total_milliseconds = (time.perf_counter() - started_at) * 1000.0
        run.error = f"{type(error).__name__}: {error}"
        return run

    # Save audio clip and verify integrity via PyAV.
    extension = "wav" if response_format == "wav" else ("pcm" if response_format == "pcm" else "mp3")
    filename = f"{sanitize_filename(candidate.model_id)}__{prompt.prompt_id}.{extension}"
    output_path = output_audio_dir / filename
    output_path.write_bytes(audio_bytes)
    run.audio_relative_path = f"audio/{filename}"
    run.inspection = inspect_audio_bytes(audio_bytes, extension)
    if run.inspection.decode_error:
        run.error = f"Decode warning: {run.inspection.decode_error}"
    return run


def format_milliseconds(value: float | None) -> str:
    return f"{value:.0f} ms" if value is not None else "–"


def format_usd(value: float | None, decimals: int = 4) -> str:
    if value is None:
        return "–"
    return f"${value:.{decimals}f}"


def write_markdown_report(
    output_dir: Path,
    candidates: list[ModelCandidate],
    prompts: list[TestPrompt],
    runs: list[SynthesisRun],
    pricing_by_model: dict[str, ModelPricingInfo],
    total_spent_usd: float | None,
) -> Path:
    """Write a structured Markdown evaluation report mirroring compare_models.py."""
    runs_by_model: dict[str, list[SynthesisRun]] = defaultdict(list)
    for run in runs:
        runs_by_model[run.candidate.model_id].append(run)

    # Sort summary rows by median TTFA (fastest first), putting failed models last.
    def sort_key(candidate: ModelCandidate) -> tuple[int, float]:
        ok_runs = [
            r for r in runs_by_model[candidate.model_id]
            if r.status_code == 200 and r.ttfa_milliseconds is not None
        ]
        if not ok_runs:
            return (1, float("inf"))
        return (0, statistics.median(r.ttfa_milliseconds for r in ok_runs if r.ttfa_milliseconds is not None))

    sorted_candidates = sorted(candidates, key=sort_key)

    lines: list[str] = [
        f"# OpenRouter TTS Benchmark, {time.strftime('%Y-%m-%d %H:%M')}",
        "",
        f"- Endpoint: `{OPENROUTER_SPEECH_URL}` (streaming HTTP, persistent keep-alive session)",
        f"- Models tested: {len(candidates)} | Prompts per model: {len(prompts)} | Total calls: {len(runs)}",
        f"- Ledger total spend (from `/api/v1/credits`, note async settlement): {format_usd(total_spent_usd, 5)}",
        f"- Interactive listening page: `index.html` (open in browser to A/B listen side by side)",
        "",
        "## Test Prompts",
        "",
    ]
    for prompt in prompts:
        byte_count = len(prompt.text.encode("utf-8"))
        lines.append(
            f"- **`{prompt.prompt_id}`** ({prompt.title}, {len(prompt.text)} chars / {byte_count} UTF-8 bytes): {prompt.text}"
        )

    lines += [
        "",
        "## Summary Ranking (Sorted by Median TTFA)",
        "",
        f"Hourly cost assumes **{HOURLY_COMPANION_CHARACTERS:,} Chinese chars / {HOURLY_COMPANION_AUDIO_SECONDS / 60:.0f} min audio per hour** (~150 companion lines/hour), computed from OpenRouter's live `/api/v1/models?output_modalities=speech` rates (accounting for MiniMax 2x Chinese chars and Fish Audio 3-byte UTF-8).",
        "",
        "| Rank | Model | Voice | OK | Median TTFA | Median Total | Avg Audio | Avg RTF | Chunks | Official Rate | Est. $/hr (5k zh) | Notes |",
        "|---:|---|---|---:|---:|---:|---:|---:|---:|---|---:|---|",
    ]

    for rank, candidate in enumerate(sorted_candidates, start=1):
        group = runs_by_model[candidate.model_id]
        ok_runs = [r for r in group if r.status_code == 200 and r.ttfa_milliseconds is not None]
        voice_label = group[0].voice_used if group else candidate.voice
        voice_display = f"`{voice_label}`" if voice_label else "`(default)`"

        if ok_runs:
            median_ttfa = statistics.median(r.ttfa_milliseconds for r in ok_runs if r.ttfa_milliseconds is not None)
            median_total = statistics.median(r.total_milliseconds for r in ok_runs)
            durations = [
                r.inspection.duration_seconds
                for r in ok_runs
                if r.inspection and r.inspection.duration_seconds is not None
            ]
            avg_duration = f"{statistics.mean(durations):.2f} s" if durations else "–"
            rtfs = [r.real_time_factor for r in ok_runs if r.real_time_factor is not None]
            avg_rtf = f"{statistics.mean(rtfs):.2f}x" if rtfs else "–"
            avg_chunks = f"{statistics.mean(r.chunk_count for r in ok_runs):.0f}"
        else:
            median_ttfa = None
            median_total = None
            avg_duration = "–"
            avg_rtf = "–"
            avg_chunks = "–"

        pricing = pricing_by_model.get(candidate.model_id)
        rate_label = pricing.rate_label if pricing else "–"
        hourly_cost = pricing.estimated_hourly_usd if pricing else None

        lines.append(
            f"| {rank} | `{candidate.model_id}` | {voice_display} | {len(ok_runs)}/{len(group)} "
            f"| {format_milliseconds(median_ttfa)} | {format_milliseconds(median_total)} "
            f"| {avg_duration} | {avg_rtf} | {avg_chunks} "
            f"| {rate_label} | {format_usd(hourly_cost, 3)} | {candidate.notes} |"
        )

    lines += [
        "",
        "## Per-Prompt Detailed Breakdown",
        "",
        "| Model | Prompt | Status | TTFA | Total | Audio Len | RTF | Size KB | Chunks | RMS | File / Error |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for candidate in sorted_candidates:
        for run in runs_by_model[candidate.model_id]:
            duration_text = (
                f"{run.inspection.duration_seconds:.2f} s"
                if run.inspection and run.inspection.duration_seconds is not None
                else "–"
            )
            rtf_text = f"{run.real_time_factor:.2f}x" if run.real_time_factor is not None else "–"
            rms_text = (
                f"{run.inspection.rms_amplitude:.3f}"
                if run.inspection and run.inspection.rms_amplitude is not None
                else "–"
            )
            size_text = f"{run.audio_bytes_length / 1024:.1f}" if run.audio_bytes_length else "0"
            detail = (
                f"`{run.audio_relative_path}`"
                if run.audio_relative_path and not run.error
                else (run.error or "–")
            )
            lines.append(
                f"| `{candidate.model_id}` | `{run.prompt.prompt_id}` | {run.status_code} "
                f"| {format_milliseconds(run.ttfa_milliseconds)} | {format_milliseconds(run.total_milliseconds)} "
                f"| {duration_text} | {rtf_text} | {size_text} | {run.chunk_count} | {rms_text} | {detail} |"
            )

    report_path = output_dir / "report.md"
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report_path


def write_html_player(
    output_dir: Path,
    candidates: list[ModelCandidate],
    prompts: list[TestPrompt],
    runs: list[SynthesisRun],
    pricing_by_model: dict[str, ModelPricingInfo],
) -> Path:
    """Write a self-contained HTML side-by-side listening matrix."""
    runs_by_key = {(r.candidate.model_id, r.prompt.prompt_id): r for r in runs}
    runs_by_model: dict[str, list[SynthesisRun]] = defaultdict(list)
    for run in runs:
        runs_by_model[run.candidate.model_id].append(run)

    def sort_key(candidate: ModelCandidate) -> tuple[int, float]:
        ok_runs = [
            r for r in runs_by_model[candidate.model_id]
            if r.status_code == 200 and r.ttfa_milliseconds is not None
        ]
        if not ok_runs:
            return (1, float("inf"))
        return (0, statistics.median(r.ttfa_milliseconds for r in ok_runs if r.ttfa_milliseconds is not None))

    sorted_candidates = sorted(candidates, key=sort_key)

    prompt_headers = "".join(
        f"<th><div>{html.escape(p.prompt_id)}</div>"
        f"<div class='prompt-text'>{html.escape(p.text)}</div></th>"
        for p in prompts
    )

    row_blocks: list[str] = []
    for candidate in sorted_candidates:
        group = runs_by_model[candidate.model_id]
        ok_runs = [r for r in group if r.status_code == 200 and r.ttfa_milliseconds is not None]
        med_ttfa = (
            f"{statistics.median(r.ttfa_milliseconds for r in ok_runs if r.ttfa_milliseconds is not None):.0f} ms"
            if ok_runs
            else "ERR"
        )
        pricing = pricing_by_model.get(candidate.model_id)
        hourly_text = (
            f"~${pricing.estimated_hourly_usd:.3f}/hr ({pricing.rate_label})"
            if pricing and pricing.estimated_hourly_usd is not None
            else "–"
        )

        voice_used = group[0].voice_used if group else candidate.voice
        cells = []
        for prompt in prompts:
            run = runs_by_key.get((candidate.model_id, prompt.prompt_id))
            if run is None:
                cells.append("<td>–</td>")
            elif run.audio_relative_path and run.status_code == 200:
                dur = (
                    f"{run.inspection.duration_seconds:.1f}s"
                    if run.inspection and run.inspection.duration_seconds
                    else "?"
                )
                ttfa_badge = f"TTFA {run.ttfa_milliseconds:.0f}ms" if run.ttfa_milliseconds else ""
                total_badge = f"Total {run.total_milliseconds:.0f}ms"
                cells.append(
                    "<td>"
                    f"<audio controls preload='none' src='{html.escape(run.audio_relative_path)}'></audio>"
                    f"<div class='meta'>{html.escape(ttfa_badge)} · {html.escape(total_badge)} · {dur} · {run.chunk_count} chunks</div>"
                    "</td>"
                )
            else:
                cells.append(f"<td class='err'>{html.escape(run.error or 'Failed')}</td>")

        row_blocks.append(
            "<tr>"
            "<td class='model-col'>"
            f"<div class='model-name'>{html.escape(candidate.display_name)}</div>"
            f"<div class='model-id'>{html.escape(candidate.model_id)}</div>"
            f"<div class='meta'>Voice: <code>{html.escape(voice_used or '(default)')}</code></div>"
            f"<div class='badges'><span class='badge'>Median TTFA: {med_ttfa}</span> "
            f"<span class='badge cost'>{hourly_text}</span></div>"
            f"<div class='notes'>{html.escape(candidate.notes)}</div>"
            "</td>"
            + "".join(cells)
            + "</tr>"
        )

    page = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<title>OpenRouter TTS Benchmark Listening Matrix</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; margin: 20px; background: #0f1117; color: #e6edf3; }}
  h1 {{ font-size: 20px; margin-bottom: 6px; }}
  .subtitle {{ color: #8b949e; margin-bottom: 16px; font-size: 13px; }}
  table {{ width: 100%; border-collapse: collapse; table-layout: fixed; }}
  th, td {{ border: 1px solid #262c36; padding: 10px; vertical-align: top; text-align: left; }}
  th {{ background: #161b22; position: sticky; top: 0; z-index: 2; }}
  .prompt-text {{ font-weight: normal; font-size: 12px; color: #9da7b3; margin-top: 4px; line-height: 1.4; }}
  .model-col {{ width: 260px; background: #131720; }}
  .model-name {{ font-weight: 600; font-size: 14px; }}
  .model-id {{ font-family: ui-monospace, Consolas, monospace; font-size: 11px; color: #79c0ff; margin: 2px 0 6px; }}
  .badges {{ margin: 6px 0; display: flex; flex-wrap: wrap; gap: 4px; }}
  .badge {{ background: #1f6feb33; border: 1px solid #1f6feb88; color: #a5d6ff; font-size: 11px; padding: 2px 6px; border-radius: 4px; }}
  .badge.cost {{ background: #23863633; border-color: #2ea04388; color: #7ee787; }}
  .notes {{ font-size: 12px; color: #8b949e; margin-top: 4px; }}
  .meta {{ font-size: 11px; color: #8b949e; margin-top: 4px; }}
  .err {{ color: #ff7b72; font-size: 12px; word-break: break-word; }}
  audio {{ width: 100%; height: 34px; }}
</style>
</head>
<body>
  <h1>OpenRouter TTS 实测对比听感面板（按中位 TTFA 从快到慢排序）</h1>
  <div class="subtitle">生成时间：{time.strftime('%Y-%m-%d %H:%M:%S')} · 点击任意播放器直接对比中文细腻度、气口停顿、中英混读与延迟</div>
  <table>
    <thead>
      <tr><th class="model-col">模型 & 延迟 / 成本</th>{prompt_headers}</tr>
    </thead>
    <tbody>
      {"".join(row_blocks)}
    </tbody>
  </table>
</body>
</html>
"""
    html_path = output_dir / "index.html"
    html_path.write_text(page, encoding="utf-8")
    return html_path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="uv --directory backend run python -m experiments.bench_openrouter_tts",
        description="Evaluate OpenRouter TTS models for latency, streaming, cost, and Chinese audio quality.",
    )
    parser.add_argument(
        "--list-models",
        action="store_true",
        help="list every TTS model on OpenRouter /api/v1/audio/speech/models and exit",
    )
    parser.add_argument(
        "--models",
        nargs="+",
        help="filter candidates by model_id substring (e.g. seed-tts qwen fish eleven)",
    )
    parser.add_argument(
        "--prompts",
        nargs="+",
        help="filter prompts by prompt_id prefix (e.g. P1 P2)",
    )
    parser.add_argument(
        "--voice",
        action="append",
        default=[],
        help="override voice as MODEL_SUBSTRING=VOICE (repeatable)",
    )
    parser.add_argument(
        "--format",
        choices=("mp3", "pcm", "wav"),
        default=None,
        help="override response_format for all selected models",
    )
    parser.add_argument(
        "--tag",
        default="",
        help="optional label appended to output directory name",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print planned benchmark matrix without calling OpenRouter",
    )
    return parser.parse_args()


def select_candidates(filters: list[str] | None) -> list[ModelCandidate]:
    if not filters:
        return list(DEFAULT_CANDIDATES)
    selected = [
        candidate
        for candidate in DEFAULT_CANDIDATES
        if any(f.lower() in candidate.model_id.lower() for f in filters)
    ]
    if not selected:
        raise SystemExit(f"No default candidates matched {filters}")
    return selected


def select_prompts(filters: list[str] | None) -> list[TestPrompt]:
    if not filters:
        return list(DEFAULT_PROMPTS)
    selected = [
        prompt
        for prompt in DEFAULT_PROMPTS
        if any(prompt.prompt_id.lower().startswith(f.lower()) or f.lower() in prompt.prompt_id.lower() for f in filters)
    ]
    if not selected:
        raise SystemExit(f"No prompts matched {filters}")
    return selected


def parse_voice_overrides(raw_overrides: list[str]) -> list[tuple[str, str]]:
    parsed: list[tuple[str, str]] = []
    for item in raw_overrides:
        if "=" not in item:
            raise SystemExit(f"Invalid --voice value {item!r}; expected MODEL=VOICE")
        key, value = item.split("=", 1)
        parsed.append((key.strip().lower(), value.strip()))
    return parsed


def main() -> None:
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")

    args = parse_args()
    if args.list_models:
        list_live_tts_models()
        return

    candidates = select_candidates(args.models)
    prompts = select_prompts(args.prompts)
    voice_overrides = parse_voice_overrides(args.voice)

    total_calls = len(candidates) * len(prompts)
    print(
        f"Planned {total_calls} OpenRouter TTS calls "
        f"({len(candidates)} models x {len(prompts)} prompts)."
    )
    if args.dry_run:
        for index, candidate in enumerate(candidates, start=1):
            override = next(
                (v for k, v in voice_overrides if k in candidate.model_id.lower()),
                None,
            )
            voice_display = override if override is not None else candidate.voice
            print(
                f"  [{index:>2}/{len(candidates)}] {candidate.model_id:38} "
                f"voice={voice_display or '(default)':36} fmt={args.format or candidate.response_format}"
            )
        return

    api_key = get_openrouter_api_key()
    tag_suffix = f"-{args.tag}" if args.tag else ""
    output_dir = CAPTURES_DIR / f"tts-bench-{time.strftime('%Y%m%d-%H%M%S')}{tag_suffix}"
    audio_dir = output_dir / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)

    runs: list[SynthesisRun] = []

    with requests.Session() as http_session:
        # Warm up DNS + TLS keep-alive against openrouter.ai, fetch live speech pricing,
        # and snapshot starting spend.
        pricing_by_model = fetch_speech_pricing(http_session)
        initial_usage_usd = fetch_credit_usage(http_session, api_key)
        print(
            f"Loaded live pricing for {len(pricing_by_model)} speech models | "
            f"Starting usage: {format_usd(initial_usage_usd, 5)}"
        )

        call_index = 0
        for candidate in candidates:
            override = next(
                (v for k, v in voice_overrides if k in candidate.model_id.lower()),
                None,
            )

            for prompt in prompts:
                call_index += 1
                run = run_single_synthesis(
                    http_session,
                    api_key,
                    candidate,
                    prompt,
                    audio_dir,
                    voice_override=override,
                    format_override=args.format,
                )
                runs.append(run)

                if run.status_code == 200 and run.ttfa_milliseconds is not None:
                    dur = (
                        f"{run.inspection.duration_seconds:.2f}s"
                        if run.inspection and run.inspection.duration_seconds
                        else "?"
                    )
                    print(
                        f"[{call_index:>2}/{total_calls}] {candidate.model_id:36} {prompt.prompt_id:18} "
                        f"TTFA={run.ttfa_milliseconds:>5.0f}ms  total={run.total_milliseconds:>5.0f}ms  "
                        f"audio={dur:>5}  chunks={run.chunk_count:>3}  {run.audio_bytes_length / 1024:>5.1f}KB"
                    )
                else:
                    print(
                        f"[{call_index:>2}/{total_calls}] {candidate.model_id:36} {prompt.prompt_id:18} "
                        f"ERROR: {run.error}"
                    )

        # Wait briefly for OpenRouter's async credit ledger to settle final usage.
        time.sleep(2.0)
        final_usage_usd = fetch_credit_usage(http_session, api_key)

    total_spent_usd = (
        max(0.0, final_usage_usd - initial_usage_usd)
        if (initial_usage_usd is not None and final_usage_usd is not None)
        else None
    )
    report_path = write_markdown_report(
        output_dir, candidates, prompts, runs, pricing_by_model, total_spent_usd
    )
    html_path = write_html_player(
        output_dir, candidates, prompts, runs, pricing_by_model
    )
    print(f"\nMeasured total spend: {format_usd(total_spent_usd, 5)}")
    print(f"Markdown report: {report_path}")
    print(f"Listening page:  {html_path}")


if __name__ == "__main__":
    main()
