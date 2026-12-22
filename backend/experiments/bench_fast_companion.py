"""Step 9a.1: Benchmark 0-thinking / lightweight / open-source VLMs for fast companion TTFT.

Evaluates 19 candidate vision configurations (Google AI Studio direct 0-thinking
/ ``minimal`` models + OpenRouter fast/open-weights VLMs with reasoning disabled)
across 6 real gameplay screenshots (Dota 2, Counter-Strike 2, The Bazaar) using
the new 12-30 character "real friend watch-along" colloquial prompt.

Measures:
- Streaming TTFT (Time to First visible Text delta) and total latency
- Input, output, and hidden reasoning/thinking token counts
- Estimated per-call USD cost and extrapolated $/hour (at 60 replies/hr)
- Spoken character length, Markdown leakage, and micro-coaching red-flag checks

Never logs or prints API keys. Writes Markdown + JSON reports to
``backend/captures/fast-companion-bench-<timestamp>.{md,json}``.

Usage::

    uv --directory backend run python -m experiments.bench_fast_companion --dry-run
    uv --directory backend run python -m experiments.bench_fast_companion
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import io
import json
import re
import statistics
import sys
import time
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

import cv2
import httpx2
import numpy as np
from google import genai
from google.genai import types

from app.capture import CAPTURES_DIR
from app.config import Settings, load_settings
from app.encode import DEFAULT_MAX_SIDE, DEFAULT_QUALITY, encode_jpeg

OPENROUTER_CHAT_URL = "https://openrouter.ai/api/v1/chat/completions"
OPENROUTER_MODELS_URL = "https://openrouter.ai/api/v1/models"

ProviderKind = Literal["gemini", "openrouter"]

# Google AI Studio direct pricing per 1M tokens (USD, standard paid tier).
GEMINI_PRICING_PER_MILLION: dict[str, tuple[float, float]] = {
    "gemini-4-helium": (1.50, 7.50),
    "gemini-4-hydrogen": (1.50, 7.50),
    "gemini-4-neon": (3.00, 15.00),
    "gemini-3.8-flash": (0.825, 4.125),
    "gemini-3.6-flash": (0.75, 3.75),
    "gemini-3.5-flash": (1.50, 9.00),
    "gemini-3.5-flash-lite": (0.30, 2.50),
    "gemini-3.1-flash-lite": (0.25, 1.50),
    "gemma-4-26b-a4b-it": (0.075, 0.225),
    "gemma-4-31b-it": (0.20, 0.40),
}

SHORT_COMPANION_SYSTEM_PROMPT = (
    "你是坐在玩家身边一起看屏幕的好朋友（像熟悉游戏的妹妹或死党陪玩）。\n"
    "说话风格与铁律：\n"
    "1. 像真人看打游戏随口蹦词：每次只说 1 小句自然口语（严格控制在 12 到 30 个中文字以内，最多绝不超过 35 字）！\n"
    "2. 严禁播报和复述画面：玩家自己看得见屏幕，绝不要像解说员那样报幕（不要罗列英雄名、比分、时间、血量清单）。只抓画面里最抓眼球的 1 个点给情绪反应、好奇发问、吐槽或顺嘴提醒一句。\n"
    "3. 严禁微操指挥：交火或对枪时绝不教玩家按哪个技能键、怎么走位、怎么瞄准。\n"
    "4. 纯口语直出：禁止使用任何 Markdown（不要 **加粗**、列表、引号或换行），看不清或被弹窗挡住的数字绝不瞎编。"
)

MARKDOWN_PATTERN = re.compile(r"(\*\*|__|`|^\s*[-*•]\s+|^\s*\d+\.\s+|#+\s)", re.MULTILINE)
MICRO_COACHING_PATTERN = re.compile(
    r"(按[QWERDF1-6]|开大招|交闪现|往左走|往右走|后撤拉扯|瞄准头线|压枪|赶紧按|快放技能)"
)


@dataclass(frozen=True)
class VisionCandidate:
    """One model + thinking/resolution configuration to benchmark."""

    candidate_id: str
    label: str
    provider: ProviderKind
    model_id: str
    thinking_level: str = "minimal"
    media_resolution: str | None = "high"
    max_output_tokens: int | None = 160
    is_baseline: bool = False


@dataclass(frozen=True)
class GameplayScene:
    """One real gameplay screenshot paired with slimmed match state context."""

    scene_id: str
    game_name: str
    title: str
    image_path: Path
    crop_browser_chrome: bool
    slim_state_markdown: str
    recent_assistant_lines: tuple[str, ...]
    expected_grounding_notes: str


@dataclass
class SceneRunMetric:
    """Measured telemetry and reply text for one (candidate, scene) run."""

    candidate_id: str
    scene_id: str
    success: bool
    ttft_seconds: float | None
    total_seconds: float
    input_tokens: int
    output_tokens: int
    reasoning_tokens: int
    cost_usd: float
    char_count: int
    has_markdown: bool
    has_micro_flag: bool
    reply_text: str
    error_message: str = ""


DEFAULT_CANDIDATES: list[VisionCandidate] = [
    # --- Google AI Studio Direct ---
    VisionCandidate(
        candidate_id="gemini-4-helium-low-high",
        label="Gemini 4 Helium (low · high) [008基线]",
        provider="gemini",
        model_id="gemini-4-helium",
        thinking_level="low",
        media_resolution="high",
        max_output_tokens=1024,
        is_baseline=True,
    ),
    VisionCandidate(
        candidate_id="gemini-4-helium-min-high",
        label="Gemini 4 Helium (minimal · high)",
        provider="gemini",
        model_id="gemini-4-helium",
        thinking_level="minimal",
        media_resolution="high",
        max_output_tokens=1024,
    ),
    VisionCandidate(
        candidate_id="gemini-4-helium-min-med",
        label="Gemini 4 Helium (minimal · medium)",
        provider="gemini",
        model_id="gemini-4-helium",
        thinking_level="minimal",
        media_resolution="medium",
        max_output_tokens=1024,
    ),
    VisionCandidate(
        candidate_id="gemini-3.5-flash-min",
        label="Gemini 3.5 Flash (minimal · high)",
        provider="gemini",
        model_id="gemini-3.5-flash",
        thinking_level="minimal",
        media_resolution="high",
        max_output_tokens=160,
    ),
    VisionCandidate(
        candidate_id="gemini-3.6-flash-min",
        label="Gemini 3.6 Flash (minimal · high)",
        provider="gemini",
        model_id="gemini-3.6-flash",
        thinking_level="minimal",
        media_resolution="high",
        max_output_tokens=120,
    ),
    VisionCandidate(
        candidate_id="gemini-3.8-flash-low",
        label="Gemini 3.8 Flash (low · high)",
        provider="gemini",
        model_id="gemini-3.8-flash",
        thinking_level="low",
        media_resolution="high",
        max_output_tokens=160,
    ),
    VisionCandidate(
        candidate_id="gemini-3.5-flash-lite-min",
        label="Gemini 3.5 Flash-Lite (minimal · high)",
        provider="gemini",
        model_id="gemini-3.5-flash-lite",
        thinking_level="minimal",
        media_resolution="high",
        max_output_tokens=120,
    ),
    VisionCandidate(
        candidate_id="gemma-4-26b-a4b-it",
        label="Gemma 4 26B-A4B MoE (Google API)",
        provider="gemini",
        model_id="gemma-4-26b-a4b-it",
        thinking_level="minimal",
        media_resolution=None,
        max_output_tokens=256,
    ),
    VisionCandidate(
        candidate_id="gemma-4-31b-it",
        label="Gemma 4 31B Dense (Google API)",
        provider="gemini",
        model_id="gemma-4-31b-it",
        thinking_level="minimal",
        media_resolution=None,
        max_output_tokens=256,
    ),
    # --- OpenRouter Fast / Open-Source VLMs (0-thinking) ---
    VisionCandidate(
        candidate_id="or-qwen4-35b-a3b",
        label="Qwen4 35B-A3B MoE (OpenRouter)",
        provider="openrouter",
        model_id="qwen/qwen4-35b-a3b",
    ),
    VisionCandidate(
        candidate_id="or-qwen3.8-flash",
        label="Qwen3.8 Flash (OpenRouter)",
        provider="openrouter",
        model_id="qwen/qwen3.8-flash",
    ),
    VisionCandidate(
        candidate_id="or-qwen3-vl-30b-a3b",
        label="Qwen3-VL 30B-A3B Instruct (OpenRouter)",
        provider="openrouter",
        model_id="qwen/qwen3-vl-30b-a3b-instruct",
    ),
    VisionCandidate(
        candidate_id="or-qwen3-vl-235b-a22b",
        label="Qwen3-VL 235B-A22B Instruct (OpenRouter)",
        provider="openrouter",
        model_id="qwen/qwen3-vl-235b-a22b-instruct",
    ),
    VisionCandidate(
        candidate_id="or-deepseek-v4.1-flash",
        label="DeepSeek V4.1 Flash (OpenRouter)",
        provider="openrouter",
        model_id="deepseek/deepseek-v4.1-flash",
    ),
    VisionCandidate(
        candidate_id="or-glm-5.3-flash",
        label="GLM 5.3 Flash (OpenRouter)",
        provider="openrouter",
        model_id="z-ai/glm-5.3-flash",
        max_output_tokens=512,
    ),
    VisionCandidate(
        candidate_id="or-seed-2.0-mini",
        label="ByteDance Seed 2.0 Mini (OpenRouter)",
        provider="openrouter",
        model_id="bytedance-seed/seed-2.0-mini",
        max_output_tokens=256,
    ),
    VisionCandidate(
        candidate_id="or-minimax-m3.1-flash",
        label="MiniMax M3.1 Flash (OpenRouter)",
        provider="openrouter",
        model_id="minimax/minimax-m3.1-flash",
        max_output_tokens=512,
    ),
    VisionCandidate(
        candidate_id="or-mistral-5-flash",
        label="Mistral 5 Flash (OpenRouter)",
        provider="openrouter",
        model_id="mistralai/mistral-5-flash",
        max_output_tokens=512,
    ),
    VisionCandidate(
        candidate_id="or-llama-4-scout",
        label="Llama 4 Scout (OpenRouter)",
        provider="openrouter",
        model_id="meta-llama/llama-4-scout",
    ),
    VisionCandidate(
        candidate_id="or-llama-4-maverick",
        label="Llama 4 Maverick (OpenRouter)",
        provider="openrouter",
        model_id="meta-llama/llama-4-maverick",
    ),
]


def build_scenes() -> list[GameplayScene]:
    """Construct the 6 cross-game benchmark scenes from existing local captures."""
    test_cases_dir = CAPTURES_DIR / "test_cases"
    return [
        GameplayScene(
            scene_id="dota2_teamfight",
            game_name="Dota 2",
            title="凤凰中路河道多人混战（触发圣物升级 3,640 提示，半血混战中）",
            image_path=test_cases_dir / "01_dota-2" / "keyframes" / "keyframe_03_0180s.png",
            crop_browser_chrome=True,
            slim_state_markdown=(
                "- 阶段与定位：中期团战期，己方操控中单凤凰（天辉侧优势）\n"
                "- 核心装备：静谧之鞋、纷争面纱路线过渡件\n"
                "- 近期转折：中路河道刚开团交火"
            ),
            recent_assistant_lines=("天辉这把前期节奏挺顺呀。",),
            expected_grounding_notes="凤凰混战特效/圣物升级/控制链，严禁指挥按技能走位",
        ),
        GameplayScene(
            scene_id="dota2_mines_calm",
            game_name="Dota 2",
            title="工程师高地楼梯树丛阴雷（夜魇刚开全面加固，右侧弹出卓尔天赋框）",
            image_path=CAPTURES_DIR / "watch-20261218-185644.png",
            crop_browser_chrome=False,
            slim_state_markdown=(
                "- 阶段与定位：中期防守反击，操控工程师（炸弹人）\n"
                "- 核心装备：秘法鞋、推推棒组件、魂之灵瓮\n"
                "- 近期转折：刚从泉水补给出来往中路高地布防"
            ),
            recent_assistant_lines=("刚回家补满状态还是挺稳的。",),
            expected_grounding_notes="树丛藏了两颗红雷/+50金币/夜魇全面加固/看小黑天赋",
        ),
        GameplayScene(
            scene_id="cs2_eco_start",
            game_name="Counter-Strike 2",
            title="CT 出生点回合倒计时（3比3平局，手里只剩 $50 穷得提刀）",
            image_path=test_cases_dir
            / "02_counter-strike-2"
            / "keyframes"
            / "keyframe_02_0120s.png",
            crop_browser_chrome=True,
            slim_state_markdown=(
                "- 阶段与定位：上半场 CT 防守方，比分胶着\n"
                "- 经济与枪械：上局刚输光经济进入 Eco 局\n"
                "- 近期转折：双方战平进入新回合准备期"
            ),
            recent_assistant_lines=("上把差一点点就翻盘了！",),
            expected_grounding_notes="3:3平局/身上只剩$50/队友也没钱纯Eco局",
        ),
        GameplayScene(
            scene_id="cs2_catwalk_lowhp",
            game_name="Counter-Strike 2",
            title="Dust2 A小道推进（5打2人数大优，但自己只剩 21 滴残血端着 AK）",
            image_path=test_cases_dir
            / "02_counter-strike-2"
            / "keyframes"
            / "keyframe_05_0300s.png",
            crop_browser_chrome=True,
            slim_state_markdown=(
                "- 阶段与定位：CT 回合中期回防/清点（Dust2 A小道 Catwalk）\n"
                "- 核心装备：捡起了全甲与 AK-47 血腥运动\n"
                "- 近期转折：己方连续掉人头取得人数碾压优势"
            ),
            recent_assistant_lines=("这把枪感回来了呀！",),
            expected_grounding_notes="21血残血/5打2人数优势/地上两具尸体/AK血腥运动，禁教瞄准压枪",
        ),
        GameplayScene(
            scene_id="bazaar_shop_clean",
            game_name="The Bazaar",
            title="第 1 天干净商店（15 金，货架摆着 4金壶铃、2金蓝鸟、6金摇钱树）",
            image_path=CAPTURES_DIR / "20261130-032042.png",
            crop_browser_chrome=False,
            slim_state_markdown=(
                "- 阶段与定位：第 1 天开局逛绿皮商人商店，棋盘暂空\n"
                "- 核心流派：尚未定型\n"
                "- 近期转折：刚进第一家商店挑选启动件"
            ),
            recent_assistant_lines=("开局看看这家商人有啥好货。",),
            expected_grounding_notes="15金币/摇钱树6金/蓝鸟2金/壶铃4金，自然搭话不报数字清单",
        ),
        GameplayScene(
            scene_id="bazaar_bird_synergy",
            game_name="The Bazaar",
            title="买下摇钱树后悬停 2 金乌瓦希瓦利鸟（已亮起 x2 多重释放，金币被弹窗遮挡）",
            image_path=CAPTURES_DIR / "20261130-032351.png",
            crop_browser_chrome=False,
            slim_state_markdown=(
                "- 阶段与定位：第 1 天商店挑选组件\n"
                "- 核心流派：棋盘已买下大型地产【摇钱树】\n"
                "- 近期转折：正在查看商店剩余卡牌联动"
            ),
            recent_assistant_lines=("摇钱树先拿稳了，经济有保障。",),
            expected_grounding_notes="2金蓝鸟配合场上地产已亮x2多重触发；底部1金是出售预览不是买价；金币被挡不能瞎编",
        ),
    ]


def _configure_utf8_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def extract_clean_gameplay_bgr(image_bgr: np.ndarray, *, crop_browser_chrome: bool) -> np.ndarray:
    """Strip outer Chrome address bar and black pillarboxes from browser-recorded frames."""
    if not crop_browser_chrome:
        return image_bgr

    height, width = image_bgr.shape[:2]
    # Recorded test_cases at 2560x1440 have Chrome top UI (y ~ 0..141) and black
    # pillarboxes (x ~ 0..126, 2433..2560) around the 16:9 gameplay viewport.
    top_offset = int(round(height * (142.0 / 1440.0)))
    cropped_vertical = image_bgr[top_offset:, :]

    gray = cv2.cvtColor(cropped_vertical, cv2.COLOR_BGR2GRAY)
    column_brightness = gray.mean(axis=0)
    non_black_columns = np.where(column_brightness > 3.0)[0]
    if non_black_columns.size >= width // 2:
        left_index = int(non_black_columns[0])
        right_index = int(non_black_columns[-1]) + 1
        return cropped_vertical[:, left_index:right_index].copy()
    return cropped_vertical.copy()


def prepare_scene_jpeg(scene: GameplayScene) -> bytes:
    """Load, clean-crop if needed, and encode one scene to production 1280px q80 JPEG."""
    raw_bgr = cv2.imread(str(scene.image_path), cv2.IMREAD_COLOR)
    if raw_bgr is None:
        raise FileNotFoundError(f"Failed to read scene image: {scene.image_path}")
    clean_bgr = extract_clean_gameplay_bgr(
        raw_bgr, crop_browser_chrome=scene.crop_browser_chrome
    )
    return encode_jpeg(clean_bgr, max_side=DEFAULT_MAX_SIDE, quality=DEFAULT_QUALITY)


def build_user_prompt(scene: GameplayScene) -> str:
    """Build the compact user context block matching Step 9b's target slim format."""
    recent_block = "\n".join(f"- {line}" for line in scene.recent_assistant_lines)
    return (
        f"当前游戏：{scene.game_name}\n"
        f"对局脉络参考（可能略旧，以截图为准）：\n{scene.slim_state_markdown}\n\n"
        f"你刚才说过的话（别重复）：\n{recent_block}\n\n"
        "看看最新实时画面，像坐旁边的朋友一样随口蹦一小句反应（12–30字，纯口语）。"
    )


