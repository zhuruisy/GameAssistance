"""Zero-extra-key Google Search grounding and automated per-game Wiki builder.

Reuses the existing ``GEMINI_API_KEY`` via Gemini's native ``google_search``
grounding tool so the outer LangChain agent can check live game patches, item
changes, and mechanics without introducing a third-party search API key.
"""

from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.agent.base import redact_configured_secrets
from app.config import AppLanguage, Settings
from app.engines.base import (
    Engine,
    EngineError,
    EngineRequest,
    StructuredJsonCapable,
    collect_stream,
)
from app.state import (
    DEFAULT_STATE_TEMPLATE_MARKDOWN,
    GAMES_DIR,
    PacingMode,
    atomic_write_text,
    default_state_template_markdown,
    infer_default_pacing,
    slugify_game_name,
)

_MAX_GROUNDED_SOURCES = 6
_MAX_WIKI_MARKDOWN_CHARS = 6000
_MAX_TEMPLATE_MARKDOWN_CHARS = 900

GROUNDED_SEARCH_SYSTEM_PROMPT = (
    "你是游戏资料实时检索助手。请利用 Google 搜索查证用户询问的游戏机制、最新补丁、装备/卡牌/英雄改动"
    "或常见玩法要点，输出简洁、准确、重点突出的中文摘要（300–600 字以内），"
    "明确标注版本号或时间背景，不编造未查证的数据。"
)

GROUNDED_SEARCH_SYSTEM_PROMPT_EN = (
    "You are a live game knowledge researcher. Use Google Search to verify game mechanics, recent patches, "
    "item/card/hero changes, or gameplay tips, and output a crisp, accurate, high-signal English summary "
    "(roughly 150–350 words). Note patch numbers or dates clearly and never invent unverified stats."
)

GAME_WIKI_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "pacing": {
            "type": "string",
            "enum": ["fast", "balanced", "strategy"],
        },
        "wiki_markdown": {"type": "string"},
        "state_template_markdown": {"type": "string"},
    },
    "required": ["pacing", "wiki_markdown", "state_template_markdown"],
}

GAME_WIKI_SYSTEM_PROMPT = (
    "你是游戏陪玩助手的知识档案工程师。请结合联网检索结果与你的知识，为指定游戏生成三项配置，"
    "并以严格 JSON 对象输出：\n"
    "1. `pacing`：从 `\"fast\"`（快节奏动作/MOBA/FPS，如 Dota 2、CS2、LoL）、"
    "`\"balanced\"`（中节奏 RPG/生存/混合动作）、`\"strategy\"`（慢节奏卡牌/肉鸽/回合策略，如 The Bazaar、杀戮尖塔）中选一项。\n"
    "2. `wiki_markdown`：一份高信息密度、可直接指导 AI Agent 查资料和看画面的中文游戏知识档案（1000–2800 字，Markdown 格式），按以下 5 节组织：\n"
    "   - **核心规则与当前版本机制要点**：明确标注最新补丁号/赛季与近期重大改动；\n"
    "   - **画面与 HUD 空间布局速查**：清楚说明顶部状态栏、小地图/雷达方位（及关键 Boss/资源点图标、训练场/试玩模式与标准对战的布局差异）、聊天框、底部技能/物品栏、商店/选人网格在屏幕的相对方位特征，以及敌我颜色区分方法；\n"
    "   - **权威数据源、OpenData API 与联网检索导航（Agent 查资料专用）**：明确列出查高分出装/胜率统计、英雄/流派克制、物品/卡牌数据库、补丁日志最权威的网站域名、公开 OpenData REST API 入口（如 `api.opendota.com/api/...` 等真实已知端点）以及公开静态图标 CDN 规律，指导 Agent 后续调用 `web_search_game_info` 时优先针对这些站点检索（不确定具体 URL 时只写确认存在的域名，绝不编造虚假链接）；\n"
    "   - **高频实战决策框架**：核心构筑/出装演进思路与局势克制判断框架；\n"
    "   - **当前版本实战常见误区**：3–5 条最容易犯的版本或操作误区。\n"
    "3. `state_template_markdown`：3 到 5 条 `- **标题**：说明` 形式的对局状态笔记模板，"
    "只追踪低频、长期稳定的局势信息（如角色/阵营/核心成型装备/阶段转折），"
    "**严格禁止**包含每秒跳动的瞬时数字（秒表、实时金币、精确血蓝、补刀或 FPS/Ping）。\n"
    "只输出合法 JSON 对象，不要输出额外说明。"
)

