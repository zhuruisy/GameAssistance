"""Smart Overlay and Guided Playbook LangChain tools for the Outer Agent."""

from __future__ import annotations

import json
import time
from typing import Any, Literal

from langchain_core.tools import BaseTool, tool

from app.agent.base import AgentRuntimePort
from app.agent.tools.core_tools import _safe_report_sub_step
from app.agent.tools.schemas import (
    GuidedOverlayStepInput,
    PresentGuidedOverlayPlaybookInput,
    PresentOverlayAffixRowInput,
    PresentOverlayAnnotationInput,
    PresentOverlayBulletInput,
    PresentOverlayComboStepInput,
    PresentOverlayItemInput,
    PresentOverlayPathInput,
    PresentOverlayRecipeComponentInput,
    PresentOverlayTextOverlayInput,
    PresentOverlayThreatTargetInput,
    PresentOverlayTimerInput,
    PresentOverlayZoneInput,
    PresentSmartOverlayInput,
)
from app.config import AppLanguage, Settings


def build_overlay_agent_tools(
    runtime: AgentRuntimePort,
    *,
    settings: Settings,
    reply_language: AppLanguage | None = None,
) -> tuple[BaseTool, ...]:
    """Construct the 2 Smart Overlay LangChain ``@tool`` instances."""
    active_language: AppLanguage = (
        reply_language if reply_language is not None else settings.app_language
    )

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
                    "region_hint": path.region_hint.strip() or None,
                    "waypoint_targets": [
                        item.strip() for item in path.waypoint_targets if item.strip()
                    ][:8],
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

    @tool("present_guided_overlay_playbook", args_schema=PresentGuidedOverlayPlaybookInput)
    async def present_guided_overlay_playbook(
        title: str,
        steps: list[GuidedOverlayStepInput],
        abort_when: str = "",
        spoken_summary: str = "",
    ) -> str:
        """为跨多页面/多标签的点击任务启动后台静默分步引导（一次规划 2..6 步，后端按画面条件自动静默推进下一步高亮，无需再次占用对话锁）。"""
        if len(steps) < 2 or len(steps) > 6:
            return json.dumps(
                {
                    "ok": False,
                    "reason": "invalid_steps_count",
                    "message": "present_guided_overlay_playbook requires between 2 and 6 steps.",
                },
                ensure_ascii=False,
            )
        _safe_report_sub_step(
            runtime,
            "present_guided_overlay_playbook",
            "locating_targets",
            title,
        )
        playbook_request: dict[str, Any] = {
            "title": title.strip(),
            "steps": [
                {
                    "instruction": step.instruction,
                    "advance_when": step.advance_when,
                    "auto_locate_targets": list(step.auto_locate_targets[:3]),
                    "annotations": [
                        {
                            "annotation_id": annotation.annotation_id,
                            "box_2d": annotation.box_2d,
                            "label": annotation.label,
                            "style": annotation.style,
                            "tone": annotation.tone,
                            "step_number": step_index,
                        }
                        for annotation in step.annotations[:4]
                    ],
                    "tone": step.tone,
                }
                for step_index, step in enumerate(steps[:6], start=1)
            ],
            "abort_when": abort_when.strip() or None,
            "spoken_summary": spoken_summary.strip() or None,
        }
        result = await runtime.present_overlay_playbook(playbook_request)
        return json.dumps(result, ensure_ascii=False)

    return (
        present_smart_overlay,
        present_guided_overlay_playbook,
    )
