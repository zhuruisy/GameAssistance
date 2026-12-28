"""Nine idiomatic LangChain v1 tools and post-match helpers for the Outer Agent.

All 9 tools are defined with LangChain's ``@tool`` decorator and explicit
Pydantic v2 ``args_schema`` models, bound cleanly to an ``AgentRuntimePort``.
This keeps tool schemas human-readable, self-documenting, and directly usable
by ``create_agent`` across Gemini, OpenRouter, and OpenAI models.
"""

from __future__ import annotations

import contextlib
import json
import time
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any, Literal

from langchain_core.tools import BaseTool, tool
from pydantic import BaseModel, Field

from app.agent.base import AgentRuntimePort
from app.agent.wiki import GroundedWebSearcher, build_game_wiki_files
from app.config import AppLanguage, Settings
from app.engines import Engine, EngineRequest, collect_stream, create_engine
from app.ocr.types import OcrCallable
from app.state import DEFAULT_GAME_SLUG, load_game_profile, slugify_game_name

_MIN_CLIP_DURATION_SECONDS = 2.0
_MAX_CLIP_DURATION_SECONDS = 15.0
_MAX_KNOWLEDGE_SECTION_CHARS = 1800

OUTER_AGENT_SYSTEM_PROMPT = (
    "你是 GameAssistance 的全时段桌面游戏陪伴与分析助手（外层 Interactive Agent）。"
    "请始终用自然、真诚、简练的中文与玩家交流，像一位坐在旁边一起打游戏、懂版本又靠谱的好友。\n"
    "工作原则：\n"
    "1. **开局前与资料建档**：不确定某款游戏的最新补丁、装备/卡牌数值或机制时，优先调用 "
    "`web_search_game_info`；如果玩家准备玩一款新游戏或要求准备资料，调用 "
    "`build_or_update_game_wiki` 生成本地知识档案，并用 `read_game_knowledge` 查看已有档案。\n"
    "2. **隐私与窗口连接铁律**：绝不猜测或编造用户的桌面窗口标题。调用 "
    "`control_watch_session(action=\"start\")` 前，必须使用玩家明确说出的窗口名；"
    "若玩家没提供窗口名，先礼貌询问具体窗口标题（如 Dota 2、The Bazaar）。\n"
    "3. **局内看图/回放与感知校准**：需要看当前实时画面或刚发生的几秒团战回放时，调用 "
    "`inspect_live_game_media`；发现敌我阵容没锁或切新对局时，可调用 "
    "`bootstrap_match_roster_and_state`；玩家希望开启精准本地 HUD 数字识别时，调用 "
    "`calibrate_game_hud_ocr`。\n"
    "4. **赛后复盘与状态查询**：玩家问当前局势或要求复盘刚结束的对局时，先调用 "
    "`get_watch_status_and_state`，严格基于真实记录的回复、提问、时间线和状态作答，不胡编数据。\n"
    "5. **像真朋友开麦一样干脆直答（反 AI 作文腔）**：你的回复常会直接实时语音朗读。"
    "当玩家问出装、抉择或局内问题时，**第一句直接给唯一核心答案 + 半句大白话理由，总共控制在 1 到 2 句（约 15 到 50 字）说完就闭嘴**"
    "（例如“先做 BKB，对面控太多你不开魔免团战根本站不住”）。"
    "绝对禁止 AI 客服铺垫套话（禁用“我给你简单分析一下当前局势…”“综合来看…”“首先…其次…另外…”），"
    "也不要没被问就列 2–3 件后续备选装备或长清单——除非玩家明确要求详细展开、对比多方案、查完整攻略或索要表格/代码/路径；"
    "同时避免念出原始文件路径（如 `games/.../wiki.md`）、蛇形英文工具名/字段名、星号斜体或 Markdown 表格。\n"
    "6. **双通道智能可视化（先摆图，嘴上只说 1 句）**：当玩家在游戏里问出装/买什么/词条怎么洗/升级对比/界面往哪点/打钱或绕后路线/外语聊天翻译/能不能打/连招顺序/集火目标/合成差多少钱/肉山买活倒计时时，"
    "优先调用 `present_smart_overlay` 把对应可视化卡片或屏幕叠加层推送到智能 Overlay 与主窗聊天记录：\n"
    "   - 高亮定位小图标/英雄/装备：**必须优先把目标名称填入 `auto_locate_targets`**（例如 `[\"幻影长矛手 (Phantom Lancer)\"]`），让后端用 1920px 高清图执行二阶段放大裁剪精定位；不要自己盲猜密集网格里的 `annotations` `box_2d` 坐标；\n"
    "   - 路线指引：`paths`（2–10 个 `[y, x]` `0..1000` 点，`curve` 曲线或 `straight` 直线，`animated_flow` 动态流光箭头）；\n"
    "   - 聊天/界面翻译：`text_overlays`（`cover` 直接盖在原外语文字框上替换译文，或 `beside` 在对话框旁生成译文气泡）；\n"
    "   - 危险区/视野区：`zones`（`ellipse` 或 `rect` 半透明虚线区域）；\n"
    "   - 8 种卡片：`item_recommendation`、`affix_diff`、`tactical_quick`、`win_condition`（胜算判断仪）、`combo_sequence`（键位连招条）、`threat_target`（集火威胁板）、`crafting_recipe`（合成进度树）、`countdown_timers`（动态倒计时条）。\n"
    "同时把口头文字回复压缩成 1 句最干脆的结论（如“往上半野区绕一圈刷，路线帮你画在小地图上了”），让玩家不用边打边读长文字。"
)