GAME_WIKI_SYSTEM_PROMPT_EN = (
    "You are a game knowledge architect for a desktop game companion. Combine the live search notes and your own knowledge "
    "to generate three fields for the specified game as a strict JSON object:\n"
    "1. `pacing`: choose one of `\"fast\"` (fast-paced MOBA/FPS/action like Dota 2, CS2, LoL), "
    "`\"balanced\"` (mid-tempo RPG/survival/hybrid action), or `\"strategy\"` (slower card/roguelike/turn-based like The Bazaar, Slay the Spire).\n"
    "2. `wiki_markdown`: a high-signal English reference guide (roughly 500–1400 words, Markdown) structured into 5 sections:\n"
    "   - **Core rules & current patch highlights**: note the latest patch/season and major mechanics changes;\n"
    "   - **Screen & HUD spatial layout guide**: top bar, minimap/radar orientation (including major boss/objective icons and any practice/demo-mode layout differences), chat box, bottom ability/item bar, shop/draft grid positions, and ally-vs-enemy color cues;\n"
    "   - **Authoritative data sources, OpenData APIs & web lookup guide (for Agent retrieval)**: list verified authoritative websites, stats/build databases, wikis, patch note portals, known public OpenData REST API endpoints (e.g. `api.opendota.com/api/...`), and static icon CDN patterns so the agent knows where to search via `web_search_game_info` (only list real verified domains; never fabricate fake URLs);\n"
    "   - **High-frequency decision framework**: item/build progression and matchup adaptation logic;\n"
    "   - **Common current-patch mistakes**: 3–5 concise pitfalls.\n"
    "3. `state_template_markdown`: 3 to 5 bullet lines (`- **Title**: guidance`) for low-frequency durable match notes "
    "(character/side/core completed build/turning points). **Strictly forbid** volatile per-second numbers "
    "(match clock, live gold, exact HP/mana, CS, or FPS/Ping).\n"
    "Return a valid JSON object only with no extra text."
)


@dataclass(frozen=True)
class GroundedSearchResult:
    """One completed Google Search grounding lookup."""

    query: str
    summary_markdown: str
    sources: tuple[tuple[str, str], ...] = ()
    model: str = ""
    available: bool = True

    def render_for_tool(self, *, language: AppLanguage = "zh-CN") -> str:
        """Render the search summary and verifiable citations as tool output text."""
        empty_fallback = (
            "No matching results found."
            if language == "en"
            else "未检索到相关内容。"
        )
        lines: list[str] = [self.summary_markdown.strip() or empty_fallback]
        if self.sources:
            lines.append("")
            lines.append("Sources:" if language == "en" else "参考来源：")
            for title, url in self.sources:
                label = title.strip() or url
                lines.append(f"- [{label}]({url})")
        return "\n".join(lines)


def _extract_grounding_sources(response: Any) -> tuple[tuple[str, str], ...]:
    """Extract deduplicated ``(title, url)`` citations from Gemini grounding metadata."""
    candidates = getattr(response, "candidates", None) or []
    if not candidates:
        return ()
    grounding_metadata = getattr(candidates[0], "grounding_metadata", None)
    if grounding_metadata is None:
        return ()
    grounding_chunks = getattr(grounding_metadata, "grounding_chunks", None) or []

    collected: list[tuple[str, str]] = []
    seen_urls: set[str] = set()
    for chunk in grounding_chunks:
        web_source = getattr(chunk, "web", None)
        if web_source is None:
            continue
        url = str(getattr(web_source, "uri", "") or "").strip()
        if not url or url in seen_urls:
            continue
        title = str(getattr(web_source, "title", "") or url).strip()
        seen_urls.add(url)
        collected.append((title, url))
        if len(collected) >= _MAX_GROUNDED_SOURCES:
            break
    return tuple(collected)


