"""Entrance Decision Router for the Outer Interactive Agent.

Uses a lightweight, text-only parallel Decisions API call (0 output tokens,
~0.20-0.35s latency) to route each ``mode="agent"`` question before launching
the LangChain tool loop:

- ``light_execution`` -> ``medium`` slot (e.g. ``gemini-4-helium``) for live
  chat translation, countdown timers, quick state reads, and watch controls.
- ``deep_planning`` -> ``strong`` slot (or explicit ``agent_model`` when
  different from ``medium``, e.g. ``gemini-4-neon``) for minimap route
  planning, build/affix trade-offs, wiki building, and dense visual locating.
- ``needs_fine_grounding`` -> enables 1920px two-stage zoom-crop refinement
  whenever the player asks to highlight/locate a small hero, item, or UI tile.

This module uses only stdlib, ``app.config``, ``app.engines.base``, and
``app.engines.routing`` (zero FastAPI, LangChain, or provider SDK imports).
"""

from __future__ import annotations

import asyncio
import math
import re
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from app.config import EngineName, Settings
from app.engines.base import EngineError, Turn
from app.engines.routing import ResolvedModelSlot, resolve_effective_model_routes

AgentComplexity = Literal["light_execution", "deep_planning"]

DEFAULT_AGENT_ROUTER_TIMEOUT_SECONDS = 3.0

AGENT_ENTRANCE_DECISION_QUESTIONS: dict[str, dict[str, Any]] = {
    "agent_complexity": {
        "type": "choice",
        "instructions": (
            "判断玩家本次向游戏助手提出的请求复杂度，决定交给轻量快速模型（light_execution）"
            "还是深度规划模型（deep_planning）执行工具循环。"
        ),
        "criteria": {
            "light_execution": (
                "常规单步问答与即时执行：当前英雄下一件装备/加点快问快答、单个技能/物品/英雄机制说明、"
                "实时翻译屏幕聊天框/界面外语、开启或记录倒计时、读取当前面板数值/已锁定阵容/合成差价、"
                "控制观战会话（启动/暂停/恢复/静音/停止），或简短闲聊/确认。"
            ),
            "deep_planning": (
                "需要深度多步推理、规划、联网检索或精细空间定位/纠偏的任务：规划小地图打钱/刷野/绕后路线、"
                "跨多页分步 UI 引导、评估团战能否接战与宏观胜算推演、复杂词条洗练与多套体系克制对比、"
                "实时联网查新版本补丁/英雄强度排行梯队、构建/更新游戏 Wiki、赛后复盘，"
                "或在密集图标网格中精准高亮目标及纠偏上一轮画错的 Overlay。"
            ),
        },
    },
    "needs_fine_grounding": {
        "type": "noul",
        "instructions": (
            "判断玩家是否要求在游戏画面中精确定位、高亮、圈出或指出某个具体英雄头像、"
            "装备图标、卡牌或小按钮的位置（包括纠正上一次高亮标错的位置）。"
        ),
        "criteria": {
            "true_description": (
                "玩家在问某个具体英雄/装备/卡牌/按钮在屏幕哪儿、哪个是某某、帮我高亮/圈出/指出来、"
                "问鼠标正指着/悬停的物品是什么、要求一步步分步教点击菜单，或纠正说上一次高亮标错了/不是这个。"
            ),
            "false_description": (
                "常规出装/策略问答、整块聊天框翻译、小地图路线规划、倒计时、联网查资料、"
                "构建 Wiki 或控制观战会话，无需在密集小图标里做单格精确框选。"
            ),
        },
    },
}

_FINE_GROUNDING_PATTERN = re.compile(
    r"(高亮|在哪|哪儿|哪个是|标出|圈出|指一下|指出|标错|画错|圈错|不是这个|找一下"
    r"|鼠标指|我指的|指着的|悬停|一步步|分步|教我怎么点|怎么打开|带我找"
    r"|highlight|where\s+is|locate|which\s+one\s+is|point\s+to|circle\s+the|wrong\s+hero|wrong\s+item"
    r"|cursor|pointing\s+at|hovering|step\s+by\s+step|walk\s+me\s+through|guide\s+me\s+to)",
    re.IGNORECASE,
)

