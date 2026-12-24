"""Cross-game strong-model Match Bootstrap for locking durable match anchors.

Runs once when a match transitions into active gameplay (or on explicit user /
Outer Agent request) using the ``strong`` vision tier with structured JSON
output. Locks high-authority durable facts — such as 5v5 allied vs. enemy
rosters and the player's own hero/faction in MOBAs, team side/map in shooters,
or chosen character/build archetype in deckbuilders — into
``MatchState.structured_fields`` under ``StateSource.BOOTSTRAP`` so fast
0-thinking companion models never confuse allies with enemies.
"""

from __future__ import annotations

import json
import math
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.engines.base import (
    Engine,
    EngineRequest,
    StructuredJsonCapable,
    collect_stream,
)
from app.state import GameProfile, MatchState

_MAX_BOOTSTRAP_WIKI_CHARS = 1800
_MAX_ANCHOR_FIELDS = 6

MATCH_BOOTSTRAP_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "anchored_fields": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "field_name": {"type": "string"},
                    "label": {"type": "string"},
                    "value": {"type": "string"},
                    "confidence": {"type": "number"},
                },
                "required": ["field_name", "label", "value", "confidence"],
            },
        },
        "summary_note": {"type": "string"},
    },
    "required": ["anchored_fields"],
}

MATCH_BOOTSTRAP_SYSTEM_PROMPT = (
    "你是游戏陪玩助手的开局建档分析器（Match Bootstrap）。你的任务是只看当前这张高清对局截图，"
    "提取 1 到 6 个在本局/本回合内**长期不变的关键锚点事实**，供后续轻量陪玩模型作为不可覆盖的真值参考，"
    "彻底杜绝“把队友认成敌人”或“切视角认错主角”的幻觉。\n"
    "按游戏类型自动选择最合适的字段（绝不硬编码不相关字段）：\n"
    "- MOBA / 团队竞技（如 Dota 2、LoL）：优先核对屏幕顶部 5v5 头像栏和底部中央主角头像/血条颜色，"
    "提取 `player_identity`（玩家操控英雄 + 阵营 + 血条颜色，如“幽鬼（天辉，绿血条）”）、"
    "`allied_roster`（己方 5 名英雄完整名单）、`enemy_roster`（敌方 5 名英雄完整名单）。\n"
    "- 战术射击（如 CS2、Valorant）：提取 `map_or_mode`（地图/模式）、`team_side`（进攻方/防守方或 CT/T）。\n"
    "- 卡牌/肉鸽/策略（如 The Bazaar、杀戮尖塔）：提取 `player_character`（所选角色/英雄）、`match_mode`（模式或开局方向）。\n"
    "严格要求：\n"
    "1. 只写清晰可见且高度确定的信息；看不清的英雄或图标用“未知”或降低 `confidence`（0.0 到 1.0），绝不瞎猜。\n"
    "2. 绝不提取会每秒跳动的瞬时数字（不要写比赛秒表、实时金币、血蓝数值、补刀、KDA 或 FPS/Ping）。\n"
    "3. `field_name` 使用简洁英文 snake_case，`label` 使用简洁中文标题，`value` 使用精炼单行中文文本。\n"
    "4. 只输出严格 JSON 对象，包含 `anchored_fields` 数组和可选的 `summary_note` 字符串。"
)


@dataclass(frozen=True)
class BootstrapAnchorField:
    """One durable match-level anchor extracted by Match Bootstrap."""

    field_name: str
    label: str
    value: str
    confidence: float


@dataclass(frozen=True)
class MatchBootstrapResult:
    """Structured result from one Match Bootstrap execution."""

    anchored_fields: tuple[BootstrapAnchorField, ...]
    summary_note: str | None
    model: str
    latency_seconds: float
    input_tokens: int
    output_tokens: int


def extract_json_object(raw_text: str) -> dict[str, Any]:
    """Extract a JSON object from raw or markdown-fenced model output."""
    cleaned = raw_text.strip()
    if not cleaned:
        raise ValueError("Match bootstrap returned empty output.")

    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, re.DOTALL)
    candidate_text = fence_match.group(1) if fence_match is not None else cleaned
    try:
        parsed = json.loads(candidate_text)
    except json.JSONDecodeError:
        first_brace = candidate_text.find("{")
        last_brace = candidate_text.rfind("}")
        if first_brace == -1 or last_brace <= first_brace:
            raise ValueError("Match bootstrap output did not contain a JSON object.") from None
        parsed = json.loads(candidate_text[first_brace : last_brace + 1])

    if not isinstance(parsed, dict):
        raise ValueError("Match bootstrap payload must be a JSON object.")
    return parsed