class GroundedWebSearcher:
    """Stateless web searcher backed by Gemini's native ``google_search`` grounding."""

    def __init__(
        self,
        settings: Settings,
        *,
        model: str | None = None,
        genai_client: Any | None = None,
        search_handler: Callable[[str], Awaitable[GroundedSearchResult]] | None = None,
    ) -> None:
        self._settings = settings
        self._model = model or settings.gemini_medium_model
        self._genai_client = genai_client
        self._owns_client = False
        self._search_handler = search_handler

    def _ensure_client(self) -> Any | None:
        if self._genai_client is not None:
            return self._genai_client
        if self._settings.gemini_api_key is None:
            return None
        from google import genai

        self._genai_client = genai.Client(
            api_key=self._settings.gemini_api_key.get_secret_value()
        )
        self._owns_client = True
        return self._genai_client

    async def search(
        self,
        query: str,
        *,
        language: AppLanguage = "zh-CN",
    ) -> GroundedSearchResult:
        """Run one stateless grounded web search and return summary + citations."""
        is_english = language == "en"
        cleaned_query = query.strip()
        if not cleaned_query:
            return GroundedSearchResult(
                query="",
                summary_markdown=(
                    "Search query is empty. Please provide a specific game title or mechanic."
                    if is_english
                    else "搜索关键词为空，请提供具体的游戏名称或机制问题。"
                ),
                available=False,
            )

        if self._search_handler is not None:
            return await self._search_handler(cleaned_query)

        client = self._ensure_client()
        if client is None:
            return GroundedSearchResult(
                query=cleaned_query,
                summary_markdown=(
                    "GEMINI_API_KEY is not configured, so live Google Search grounding is unavailable. "
                    "Answer from existing knowledge or local game files and note that live search was skipped."
                    if is_english
                    else (
                        "未配置 GEMINI_API_KEY，当前无法执行实时 Google 联网检索；"
                        "请依据已有知识或本地游戏档案作答，并向用户说明未经实时联网核验。"
                    )
                ),
                available=False,
            )

        from google.genai import types

        from app.engines.gemini import minimal_thinking_for

        config_kwargs: dict[str, Any] = {
            "system_instruction": (
                GROUNDED_SEARCH_SYSTEM_PROMPT_EN
                if is_english
                else GROUNDED_SEARCH_SYSTEM_PROMPT
            ),
            "tools": [types.Tool(google_search=types.GoogleSearch())],
        }
        if not self._model.lower().startswith("gemma-"):
            config_kwargs["thinking_config"] = types.ThinkingConfig(
                thinking_level=minimal_thinking_for(self._model)
            )
        config = types.GenerateContentConfig(**config_kwargs)
        try:
            response = await client.aio.models.generate_content(
                model=self._model,
                contents=cleaned_query,
                config=config,
            )
        except Exception as error:
            safe_message = redact_configured_secrets(str(error), self._settings)
            raise EngineError(
                f"Grounded web search failed ({type(error).__name__}): {safe_message}"
            ) from None

        summary_text = str(getattr(response, "text", "") or "").strip()
        sources = _extract_grounding_sources(response)
        resolved_model = str(getattr(response, "model_version", "") or self._model)
        return GroundedSearchResult(
            query=cleaned_query,
            summary_markdown=summary_text
            or (
                "No verifiable results found."
                if is_english
                else "未检索到可引用的明确结果。"
            ),
            sources=sources,
            model=resolved_model,
            available=True,
        )

    async def aclose(self) -> None:
        """Close an owned ``google-genai`` async client if created by this instance."""
        if self._owns_client and self._genai_client is not None:
            await self._genai_client.aio.aclose()
            self._genai_client = None
            self._owns_client = False


