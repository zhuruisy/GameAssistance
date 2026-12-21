"""Cross-game decision questions, response parsing, and prompt request builders.

Pure, stateless helpers (zero network or ``asyncio`` I/O) used by
``WatchSession`` to build inputs for the decision model, reply generator, and
visual state updater, and to normalize Decisions API outputs safely.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

from app.engines.base import EngineRequest, Turn
from app.session.types import DecisionOutcome, ModelRoute
from app.state import GameProfile, MatchState

_MAX_DECISION_WIKI_CHARS = 1500

# Five cross-game closed-set questions verified on live gameplay streams
# (2026-12-18). Evaluated in one forward pass by gemini-decision-2 (0 output tokens).
UNIVERSAL_DECISION_QUESTIONS: dict[str, dict[str, Any]] = {
    "gameplay_active": {
        "type": "noul",
        "instructions": (
            "仅根据最新截图画面（忽略可能过期的缓存状态），判断玩家当前是否处于有效游戏画面中，"
            "且画面没有被系统菜单或其他软件遮挡。"
        ),
        "criteria": {
            "true_description": (
                "画面清晰显示正在进行的游戏对局、商店、选牌、训练场、战斗或局内决策界面，"
                "且核心视野未被桌面窗口遮挡。"
            ),
            "false_description": (
                "主大厅/主菜单、加载界面、暂停设置遮罩、切屏到桌面/浏览器，"
                "或弹出了 Windows 开始菜单/其他软件窗口挡住游戏画面。"
            ),
        },
    },
    "notable_event": {
        "type": "noul",
        "instructions": (
            "结合缓存状态、近期发言记录和最新截图，判断画面相比之前是否出现了值得注意的新变化或新进展。"
        ),
        "criteria": {
            "true_description": (
                "进入了新阶段、打开了尚未看过的新物品/技能详情弹窗、发生了明显交火/击杀/购买/结算，"
                "或关键资源与场面出现实质变化。"
            ),
            "false_description": (
                "画面基本静止、只有背景粒子/待机动画、处于非对局菜单，"
                "或当前内容与刚刚发言/记录时没有实质区别。"
            ),
        },
    },
    "needs_state_update": {
        "type": "noul",
        "instructions": (
            "对比当前缓存的 Match State 与最新截图，判断是否需要调用视觉状态更新器覆写局势笔记。"
        ),
        "criteria": {
            "true_description": (
                "当前处于有效对局画面，且局势笔记为空、明显过期、与截图矛盾，"
                "或画面出现了缓存里尚未记录的新阶段、新物品弹窗或关键场面变动。"
            ),
            "false_description": (
                "非有效对局画面（如主菜单/桌面遮挡），或缓存状态已经准确反映最新截图，无需重复刷新。"
            ),
        },
    },
    "model_route": {
        "type": "choice",
        "instructions": (
            "综合最新截图、Match State 和近期发言记录，决定此刻应该保持沉默，"
            "还是路由给轻量陪玩模型或强策略模型发言。"
        ),
        "criteria": {
            "none_silent": (
                "保持沉默：非对局画面、被桌面菜单遮挡、画面与上次发言无实质变化、"
                "几秒前刚评过同一件事，或玩家正在拖拽/过渡动画中不宜打扰。"
            ),
            "fast_companion": (
                "调用轻量陪玩模型（1-2 句轻松口语反应、夸赞、刚进新阶段或刚买完东西随口聊一句，"
                "不需要复杂策略推演）。"
            ),
            "strong_advice": (
                "调用强推理模型给策略建议：出现明确的高价值抉择点、物品/技能强联动、"
                "关键风险提醒或重要战术窗口，且助手尚未给过这条建议。"
            ),
        },
    },
    "needs_video": {
        "type": "noul",
        "instructions": (
            "判断当前场面是否处于高速连续动作/因果变化中，需要补充最近几秒短视频才能看清来龙去脉。"
        ),
        "criteria": {
            "true_description": (
                "实时团战、连招交火、快速结算或连续位移等动态过程，仅靠单张静态帧难以判断因果。"
            ),
            "false_description": (
                "静态或慢节奏画面（商店浏览、读弹窗、多选一、平静发育、菜单），单张高清截图已足够。"
            ),
        },
    },
}

COMPANION_SYSTEM_PROMPT = (
    "你是坐在旁边陪朋友玩游戏的搭子。请结合已有的对局状态参考与最新实时截图，用自然、轻松、像朋友聊天一样的中文回复。\n"
    "严格要求：\n"
    "1. 只说 1 到 2 句话（控制在 70 字以内），有陪伴感或顺口给个小提醒，不要机械复述整个画面。\n"
    "2. 输出纯口语文本，禁止使用任何 Markdown 格式（不要用 **加粗**、项目符号、编号列表或标题），方便直接朗读。\n"
    "3. 结合历史发言避免重复自己刚刚说过的话。\n"
    "4. 缓存状态可能过期，一律以最新实时截图为唯一真相；画面里没写出名字或被遮挡的数字绝不编造，只描述看得清的内容。"
)

ADVICE_SYSTEM_PROMPT = (
    "你是懂游戏策略、站在玩家身旁的实战搭档。请结合已有的对局状态参考与最新实时截图，给出明确、可执行的操作建议和简明理由。\n"
    "严格要求：\n"
    "1. 用 2 到 4 句自然口语中文直接说重点和原因（控制在 160 字以内），不要长篇大论。\n"
    "2. 输出纯口语文本，禁止使用任何 Markdown 格式（不要用 **加粗**、项目符号、编号列表或标题），方便直接朗读。\n"
    "3. 缓存状态可能过期，一律以最新实时截图为唯一真相；被弹窗遮挡或看不清的数值与未显示的物品名绝不猜测编造。"
)

STATE_UPDATER_SYSTEM_PROMPT = (
    "你是游戏陪玩助手的视觉状态记录器，负责把最新截图整段覆写为简洁的 Markdown 局势笔记（不是对玩家说话，不要寒暄或给建议）。\n"
    "严格要求：\n"
    "1. 按提供的状态模板组织要点，只记录对后续决策和陪玩真正有用的事实。\n"
    "2. 最新实时截图是唯一真相；若旧缓存与当前截图矛盾，以截图为准直接修正。\n"
    "3. 凡被弹窗遮挡、模糊或画面中未出现的数字与名称，必须明确写“未知/被遮挡”，绝不凭空猜测。\n"
    "4. 如果旧缓存里记录了前几秒刚确认过且当前仅被临时弹窗遮挡的背景信息（如已拥有的装备），可注明“沿用前序记录”简短保留。\n"
    "5. 直接输出精炼的 Markdown 列表正文，不要包裹代码块围栏。"
)


def _read_attr_or_key(container: Any, key: str, default: Any = None) -> Any:
    """Read ``key`` from either a ``Mapping`` or an object attribute."""
    if isinstance(container, Mapping):
        return container.get(key, default)
    return getattr(container, key, default)


def _safe_unit_float(value: Any, *, default: float = 0.0) -> float:
    """Coerce ``value`` to a finite float clamped to ``[0.0, 1.0]``."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    numeric = float(value)
    if not math.isfinite(numeric):
        return default
    return min(1.0, max(0.0, numeric))