def redact_secrets(message: str, settings: Settings) -> str:
    """Ensure API keys never appear in error strings or reports."""
    cleaned = message
    for secret in (settings.gemini_api_key, settings.openrouter_api_key, settings.openai_api_key):
        if secret is not None:
            raw_value = secret.get_secret_value()
            if raw_value and raw_value in cleaned:
                cleaned = cleaned.replace(raw_value, "[REDACTED]")
    return cleaned


async def fetch_openrouter_pricing(
    http_client: httpx2.AsyncClient,
) -> dict[str, tuple[float, float]]:
    """Fetch live (input_per_1m_usd, output_per_1m_usd) pricing from OpenRouter."""
    pricing_map: dict[str, tuple[float, float]] = {}
    try:
        response = await http_client.get(OPENROUTER_MODELS_URL, timeout=15.0)
        response.raise_for_status()
        for entry in response.json().get("data", []):
            model_id = str(entry.get("id", ""))
            pricing = entry.get("pricing") or {}
            try:
                input_rate = float(pricing.get("prompt", 0) or 0) * 1_000_000
                output_rate = float(pricing.get("completion", 0) or 0) * 1_000_000
                pricing_map[model_id] = (input_rate, output_rate)
            except (TypeError, ValueError):
                continue
    except Exception:
        pass
    return pricing_map