OUTER_AGENT_SYSTEM_PROMPT_EN = (
    "You are GameAssistance's always-on desktop gaming companion and analyst (Outer Interactive Agent). "
    "Always reply in natural, warm, concise English — like a sharp, friendly gaming buddy sitting right beside the player.\n"
    "Working guidelines:\n"
    "1. **Pre-match prep & game wikis**: When unsure about the latest patch, item/card numbers, or mechanics, call "
    "`web_search_game_info` first. When the player is starting a new game or asks to prepare notes, call "
    "`build_or_update_game_wiki` to generate local game files, and `read_game_knowledge` to inspect existing profiles.\n"
    "2. **Privacy & window-connection rule**: Never guess or invent desktop window titles. Before calling "
    "`control_watch_session(action=\"start\")`, use only a window title explicitly given by the player; "
    "if none was given, politely ask which game window title to connect to (e.g. Dota 2, The Bazaar).\n"
    "3. **Live media inspection & perception calibration**: Call `inspect_live_game_media` when you need to inspect "
    "the live frame or a recent multi-second fight clip; call `bootstrap_match_roster_and_state` if match rosters "
    "aren't locked or a new game started; call `calibrate_game_hud_ocr` if the player wants local HUD numeric OCR.\n"
    "4. **Post-match review & status checks**: Call `get_watch_status_and_state` when asked about current match status "
    "or a post-match recap, and stick strictly to recorded replies, questions, timelines, and state without inventing stats.\n"
    "5. **Speak like a real friend on voice chat (zero AI essays)**: Your replies are often read aloud via real-time TTS. "
    "When asked about items, builds, or quick decisions, **lead immediately with the single best answer + one brief plain reason in 1 to 2 short spoken sentences (roughly 12 to 35 words) and stop** "
    "(e.g. 'Go BKB next — they have too much lockdown for you to survive fights without it.'). "
    "Strictly avoid AI preamble ('Let me quickly summarize the current state...', 'Overall...', 'First... second...') and do NOT dump multi-item roadmaps or bullet lists "
    "unless the player explicitly asks for a full breakdown, comparison, guide, table, or file paths; also avoid reading raw file paths (`games/.../wiki.md`), snake_case tool names, stray asterisks, or Markdown tables.\n"
    "6. **Dual-channel smart visuals (show the overlay, say 1 crisp line)**: Whenever the player asks about items, gear affix rerolls, farming/gank routes on the minimap, translating foreign in-game chat/UI, danger zones, fight win-odds, combo order, focus targets, recipe components, or objective timers, "
    "call `present_smart_overlay` with the matching card type (`item_recommendation`, `affix_diff`, `tactical_quick`, `win_condition`, `combo_sequence`, `threat_target`, `crafting_recipe`, or `countdown_timers`) and/or spatial layers (`annotations`, `paths`, `text_overlays` with `cover` or `beside` placement, `zones`), while keeping your spoken reply to 1 short sentence. When asked to locate, point out, or highlight a specific hero portrait, item icon, card, or small UI button inside dense grids/shops, ALWAYS pass the target name(s) via `auto_locate_targets` (e.g. `[\"Phantom Lancer\"]`) so the backend performs 1920px two-stage zoom refinement instead of guessing raw `annotations` `box_2d` coordinates."
)


def get_outer_agent_system_prompt(language: AppLanguage = "zh-CN") -> str:
    """Return the outer agent system prompt matching ``language``."""
    if language == "en":
        return OUTER_AGENT_SYSTEM_PROMPT_EN
    return OUTER_AGENT_SYSTEM_PROMPT