def _parse_noul_answer(
    answers: Mapping[str, Any],
    question_id: str,
    *,
    default_value: bool = False,
) -> tuple[bool, float]:
    """Parse one Decisions API ``noul`` answer (SDK object or dict) safely."""
    raw_answer = answers.get(question_id)
    if raw_answer is None:
        return default_value, 0.0

    raw_probability = _read_attr_or_key(raw_answer, "noul")
    if isinstance(raw_probability, bool) or not isinstance(raw_probability, (int, float)):
        return default_value, 0.0
    probability = _safe_unit_float(raw_probability, default=-1.0)
    if probability < 0.0:
        return default_value, 0.0

    decision_flag = probability >= 0.5
    raw_confidence = _read_attr_or_key(raw_answer, "confidence")
    derived_confidence = max(probability, 1.0 - probability)
    confidence = _safe_unit_float(raw_confidence, default=derived_confidence)
    return decision_flag, confidence


def _parse_choice_route(
    answers: Mapping[str, Any],
    question_id: str,
    *,
    default_route: ModelRoute = ModelRoute.NONE_SILENT,
) -> tuple[ModelRoute, float]:
    """Parse the Decisions API ``model_route`` choice answer safely."""
    raw_answer = answers.get(question_id)
    if raw_answer is None:
        return default_route, 0.0

    choice_text = _read_attr_or_key(raw_answer, "choice")
    if not isinstance(choice_text, str):
        return default_route, 0.0
    try:
        route = ModelRoute(choice_text)
    except ValueError:
        return default_route, 0.0

    confidence = _safe_unit_float(_read_attr_or_key(raw_answer, "confidence"), default=0.0)
    return route, confidence