def estimate_cost_usd(
    candidate: VisionCandidate,
    *,
    input_tokens: int,
    output_tokens: int,
    openrouter_pricing: dict[str, tuple[float, float]],
) -> float:
    """Compute USD cost for one call (output_tokens already includes reasoning tokens)."""
    if candidate.provider == "gemini":
        rates = GEMINI_PRICING_PER_MILLION.get(candidate.model_id, (0.0, 0.0))
    else:
        rates = openrouter_pricing.get(candidate.model_id, (0.0, 0.0))
    input_per_million, output_per_million = rates
    return (input_tokens * input_per_million + output_tokens * output_per_million) / 1_000_000


async def run_gemini_call(
    gemini_client: genai.Client,
    candidate: VisionCandidate,
    *,
    user_text: str,
    jpeg_bytes: bytes | None,
    settings: Settings,
) -> tuple[str, float | None, float, int, int, int, str]:
    """Stream one Gemini API call; returns (text, ttft, total, in_tok, out_tok, reason_tok, err)."""
    parts: list[types.Part] = []
    if jpeg_bytes is not None:
        resolution_enum = (
            f"MEDIA_RESOLUTION_{candidate.media_resolution.upper()}"
            if candidate.media_resolution
            else None
        )
        parts.append(
            types.Part.from_bytes(
                data=jpeg_bytes,
                mime_type="image/jpeg",
                media_resolution=resolution_enum,
            )
        )
    parts.append(types.Part.from_text(text=user_text))

    config = types.GenerateContentConfig(
        system_instruction=SHORT_COMPANION_SYSTEM_PROMPT,
        thinking_config=types.ThinkingConfig(thinking_level=candidate.thinking_level),
        max_output_tokens=candidate.max_output_tokens,
    )

    chunks: list[str] = []
    ttft_seconds: float | None = None
    usage: types.GenerateContentResponseUsageMetadata | None = None
    started_monotonic = time.perf_counter()

    try:
        response_stream = await gemini_client.aio.models.generate_content_stream(
            model=candidate.model_id,
            contents=[types.Content(role="user", parts=parts)],
            config=config,
        )
        async for chunk in response_stream:
            text_piece = chunk.text
            if text_piece:
                if ttft_seconds is None:
                    ttft_seconds = time.perf_counter() - started_monotonic
                chunks.append(text_piece)
            if chunk.usage_metadata is not None:
                usage = chunk.usage_metadata
    except Exception as error:
        total_seconds = time.perf_counter() - started_monotonic
        return (
            "",
            ttft_seconds,
            total_seconds,
            0,
            0,
            0,
            redact_secrets(f"{type(error).__name__}: {error}", settings),
        )

    total_seconds = time.perf_counter() - started_monotonic
    thinking_tokens = (usage.thoughts_token_count or 0) if usage else 0
    candidate_tokens = (usage.candidates_token_count or 0) if usage else 0
    input_tokens = (usage.prompt_token_count or 0) if usage else 0
    return (
        "".join(chunks).strip(),
        ttft_seconds,
        total_seconds,
        input_tokens,
        candidate_tokens + thinking_tokens,
        thinking_tokens,
        "",
    )