def extract_json_object(raw_text: str) -> dict[str, Any]:
    """Parse one JSON object from raw or markdown-fenced model output."""
    cleaned = raw_text.strip()
    if not cleaned:
        raise ValueError("Model returned empty JSON text.")

    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, re.DOTALL)
    candidate_text = fence_match.group(1) if fence_match is not None else cleaned
    try:
        parsed = json.loads(candidate_text)
    except json.JSONDecodeError:
        first_brace = candidate_text.find("{")
        last_brace = candidate_text.rfind("}")
        if first_brace == -1 or last_brace <= first_brace:
            raise ValueError("No JSON object found in model output.") from None
        parsed = json.loads(candidate_text[first_brace : last_brace + 1])

    if not isinstance(parsed, dict):
        raise ValueError("Parsed wiki payload must be a JSON object.")
    return parsed


def _load_existing_profile_payload(profile_json_path: Path) -> dict[str, Any]:
    """Load existing ``profile.json`` dictionary if valid so user ``tuning`` stays intact."""
    if not profile_json_path.is_file():
        return {}
    try:
        parsed = json.loads(profile_json_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return {}
    return dict(parsed) if isinstance(parsed, Mapping) else {}


def _resolve_valid_pacing(raw_pacing: Any, *, game_slug: str) -> PacingMode:
    if isinstance(raw_pacing, str):
        try:
            return PacingMode(raw_pacing.strip().lower())
        except ValueError:
            pass
    return infer_default_pacing(game_slug)


async def build_game_wiki_files(
    *,
    game_name: str,
    focus_topic: str = "",
    searcher: GroundedWebSearcher | None,
    model_engine: Engine,
    games_directory: Path = GAMES_DIR,
    language: AppLanguage = "zh-CN",
    progress_callback: Callable[[str, str], None] | None = None,
) -> dict[str, Any]:
    """Research a game and atomically generate ``wiki.md``, ``state_template.md``, and ``profile.json``."""
    is_english = language == "en"
    cleaned_game_name = game_name.strip()
    if not cleaned_game_name:
        raise ValueError("game_name must not be empty.")
    cleaned_focus = focus_topic.strip()
    game_slug = slugify_game_name(cleaned_game_name)

    grounded_result: GroundedSearchResult | None = None
    if searcher is not None:
        if progress_callback is not None:
            progress_callback("searching_web", cleaned_game_name)
        search_query = (
            f"{cleaned_game_name} core gameplay HUD layout latest patch wiki database opendata API stats build site"
            if is_english
            else f"{cleaned_game_name} 核心玩法 最新版本 机制 HUD布局 权威数据库 OpenData API 胜率出装网站 wiki"
        )
        if cleaned_focus:
            search_query = f"{search_query} {cleaned_focus}"
        try:
            grounded_result = await searcher.search(search_query, language=language)
        except TypeError:
            grounded_result = await searcher.search(search_query)

    if is_english:
        prompt_sections: list[str] = [
            f"Target game: `{cleaned_game_name}` (directory slug: `{game_slug}`)",
        ]
        if cleaned_focus:
            prompt_sections.append(f"Player's requested focus topic: {cleaned_focus}")
        if grounded_result is not None and grounded_result.available:
            prompt_sections.append(
                f"## Live Grounded Search Reference\n{grounded_result.render_for_tool(language='en')}"
            )
        else:
            prompt_sections.append(
                "## Live Grounded Search Reference\nLive web search was unavailable; generate a practical guide from existing game knowledge."
            )
        prompt_sections.append(
            "Generate `pacing`, `wiki_markdown`, and `state_template_markdown` in English and return strict JSON."
        )
    else:
        prompt_sections = [
            f"目标游戏：`{cleaned_game_name}`（目录 slug：`{game_slug}`）",
        ]
        if cleaned_focus:
            prompt_sections.append(f"用户特别关注的主题：{cleaned_focus}")
        if grounded_result is not None and grounded_result.available:
            prompt_sections.append(
                f"## 实时联网检索参考\n{grounded_result.render_for_tool(language='zh-CN')}"
            )
        else:
            prompt_sections.append(
                "## 实时联网检索参考\n当前未获取实时搜索结果，请基于已有游戏知识生成实用档案。"
            )
        prompt_sections.append(
            "请生成 `pacing`、`wiki_markdown` 与 `state_template_markdown`，以严格 JSON 返回。"
        )

    if progress_callback is not None:
        progress_callback("drafting_wiki", cleaned_game_name)
    request = EngineRequest(
        instructions=(
            GAME_WIKI_SYSTEM_PROMPT_EN if is_english else GAME_WIKI_SYSTEM_PROMPT
        ),
        text="\n\n".join(prompt_sections),
        tier="medium",
    )
    if isinstance(model_engine, StructuredJsonCapable):
        reply_result = await model_engine.generate_json(
            request,
            response_json_schema=GAME_WIKI_JSON_SCHEMA,
        )
    else:
        reply_result = await collect_stream(model_engine.stream(request))

    payload = extract_json_object(reply_result.text)
    pacing_mode = _resolve_valid_pacing(payload.get("pacing"), game_slug=game_slug)

    raw_wiki_markdown = str(payload.get("wiki_markdown", "") or "").strip()
    if not raw_wiki_markdown:
        raw_wiki_markdown = (
            f"# {cleaned_game_name}\n\n(No detailed notes available yet.)"
            if is_english
            else f"# {cleaned_game_name}\n\n（暂无详细条目）"
        )
    wiki_markdown = raw_wiki_markdown[:_MAX_WIKI_MARKDOWN_CHARS].rstrip() + "\n"

    raw_template_markdown = str(
        payload.get("state_template_markdown", "") or ""
    ).strip()
    if not raw_template_markdown:
        raw_template_markdown = default_state_template_markdown(language)
    template_markdown = (
        raw_template_markdown[:_MAX_TEMPLATE_MARKDOWN_CHARS].rstrip() + "\n"
    )

    target_directory = games_directory / game_slug
    wiki_path = target_directory / "wiki.md"
    template_path = target_directory / "state_template.md"
    profile_path = target_directory / "profile.json"

    profile_payload = _load_existing_profile_payload(profile_path)
    profile_payload["schema_version"] = 1
    profile_payload["game_name"] = cleaned_game_name
    profile_payload["pacing"] = pacing_mode.value

    if progress_callback is not None:
        progress_callback("saving_wiki", game_slug)
    atomic_write_text(wiki_path, wiki_markdown)
    atomic_write_text(template_path, template_markdown)
    atomic_write_text(
        profile_path,
        json.dumps(profile_payload, ensure_ascii=False, indent=2) + "\n",
    )

    return {
        "game_name": cleaned_game_name,
        "game_slug": game_slug,
        "directory": str(target_directory),
        "pacing": pacing_mode.value,
        "saved_files": [
            str(wiki_path),
            str(template_path),
            str(profile_path),
        ],
        "grounded_search_used": bool(
            grounded_result is not None and grounded_result.available
        ),
        "grounded_sources_count": (
            len(grounded_result.sources) if grounded_result is not None else 0
        ),
        "model": reply_result.model,
        "wiki_preview": wiki_markdown[:240].strip(),
    }


__all__ = [
    "GAME_WIKI_JSON_SCHEMA",
    "GAME_WIKI_SYSTEM_PROMPT",
    "GAME_WIKI_SYSTEM_PROMPT_EN",
    "GROUNDED_SEARCH_SYSTEM_PROMPT",
    "GROUNDED_SEARCH_SYSTEM_PROMPT_EN",
    "GroundedSearchResult",
    "GroundedWebSearcher",
    "build_game_wiki_files",
    "extract_json_object",
]