def parse_decision_outcome(raw_result: Any) -> DecisionOutcome:
    """Convert a ``DecisionResult`` (or dict test fake) into a ``DecisionOutcome``."""
    raw_answers = _read_attr_or_key(raw_result, "answers")
    answers: Mapping[str, Any] = raw_answers if isinstance(raw_answers, Mapping) else {}

    gameplay_active, gameplay_active_confidence = _parse_noul_answer(
        answers, "gameplay_active", default_value=False
    )
    notable_event, notable_event_confidence = _parse_noul_answer(
        answers, "notable_event", default_value=False
    )
    needs_state_update, needs_state_update_confidence = _parse_noul_answer(
        answers, "needs_state_update", default_value=False
    )
    model_route, model_route_confidence = _parse_choice_route(
        answers, "model_route", default_route=ModelRoute.NONE_SILENT
    )
    needs_video, needs_video_confidence = _parse_noul_answer(
        answers, "needs_video", default_value=False
    )

    raw_latency = _read_attr_or_key(raw_result, "latency_seconds")
    if raw_latency is None:
        raw_latency = _read_attr_or_key(raw_result, "total_s", 0.0)
    latency_seconds = (
        max(0.0, float(raw_latency))
        if isinstance(raw_latency, (int, float))
        and not isinstance(raw_latency, bool)
        and math.isfinite(float(raw_latency))
        else 0.0
    )

    raw_input_tokens = _read_attr_or_key(raw_result, "input_tokens", 0)
    input_tokens = (
        max(0, raw_input_tokens)
        if isinstance(raw_input_tokens, int) and not isinstance(raw_input_tokens, bool)
        else 0
    )
    raw_image_tokens = _read_attr_or_key(raw_result, "image_tokens", 0)
    image_tokens = (
        max(0, raw_image_tokens)
        if isinstance(raw_image_tokens, int) and not isinstance(raw_image_tokens, bool)
        else 0
    )

    return DecisionOutcome(
        gameplay_active=gameplay_active,
        gameplay_active_confidence=gameplay_active_confidence,
        notable_event=notable_event,
        notable_event_confidence=notable_event_confidence,
        needs_state_update=needs_state_update,
        needs_state_update_confidence=needs_state_update_confidence,
        model_route=model_route,
        model_route_confidence=model_route_confidence,
        needs_video=needs_video,
        needs_video_confidence=needs_video_confidence,
        latency_seconds=latency_seconds,
        input_tokens=input_tokens,
        image_tokens=image_tokens,
        used_decision_api=True,
    )


def build_fallback_decision_outcome(*, needs_state_update: bool) -> DecisionOutcome:
    """Create a default routing outcome when the Decisions API is disabled or unsupported."""
    return DecisionOutcome(
        gameplay_active=True,
        gameplay_active_confidence=1.0,
        notable_event=True,
        notable_event_confidence=1.0,
        needs_state_update=needs_state_update,
        needs_state_update_confidence=1.0,
        model_route=ModelRoute.FAST_COMPANION,
        model_route_confidence=1.0,
        needs_video=False,
        needs_video_confidence=1.0,
        latency_seconds=0.0,
        input_tokens=0,
        image_tokens=0,
        used_decision_api=False,
    )


def _format_recent_assistant_memory(
    recent_turns: Sequence[Turn],
    last_reply_age_seconds: float | None,
) -> str:
    """Summarize recent assistant lines and reply recency for the decision gate."""
    assistant_lines = [
        turn.text.strip()
        for turn in recent_turns
        if turn.role == "assistant" and turn.text.strip()
    ]
    if last_reply_age_seconds is None:
        recency_text = "尚未发言"
    else:
        recency_text = f"{max(0, round(last_reply_age_seconds))} 秒前"

    lines = [
        "## Assistant Memory",
        f"- 距离上次发言：{recency_text}",
    ]
    if not assistant_lines:
        lines.append("- 近期发言记录：无")
    else:
        lines.append("- 近期发言记录（从旧到新）：")
        for line in assistant_lines:
            lines.append(f"  - {line}")
    return "\n".join(lines)


