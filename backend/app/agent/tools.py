"""Eight idiomatic LangChain v1 tools and post-match helpers for the Outer Agent.

All 8 tools are defined with LangChain's ``@tool`` decorator and explicit
Pydantic v2 ``args_schema`` models, bound cleanly to an ``AgentRuntimePort``.
This keeps tool schemas human-readable, self-documenting, and directly usable
by ``create_agent`` across Gemini, OpenRouter, and OpenAI models.
"""

from __future__ import annotations

import contextlib
import json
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
    "同时避免念出原始文件路径（如 `games/.../wiki.md`）、蛇形英文工具名/字段名、星号斜体或 Markdown 表格。"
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
    "unless the player explicitly asks for a full breakdown, comparison, guide, table, or file paths; also avoid reading raw file paths (`games/.../wiki.md`), snake_case tool names, stray asterisks, or Markdown tables."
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


def build_agent_tools(
    runtime: AgentRuntimePort,
    *,
    settings: Settings,
    searcher: GroundedWebSearcher | None = None,
    engine_factory: Callable[[Settings], Engine] = create_engine,
    ocr_callable: OcrCallable | None = None,
    reply_language: AppLanguage | None = None,
) -> tuple[BaseTool, ...]:
    """Construct the 8 LangChain ``@tool`` instances bound to ``runtime``."""
    active_language: AppLanguage = (
        reply_language if reply_language is not None else settings.app_language
    )
    active_searcher = (
        searcher if searcher is not None else GroundedWebSearcher(settings)
    )

    @tool("web_search_game_info", args_schema=WebSearchGameInfoInput)
    async def web_search_game_info(query: str) -> str:
        """实时联网搜索游戏版本更新、装备/技能机制、阵容克制或攻略信息（复用 Gemini Google Search）。"""
        try:
            search_result = await active_searcher.search(
                query, language=active_language
            )
        except TypeError:
            search_result = await active_searcher.search(query)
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
        result = await runtime.bootstrap_match(force=True)
        return json.dumps(result, ensure_ascii=False)

    @tool("calibrate_game_hud_ocr", args_schema=EmptyToolInput)
    async def calibrate_game_hud_ocr() -> str:
        """对当前实时画面执行本地 RapidOCR 探路 + 大模型认领，自动校准并保存 games/<slug>/hud_regions.json 后热生效。"""
        image_bgr = runtime.get_live_frame_bgr()
        if image_bgr is None:
            return "当前没有可用的游戏实时画面帧，请先连接并进入游戏对局后再校准 HUD OCR 区域。"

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

    return (
        web_search_game_info,
        build_or_update_game_wiki,
        read_game_knowledge,
        get_watch_status_and_state,
        inspect_live_game_media,
        bootstrap_match_roster_and_state,
        calibrate_game_hud_ocr,
        control_watch_session,
    )


__all__ = [
    "BuildOrUpdateGameWikiInput",
    "ControlWatchSessionInput",
    "EmptyToolInput",
    "GetWatchStatusAndStateInput",
    "InspectLiveGameMediaInput",
    "OUTER_AGENT_SYSTEM_PROMPT",
    "OUTER_AGENT_SYSTEM_PROMPT_EN",
    "ReadGameKnowledgeInput",
    "WebSearchGameInfoInput",
    "build_agent_tools",
    "get_outer_agent_system_prompt",
    "summarize_latest_session_log",
]
