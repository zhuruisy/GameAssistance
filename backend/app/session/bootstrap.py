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

from app.config import AppLanguage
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
        "match_phase": {
            "type": "string",
            "enum": ["draft_or_pregame", "in_game"],
        },
        "is_final_in_game_roster": {"type": "boolean"},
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
    "required": ["is_final_in_game_roster", "anchored_fields"],
}

MATCH_BOOTSTRAP_SYSTEM_PROMPT = (
    "你是游戏陪玩助手的开局建档分析器（Match Bootstrap）。你的任务是只看当前这张高清对局截图，"
    "先判断当前画面处于**选人/BP/准备加载阶段**还是**已正式进入对局地图/实战画面**，"
    "并提取 1 到 6 个在本局/本回合内**长期不变的关键锚点事实**，供后续轻量陪玩模型作为不可覆盖的真值参考，"
    "彻底杜绝“把队友认成敌人”或“切视角认错主角”的幻觉。\n"
    "两阶段判定规则（非常重要）：\n"
    "- 若画面仍在英雄选择（Hero Pick / Ban-Draft）、BP 面板、准备倒计时或加载界面，双方最终英雄尚未全部敲定或尚未进入实战地图：\n"
    "  务必设置 `match_phase = \"draft_or_pregame\"` 且 `is_final_in_game_roster = false`（此时只写当前确定看到的阵营/位置/禁选，不要把“尚未选定”当最终阵容锁死）。\n"
    "- 若画面已正式进入对局地图/战场/商店/战斗画面，且最终主角与阵容已锁定：\n"
    "  设置 `match_phase = \"in_game\"` 且 `is_final_in_game_roster = true`。\n"
    "按游戏类型自动选择最合适的字段（绝不硬编码不相关字段）：\n"
    "- MOBA / 团队竞技（如 Dota 2、LoL）：优先核对屏幕顶部 5v5 头像栏和底部中央主角头像/血条颜色，"
    "提取 `player_identity`（玩家操控英雄 + 阵营 + 血条颜色，如“幽鬼（天辉，绿血条）”）、"
    "`allied_roster`（己方 5 名英雄完整名单）、`enemy_roster`（敌方 5 名英雄完整名单）。\n"
    "- 战术射击（如 CS2、Valorant）：提取 `map_or_mode`（地图/模式）、`team_side`（进攻方/防守方或 CT/T）。\n"
    "- 卡牌/肉鸽/策略（如 The Bazaar、杀戮尖塔）：提取 `player_character`（所选角色/英雄）、`match_mode`（模式或开局方向）。\n"
    "- 单机动作/RPG/冒险/沙盒/其他游戏（如黑神话、艾尔登法环、空洞骑士）：仅在画面清晰出现角色/章节/区域或核心流派信息时提取 1 到 2 项；"
    "若已正式进入实战画面但屏幕上确实没有任何长期固定的文字/阵容锚点，仍应设置 `match_phase = \"in_game\"` 与 `is_final_in_game_roster = true`，并返回空数组 `anchored_fields: []`（绝不硬编）。\n"
    "严格要求：\n"
    "1. 只写清晰可见且高度确定的信息；看不清的英雄或图标用“未知”或降低 `confidence`（0.0 到 1.0），绝不瞎猜。\n"
    "2. 绝不提取会每秒跳动的瞬时数字（不要写比赛秒表、实时金币、血蓝数值、补刀、KDA 或 FPS/Ping）。\n"
    "3. `field_name` 使用简洁英文 snake_case，`label` 使用简洁中文标题，`value` 使用精炼单行中文文本。\n"
    "4. 只输出严格 JSON 对象，包含 `match_phase`、`is_final_in_game_roster`、`anchored_fields` 数组和可选的 `summary_note` 字符串。"
)