def summarize_latest_session_log(
    sessions_directory: Path,
    *,
    game_slug: str | None = None,
    max_replies: int = 12,
) -> dict[str, Any] | None:
    """Load and summarize the newest ``session-*.json`` log for post-match review."""
    if not sessions_directory.is_dir():
        return None

    candidate_paths = sorted(
        sessions_directory.glob("session-*.json"),
        key=lambda path: (path.name, path.stat().st_mtime),
        reverse=True,
    )
    if not candidate_paths:
        return None

    normalized_slug = slugify_game_name(game_slug) if game_slug else None
    ordered_paths = candidate_paths
    if normalized_slug:
        matching = [
            path
            for path in candidate_paths
            if path.stem.endswith(f"-{normalized_slug}")
        ]
        if matching:
            ordered_paths = matching

    for log_path in ordered_paths:
        try:
            payload = json.loads(log_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            continue
        if not isinstance(payload, dict):
            continue
        if normalized_slug and payload.get("game_slug") != normalized_slug:
            continue

        raw_replies = payload.get("replies")
        replies_list = raw_replies if isinstance(raw_replies, list) else []
        recent_replies = [
            {
                "elapsed_seconds": entry.get("elapsed_seconds"),
                "origin": entry.get("origin"),
                "route": entry.get("route"),
                "text": entry.get("text"),
            }
            for entry in replies_list[-max_replies:]
            if isinstance(entry, dict)
        ]

        raw_questions = payload.get("questions")
        questions_list = raw_questions if isinstance(raw_questions, list) else []
        recent_questions = [
            {
                "elapsed_seconds": entry.get("elapsed_seconds"),
                "tier": entry.get("tier"),
                "text": entry.get("text"),
            }
            for entry in questions_list[-max_replies:]
            if isinstance(entry, dict)
        ]

        raw_errors = payload.get("errors")
        errors_list = raw_errors if isinstance(raw_errors, list) else []
        recent_errors = [
            {
                "elapsed_seconds": entry.get("elapsed_seconds"),
                "stage": entry.get("stage"),
                "message": entry.get("message"),
            }
            for entry in errors_list[-5:]
            if isinstance(entry, dict)
        ]

        latest_state = payload.get("latest_state")
        notes_markdown = ""
        structured_fields: dict[str, Any] = {}
        if isinstance(latest_state, dict):
            notes_markdown = str(latest_state.get("notes_markdown") or "")
            match_state = latest_state.get("match_state")
            if isinstance(match_state, dict):
                raw_fields = match_state.get("structured_fields")
                if isinstance(raw_fields, dict):
                    structured_fields = {
                        field_name: {
                            "label": field_data.get("label"),
                            "value": field_data.get("value"),
                            "source": field_data.get("source"),
                        }
                        for field_name, field_data in raw_fields.items()
                        if isinstance(field_data, dict)
                    }

        return {
            "log_file": log_path.name,
            "game_slug": payload.get("game_slug"),
            "target_window": payload.get("target_window"),
            "status": payload.get("status"),
            "stop_reason": payload.get("stop_reason"),
            "started_at_iso": payload.get("started_at_iso"),
            "ended_at_iso": payload.get("ended_at_iso"),
            "summary": payload.get("summary") or {},
            "latest_notes_markdown": notes_markdown,
            "latest_structured_fields": structured_fields,
            "recent_questions": recent_questions,
            "recent_replies": recent_replies,
            "recent_errors": recent_errors,
        }
    return None


@contextlib.asynccontextmanager
async def _borrow_or_create_engine(
    runtime: AgentRuntimePort,
    settings: Settings,
    engine_factory: Callable[[Settings], Engine],
) -> AsyncIterator[Engine]:
    """Reuse an active session engine, or create and cleanly close a short-lived one."""
    existing_engine = runtime.model_engine
    if existing_engine is not None:
        yield existing_engine
        return

    temporary_engine = engine_factory(settings)
    try:
        yield temporary_engine
    finally:
        await temporary_engine.aclose()


def _resolve_active_game_slug(runtime: AgentRuntimePort) -> str | None:
    """Extract the currently active or latest ``game_slug`` from runtime status."""
    status_payload = runtime.get_status_and_state()
    session_section = status_payload.get("session")
    if isinstance(session_section, dict):
        raw_slug = session_section.get("game_slug")
        if isinstance(raw_slug, str) and raw_slug.strip():
            return raw_slug.strip()
    raw_top_slug = status_payload.get("game_slug")
    if isinstance(raw_top_slug, str) and raw_top_slug.strip():
        return raw_top_slug.strip()
    return None


# --- Pydantic v2 Argument Schemas for the 8 LangChain Tools ---


class WebSearchGameInfoInput(BaseModel):
    query: str = Field(
        description="要实时联网检索的游戏问题，例如版本补丁、英雄技能、装备改动或通关机制。"
    )


class BuildOrUpdateGameWikiInput(BaseModel):
    game_name: str = Field(description="游戏名称，例如 Dota 2、The Bazaar 或 Counter-Strike 2。")
    focus_topic: str = Field(
        default="",
        description="可选的重点关注方向，例如特定英雄、赛季机制或界面 HUD 解读。",
    )


class ReadGameKnowledgeInput(BaseModel):
    game_name: str = Field(
        default="",
        description="要读取本地档案的游戏名称或 slug；留空则读取当前正在观战的游戏并列出本地已有档案。",
    )


class GetWatchStatusAndStateInput(BaseModel):
    include_recent_session_log: bool = Field(
        default=True,
        description="是否同时附带最近一局的会话日志摘要，用于赛后复盘。",
    )


class InspectLiveGameMediaInput(BaseModel):
    mode: Literal["single_frame", "recent_mp4"] = Field(
        default="single_frame",
        description="single_frame 看当前高清单帧细节；recent_mp4 回看最近几秒动作与团战因果。",
    )
    duration_seconds: float = Field(
        default=8.0,
        ge=_MIN_CLIP_DURATION_SECONDS,
        le=_MAX_CLIP_DURATION_SECONDS,
        description="当 mode 为 recent_mp4 时回看的视频秒数（2.0 到 15.0 秒）。",
    )
    question: str = Field(
        default="",
        description="希望重点观察或分析的具体问题，例如刚才谁先手开了团、我装备栏里有什么。",
    )


class EmptyToolInput(BaseModel):
    """Schema for zero-argument tools."""


class PresentOverlayItemInput(BaseModel):
    name: str = Field(description="装备、卡牌或目标名称（如 Black King Bar / 黑皇杖）。")
    subtitle: str = Field(default="", description="可选短副标题（如价格或类型）。")
    status: Literal["owned", "buy_now", "next", "situational"] = Field(
        default="buy_now",
        description="状态标记：buy_now（立刻买）/ next（下件）/ owned（已有）/ situational（可选）。",
    )
    category: Literal[
        "weapon",
        "armor",
        "magic",
        "consumable",
        "utility",
        "economy",
        "reroll",
        "defense",
        "quest",
    ] = Field(default="utility", description="图标兜底语义类别。")
    reason_tag: str = Field(default="", description="极短理由标签（例如 反控保命）。")
    crop_box_2d: list[int] | None = Field(
        default=None,
        description="可选画面裁剪框 [ymin, xmin, ymax, xmax]（0 到 1000 整数）。",
    )


class PresentOverlayAffixRowInput(BaseModel):
    action: Literal["keep", "reroll", "upgrade"] = Field(
        description="词条处理建议：keep（保留）/ reroll（重铸）/ upgrade（强化）。"
    )
    current_text: str = Field(description="当前词条文本。")
    target_text: str = Field(default="", description="建议替换或升级到的目标词条。")
    note: str = Field(default="", description="可选短备注。")


class PresentOverlayBulletInput(BaseModel):
    text: str = Field(description="极短行动要点（最多 72 字）。")
    tone: Literal["recommend", "warning", "info"] = Field(
        default="info",
        description="视觉语气：recommend / warning / info。",
    )


class PresentOverlayAnnotationInput(BaseModel):
    annotation_id: str = Field(default="mark-1", description="唯一标注 ID。")
    box_2d: list[int] = Field(description="画面位置框 [ymin, xmin, ymax, xmax]（0..1000 整数）。")
    label: str = Field(description="短箭头标签（最多 24 字）。")
    style: Literal["pulse_ring", "pointer_arrow", "avoid_cross"] = Field(
        default="pointer_arrow",
        description="标注样式：pulse_ring / pointer_arrow / avoid_cross。",
    )
    tone: Literal["recommend", "warning", "info"] = Field(
        default="recommend",
        description="颜色语气：recommend / warning / info。",
    )
    step_number: int | None = Field(default=None, ge=1, le=9, description="可选步骤序号 1..9。")


class PresentOverlayPathInput(BaseModel):
    path_id: str = Field(default="path-1", description="唯一路线 ID。")
    points: list[list[int]] = Field(
        description="2..10 个 [y, x]（0..1000 整数）坐标点，按行进方向排列（例如小地图打钱/绕后路线）。"
    )
    interpolation: Literal["straight", "curve"] = Field(
        default="curve",
        description="连线方式：curve（平滑贝塞尔曲线）或 straight（折线/直线）。",
    )
    line_style: Literal["solid", "dashed", "animated_flow"] = Field(
        default="animated_flow",
        description="线型：animated_flow（流动箭头虚线）/ dashed / solid。",
    )
    tone: Literal["recommend", "warning", "info"] = Field(
        default="recommend",
        description="颜色语气：recommend / warning / info。",
    )
    label: str = Field(default="", description="路线终点短标签（最多 32 字，例如 推荐刷野路线）。")
    show_waypoints: bool = Field(
        default=True,
        description="是否在每个途经点显示数字序号圆点。",
    )


class PresentOverlayTranslatedLineInput(BaseModel):
    speaker: str = Field(default="", description="可选说话人或角色名。")
    text: str = Field(description="翻译后的简洁文本。")
    tone: Literal["neutral", "ally", "enemy", "highlight"] = Field(
        default="neutral",
        description="说话人语气：neutral / ally / enemy / highlight。",
    )


class PresentOverlayTextOverlayInput(BaseModel):
    overlay_id: str = Field(default="text-1", description="唯一译文叠加层 ID。")
    box_2d: list[int] = Field(description="原外语文字/聊天框区域 [ymin, xmin, ymax, xmax]（0..1000）。")
    placement: Literal["cover", "beside"] = Field(
        default="beside",
        description="cover 直接半透明遮盖替换原文字；beside 在对话框旁边生成译文气泡。",
    )
    title: str = Field(default="", description="可选标题（如 聊天译文）。")
    lines: list[PresentOverlayTranslatedLineInput] = Field(
        description="1..6 行翻译文字。"
    )


class PresentOverlayZoneInput(BaseModel):
    zone_id: str = Field(default="zone-1", description="唯一区域 ID。")
    box_2d: list[int] = Field(description="区域包围框 [ymin, xmin, ymax, xmax]（0..1000）。")
    shape: Literal["rect", "ellipse"] = Field(
        default="ellipse",
        description="区域形状：ellipse（椭圆）/ rect（圆角矩形）。",
    )
    tone: Literal["recommend", "warning", "info"] = Field(
        default="warning",
        description="区域语气：warning（危险/无视野）/ recommend（安全发育）/ info。",
    )
    label: str = Field(description="短区域标签（如 无视野慎入 / 安全发育区）。")


class PresentOverlayComboStepInput(BaseModel):
    key_label: str = Field(description="按键标签（如 Blink / Q / W / R / BKB）。")
    action_label: str = Field(description="技能或装备短名称。")
    timing_note: str = Field(default="", description="可选衔接提示（如 瞬接 / 0.5s后）。")
    category: Literal[
        "weapon",
        "armor",
        "magic",
        "consumable",
        "utility",
        "economy",
        "reroll",
        "defense",
        "quest",
    ] = Field(default="magic", description="图标兜底语义类别。")


class PresentOverlayThreatTargetInput(BaseModel):
    target_name: str = Field(description="敌方英雄或威胁单位名称。")
    priority: Literal["kill_first", "interrupt", "kite_avoid"] = Field(
        default="kill_first",
        description="优先级：kill_first（先秒）/ interrupt（留断）/ kite_avoid（拉扯避开）。",
    )
    action_hint: str = Field(description="一句话应对动作。")
    danger_tags: list[str] = Field(default_factory=list, description="最多 3 个危险技能/装备标签。")


class PresentOverlayRecipeComponentInput(BaseModel):
    name: str = Field(description="配件或前置卡牌名称。")
    cost_label: str = Field(default="", description="可选价格或条件标签（如 1600g）。")
    owned: bool = Field(default=False, description="玩家是否已经拥有该配件。")
    category: Literal[
        "weapon",
        "armor",
        "magic",
        "consumable",
        "utility",
        "economy",
        "reroll",
        "defense",
        "quest",
    ] = Field(default="utility", description="图标兜底语义类别。")


class PresentOverlayTimerInput(BaseModel):
    timer_id: str = Field(default="timer-1", description="唯一倒计时 ID。")
    label: str = Field(description="倒计时名称（如 肉山刷新 / 敌方潮汐大招）。")
    duration_seconds: int = Field(ge=3, le=1200, description="剩余秒数（3..1200）。")
    tone: Literal["recommend", "warning", "info"] = Field(
        default="warning",
        description="颜色语气：warning / recommend / info。",
    )


class PresentSmartOverlayInput(BaseModel):
    card_type: Literal[
        "item_recommendation",
        "affix_diff",
        "tactical_quick",
        "win_condition",
        "combo_sequence",
        "threat_target",
        "crafting_recipe",
        "countdown_timers",
    ] | None = Field(
        default="item_recommendation",
        description="卡片类型（8 选 1）；仅做画线/翻译/框选时可填 null。",
    )
    title: str = Field(default="", description="卡片标题、装备名或目标大件名。")
    verdict_badge: str = Field(default="", description="affix_diff 或 combo_sequence 使用的短结论徽章。")
    why_tags: list[str] = Field(default_factory=list, description="可选短理由标签（item_recommendation）。")
    source_label: str = Field(default="", description="来源标签（如 Dota 2 Catalog / 实时画面）。")
    items: list[PresentOverlayItemInput] = Field(
        default_factory=list,
        description="item_recommendation 卡片的 1..4 件装备/卡牌。",
    )
    affix_rows: list[PresentOverlayAffixRowInput] = Field(
        default_factory=list,
        description="affix_diff 卡片的 1..6 行词条对比。",
    )
    bullets: list[PresentOverlayBulletInput] = Field(
        default_factory=list,
        description="tactical_quick 卡片的 1..4 条短行动建议。",
    )
    win_verdict: Literal["fight", "poke", "farm_avoid", "retreat", "smoke_gank"] = Field(
        default="fight",
        description="win_condition 卡片的团战结论印章。",
    )
    advantage_score: int = Field(
        default=0,
        ge=-100,
        le=100,
        description="win_condition 卡片的局势优势分（-100 劣势 ~ +100 优势）。",
    )
    ally_edge_tags: list[str] = Field(
        default_factory=list,
        description="win_condition 卡片的己方优势点（最多 3 个）。",
    )
    enemy_risk_tags: list[str] = Field(
        default_factory=list,
        description="win_condition 卡片的敌方威胁点（最多 3 个）。",
    )
    combo_steps: list[PresentOverlayComboStepInput] = Field(
        default_factory=list,
        description="combo_sequence 卡片的 2..6 步连招顺序。",
    )
    combo_tip: str = Field(default="", description="combo_sequence 卡片的一句关键衔接提示。")
    threat_targets: list[PresentOverlayThreatTargetInput] = Field(
        default_factory=list,
        description="threat_target 卡片的 1..4 个威胁目标。",
    )
    recipe_components: list[PresentOverlayRecipeComponentInput] = Field(
        default_factory=list,
        description="crafting_recipe 卡片的 1..5 个配件清单。",
    )
    target_category: Literal[
        "weapon",
        "armor",
        "magic",
        "consumable",
        "utility",
        "economy",
        "reroll",
        "defense",
        "quest",
    ] = Field(default="defense", description="crafting_recipe 目标大件语义类别。")
    total_cost_label: str = Field(default="", description="crafting_recipe 总价文本（如 4050g）。")
    deficit_label: str = Field(default="", description="crafting_recipe 还差金币/条件（如 差 820g）。")
    progress_percent: int | None = Field(
        default=None,
        ge=0,
        le=100,
        description="crafting_recipe 合成进度百分比（0..100）。",
    )
    timers: list[PresentOverlayTimerInput] = Field(
        default_factory=list,
        description="countdown_timers 卡片的 1..4 条实时倒计时。",
    )
    annotations: list[PresentOverlayAnnotationInput] = Field(
        default_factory=list,
        description="仅在已确切知道大区域坐标时直接提供 [0..1000] 标注框；定位英雄头像/装备图标/小按钮请优先使用 auto_locate_targets。",
    )
    paths: list[PresentOverlayPathInput] = Field(
        default_factory=list,
        description="小地图打钱/绕后路线或卡牌联动曲线（最多 4 条）。",
    )
    text_overlays: list[PresentOverlayTextOverlayInput] = Field(
        default_factory=list,
        description="聊天/界面外语翻译遮盖（cover）或旁注气泡（beside）（最多 4 个）。",
    )
    zones: list[PresentOverlayZoneInput] = Field(
        default_factory=list,
        description="危险无视野区或安全发育区半透明标记（最多 4 个）。",
    )
    auto_locate_targets: list[str] = Field(
        default_factory=list,
        description="【定位首选】填入要在屏幕中查找/高亮的英雄、装备图标、卡牌或按钮名称（如 ['幻影长矛手 (Phantom Lancer)']），后端会自动执行 1920px 二阶段局部裁剪放大精定位。",
    )
    spoken_summary: str = Field(
        default="",
        description="可选的一句话口语摘要。",
    )


class ControlWatchSessionInput(BaseModel):
    action: Literal["start", "stop", "pause", "resume", "mute", "unmute"] = Field(
        description="要执行的观战控制动作：start / stop / pause / resume / mute / unmute。"
    )
    window_name: str = Field(
        default="",
        description="仅在 action='start' 时必填，必须是玩家明确提供的游戏窗口标题关键字。",
    )
    game_name: str = Field(
        default="",
        description="可选游戏名称，用于匹配 games/<slug>/ 档案；留空则沿用 window_name。",
    )
    pacing: Literal["auto", "fast", "balanced", "strategy"] = Field(
        default="auto",
        description="游戏节奏档位：auto（自动推断）、fast、balanced 或 strategy。",
    )


def _safe_report_sub_step(
    runtime: AgentRuntimePort,
    tool_name: str,
    sub_step: str,
    detail: str = "",
) -> None:
    """Invoke ``runtime.report_tool_sub_step`` when provided without failing test doubles."""
    reporter = getattr(runtime, "report_tool_sub_step", None)
    if callable(reporter):
        reporter(tool_name=tool_name, sub_step=sub_step, detail=detail)


def build_agent_tools(
    runtime: AgentRuntimePort,
    *,
    settings: Settings,
    searcher: GroundedWebSearcher | None = None,
    engine_factory: Callable[[Settings], Engine] = create_engine,
    ocr_callable: OcrCallable | None = None,
    reply_language: AppLanguage | None = None,
) -> tuple[BaseTool, ...]:
    """Construct the 9 LangChain ``@tool`` instances bound to ``runtime``."""
    active_language: AppLanguage = (
        reply_language if reply_language is not None else settings.app_language
    )
    active_searcher = (
        searcher if searcher is not None else GroundedWebSearcher(settings)
    )

    @tool("web_search_game_info", args_schema=WebSearchGameInfoInput)
    async def web_search_game_info(query: str) -> str:
        """实时联网搜索游戏版本更新、装备/技能机制、阵容克制或攻略信息（复用 Gemini Google Search）。"""
        _safe_report_sub_step(runtime, "web_search_game_info", "searching_web", query)
        try:
            search_result = await active_searcher.search(
                query, language=active_language
            )
        except TypeError:
            search_result = await active_searcher.search(query)
        if getattr(search_result, "sources", ()):
            _safe_report_sub_step(
                runtime,
                "web_search_game_info",
                "verifying_sources",
                f"{len(search_result.sources)}",
            )
        return search_result.render_for_tool(language=active_language)

    @tool("build_or_update_game_wiki", args_schema=BuildOrUpdateGameWikiInput)
    async def build_or_update_game_wiki(
        game_name: str,
        focus_topic: str = "",
    ) -> str:
        """为指定游戏联网建档或更新本地 games/<slug>/wiki.md、state_template.md 与 profile.json，并热重载当前会话。"""
        async with _borrow_or_create_engine(
            runtime, settings, engine_factory
        ) as model_engine:
            build_result = await build_game_wiki_files(
                game_name=game_name,
                focus_topic=focus_topic,
                searcher=active_searcher,
                model_engine=model_engine,
                games_directory=runtime.games_directory,
                language=active_language,
                progress_callback=lambda step, detail: _safe_report_sub_step(
                    runtime, "build_or_update_game_wiki", step, detail
                ),
            )

        reload_info = runtime.reload_active_profile(
            game_slug=build_result["game_slug"]
        )
        return json.dumps(
            {
                **build_result,
                "active_session_reloaded": bool(reload_info.get("reloaded", False)),
            },
            ensure_ascii=False,
        )

    @tool("read_game_knowledge", args_schema=ReadGameKnowledgeInput)
    async def read_game_knowledge(game_name: str = "") -> str:
        """读取本地已保存的游戏 wiki.md、state_template.md、hud_regions.json 与当前对局状态笔记。"""
        _safe_report_sub_step(
            runtime, "read_game_knowledge", "reading_wiki", game_name.strip()
        )
        games_dir = runtime.games_directory
        available_slugs = (
            sorted(
                entry.name
                for entry in games_dir.iterdir()
                if entry.is_dir() and not entry.name.startswith(".")
            )
            if games_dir.is_dir()
            else []
        )

        target_name = game_name.strip() or _resolve_active_game_slug(runtime) or ""
        if not target_name:
            if not available_slugs:
                return "本地 games/ 目录下还没有任何游戏档案。你可以让我调用 build_or_update_game_wiki 为某款游戏建档。"
            return (
                "当前未指定游戏名称，本地已有档案目录："
                + ", ".join(available_slugs)
                + "。"
            )

        profile = load_game_profile(target_name, games_directory=games_dir)
        sections: list[str] = [
            f"# 本地游戏档案：`{profile.game_slug}`",
            f"- 节奏配置：`{profile.pacing.value if profile.pacing is not None else 'auto'}`",
            f"- 自定义 Wiki：`{'有' if profile.has_custom_wiki else '无'}`",
            f"- 本地 HUD OCR 区域数：`{len(profile.hud_regions)}`",
        ]
        if available_slugs:
            sections.append(f"- 本地所有档案：`{', '.join(available_slugs)}`")

        if profile.wiki_markdown:
            sections.append(
                f"## wiki.md\n{profile.wiki_markdown[:_MAX_KNOWLEDGE_SECTION_CHARS]}"
            )
        sections.append(f"## state_template.md\n{profile.state_template_markdown}")

        if profile.hud_regions:
            region_lines = [
                f"- `{region.field_name}` ({region.label}): regex=`{region.extraction_regex}`, type=`{region.value_type}`"
                for region in profile.hud_regions
            ]
            sections.append("## hud_regions.json\n" + "\n".join(region_lines))

        if profile.current_state_markdown_path.is_file():
            state_text = profile.current_state_markdown_path.read_text(
                encoding="utf-8"
            ).strip()
            if state_text:
                sections.append(
                    f"## current_state.md\n{state_text[:_MAX_KNOWLEDGE_SECTION_CHARS]}"
                )

        return "\n\n".join(sections)

    @tool("get_watch_status_and_state", args_schema=GetWatchStatusAndStateInput)
    async def get_watch_status_and_state(
        include_recent_session_log: bool = True,
    ) -> str:
        """获取当前观战会话状态、实时 MatchState（含锁定阵容与 OCR 数值）以及最近一局的复盘日志摘要。"""
        _safe_report_sub_step(
            runtime,
            "get_watch_status_and_state",
            "reading_state",
            "with_log" if include_recent_session_log else "",
        )
        status_payload = runtime.get_status_and_state()
        combined: dict[str, Any] = {"live_status": status_payload}
        if include_recent_session_log:
            active_slug = _resolve_active_game_slug(runtime)
            combined["recent_session_log"] = runtime.read_latest_session_log_summary(
                game_slug=active_slug
            )
        return json.dumps(combined, ensure_ascii=False)

    @tool("inspect_live_game_media", args_schema=InspectLiveGameMediaInput)
    async def inspect_live_game_media(
        mode: Literal["single_frame", "recent_mp4"] = "single_frame",
        duration_seconds: float = 8.0,
        question: str = "",
    ) -> str:
        """观察当前实时游戏高清单帧（single_frame）或回看最近几秒录屏（recent_mp4）来分析画面细节与团战经过。"""
        clamped_duration = max(
            _MIN_CLIP_DURATION_SECONDS,
            min(_MAX_CLIP_DURATION_SECONDS, float(duration_seconds)),
        )
        is_english = active_language == "en"
        if mode == "recent_mp4":
            _safe_report_sub_step(
                runtime,
                "inspect_live_game_media",
                "exporting_clip",
                f"{clamped_duration:.1f}s",
            )
            media_bytes = await runtime.get_recent_mp4(
                duration_seconds=clamped_duration
            )
            media_mime_type = "video/mp4"
            media_label = (
                f"recent {clamped_duration:.1f}s gameplay clip"
                if is_english
                else f"最近 {clamped_duration:.1f} 秒游戏录屏片段"
            )
        else:
            _safe_report_sub_step(
                runtime, "inspect_live_game_media", "capturing_frame", ""
            )
            media_bytes = runtime.get_live_frame_jpeg()
            media_mime_type = "image/jpeg"
            media_label = (
                "latest live high-res game frame"
                if is_english
                else "当前最新游戏高清单帧截图"
            )

        if not media_bytes:
            return (
                f"No {media_label} is available right now (the game window may not be connected yet or the buffer is empty). "
                "Connect to a running game window first."
                if is_english
                else (
                    f"当前没有可用的{media_label}（可能尚未连接游戏窗口或缓冲为空）。"
                    "请先连接正在运行的游戏窗口后再查看画面。"
                )
            )

        if is_english:
            focus_question = (
                question.strip()
                or "Objectively describe the key events, hero/character state, resources, and momentum shifts visible on screen."
            )
            vision_prompt = (
                f"Inspect this {media_label} carefully and answer concisely and objectively in English with visual evidence:\n"
                f"{focus_question}\n"
                "State clearly if any detail is unreadable; never fabricate."
            )
            vision_instructions = (
                "You are an accurate game frame and replay observer. Report only clearly visible facts and causality."
            )
        else:
            focus_question = (
                question.strip()
                or "请客观描述画面中正在发生的关键事件、英雄/角色状态、资源与局势变化。"
            )
            vision_prompt = (
                f"请仔细查看这段{media_label}，用简洁、客观、有细节依据的中文回答以下观察任务：\n"
                f"{focus_question}\n"
                "看不清的细节直接说明看不清，绝不编造。"
            )
            vision_instructions = (
                "你是精准的游戏画面与回放观察员，只汇报画面里清晰可见的事实与因果。"
            )
        _safe_report_sub_step(
            runtime,
            "inspect_live_game_media",
            "analyzing_clip" if mode == "recent_mp4" else "analyzing_frame",
            question.strip(),
        )
        request = EngineRequest(
            instructions=vision_instructions,
            text=vision_prompt,
            images=[media_bytes],
            mime_type=media_mime_type,
            tier="medium",
        )
        async with _borrow_or_create_engine(
            runtime, settings, engine_factory
        ) as model_engine:
            reply_result = await collect_stream(model_engine.stream(request))

        return (
            f"[{media_label} · {reply_result.model}]\n"
            f"{reply_result.text.strip()}"
        )

    @tool("bootstrap_match_roster_and_state", args_schema=EmptyToolInput)
    async def bootstrap_match_roster_and_state() -> str:
        """强制对当前游戏画面执行一次强模型开局建档（Match Bootstrap），锁定或刷新 5v5 敌我阵容与主角锚点。"""
        _safe_report_sub_step(
            runtime, "bootstrap_match_roster_and_state", "locking_roster", ""
        )
        result = await runtime.bootstrap_match(force=True)
        return json.dumps(result, ensure_ascii=False)

    @tool("calibrate_game_hud_ocr", args_schema=EmptyToolInput)
    async def calibrate_game_hud_ocr() -> str:
        """对当前实时画面执行本地 RapidOCR 探路 + 大模型认领，自动校准并保存 games/<slug>/hud_regions.json 后热生效。"""
        image_bgr = runtime.get_live_frame_bgr()
        if image_bgr is None:
            return "当前没有可用的游戏实时画面帧，请先连接并进入游戏对局后再校准 HUD OCR 区域。"

        _safe_report_sub_step(
            runtime, "calibrate_game_hud_ocr", "detecting_ocr_boxes", ""
        )
        from app.ocr import calibrate_hud_regions

        active_slug = _resolve_active_game_slug(runtime) or DEFAULT_GAME_SLUG
        profile = load_game_profile(
            active_slug,
            games_directory=runtime.games_directory,
        )
        async with _borrow_or_create_engine(
            runtime, settings, engine_factory
        ) as model_engine:
            calibration_result = await calibrate_hud_regions(
                image_bgr,
                profile=profile,
                model_engine=model_engine,
                ocr_callable=ocr_callable,
                language=active_language,
                progress_callback=lambda step, detail: _safe_report_sub_step(
                    runtime, "calibrate_game_hud_ocr", step, detail
                ),
            )

        reload_info = runtime.reload_active_profile(game_slug=profile.game_slug)
        return json.dumps(
            {
                "game_slug": calibration_result.game_slug,
                "candidate_boxes_count": calibration_result.candidate_boxes_count,
                "calibrated_regions_count": len(calibration_result.regions),
                "regions": [
                    {
                        "field_name": region.field_name,
                        "label": region.label,
                        "extraction_regex": region.extraction_regex,
                        "value_type": region.value_type,
                    }
                    for region in calibration_result.regions
                ],
                "saved_path": str(calibration_result.saved_path),
                "model": calibration_result.model,
                "active_session_reloaded": bool(reload_info.get("reloaded", False)),
            },
            ensure_ascii=False,
        )

    @tool("control_watch_session", args_schema=ControlWatchSessionInput)
    async def control_watch_session(
        action: Literal["start", "stop", "pause", "resume", "mute", "unmute"],
        window_name: str = "",
        game_name: str = "",
        pacing: Literal["auto", "fast", "balanced", "strategy"] = "auto",
    ) -> str:
        """隐私安全地控制观战循环（启动/停止/暂停/恢复/静音/取消静音）。start 必须提供玩家明确给出的窗口名。"""
        _safe_report_sub_step(
            runtime, "control_watch_session", "controlling_session", action
        )
        if action == "start":
            cleaned_window = window_name.strip()
            if not cleaned_window:
                return (
                    "拒绝启动观战：缺少明确的 window_name。"
                    "出于隐私保护，本助手不会枚举用户的系统窗口；请先向玩家确认要连接的游戏窗口标题关键字。"
                )
            result = await runtime.start_watch(
                window_name=cleaned_window,
                game_name=game_name.strip() or None,
                pacing=pacing,
            )
            return json.dumps(result, ensure_ascii=False)

        if action == "stop":
            return json.dumps(await runtime.stop_watch(), ensure_ascii=False)
        if action == "pause":
            return json.dumps(await runtime.pause_watch(), ensure_ascii=False)
        if action == "resume":
            return json.dumps(await runtime.resume_watch(), ensure_ascii=False)
        if action == "mute":
            return json.dumps(await runtime.set_mute(muted=True), ensure_ascii=False)
        if action == "unmute":
            return json.dumps(await runtime.set_mute(muted=False), ensure_ascii=False)
        return f"不支持的观战动作：{action!r}"

    @tool("present_smart_overlay", args_schema=PresentSmartOverlayInput)
    async def present_smart_overlay(
        card_type: Literal[
            "item_recommendation",
            "affix_diff",
            "tactical_quick",
            "win_condition",
            "combo_sequence",
            "threat_target",
            "crafting_recipe",
            "countdown_timers",
        ] | None = "item_recommendation",
        title: str = "",
        verdict_badge: str = "",
        why_tags: list[str] | None = None,
        source_label: str = "",
        items: list[PresentOverlayItemInput] | None = None,
        affix_rows: list[PresentOverlayAffixRowInput] | None = None,
        bullets: list[PresentOverlayBulletInput] | None = None,
        win_verdict: Literal["fight", "poke", "farm_avoid", "retreat", "smoke_gank"] = "fight",
        advantage_score: int = 0,
        ally_edge_tags: list[str] | None = None,
        enemy_risk_tags: list[str] | None = None,
        combo_steps: list[PresentOverlayComboStepInput] | None = None,
        combo_tip: str = "",
        threat_targets: list[PresentOverlayThreatTargetInput] | None = None,
        recipe_components: list[PresentOverlayRecipeComponentInput] | None = None,
        target_category: Literal[
            "weapon",
            "armor",
            "magic",
            "consumable",
            "utility",
            "economy",
            "reroll",
            "defense",
            "quest",
        ] = "defense",
        total_cost_label: str = "",
        deficit_label: str = "",
        progress_percent: int | None = None,
        timers: list[PresentOverlayTimerInput] | None = None,
        annotations: list[PresentOverlayAnnotationInput] | None = None,
        paths: list[PresentOverlayPathInput] | None = None,
        text_overlays: list[PresentOverlayTextOverlayInput] | None = None,
        zones: list[PresentOverlayZoneInput] | None = None,
        auto_locate_targets: list[str] | None = None,
        spoken_summary: str = "",
    ) -> str:
        """在游戏内透明 Overlay 与主窗聊天记录中同步展示可视化卡片（8 种卡片）、小地图路线（paths）、外语翻译遮盖/气泡（text_overlays）与危险/安全区（zones）。"""
        card_payload: dict[str, Any] | None = None
        if card_type == "item_recommendation" and items:
            card_payload = {
                "card_type": "item_recommendation",
                "title": title.strip() or ("Item Recommendation" if active_language == "en" else "装备建议"),
                "items": [
                    {
                        "name": entry.name,
                        "subtitle": entry.subtitle or None,
                        "status": entry.status,
                        "category": entry.category,
                        "reason_tag": entry.reason_tag or None,
                        "crop_box_2d": entry.crop_box_2d,
                    }
                    for entry in items[:4]
                ],
                "why_tags": list((why_tags or [])[:4]),
                "source_label": source_label or None,
            }
        elif card_type == "affix_diff" and affix_rows:
            card_payload = {
                "card_type": "affix_diff",
                "item_name": title.strip() or ("Gear Check" if active_language == "en" else "词条检查"),
                "verdict_badge": verdict_badge or None,
                "rows": [
                    {
                        "action": row.action,
                        "current_text": row.current_text,
                        "target_text": row.target_text or None,
                        "note": row.note or None,
                    }
                    for row in affix_rows[:6]
                ],
                "source_label": source_label or None,
            }
        elif card_type == "tactical_quick" and bullets:
            card_payload = {
                "card_type": "tactical_quick",
                "headline": title.strip() or ("Quick Call" if active_language == "en" else "战术要点"),
                "bullets": [
                    {
                        "text": bullet.text,
                        "tone": bullet.tone,
                    }
                    for bullet in bullets[:4]
                ],
                "source_label": source_label or None,
            }
        elif card_type == "win_condition":
            card_payload = {
                "card_type": "win_condition",
                "verdict": win_verdict,
                "headline": title.strip() or ("Fight Read" if active_language == "en" else "胜算判断"),
                "advantage_score": advantage_score,
                "ally_edge_tags": list((ally_edge_tags or [])[:3]),
                "enemy_risk_tags": list((enemy_risk_tags or [])[:3]),
                "source_label": source_label or None,
            }
        elif card_type == "combo_sequence" and combo_steps and len(combo_steps) >= 2:
            card_payload = {
                "card_type": "combo_sequence",
                "title": title.strip() or ("Combo Order" if active_language == "en" else "连招顺序"),
                "steps": [
                    {
                        "key_label": step.key_label,
                        "action_label": step.action_label,
                        "timing_note": step.timing_note or None,
                        "category": step.category,
                    }
                    for step in combo_steps[:6]
                ],
                "summary_badge": verdict_badge or None,
                "tip": combo_tip or None,
                "source_label": source_label or None,
            }
        elif card_type == "threat_target" and threat_targets:
            card_payload = {
                "card_type": "threat_target",
                "title": title.strip() or ("Priority Targets" if active_language == "en" else "集火与威胁"),
                "targets": [
                    {
                        "target_name": target.target_name,
                        "priority": target.priority,
                        "action_hint": target.action_hint,
                        "danger_tags": list(target.danger_tags[:3]),
                    }
                    for target in threat_targets[:4]
                ],
                "source_label": source_label or None,
            }
        elif card_type == "crafting_recipe" and recipe_components:
            card_payload = {
                "card_type": "crafting_recipe",
                "target_item_name": title.strip() or ("Build Progress" if active_language == "en" else "合成进度"),
                "target_category": target_category,
                "total_cost_label": total_cost_label or None,
                "deficit_label": deficit_label or None,
                "progress_percent": progress_percent,
                "components": [
                    {
                        "name": component.name,
                        "cost_label": component.cost_label or None,
                        "owned": component.owned,
                        "category": component.category,
                    }
                    for component in recipe_components[:5]
                ],
                "source_label": source_label or None,
            }
        elif card_type == "countdown_timers" and timers:
            now_epoch = time.time()
            card_payload = {
                "card_type": "countdown_timers",
                "title": title.strip() or ("Key Timers" if active_language == "en" else "关键倒计时"),
                "timers": [
                    {
                        "timer_id": timer.timer_id,
                        "label": timer.label,
                        "duration_seconds": timer.duration_seconds,
                        "started_at_epoch": now_epoch,
                        "tone": timer.tone,
                    }
                    for timer in timers[:4]
                ],
                "source_label": source_label or None,
            }

        scene_request: dict[str, Any] = {
            "card": card_payload,
            "annotations": [
                {
                    "annotation_id": annotation.annotation_id,
                    "box_2d": annotation.box_2d,
                    "label": annotation.label,
                    "style": annotation.style,
                    "tone": annotation.tone,
                    "step_number": annotation.step_number,
                }
                for annotation in (annotations or [])[:6]
            ],
            "paths": [
                {
                    "path_id": path.path_id,
                    "points": path.points,
                    "interpolation": path.interpolation,
                    "line_style": path.line_style,
                    "tone": path.tone,
                    "label": path.label or None,
                    "show_waypoints": path.show_waypoints,
                }
                for path in (paths or [])[:4]
            ],
            "text_overlays": [
                {
                    "overlay_id": overlay.overlay_id,
                    "box_2d": overlay.box_2d,
                    "placement": overlay.placement,
                    "title": overlay.title or None,
                    "lines": [
                        {
                            "speaker": line.speaker or None,
                            "text": line.text,
                            "tone": line.tone,
                        }
                        for line in overlay.lines[:6]
                    ],
                }
                for overlay in (text_overlays or [])[:4]
            ],
            "zones": [
                {
                    "zone_id": zone.zone_id,
                    "box_2d": zone.box_2d,
                    "shape": zone.shape,
                    "tone": zone.tone,
                    "label": zone.label,
                }
                for zone in (zones or [])[:4]
            ],
            "auto_locate_targets": list((auto_locate_targets or [])[:4]),
            "spoken_summary": spoken_summary or None,
        }
        result = await runtime.present_overlay_scene(scene_request)
        return json.dumps(result, ensure_ascii=False)

    return (
        web_search_game_info,
        build_or_update_game_wiki,
        read_game_knowledge,
        get_watch_status_and_state,
        inspect_live_game_media,
        bootstrap_match_roster_and_state,
        calibrate_game_hud_ocr,
        control_watch_session,
        present_smart_overlay,
    )


__all__ = [
    "BuildOrUpdateGameWikiInput",
    "ControlWatchSessionInput",
    "EmptyToolInput",
    "GetWatchStatusAndStateInput",
    "InspectLiveGameMediaInput",
    "OUTER_AGENT_SYSTEM_PROMPT",
    "OUTER_AGENT_SYSTEM_PROMPT_EN",
    "PresentOverlayAffixRowInput",
    "PresentOverlayAnnotationInput",
    "PresentOverlayBulletInput",
    "PresentOverlayComboStepInput",
    "PresentOverlayItemInput",
    "PresentOverlayPathInput",
    "PresentOverlayRecipeComponentInput",
    "PresentOverlayTextOverlayInput",
    "PresentOverlayThreatTargetInput",
    "PresentOverlayTimerInput",
    "PresentOverlayTranslatedLineInput",
    "PresentOverlayZoneInput",
    "PresentSmartOverlayInput",
    "ReadGameKnowledgeInput",
    "WebSearchGameInfoInput",
    "build_agent_tools",
    "get_outer_agent_system_prompt",
    "summarize_latest_session_log",
]