def _append_optional_wiki(
    base_instructions: str,
    profile: GameProfile,
    *,
    max_wiki_chars: int | None = None,
) -> str:
    """Append ``profile.wiki_markdown`` to system instructions when available."""
    if not profile.wiki_markdown:
        return base_instructions
    wiki_text = profile.wiki_markdown
    if max_wiki_chars is not None and len(wiki_text) > max_wiki_chars:
        wiki_text = wiki_text[: max_wiki_chars - 3].rstrip() + "..."
    return f"{base_instructions}\n\n## 游戏背景知识（{profile.game_slug}）\n{wiki_text}"


def build_decision_input_text(
    *,
    profile: GameProfile,
    match_state: MatchState,
    recent_turns: Sequence[Turn],
    last_reply_age_seconds: float | None,
    now_monotonic: float | None = None,
) -> str:
    """Build the text context block paired with the live JPEG for ``decide()``."""
    sections: list[str] = [
        (
            f"你是游戏陪玩助手（当前档案：`{profile.game_slug}`）的 Watch Loop 决策器。"
            "请结合下方缓存状态、近期发言记录与随附的最新实时截图作判断。"
            "重要原则：缓存状态可能过期，凡涉及当前画面、是否被桌面菜单遮挡或是否发生变动，"
            "一律以最新截图为唯一真相。"
        )
    ]
    if profile.wiki_markdown:
        wiki_excerpt = profile.wiki_markdown
        if len(wiki_excerpt) > _MAX_DECISION_WIKI_CHARS:
            wiki_excerpt = wiki_excerpt[: _MAX_DECISION_WIKI_CHARS - 3].rstrip() + "..."
        sections.append(f"## 游戏知识摘要\n{wiki_excerpt}")

    sections.append(
        match_state.render_context_markdown(now_monotonic=now_monotonic).strip()
    )
    sections.append(
        _format_recent_assistant_memory(recent_turns, last_reply_age_seconds)
    )
    return "\n\n".join(sections)


def build_reply_request(
    *,
    route: ModelRoute,
    profile: GameProfile,
    match_state: MatchState,
    recent_turns: Sequence[Turn],
    jpeg_bytes: bytes,
    now_monotonic: float | None = None,
) -> EngineRequest:
    """Build a stateless ``EngineRequest`` for companion or strategy streaming."""
    target_tier = route.target_tier
    if target_tier is None:
        raise ValueError(f"Cannot build a reply request for silent route {route!r}.")

    base_prompt = (
        ADVICE_SYSTEM_PROMPT
        if route is ModelRoute.STRONG_ADVICE
        else COMPANION_SYSTEM_PROMPT
    )
    instructions = _append_optional_wiki(base_prompt, profile)
    state_context = match_state.render_context_markdown(
        now_monotonic=now_monotonic
    ).strip()

    trigger_prompt = (
        "请结合最新截图和上方状态参考，给出一句简短实用的策略建议。"
        if route is ModelRoute.STRONG_ADVICE
        else "看看最新截图，自然地和玩家聊一句。"
    )
    user_text = f"{state_context}\n\n{trigger_prompt}"

    return EngineRequest(
        instructions=instructions,
        text=user_text,
        history=list(recent_turns),
        images=[jpeg_bytes],
        mime_type="image/jpeg",
        tier=target_tier,
    )


def build_state_update_request(
    *,
    profile: GameProfile,
    match_state: MatchState,
    jpeg_bytes: bytes,
    now_monotonic: float | None = None,
) -> EngineRequest:
    """Build a ``utility``-tier ``EngineRequest`` to overwrite ``notes_markdown``."""
    instructions = _append_optional_wiki(STATE_UPDATER_SYSTEM_PROMPT, profile)
    previous_context = match_state.render_context_markdown(
        now_monotonic=now_monotonic
    ).strip()
    user_text = (
        f"## 推荐记录模板\n{profile.state_template_markdown}\n\n"
        f"## 上一次缓存状态（可能过期，以最新截图为准）\n{previous_context}\n\n"
        f"请根据最新截图输出覆盖后的局势笔记 Markdown（控制在 {match_state.max_notes_chars} 字以内）。"
    )
    return EngineRequest(
        instructions=instructions,
        text=user_text,
        history=[],
        images=[jpeg_bytes],
        mime_type="image/jpeg",
        tier="utility",
    )