_LIGHT_EXECUTION_PATTERN = re.compile(
    r"(翻译|译一下|说的什么|说啥|在说什么|聊天框|倒计时|计时器|记个时间|计时"
    r"|静音|取消静音|开麦|闭麦|暂停|恢复观战|停止观战|差多少钱|差多少"
    r"|translate|what\s+are\s+they\s+saying|chat\s+box|timer|countdown|mute|unmute|pause|resume)",
    re.IGNORECASE,
)

_DEEP_PLANNING_PATTERN = re.compile(
    r"(路线|刷野|打钱路线|绕后|规划|团战|能打吗|能不能打|胜算|复盘|攻略|补丁|新版本|强度排行|梯队|排行"
    r"|一步步|分步|教我怎么点|怎么打开|带我找"
    r"|wiki|建档|词条|洗练|出装体系|克制体系|连招"
    r"|recipe|route|farm|gank|win\s+rate|patch|tier\s+list|meta|review"
    r"|step\s+by\s+step|walk\s+me\s+through|guide\s+me\s+to)",
    re.IGNORECASE,
)

_NON_DEICTIC_TIME_PHRASE_PATTERN = re.compile(
    r"(这(?:个)?时候|这段时间|这局|这把游戏|这盘|这波)",
    re.IGNORECASE,
)

_DEICTIC_CURSOR_PATTERN = re.compile(
    r"(这个|这件|这张|这把|这个技能|这个物品|这俩|这两个|这里|这儿|那件|那个|我指|鼠标|悬停|圈出|圈住|准星|十字准星"
    r"|\b(?:this|that|these|those|here)\b|hover(?:ed|ing)?|point(?:ed|ing)?|cursor|circled|crosshair|reticle)",
    re.IGNORECASE,
)

_CROSSHAIR_INTENT_PATTERN = re.compile(
    r"(准星|十字准星|瞄准的|正前方对着|crosshair|reticle|aiming\s+at)",
    re.IGNORECASE,
)

DecisionCallable = Callable[..., Awaitable[Any]]


def has_deictic_cursor_intent(user_text: str) -> bool:
    """Return ``True`` when ``user_text`` refers to something pointed/hovered on screen."""
    cleaned = _NON_DEICTIC_TIME_PHRASE_PATTERN.sub("", user_text.strip())
    if not cleaned:
        return False
    return bool(_DEICTIC_CURSOR_PATTERN.search(cleaned))


def has_crosshair_intent(user_text: str) -> bool:
    """Return ``True`` when the player explicitly asks about their FPS/3D center crosshair."""
    cleaned = user_text.strip()
    if not cleaned:
        return False
    return bool(_CROSSHAIR_INTENT_PATTERN.search(cleaned))


@dataclass(frozen=True)
class AgentRouteDecision:
    """Result of routing one outer-agent turn between light and deep models."""

    complexity: AgentComplexity
    resolved_provider: EngineName
    resolved_model: str
    resolved_model_spec: str
    needs_fine_grounding: bool
    route_reason: str
    confidence: float
    decision_latency_seconds: float
    used_decision_api: bool
    uses_cursor_pointing: bool = False

    def to_dict(self) -> dict[str, Any]:
        """Serialize into a compact JSON-safe dictionary for API responses and logs."""
        return {
            "complexity": self.complexity,
            "resolved_provider": self.resolved_provider,
            "resolved_model": self.resolved_model,
            "resolved_model_spec": self.resolved_model_spec,
            "needs_fine_grounding": self.needs_fine_grounding,
            "route_reason": self.route_reason,
            "confidence": round(self.confidence, 4),
            "decision_latency_seconds": round(self.decision_latency_seconds, 3),
            "used_decision_api": self.used_decision_api,
            "uses_cursor_pointing": self.uses_cursor_pointing,
        }


def classify_agent_query_heuristic(
    user_text: str,
) -> tuple[AgentComplexity, bool]:
    """Deterministic bilingual fallback when Decisions API is disabled or fails."""
    cleaned = user_text.strip()
    if not cleaned:
        return "light_execution", False

    if has_overlay_correction_intent(cleaned) or _FINE_GROUNDING_PATTERN.search(cleaned):
        return "deep_planning", True
    if _DEEP_PLANNING_PATTERN.search(cleaned) and not _LIGHT_EXECUTION_PATTERN.search(cleaned):
        return "deep_planning", False
    return "light_execution", False


def _read_attr_or_key(container: Any, key: str, default: Any = None) -> Any:
    if isinstance(container, Mapping):
        return container.get(key, default)
    return getattr(container, key, default)