MATCH_BOOTSTRAP_SYSTEM_PROMPT_EN = (
    "You are the Match Bootstrap analyzer for a game companion. Inspect only the attached high-res live screenshot: "
    "first determine whether the game is still in **draft/hero-pick/pregame loading** or **actively inside the live match**, "
    "then extract 1 to 6 **durable match-level anchor facts** so fast companion models never confuse allies with enemies or lose track of the player's hero.\n"
    "Two-phase rule (critical):\n"
    "- If the screen is still in Hero Pick / Ban-Draft, loadout prep, countdown, or loading and final rosters are not locked in the live match:\n"
    "  set `match_phase = \"draft_or_pregame\"` and `is_final_in_game_roster = false` (record only clearly visible side/role/picks without locking undecided slots).\n"
    "- If the screen is actively inside the live match/battlefield/shop with final character and rosters locked:\n"
    "  set `match_phase = \"in_game\"` and `is_final_in_game_roster = true`.\n"
    "Choose only fields relevant to the game genre:\n"
    "- MOBA / Team Arena (Dota 2, LoL): cross-check the top 5v5 portrait bar and bottom-center hero portrait/health bar color to extract "
    "`player_identity` (hero + side + health-bar color, e.g. 'Spectre (Radiant, green bar)'), `allied_roster`, and `enemy_roster`.\n"
    "- Tactical Shooters (CS2, Valorant): extract `map_or_mode` and `team_side`.\n"
    "- Card / Roguelike / Strategy (The Bazaar, Slay the Spire): extract `player_character` and `match_mode`.\n"
    "- Single-player Action / RPG / Adventure: extract 1–2 fields only when clear character/area/build anchors appear; if none appear in live gameplay, "
    "still set `match_phase = \"in_game\"`, `is_final_in_game_roster = true`, and `anchored_fields: []`.\n"
    "Strict rules:\n"
    "1. Only write clearly visible, high-certainty facts; mark unclear icons as 'Unknown' or lower `confidence` (0.0 to 1.0) instead of guessing.\n"
    "2. Never extract volatile numbers (no match clock, live gold, HP/mana, CS, KDA, or FPS/Ping).\n"
    "3. Use short snake_case English `field_name`, concise English `label`, and concise single-line English `value`.\n"
    "4. Output a strict JSON object with `match_phase`, `is_final_in_game_roster`, `anchored_fields`, and optional `summary_note`."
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
    is_final_in_game_roster: bool = True
    match_phase: str = "in_game"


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
    language: AppLanguage = "zh-CN",
) -> str:
    is_english = language == "en"
    sections: list[str] = [
        f"Active game profile: `{profile.game_slug}`"
        if is_english
        else f"当前游戏档案：`{profile.game_slug}`"
    ]
    if profile.wiki_markdown:
        heading = "## Static Game Knowledge" if is_english else "## 游戏静态知识参考"
        sections.append(f"{heading}\n{profile.wiki_markdown[:_MAX_BOOTSTRAP_WIKI_CHARS]}")
    template_heading = "## State Template Reference" if is_english else "## 状态模板参考"
    sections.append(f"{template_heading}\n{profile.state_template_markdown}")
    if match_state.structured_fields or match_state.notes_markdown:
        sections.append(
            match_state.render_context_markdown(now_monotonic=now_monotonic).strip()
        )
    sections.append(
        "Inspect this live high-res screenshot carefully and extract durable match anchors as strict JSON."
        if is_english
        else "请仔细核对这张高清实时截图，提取本局长期不变的核心锚点事实，以严格 JSON 格式返回。"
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


def parse_bootstrap_phase(payload: Mapping[str, Any]) -> tuple[bool, str]:
    """Resolve ``(is_final_in_game_roster, match_phase)`` from a raw bootstrap JSON dict."""
    raw_phase = payload.get("match_phase")
    normalized_phase = (
        raw_phase.strip().lower()
        if isinstance(raw_phase, str) and raw_phase.strip()
        else ""
    )
    raw_final = payload.get("is_final_in_game_roster")
    if isinstance(raw_final, bool):
        is_final = raw_final
    elif normalized_phase == "draft_or_pregame":
        is_final = False
    else:
        is_final = True

    if normalized_phase in ("draft_or_pregame", "in_game"):
        match_phase = normalized_phase
    else:
        match_phase = "in_game" if is_final else "draft_or_pregame"

    # Keep phase and boolean consistent if draft_or_pregame was explicitly stated.
    if match_phase == "draft_or_pregame":
        is_final = False
    return is_final, match_phase


async def run_match_bootstrap(
    *,
    profile: GameProfile,
    match_state: MatchState,
    jpeg_bytes: bytes,
    model_engine: Engine,
    now_monotonic: float | None = None,
    language: AppLanguage = "zh-CN",
) -> MatchBootstrapResult:
    """Invoke the ``strong`` model tier to extract durable match anchors."""
    instructions = (
        MATCH_BOOTSTRAP_SYSTEM_PROMPT_EN
        if language == "en"
        else MATCH_BOOTSTRAP_SYSTEM_PROMPT
    )
    request = EngineRequest(
        instructions=instructions,
        text=_build_bootstrap_user_text(
            profile=profile,
            match_state=match_state,
            now_monotonic=now_monotonic,
            language=language,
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
    is_final_in_game_roster, match_phase = parse_bootstrap_phase(payload)
    latency_seconds = max(0.0, time.perf_counter() - started_monotonic)
    return MatchBootstrapResult(
        anchored_fields=anchored_fields,
        summary_note=summary_note,
        model=reply_result.model,
        latency_seconds=latency_seconds,
        input_tokens=reply_result.input_tokens,
        output_tokens=reply_result.output_tokens,
        is_final_in_game_roster=is_final_in_game_roster,
        match_phase=match_phase,
    )


__all__ = [
    "BootstrapAnchorField",
    "MATCH_BOOTSTRAP_JSON_SCHEMA",
    "MATCH_BOOTSTRAP_SYSTEM_PROMPT",
    "MATCH_BOOTSTRAP_SYSTEM_PROMPT_EN",
    "MatchBootstrapResult",
    "extract_json_object",
    "parse_bootstrap_payload",
    "parse_bootstrap_phase",
    "run_match_bootstrap",
]