def _build_bootstrap_user_text(
    *,
    profile: GameProfile,
    match_state: MatchState,
    now_monotonic: float | None = None,
) -> str:
    sections: list[str] = [f"当前游戏档案：`{profile.game_slug}`"]
    if profile.wiki_markdown:
        sections.append(
            f"## 游戏静态知识参考\n{profile.wiki_markdown[:_MAX_BOOTSTRAP_WIKI_CHARS]}"
        )
    sections.append(f"## 状态模板参考\n{profile.state_template_markdown}")
    if match_state.structured_fields or match_state.notes_markdown:
        sections.append(
            match_state.render_context_markdown(now_monotonic=now_monotonic).strip()
        )
    sections.append(
        "请仔细核对这张高清实时截图，提取本局长期不变的核心锚点事实，以严格 JSON 格式返回。"
    )
    return "\n\n".join(sections)


def parse_bootstrap_payload(payload: Mapping[str, Any]) -> tuple[tuple[BootstrapAnchorField, ...], str | None]:
    """Validate and normalize raw JSON bootstrap output into ``BootstrapAnchorField`` items."""
    raw_fields = payload.get("anchored_fields")
    if not isinstance(raw_fields, list):
        raw_fields = []

    parsed_fields: list[BootstrapAnchorField] = []
    seen_field_names: set[str] = set()
    for entry in raw_fields:
        if len(parsed_fields) >= _MAX_ANCHOR_FIELDS:
            break
        if not isinstance(entry, Mapping):
            continue

        raw_name = str(entry.get("field_name", "")).strip()
        normalized_name = re.sub(r"[^a-zA-Z0-9_]+", "_", raw_name).strip("_").lower()
        if not normalized_name or normalized_name in seen_field_names:
            continue

        raw_value = entry.get("value")
        if raw_value is None:
            continue
        cleaned_value = str(raw_value).strip()
        if not cleaned_value:
            continue

        raw_label = str(entry.get("label", "")).strip() or normalized_name
        raw_confidence = entry.get("confidence", 0.0)
        if isinstance(raw_confidence, bool):
            continue
        try:
            confidence = float(raw_confidence)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(confidence):
            continue
        clamped_confidence = max(0.0, min(1.0, confidence))

        seen_field_names.add(normalized_name)
        parsed_fields.append(
            BootstrapAnchorField(
                field_name=normalized_name,
                label=raw_label,
                value=cleaned_value,
                confidence=clamped_confidence,
            )
        )

    raw_summary = payload.get("summary_note")
    summary_note = (
        raw_summary.strip()
        if isinstance(raw_summary, str) and raw_summary.strip()
        else None
    )
    return tuple(parsed_fields), summary_note


async def run_match_bootstrap(
    *,
    profile: GameProfile,
    match_state: MatchState,
    jpeg_bytes: bytes,
    model_engine: Engine,
    now_monotonic: float | None = None,
) -> MatchBootstrapResult:
    """Invoke the ``strong`` model tier to extract durable match anchors."""
    request = EngineRequest(
        instructions=MATCH_BOOTSTRAP_SYSTEM_PROMPT,
        text=_build_bootstrap_user_text(
            profile=profile,
            match_state=match_state,
            now_monotonic=now_monotonic,
        ),
        images=[jpeg_bytes],
        mime_type="image/jpeg",
        tier="strong",
    )
    started_monotonic = time.perf_counter()
    if isinstance(model_engine, StructuredJsonCapable):
        reply_result = await model_engine.generate_json(
            request,
            response_json_schema=MATCH_BOOTSTRAP_JSON_SCHEMA,
        )
    else:
        reply_result = await collect_stream(model_engine.stream(request))

    payload = extract_json_object(reply_result.text)
    anchored_fields, summary_note = parse_bootstrap_payload(payload)
    latency_seconds = max(0.0, time.perf_counter() - started_monotonic)
    return MatchBootstrapResult(
        anchored_fields=anchored_fields,
        summary_note=summary_note,
        model=reply_result.model,
        latency_seconds=latency_seconds,
        input_tokens=reply_result.input_tokens,
        output_tokens=reply_result.output_tokens,
    )


__all__ = [
    "BootstrapAnchorField",
    "MATCH_BOOTSTRAP_JSON_SCHEMA",
    "MATCH_BOOTSTRAP_SYSTEM_PROMPT",
    "MatchBootstrapResult",
    "extract_json_object",
    "parse_bootstrap_payload",
    "run_match_bootstrap",
]