def _safe_unit_float(value: Any, *, default: float = 0.0) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    numeric = float(value)
    if not math.isfinite(numeric):
        return default
    return max(0.0, min(1.0, numeric))


def _build_router_prompt_text(
    *,
    user_text: str,
    active_game_slug: str | None,
    watch_active: bool,
    recent_history: Sequence[Turn],
) -> str:
    sections: list[str] = [
        f"watch_active={watch_active}",
        f"game_slug={active_game_slug or 'none'}",
    ]
    tail_turns = list(recent_history)[-2:]
    if tail_turns:
        history_lines = []
        for turn in tail_turns:
            snippet = turn.text.replace("\n", " ").strip()
            if len(snippet) > 120:
                snippet = snippet[:117].rstrip() + "..."
            history_lines.append(f"{turn.role}: {snippet}")
        sections.append("recent_context:\n" + "\n".join(history_lines))
    sections.append(f"user_request: {user_text.strip()}")
    return "\n".join(sections)


def _parse_entrance_decision_answers(
    raw_result: Any,
) -> tuple[AgentComplexity, float, bool, float]:
    """Parse ``(complexity, complexity_confidence, needs_fine_grounding, decision_latency_seconds)``."""
    raw_answers = _read_attr_or_key(raw_result, "answers")
    answers: Mapping[str, Any] = raw_answers if isinstance(raw_answers, Mapping) else {}

    complexity_answer = answers.get("agent_complexity")
    raw_choice = str(_read_attr_or_key(complexity_answer, "choice", "") or "").strip()
    complexity: AgentComplexity = (
        "light_execution" if raw_choice == "light_execution" else "deep_planning"
    )
    complexity_confidence = _safe_unit_float(
        _read_attr_or_key(complexity_answer, "confidence", 0.0),
        default=0.0,
    )

    grounding_answer = answers.get("needs_fine_grounding")
    raw_probability = _read_attr_or_key(grounding_answer, "probability")
    grounding_probability = _safe_unit_float(raw_probability, default=0.0)
    needs_fine_grounding = grounding_probability >= 0.5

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
    return complexity, complexity_confidence, needs_fine_grounding, latency_seconds


def _resolve_candidate_slots(
    settings: Settings,
) -> tuple[ResolvedModelSlot, ResolvedModelSlot, ResolvedModelSlot, bool]:
    """Return ``(light_slot, deep_slot, pinned_agent_slot, decision_enabled)``."""
    routes = resolve_effective_model_routes(settings)
    light_slot = routes.medium
    if settings.agent_model and routes.agent.spec != routes.medium.spec:
        deep_slot = routes.agent
    else:
        deep_slot = routes.strong
    return light_slot, deep_slot, routes.agent, (not routes.decision.disabled)


def _slot_to_decision(
    slot: ResolvedModelSlot,
    *,
    complexity: AgentComplexity,
    needs_fine_grounding: bool,
    route_reason: str,
    confidence: float,
    decision_latency_seconds: float,
    used_decision_api: bool,
    fallback_provider: EngineName,
    uses_cursor_pointing: bool = False,
) -> AgentRouteDecision:
    provider: EngineName = slot.provider or fallback_provider
    model = slot.model or ""
    spec = slot.spec or f"{provider}:{model}"
    return AgentRouteDecision(
        complexity=complexity,
        resolved_provider=provider,
        resolved_model=model,
        resolved_model_spec=spec,
        needs_fine_grounding=needs_fine_grounding,
        route_reason=route_reason,
        confidence=confidence,
        decision_latency_seconds=decision_latency_seconds,
        used_decision_api=used_decision_api,
        uses_cursor_pointing=uses_cursor_pointing,
    )