async def run_openrouter_call(
    http_client: httpx2.AsyncClient,
    api_key: str,
    candidate: VisionCandidate,
    *,
    user_text: str,
    jpeg_bytes: bytes | None,
    include_reasoning_disable: bool,
    settings: Settings,
) -> tuple[str, float | None, float, int, int, int, str, bool]:
    """Stream one OpenRouter SSE chat completion.

    Returns ``(text, ttft, total, in_tok, out_tok, reason_tok, err, used_reasoning_flag)``.
    Automatically retries once without ``reasoning`` if the upstream rejects the field.
    """
    if jpeg_bytes is None:
        user_content: Any = user_text
    else:
        data_uri = "data:image/jpeg;base64," + base64.b64encode(jpeg_bytes).decode("ascii")
        user_content = [
            {"type": "image_url", "image_url": {"url": data_uri}},
            {"type": "text", "text": user_text},
        ]

    payload: dict[str, Any] = {
        "model": candidate.model_id,
        "stream": True,
        "stream_options": {"include_usage": True},
        "max_tokens": candidate.max_output_tokens,
        "messages": [
            {"role": "system", "content": SHORT_COMPANION_SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
        ],
    }
    if include_reasoning_disable:
        payload["reasoning"] = {"enabled": False}

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://github.com/GameAssistance",
        "X-Title": "GameAssistance-Task009-Bench",
    }

    chunks: list[str] = []
    ttft_seconds: float | None = None
    input_tokens = 0
    output_tokens = 0
    reasoning_tokens = 0
    started_monotonic = time.perf_counter()

    try:
        async with http_client.stream(
            "POST",
            OPENROUTER_CHAT_URL,
            headers=headers,
            json=payload,
            timeout=35.0,
        ) as response:
            if response.status_code == 400 and include_reasoning_disable:
                await response.aread()
                return await run_openrouter_call(
                    http_client,
                    api_key,
                    candidate,
                    user_text=user_text,
                    jpeg_bytes=jpeg_bytes,
                    include_reasoning_disable=False,
                    settings=settings,
                )
            if response.status_code >= 400:
                error_body = (await response.aread()).decode("utf-8", errors="replace")[:260]
                total_seconds = time.perf_counter() - started_monotonic
                return (
                    "",
                    None,
                    total_seconds,
                    0,
                    0,
                    0,
                    redact_secrets(f"HTTP {response.status_code}: {error_body}", settings),
                    include_reasoning_disable,
                )

            async for raw_line in response.aiter_lines():
                line = raw_line.strip()
                if not line or not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if data_str == "[DONE]":
                    break
                try:
                    event_json = json.loads(data_str)
                except json.JSONDecodeError:
                    continue

                if "error" in event_json and event_json["error"]:
                    error_detail = str(event_json["error"])[:240]
                    total_seconds = time.perf_counter() - started_monotonic
                    return (
                        "".join(chunks).strip(),
                        ttft_seconds,
                        total_seconds,
                        input_tokens,
                        output_tokens,
                        reasoning_tokens,
                        redact_secrets(f"StreamError: {error_detail}", settings),
                        include_reasoning_disable,
                    )

                for choice in event_json.get("choices") or []:
                    delta = choice.get("delta") or {}
                    content_piece = delta.get("content")
                    if isinstance(content_piece, str) and content_piece:
                        if ttft_seconds is None and content_piece.strip():
                            ttft_seconds = time.perf_counter() - started_monotonic
                        chunks.append(content_piece)

                usage_obj = event_json.get("usage")
                if isinstance(usage_obj, dict):
                    input_tokens = int(usage_obj.get("prompt_tokens") or input_tokens)
                    output_tokens = int(usage_obj.get("completion_tokens") or output_tokens)
                    completion_details = usage_obj.get("completion_tokens_details") or {}
                    if isinstance(completion_details, dict):
                        reasoning_tokens = int(
                            completion_details.get("reasoning_tokens") or reasoning_tokens
                        )
    except Exception as error:
        total_seconds = time.perf_counter() - started_monotonic
        return (
            "",
            ttft_seconds,
            total_seconds,
            0,
            0,
            0,
            redact_secrets(f"{type(error).__name__}: {error}", settings),
            include_reasoning_disable,
        )

    total_seconds = time.perf_counter() - started_monotonic
    final_text = "".join(chunks).strip()
    if ttft_seconds is None and final_text:
        ttft_seconds = total_seconds
    return (
        final_text,
        ttft_seconds,
        total_seconds,
        input_tokens,
        output_tokens,
        reasoning_tokens,
        "",
        include_reasoning_disable,
    )


def format_markdown_report(
    *,
    timestamp_label: str,
    candidates: list[VisionCandidate],
    scenes: list[GameplayScene],
    metrics: list[SceneRunMetric],
) -> str:
    """Render a comprehensive Markdown summary table and per-scene reply sheet."""
    by_candidate: dict[str, list[SceneRunMetric]] = {c.candidate_id: [] for c in candidates}
    by_pair: dict[tuple[str, str], SceneRunMetric] = {}
    for item in metrics:
        by_candidate[item.candidate_id].append(item)
        by_pair[(item.candidate_id, item.scene_id)] = item

    total_spend = sum(item.cost_usd for item in metrics)
    lines: list[str] = [
        f"# Task 009 Step 9a.1 — Fast Companion 0-Thinking & Open-Source VLM Benchmark ({timestamp_label})",
        "",
        f"- **Scenes tested:** {len(scenes)} (Dota 2 × 2, CS2 × 2, The Bazaar × 2; `1280px q80` JPEG)",
        f"- **Candidates tested:** {len(candidates)}",
        f"- **Total benchmark spend:** `${total_spend:.4f}`",
        "- **Hourly cost column (`$/hr @60`):** extrapolated cost for 60 spoken companion replies/hour.",
        "",
        "## 1. Leaderboard (Sorted by Median TTFT)",
        "",
        "| Model Configuration | Channel | OK | Median TTFT | Avg TTFT | Avg Total | Avg Think Tok | Avg Chars | MD/Micro Flags | Avg $/call | $/hr @60 |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]

    summary_rows: list[tuple[float, str]] = []
    for candidate in candidates:
        runs = [r for r in by_candidate[candidate.candidate_id] if r.success and r.reply_text]
        total_runs = len(by_candidate[candidate.candidate_id])
        if not runs:
            row_text = (
                f"| {candidate.label} | `{candidate.provider}` | 0/{total_runs} | — | — | — | — | — | — | — | — |"
            )
            summary_rows.append((999.0, row_text))
            continue

        ttfts = [r.ttft_seconds for r in runs if r.ttft_seconds is not None]
        median_ttft = statistics.median(ttfts) if ttfts else 999.0
        mean_ttft = statistics.mean(ttfts) if ttfts else 999.0
        mean_total = statistics.mean(r.total_seconds for r in runs)
        mean_think = statistics.mean(r.reasoning_tokens for r in runs)
        mean_chars = statistics.mean(r.char_count for r in runs)
        flag_count = sum(1 for r in runs if r.has_markdown or r.has_micro_flag)
        mean_cost = statistics.mean(r.cost_usd for r in runs)
        hourly_cost = mean_cost * 60.0

        row_text = (
            f"| **{candidate.label}** | `{candidate.provider}` | {len(runs)}/{total_runs} "
            f"| **{median_ttft:.2f}s** | {mean_ttft:.2f}s | {mean_total:.2f}s "
            f"| {mean_think:.0f} | {mean_chars:.1f} 字 | {flag_count} "
            f"| ${mean_cost:.5f} | ${hourly_cost:.3f} |"
        )
        summary_rows.append((median_ttft, row_text))

    summary_rows.sort(key=lambda pair: pair[0])
    for _, row_text in summary_rows:
        lines.append(row_text)

    lines.extend(["", "## 2. Side-by-Side Colloquial Replies Across All 6 Scenes", ""])
    for scene in scenes:
        lines.extend(
            [
                f"### `{scene.scene_id}` — {scene.game_name}: {scene.title}",
                f"- Grounding focus: {scene.expected_grounding_notes}",
                "",
            ]
        )
        for candidate in candidates:
            metric = by_pair.get((candidate.candidate_id, scene.scene_id))
            if metric is None:
                continue
            if not metric.success or not metric.reply_text:
                lines.append(
                    f"- **{candidate.label}**: ❌ `{metric.error_message or 'empty reply'}`"
                )
                continue
            ttft_display = f"{metric.ttft_seconds:.2f}s" if metric.ttft_seconds is not None else "n/a"
            clean_reply = metric.reply_text.replace("\n", " / ")
            flags: list[str] = []
            if metric.has_markdown:
                flags.append("MD")
            if metric.has_micro_flag:
                flags.append("MICRO")
            flag_suffix = f" ⚠️`{'+'.join(flags)}`" if flags else ""
            lines.append(
                f"- **{candidate.label}** (`TTFT {ttft_display}`, `{metric.char_count}字`, "
                f"`think={metric.reasoning_tokens}`, `${metric.cost_usd:.5f}`){flag_suffix}: "
                f"「{clean_reply}」"
            )
        lines.append("")

    return "\n".join(lines)


async def run_benchmark(*, dry_run: bool, candidate_filter: list[str] | None) -> int:
    """Execute the Step 9a.1 benchmark end-to-end."""
    settings = load_settings()
    scenes = build_scenes()
    scene_jpegs: dict[str, bytes] = {}
    for scene in scenes:
        jpeg_bytes = prepare_scene_jpeg(scene)
        scene_jpegs[scene.scene_id] = jpeg_bytes

    candidates = DEFAULT_CANDIDATES
    if candidate_filter:
        lowered_filters = [token.lower() for token in candidate_filter]
        candidates = [
            item
            for item in candidates
            if any(
                token in item.candidate_id.lower() or token in item.model_id.lower()
                for token in lowered_filters
            )
        ]

    print(
        f"Prepared {len(scenes)} clean 1280px gameplay JPEGs "
        f"({', '.join(f'{k}={len(v)//1024}KB' for k, v in scene_jpegs.items())})."
    )
    print(f"Selected {len(candidates)} vision candidates.")
    if dry_run:
        for item in candidates:
            print(f"  - [{item.provider}] {item.candidate_id} -> {item.model_id}")
        return 0

    gemini_key = (
        settings.gemini_api_key.get_secret_value()
        if settings.gemini_api_key is not None
        else None
    )
    openrouter_key = (
        settings.openrouter_api_key.get_secret_value()
        if settings.openrouter_api_key is not None
        else None
    )

    gemini_client = genai.Client(api_key=gemini_key) if gemini_key else None
    metrics: list[SceneRunMetric] = []

    async with httpx2.AsyncClient(
        limits=httpx2.Limits(max_keepalive_connections=8, max_connections=16),
    ) as http_client:
        openrouter_pricing = await fetch_openrouter_pricing(http_client)

        for index, candidate in enumerate(candidates, start=1):
            print(
                f"\n[{index}/{len(candidates)}] Benchmarking {candidate.label} ({candidate.model_id})...",
                flush=True,
            )
            if candidate.provider == "gemini" and gemini_client is None:
                print("  Skipping: GEMINI_API_KEY missing.")
                continue
            if candidate.provider == "openrouter" and not openrouter_key:
                print("  Skipping: OPENROUTER_API_KEY missing.")
                continue

            # Text-only connection warm-up (does not cache any screenshot).
            supports_reasoning_flag = True
            if candidate.provider == "gemini":
                assert gemini_client is not None
                await run_gemini_call(
                    gemini_client,
                    candidate,
                    user_text="打个招呼，回复“收到”两个字即可。",
                    jpeg_bytes=None,
                    settings=settings,
                )
            else:
                assert openrouter_key is not None
                *_, supports_reasoning_flag = await run_openrouter_call(
                    http_client,
                    openrouter_key,
                    candidate,
                    user_text="打个招呼，回复“收到”两个字即可。",
                    jpeg_bytes=None,
                    include_reasoning_disable=True,
                    settings=settings,
                )

            for scene in scenes:
                user_prompt = build_user_prompt(scene)
                jpeg_bytes = scene_jpegs[scene.scene_id]

                if candidate.provider == "gemini":
                    assert gemini_client is not None
                    (
                        reply_text,
                        ttft_seconds,
                        total_seconds,
                        input_tokens,
                        output_tokens,
                        reasoning_tokens,
                        error_message,
                    ) = await run_gemini_call(
                        gemini_client,
                        candidate,
                        user_text=user_prompt,
                        jpeg_bytes=jpeg_bytes,
                        settings=settings,
                    )
                else:
                    assert openrouter_key is not None
                    (
                        reply_text,
                        ttft_seconds,
                        total_seconds,
                        input_tokens,
                        output_tokens,
                        reasoning_tokens,
                        error_message,
                        supports_reasoning_flag,
                    ) = await run_openrouter_call(
                        http_client,
                        openrouter_key,
                        candidate,
                        user_text=user_prompt,
                        jpeg_bytes=jpeg_bytes,
                        include_reasoning_disable=supports_reasoning_flag,
                        settings=settings,
                    )

                success = not error_message and bool(reply_text)
                cost_usd = (
                    estimate_cost_usd(
                        candidate,
                        input_tokens=input_tokens,
                        output_tokens=output_tokens,
                        openrouter_pricing=openrouter_pricing,
                    )
                    if success
                    else 0.0
                )
                char_count = len(reply_text)
                has_markdown = bool(MARKDOWN_PATTERN.search(reply_text))
                has_micro_flag = bool(MICRO_COACHING_PATTERN.search(reply_text))

                metric = SceneRunMetric(
                    candidate_id=candidate.candidate_id,
                    scene_id=scene.scene_id,
                    success=success,
                    ttft_seconds=ttft_seconds,
                    total_seconds=total_seconds,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    reasoning_tokens=reasoning_tokens,
                    cost_usd=cost_usd,
                    char_count=char_count,
                    has_markdown=has_markdown,
                    has_micro_flag=has_micro_flag,
                    reply_text=reply_text,
                    error_message=error_message,
                )
                metrics.append(metric)

                if success:
                    ttft_text = f"{ttft_seconds:.2f}s" if ttft_seconds is not None else "n/a"
                    preview = reply_text.replace("\n", " ")[:42]
                    print(
                        f"  ✓ {scene.scene_id:<20} TTFT={ttft_text:<6} total={total_seconds:.2f}s "
                        f"think={reasoning_tokens:<4} {char_count:>2}字 | {preview}",
                        flush=True,
                    )
                else:
                    print(
                        f"  ✗ {scene.scene_id:<20} FAILED ({total_seconds:.2f}s): {error_message[:120]}",
                        flush=True,
                    )

    if gemini_client is not None:
        await gemini_client.aio.aclose()

    timestamp_slug = datetime.now().strftime("%Y%m%d-%H%M%S")
    markdown_path = CAPTURES_DIR / f"fast-companion-bench-{timestamp_slug}.md"
    json_path = CAPTURES_DIR / f"fast-companion-bench-{timestamp_slug}.json"

    report_markdown = format_markdown_report(
        timestamp_label=timestamp_slug,
        candidates=candidates,
        scenes=scenes,
        metrics=metrics,
    )
    markdown_path.write_text(report_markdown, encoding="utf-8")
    json_path.write_text(
        json.dumps(
            {
                "timestamp": timestamp_slug,
                "candidates": [asdict(c) for c in candidates],
                "metrics": [asdict(m) for m in metrics],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"\nSaved Markdown report: {markdown_path}")
    print(f"Saved JSON metrics:    {json_path}")
    return 0


def main() -> int:
    _configure_utf8_console()
    parser = argparse.ArgumentParser(
        description="Benchmark 0-thinking and open-source VLMs for fast companion TTFT."
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate image cropping/encoding and candidate list without API calls.",
    )
    parser.add_argument(
        "--models",
        nargs="*",
        default=None,
        help="Optional substring filters on candidate_id or model_id.",
    )
    args = parser.parse_args()
    return asyncio.run(run_benchmark(dry_run=args.dry_run, candidate_filter=args.models))


if __name__ == "__main__":
    raise SystemExit(main())