async def route_outer_agent_request(
    *,
    user_text: str,
    settings: Settings,
    decision_callable: DecisionCallable | None = None,
    active_game_slug: str | None = None,
    watch_active: bool = False,
    recent_history: Sequence[Turn] = (),
    timeout_seconds: float = DEFAULT_AGENT_ROUTER_TIMEOUT_SECONDS,
) -> AgentRouteDecision:
    """Classify one outer-agent request and choose ``light`` vs ``deep`` + fine grounding."""
    light_slot, deep_slot, pinned_agent_slot, decision_enabled = _resolve_candidate_slots(
        settings
    )
    heuristic_complexity, heuristic_fine_grounding = classify_agent_query_heuristic(
        user_text
    )
    is_overlay_correction = has_overlay_correction_intent(user_text)
    uses_cursor_pointing = has_deictic_cursor_intent(user_text)

    if not settings.agent_auto_routing:
        pinned_slot = pinned_agent_slot if settings.agent_model else deep_slot
        return _slot_to_decision(
            pinned_slot,
            complexity=heuristic_complexity,
            needs_fine_grounding=heuristic_fine_grounding,
            route_reason="auto_routing_disabled",
            confidence=1.0,
            decision_latency_seconds=0.0,
            used_decision_api=False,
            fallback_provider=settings.engine,
            uses_cursor_pointing=uses_cursor_pointing,
        )

    if decision_callable is not None and decision_enabled:
        prompt_text = _build_router_prompt_text(
            user_text=user_text,
            active_game_slug=active_game_slug,
            watch_active=watch_active,
            recent_history=recent_history,
        )
        started_monotonic = time.perf_counter()
        try:
            raw_result = await asyncio.wait_for(
                decision_callable(
                    text=prompt_text,
                    questions=AGENT_ENTRANCE_DECISION_QUESTIONS,
                ),
                timeout=timeout_seconds,
            )
            (
                complexity,
                confidence,
                decision_fine_grounding,
                reported_latency,
            ) = _parse_entrance_decision_answers(raw_result)
            latency_seconds = (
                reported_latency
                if reported_latency > 0.0
                else max(0.0, time.perf_counter() - started_monotonic)
            )
            needs_fine_grounding = (
                decision_fine_grounding
                or heuristic_fine_grounding
                or is_overlay_correction
            )
            if needs_fine_grounding:
                complexity = "deep_planning"
                route_reason = (
                    "fine_grounding_decision"
                    if decision_fine_grounding
                    else "fine_grounding_keyword"
                )
            else:
                route_reason = (
                    "decision_light_execution"
                    if complexity == "light_execution"
                    else "decision_deep_planning"
                )
            selected_slot = light_slot if complexity == "light_execution" else deep_slot
            return _slot_to_decision(
                selected_slot,
                complexity=complexity,
                needs_fine_grounding=needs_fine_grounding,
                route_reason=route_reason,
                confidence=confidence,
                decision_latency_seconds=latency_seconds,
                used_decision_api=True,
                fallback_provider=settings.engine,
                uses_cursor_pointing=uses_cursor_pointing,
            )
        except asyncio.CancelledError:
            raise
        except (EngineError, TimeoutError, Exception):
            # Fall through gracefully to deterministic keyword routing.
            pass

    selected_slot = (
        light_slot if heuristic_complexity == "light_execution" else deep_slot
    )
    fallback_reason = (
        "heuristic_fine_grounding"
        if heuristic_fine_grounding
        else f"heuristic_{heuristic_complexity}"
    )
    return _slot_to_decision(
        selected_slot,
        complexity=heuristic_complexity,
        needs_fine_grounding=heuristic_fine_grounding,
        route_reason=fallback_reason,
        confidence=1.0,
        decision_latency_seconds=0.0,
        used_decision_api=False,
        fallback_provider=settings.engine,
        uses_cursor_pointing=uses_cursor_pointing,
    )


_OVERLAY_CORRECTION_PATTERN = re.compile(
    r"(没画到|画短|画偏|画错|没(?:有)?到|差一点|偏上|偏下|偏左|偏右|往左|往右|往上|往下"
    r"|标错|圈错|框错|指错|不是这个|位置不对|没指到|仔细看"
    r"|didn't\s+reach|too\s+short|off\s+by|wrong\s+(?:spot|box|line|route|hero|item)"
    r"|missed\s+the|shift\s+(?:left|right|up|down))",
    re.IGNORECASE,
)


def has_overlay_correction_intent(user_text: str) -> bool:
    """Return ``True`` when the player is correcting a prior overlay mark or route."""
    cleaned = user_text.strip()
    if not cleaned:
        return False
    return bool(_OVERLAY_CORRECTION_PATTERN.search(cleaned))


__all__ = [
    "AGENT_ENTRANCE_DECISION_QUESTIONS",
    "AgentComplexity",
    "AgentRouteDecision",
    "DEFAULT_AGENT_ROUTER_TIMEOUT_SECONDS",
    "classify_agent_query_heuristic",
    "has_crosshair_intent",
    "has_deictic_cursor_intent",
    "has_overlay_correction_intent",
    "route_outer_agent_request",
]
