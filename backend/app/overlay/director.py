"""Background OverlayDirector driving scene-bound dismissal and guided playbooks.

Keeps multi-step UI guidance completely decoupled from ``_agent_turn_lock``:
the Outer Agent plans the declarative playbook once and returns immediately,
while ``OverlayDirector`` watches live frames with L0 ``FrameMotionGate`` plus
lightweight ``decide()`` calls (~0.35s, 0 output tokens) and silently updates
``overlay_scene`` steps or emits ``overlay_dismiss`` when the screen moves on.

Heavy native libraries (``cv2`` via ``FrameMotionGate``, ``encode_jpeg``,
``IconAssetResolver``) are imported lazily inside async methods so importing
``app.overlay.director`` adds zero startup overhead.
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import math
import time
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import Any

from app.config import AppLanguage
from app.engines.base import Engine
from app.overlay.schemas import (
    GuidedOverlayPlaybook,
    GuidedPlaybookStepSpec,
    OverlayPlaybookStepProgress,
    OverlayScenePayload,
    SpatialAnnotation,
)

DEFAULT_POLL_INTERVAL_SECONDS = 0.22
DEFAULT_SCENE_WATCH_MIN_LINGER_SECONDS = 4.0
DEFAULT_SCENE_WATCH_MAX_DURATION_SECONDS = 45.0
DEFAULT_SCENE_WATCH_DECIDE_COOLDOWN_SECONDS = 1.4
DEFAULT_SCENE_DISMISS_CONFIDENCE = 0.82
DEFAULT_SCENE_MOTION_RATIO = 0.08
DEFAULT_SCENE_ROI_MOTION_RATIO = 0.10
DEFAULT_MAX_BUSY_HOLD_SECONDS = 20.0

DEFAULT_PLAYBOOK_STEP_TIMEOUT_SECONDS = 90.0
DEFAULT_PLAYBOOK_DECIDE_COOLDOWN_SECONDS = 0.45
DEFAULT_PLAYBOOK_UI_SETTLE_DELAY_SECONDS = 0.18
DEFAULT_PLAYBOOK_MOTION_RATIO = 0.018
DEFAULT_PLAYBOOK_MAX_MOTION_SKIP_SECONDS = 6.0
DEFAULT_PLAYBOOK_ADVANCE_CONFIDENCE = 0.65
DEFAULT_PLAYBOOK_COMPLETE_CONFIDENCE = 0.68
DEFAULT_PLAYBOOK_ABORT_CONFIDENCE = 0.74
DEFAULT_PLAYBOOK_COMPLETE_HOLD_SECONDS = 7.0

DecisionCallable = Callable[..., Awaitable[Any]]


def _read_attr_or_key(container: Any, name: str, default: Any = None) -> Any:
    if isinstance(container, Mapping):
        return container.get(name, default)
    return getattr(container, name, default)


def _safe_confidence(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    numeric = float(value)
    if not math.isfinite(numeric):
        return 0.0
    return max(0.0, min(1.0, numeric))


def _read_choice_answer(raw_result: Any, question_name: str) -> tuple[str, float]:
    raw_answers = _read_attr_or_key(raw_result, "answers")
    answers: Mapping[str, Any] = raw_answers if isinstance(raw_answers, Mapping) else {}
    answer = answers.get(question_name)
    choice = str(_read_attr_or_key(answer, "choice", "") or "").strip()
    confidence = _safe_confidence(_read_attr_or_key(answer, "confidence", 0.0))
    return choice, confidence


def _describe_scene_for_relevance(scene: OverlayScenePayload) -> str:
    parts: list[str] = []
    if scene.card is not None:
        card_type = scene.card.card_type
        card_title = (
            getattr(scene.card, "title", None)
            or getattr(scene.card, "headline", None)
            or getattr(scene.card, "item_name", None)
            or getattr(scene.card, "target_item_name", None)
            or ""
        )
        parts.append(f"卡片类型={card_type}" + (f"({card_title})" if card_title else ""))
    if scene.annotations:
        labels = ", ".join(item.label for item in scene.annotations[:4])
        parts.append(f"高亮标注=[{labels}]")
    if scene.paths:
        labels = ", ".join(item.label or "route" for item in scene.paths[:3])
        parts.append(f"路线=[{labels}]")
    if scene.zones:
        labels = ", ".join(item.label for item in scene.zones[:3])
        parts.append(f"区域=[{labels}]")
    if scene.spoken_summary:
        parts.append(f"摘要={scene.spoken_summary}")
    return "；".join(parts) if parts else "当前画面叠加提示"


def _build_scene_relevance_questions(
    scene: OverlayScenePayload,
    *,
    has_reference_frame: bool = False,
) -> dict[str, dict[str, Any]]:
    scene_description = _describe_scene_for_relevance(scene)
    if has_reference_frame:
        instructions = (
            f"对比两张游戏截图：图 1（BEFORE）是悬浮提示刚出现时的画面，图 2（AFTER）是当前最新画面。"
            f"悬浮提示内容为（{scene_description}）。判断图 1 中提示所指向的菜单/商店/弹窗/槽位在图 2 中是否仍然存在。"
        )
        keep_description = (
            "图 2 与图 1 仍停留在同一菜单/商店/背包/选人/地图界面，原提示指向的目标槽位依然可见且有参考价值"
            "（即使背景视角晃动、小地图或技能特效有变化）。"
        )
        dismiss_description = (
            "对比图 1，图 2 中玩家已经明显关闭了该弹窗/商店/菜单、切到了完全不同的界面、"
            "或刷新/买空导致原标注槽位里的目标已经消失，继续展示只会遮挡视野。"
        )
    else:
        instructions = (
            f"屏幕上正在展示与刚才画面相关的悬浮提示卡片（{scene_description}）。"
            "判断当前最新截图是否仍然处于同一界面/上下文中，需要继续保留提示卡片。"
        )
        keep_description = (
            "玩家仍然停留在同一菜单/商店/背包/选人/地图场景中，提示信息或高亮位置仍然有效且有参考价值。"
        )
        dismiss_description = (
            "玩家已经明显关闭了刚才的弹窗/商店/菜单、切到了完全不同的游戏画面，"
            "或者原提示指向的目标已不再出现在当前屏幕中，继续展示只会遮挡视野。"
        )
    return {
        "scene_relevance": {
            "type": "choice",
            "instructions": instructions,
            "criteria": {
                "keep_showing": keep_description,
                "dismiss_now": dismiss_description,
            },
        }
    }


def _build_playbook_transition_questions(
    *,
    playbook: GuidedOverlayPlaybook,
    step_index_zero_based: int,
    has_reference_frame: bool = False,
) -> dict[str, dict[str, Any]]:
    current_step = playbook.steps[step_index_zero_based]
    total_steps = len(playbook.steps)
    is_final_step = (step_index_zero_based + 1) >= total_steps
    abort_rule = (
        playbook.abort_when
        if playbook.abort_when
        else "玩家明显放弃了该流程（例如关闭所有菜单回去开团战斗或切到无关界面）。"
    )
    frame_comparison_prefix = (
        "对比两张截图：图 1（BEFORE）是进入当前步骤时的初始画面，图 2（AFTER）是当前最新画面。"
        if has_reference_frame
        else ""
    )

    if is_final_step:
        return {
            "playbook_transition": {
                "type": "choice",
                "instructions": (
                    f"{frame_comparison_prefix}"
                    f"分步 UI 引导「{playbook.title}」当前在最后一步 "
                    f"({step_index_zero_based + 1}/{total_steps})：{current_step.instruction}。"
                    f"完成条件：{current_step.advance_when}。判断当前画面状态。"
                ),
                "criteria": {
                    "stay_current_step": (
                        "图 2 与图 1 相比玩家尚未完成最后一步操作，界面仍停留在当前步。"
                        if has_reference_frame
                        else "玩家尚未完成最后一步操作，界面仍停留在当前步。"
                    ),
                    "complete_playbook": f"当前最新画面已经满足最后一步的完成条件：{current_step.advance_when}",
                    "abort_playbook": abort_rule,
                },
            }
        }

    next_step = playbook.steps[step_index_zero_based + 1]
    return {
        "playbook_transition": {
            "type": "choice",
            "instructions": (
                f"{frame_comparison_prefix}"
                f"分步 UI 引导「{playbook.title}」当前在第 "
                f"{step_index_zero_based + 1}/{total_steps} 步：{current_step.instruction}。"
                f"进入下一步（{next_step.instruction}）的条件：{current_step.advance_when}。"
                "判断当前最新画面处于哪种状态。"
            ),
            "criteria": {
                "stay_current_step": (
                    "图 2 与图 1 相比仍停留在当前步，尚未触发下一步页面或状态。"
                    if has_reference_frame
                    else "当前画面仍停留在当前步，尚未触发下一步页面或状态。"
                ),
                "advance_next_step": f"当前最新画面已经满足进入下一步的条件：{current_step.advance_when}",
                "abort_playbook": abort_rule,
            },
        }
    }


async def _invoke_maybe_awaitable(callback: Callable[..., Any], *args: Any) -> Any:
    result = callback(*args)
    if inspect.isawaitable(result):
        return await result
    return result


class OverlayDirector:
    """Lifecycle and multi-step guided playbook executor for Smart Overlay 2.0."""

    def __init__(
        self,
        *,
        frame_provider: Callable[[], Any | None],
        decision_callable_provider: Callable[[], Awaitable[DecisionCallable | None]],
        grounding_engine_provider: Callable[[], Engine | None],
        emit_scene_callback: Callable[[OverlayScenePayload], Any],
        dismiss_callback: Callable[[str], Any],
        games_directory_provider: Callable[[], Path],
        language_provider: Callable[[], AppLanguage],
        is_busy_callback: Callable[[], bool] | None = None,
        ui_settle_delay_seconds: float = DEFAULT_PLAYBOOK_UI_SETTLE_DELAY_SECONDS,
        complete_hold_seconds: float = DEFAULT_PLAYBOOK_COMPLETE_HOLD_SECONDS,
        poll_interval_seconds: float = DEFAULT_POLL_INTERVAL_SECONDS,
        monotonic_clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._frame_provider = frame_provider
        self._decision_callable_provider = decision_callable_provider
        self._grounding_engine_provider = grounding_engine_provider
        self._emit_scene_callback = emit_scene_callback
        self._dismiss_callback = dismiss_callback
        self._games_directory_provider = games_directory_provider
        self._language_provider = language_provider
        self._is_busy_callback = is_busy_callback
        self._ui_settle_delay_seconds = max(0.0, float(ui_settle_delay_seconds))
        self._complete_hold_seconds = max(0.0, float(complete_hold_seconds))
        self._poll_interval_seconds = max(0.05, float(poll_interval_seconds))
        self._monotonic_clock = monotonic_clock

        self._generation_id = 0
        self._watcher_task: asyncio.Task[None] | None = None
        self._active_playbook_id: str | None = None
        self._active_playbook_step_index: int | None = None

    @property
    def active_generation_id(self) -> int:
        return self._generation_id

    @property
    def is_watching(self) -> bool:
        return self._watcher_task is not None and not self._watcher_task.done()

    @property
    def active_playbook_id(self) -> str | None:
        return self._active_playbook_id if self.is_watching else None

    @property
    def active_playbook_step_index(self) -> int | None:
        return self._active_playbook_step_index if self.is_watching else None

    async def cancel_active_watcher(self) -> None:
        """Invalidate and cancel any running scene-bound or playbook watcher."""
        self._generation_id += 1
        self._active_playbook_id = None
        self._active_playbook_step_index = None
        task = self._watcher_task
        self._watcher_task = None
        if task is None or task.done():
            return
        if asyncio.current_task() is task:
            return
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    async def watch_scene_bound(
        self,
        scene: OverlayScenePayload,
        *,
        initial_frame_bgr: Any | None = None,
        min_linger_seconds: float = DEFAULT_SCENE_WATCH_MIN_LINGER_SECONDS,
        max_duration_seconds: float = DEFAULT_SCENE_WATCH_MAX_DURATION_SECONDS,
        decide_cooldown_seconds: float = DEFAULT_SCENE_WATCH_DECIDE_COOLDOWN_SECONDS,
    ) -> None:
        """Watch a ``scene_bound`` card and dismiss when the underlying UI closes."""
        await self.cancel_active_watcher()
        if scene.persistence_policy != "scene_bound" or scene.playbook_step is not None:
            return
        expected_generation = self._generation_id
        self._watcher_task = asyncio.create_task(
            self._run_scene_bound_loop(
                expected_generation=expected_generation,
                scene=scene,
                initial_frame_bgr=initial_frame_bgr,
                min_linger_seconds=max(0.0, float(min_linger_seconds)),
                max_duration_seconds=max(1.0, float(max_duration_seconds)),
                decide_cooldown_seconds=max(0.0, float(decide_cooldown_seconds)),
            ),
            name=f"overlay-scene-watch-{expected_generation}",
        )

    async def _run_scene_bound_loop(
        self,
        *,
        expected_generation: int,
        scene: OverlayScenePayload,
        initial_frame_bgr: Any | None,
        min_linger_seconds: float,
        max_duration_seconds: float,
        decide_cooldown_seconds: float,
    ) -> None:
        from app.encode import encode_jpeg
        from app.overlay.vision import crop_bgr_box_2d
        from app.session.gating import FrameMotionGate

        started_monotonic = self._monotonic_clock()
        ready_since_monotonic: float | None = None
        last_decision_monotonic = float("-inf")
        last_seen_sequence: int | None = None

        reference_jpeg_bytes: bytes | None = None
        if initial_frame_bgr is not None:
            with contextlib.suppress(Exception):
                reference_jpeg_bytes = await asyncio.to_thread(
                    encode_jpeg,
                    initial_frame_bgr,
                    max_side=1280,
                    quality=78,
                )

        use_local_roi_gates = bool(scene.annotations)
        roi_gate_entries: list[tuple[tuple[int, int, int, int], FrameMotionGate]] = []
        full_frame_motion_gate: FrameMotionGate | None = None
        if use_local_roi_gates:
            for annotation in scene.annotations[:6]:
                roi_gate = FrameMotionGate(
                    min_changed_pixel_ratio=DEFAULT_SCENE_ROI_MOTION_RATIO,
                    max_motion_skip_seconds=120.0,
                    thumbnail_width=32,
                    thumbnail_height=32,
                )
                if initial_frame_bgr is not None:
                    roi_crop = crop_bgr_box_2d(
                        initial_frame_bgr,
                        annotation.box_2d,
                        padding_ratio=0.06,
                    )
                    if roi_crop is not None:
                        roi_gate.evaluate(roi_crop, now_monotonic=started_monotonic)
                roi_gate_entries.append((annotation.box_2d, roi_gate))
        else:
            full_frame_motion_gate = FrameMotionGate(
                min_changed_pixel_ratio=DEFAULT_SCENE_MOTION_RATIO,
                max_motion_skip_seconds=120.0,
            )
            if initial_frame_bgr is not None:
                full_frame_motion_gate.evaluate(
                    initial_frame_bgr,
                    now_monotonic=started_monotonic,
                )

        while expected_generation == self._generation_id:
            await asyncio.sleep(self._poll_interval_seconds)
            if expected_generation != self._generation_id:
                return

            now_monotonic = self._monotonic_clock()
            total_elapsed_seconds = now_monotonic - started_monotonic
            if total_elapsed_seconds >= max_duration_seconds:
                return

            if (
                self._is_busy_callback is not None
                and total_elapsed_seconds < DEFAULT_MAX_BUSY_HOLD_SECONDS
            ):
                busy_now = False
                with contextlib.suppress(Exception):
                    busy_now = bool(self._is_busy_callback())
                if busy_now:
                    ready_since_monotonic = None
                    continue

            if ready_since_monotonic is None:
                ready_since_monotonic = now_monotonic
            if (now_monotonic - ready_since_monotonic) < min_linger_seconds:
                continue

            frame = self._frame_provider()
            if frame is None or getattr(frame, "image_bgr", None) is None:
                continue
            frame_sequence = getattr(frame, "sequence", None)
            if (
                isinstance(frame_sequence, int)
                and last_seen_sequence is not None
                and frame_sequence == last_seen_sequence
            ):
                continue
            if isinstance(frame_sequence, int):
                last_seen_sequence = frame_sequence

            if reference_jpeg_bytes is None:
                with contextlib.suppress(Exception):
                    reference_jpeg_bytes = await asyncio.to_thread(
                        encode_jpeg,
                        frame.image_bgr,
                        max_side=1280,
                        quality=78,
                    )

            should_evaluate_frame = False
            if use_local_roi_gates:
                for annotation_box, roi_gate in roi_gate_entries:
                    roi_crop = crop_bgr_box_2d(
                        frame.image_bgr,
                        annotation_box,
                        padding_ratio=0.06,
                    )
                    if roi_crop is None:
                        continue
                    roi_result = roi_gate.evaluate(
                        roi_crop,
                        now_monotonic=now_monotonic,
                    )
                    if roi_result.should_evaluate:
                        should_evaluate_frame = True
            elif full_frame_motion_gate is not None:
                motion_result = full_frame_motion_gate.evaluate(
                    frame.image_bgr,
                    now_monotonic=now_monotonic,
                )
                should_evaluate_frame = motion_result.should_evaluate

            if not should_evaluate_frame:
                continue
            if (now_monotonic - last_decision_monotonic) < decide_cooldown_seconds:
                continue

            decision_callable = await self._decision_callable_provider()
            if decision_callable is None:
                return

            has_reference_frame = reference_jpeg_bytes is not None
            questions = _build_scene_relevance_questions(
                scene,
                has_reference_frame=has_reference_frame,
            )
            try:
                current_jpeg_bytes = await asyncio.to_thread(
                    encode_jpeg,
                    frame.image_bgr,
                    max_side=1280,
                    quality=78,
                )
                images_tuple = (
                    (reference_jpeg_bytes, current_jpeg_bytes)
                    if reference_jpeg_bytes is not None
                    else (current_jpeg_bytes,)
                )
                last_decision_monotonic = now_monotonic
                decision_result = await decision_callable(
                    text=(
                        "Compare BEFORE (Image #1) vs AFTER (Image #2) to check whether "
                        "the overlay hint is still relevant to this screen."
                        if has_reference_frame
                        else "Check whether the overlay hint is still relevant to this screen."
                    ),
                    questions=questions,
                    images=images_tuple,
                    mime_type="image/jpeg",
                    resolution="medium",
                )
            except asyncio.CancelledError:
                raise
            except Exception:
                continue

            if expected_generation != self._generation_id:
                return
            choice, confidence = _read_choice_answer(decision_result, "scene_relevance")
            if choice == "dismiss_now" and confidence >= DEFAULT_SCENE_DISMISS_CONFIDENCE:
                await _invoke_maybe_awaitable(self._dismiss_callback, "scene_changed")
                return

    async def _build_step_scene(
        self,
        *,
        playbook: GuidedOverlayPlaybook,
        step_index_zero_based: int,
        frame_bgr: Any | None,
    ) -> OverlayScenePayload:
        from app.overlay.assets import IconAssetResolver
        from app.overlay.scene_builder import extract_grounded_boxes_with_engine

        step_spec: GuidedPlaybookStepSpec = playbook.steps[step_index_zero_based]
        step_number = step_index_zero_based + 1
        total_steps = len(playbook.steps)
        next_preview = (
            playbook.steps[step_index_zero_based + 1].instruction
            if step_number < total_steps
            else None
        )

        annotations: list[SpatialAnnotation] = [
            SpatialAnnotation(
                annotation_id=annotation.annotation_id,
                box_2d=annotation.box_2d,
                label=annotation.label,
                style=annotation.style,
                tone=annotation.tone,
                step_number=step_number,
            )
            for annotation in step_spec.annotations[:4]
        ]

        grounding_engine = self._grounding_engine_provider()
        if (
            step_spec.auto_locate_targets
            and frame_bgr is not None
            and grounding_engine is not None
        ):
            located = await extract_grounded_boxes_with_engine(
                frame_bgr,
                list(step_spec.auto_locate_targets[:3]),
                model_engine=grounding_engine,
                language=self._language_provider(),
                grounding_tier="fast",
                enable_zoom_refinement=True,
            )
            for item in located:
                annotations.append(
                    SpatialAnnotation(
                        annotation_id=f"pb-{step_number}-{item.annotation_id}",
                        box_2d=item.box_2d,
                        label=item.label,
                        style=item.style,
                        tone=step_spec.tone,
                        step_number=step_number,
                    )
                )

        progress = OverlayPlaybookStepProgress(
            playbook_id=playbook.playbook_id,
            title=playbook.title,
            step_index=step_number,
            total_steps=total_steps,
            instruction=step_spec.instruction,
            next_step_preview=next_preview,
        )
        raw_scene = OverlayScenePayload(
            reply_id=playbook.reply_id,
            question_id=playbook.question_id,
            game_slug=playbook.game_slug,
            spoken_summary=playbook.spoken_summary if step_number == 1 else None,
            card=None,
            annotations=tuple(annotations[:6]),
            persistence_policy="scene_bound",
            auto_fade_seconds=90,
            playbook_step=progress,
        )
        resolver = IconAssetResolver(games_directory=self._games_directory_provider())
        return await resolver.hydrate_overlay_scene(
            raw_scene,
            live_frame_bgr=frame_bgr,
            game_slug=playbook.game_slug,
            allow_network=False,
        )

    async def start_playbook(
        self,
        playbook: GuidedOverlayPlaybook,
        *,
        initial_frame_bgr: Any | None = None,
        step_timeout_seconds: float = DEFAULT_PLAYBOOK_STEP_TIMEOUT_SECONDS,
        decide_cooldown_seconds: float = DEFAULT_PLAYBOOK_DECIDE_COOLDOWN_SECONDS,
    ) -> dict[str, Any]:
        """Ground and emit Step 1 immediately, then advance silently in the background."""
        await self.cancel_active_watcher()
        expected_generation = self._generation_id
        self._active_playbook_id = playbook.playbook_id
        self._active_playbook_step_index = 1

        effective_initial_frame = initial_frame_bgr
        if effective_initial_frame is None:
            latest_frame = self._frame_provider()
            if latest_frame is not None:
                effective_initial_frame = getattr(latest_frame, "image_bgr", None)

        first_scene = await self._build_step_scene(
            playbook=playbook,
            step_index_zero_based=0,
            frame_bgr=effective_initial_frame,
        )
        if expected_generation != self._generation_id:
            return {
                "ok": False,
                "reason": "superseded",
                "playbook_id": playbook.playbook_id,
            }

        await _invoke_maybe_awaitable(self._emit_scene_callback, first_scene)
        self._watcher_task = asyncio.create_task(
            self._run_playbook_loop(
                expected_generation=expected_generation,
                playbook=playbook,
                initial_frame_bgr=effective_initial_frame,
                step_timeout_seconds=max(2.0, float(step_timeout_seconds)),
                decide_cooldown_seconds=max(0.0, float(decide_cooldown_seconds)),
            ),
            name=f"overlay-playbook-{playbook.playbook_id}",
        )
        return {
            "ok": True,
            "playbook_id": playbook.playbook_id,
            "title": playbook.title,
            "current_step": 1,
            "total_steps": len(playbook.steps),
            "step_1_annotations_count": len(first_scene.annotations),
            "resolved_annotations": [
                {
                    "annotation_id": item.annotation_id,
                    "label": item.label,
                    "box_2d": list(item.box_2d),
                }
                for item in first_scene.annotations
            ],
        }

    async def _run_playbook_loop(
        self,
        *,
        expected_generation: int,
        playbook: GuidedOverlayPlaybook,
        initial_frame_bgr: Any | None,
        step_timeout_seconds: float,
        decide_cooldown_seconds: float,
    ) -> None:
        from app.encode import encode_jpeg
        from app.session.gating import FrameMotionGate

        current_index = 0
        total_steps = len(playbook.steps)
        step_started_monotonic = self._monotonic_clock()
        last_decision_monotonic = float("-inf")
        last_seen_sequence: int | None = None

        motion_gate = FrameMotionGate(
            min_changed_pixel_ratio=DEFAULT_PLAYBOOK_MOTION_RATIO,
            max_motion_skip_seconds=DEFAULT_PLAYBOOK_MAX_MOTION_SKIP_SECONDS,
        )
        step_reference_jpeg_bytes: bytes | None = None
        if initial_frame_bgr is not None:
            motion_gate.evaluate(initial_frame_bgr, now_monotonic=step_started_monotonic)
            with contextlib.suppress(Exception):
                step_reference_jpeg_bytes = await asyncio.to_thread(
                    encode_jpeg,
                    initial_frame_bgr,
                    max_side=1280,
                    quality=78,
                )

        try:
            while expected_generation == self._generation_id and current_index < total_steps:
                await asyncio.sleep(self._poll_interval_seconds)
                if expected_generation != self._generation_id:
                    return

                now_monotonic = self._monotonic_clock()
                if (now_monotonic - step_started_monotonic) >= step_timeout_seconds:
                    await _invoke_maybe_awaitable(self._dismiss_callback, "playbook_timeout")
                    return

                frame = self._frame_provider()
                if frame is None or getattr(frame, "image_bgr", None) is None:
                    continue
                frame_sequence = getattr(frame, "sequence", None)
                if (
                    isinstance(frame_sequence, int)
                    and last_seen_sequence is not None
                    and frame_sequence == last_seen_sequence
                ):
                    continue
                if isinstance(frame_sequence, int):
                    last_seen_sequence = frame_sequence

                if step_reference_jpeg_bytes is None:
                    with contextlib.suppress(Exception):
                        step_reference_jpeg_bytes = await asyncio.to_thread(
                            encode_jpeg,
                            frame.image_bgr,
                            max_side=1280,
                            quality=78,
                        )

                motion_result = motion_gate.evaluate(
                    frame.image_bgr,
                    now_monotonic=now_monotonic,
                )
                if not motion_result.should_evaluate:
                    continue
                if (now_monotonic - last_decision_monotonic) < decide_cooldown_seconds:
                    continue

                decision_callable = await self._decision_callable_provider()
                if decision_callable is None:
                    return

                has_reference_frame = step_reference_jpeg_bytes is not None
                questions = _build_playbook_transition_questions(
                    playbook=playbook,
                    step_index_zero_based=current_index,
                    has_reference_frame=has_reference_frame,
                )
                try:
                    current_jpeg_bytes = await asyncio.to_thread(
                        encode_jpeg,
                        frame.image_bgr,
                        max_side=1280,
                        quality=80,
                    )
                    images_tuple = (
                        (step_reference_jpeg_bytes, current_jpeg_bytes)
                        if step_reference_jpeg_bytes is not None
                        else (current_jpeg_bytes,)
                    )
                    last_decision_monotonic = now_monotonic
                    decision_result = await decision_callable(
                        text=(
                            f"Compare BEFORE (Image #1) vs AFTER (Image #2) for guided overlay "
                            f"playbook '{playbook.title}' step {current_index + 1}/{total_steps}."
                            if has_reference_frame
                            else f"Evaluate guided overlay playbook '{playbook.title}' "
                            f"step {current_index + 1}/{total_steps}."
                        ),
                        questions=questions,
                        images=images_tuple,
                        mime_type="image/jpeg",
                        resolution="medium",
                    )
                except asyncio.CancelledError:
                    raise
                except Exception:
                    continue

                if expected_generation != self._generation_id:
                    return

                choice, confidence = _read_choice_answer(
                    decision_result, "playbook_transition"
                )
                if (
                    choice == "advance_next_step"
                    and (current_index + 1) < total_steps
                    and confidence >= DEFAULT_PLAYBOOK_ADVANCE_CONFIDENCE
                ):
                    if self._ui_settle_delay_seconds > 0:
                        await asyncio.sleep(self._ui_settle_delay_seconds)
                        if expected_generation != self._generation_id:
                            return
                    settled_frame = self._frame_provider()
                    settled_bgr = (
                        settled_frame.image_bgr
                        if (
                            settled_frame is not None
                            and getattr(settled_frame, "image_bgr", None) is not None
                        )
                        else frame.image_bgr
                    )
                    next_index = current_index + 1
                    next_scene = await self._build_step_scene(
                        playbook=playbook,
                        step_index_zero_based=next_index,
                        frame_bgr=settled_bgr,
                    )
                    if expected_generation != self._generation_id:
                        return
                    current_index = next_index
                    self._active_playbook_step_index = current_index + 1
                    step_started_monotonic = self._monotonic_clock()
                    motion_gate.reset()
                    motion_gate.evaluate(
                        settled_bgr,
                        now_monotonic=step_started_monotonic,
                    )
                    with contextlib.suppress(Exception):
                        step_reference_jpeg_bytes = await asyncio.to_thread(
                            encode_jpeg,
                            settled_bgr,
                            max_side=1280,
                            quality=78,
                        )
                    # Silent visual-only transition: zero TTS speech and zero audio cues.
                    await _invoke_maybe_awaitable(self._emit_scene_callback, next_scene)
                elif (
                    choice == "complete_playbook"
                    and (current_index + 1) >= total_steps
                    and confidence >= DEFAULT_PLAYBOOK_COMPLETE_CONFIDENCE
                ):
                    if self._complete_hold_seconds > 0:
                        await asyncio.sleep(self._complete_hold_seconds)
                    if expected_generation != self._generation_id:
                        return
                    await _invoke_maybe_awaitable(
                        self._dismiss_callback, "playbook_completed"
                    )
                    return
                elif (
                    choice == "abort_playbook"
                    and confidence >= DEFAULT_PLAYBOOK_ABORT_CONFIDENCE
                ):
                    await _invoke_maybe_awaitable(
                        self._dismiss_callback, "playbook_aborted"
                    )
                    return
        finally:
            if expected_generation == self._generation_id:
                self._active_playbook_id = None
                self._active_playbook_step_index = None


__all__ = [
    "DEFAULT_MAX_BUSY_HOLD_SECONDS",
    "DEFAULT_PLAYBOOK_ABORT_CONFIDENCE",
    "DEFAULT_PLAYBOOK_ADVANCE_CONFIDENCE",
    "DEFAULT_PLAYBOOK_COMPLETE_CONFIDENCE",
    "DEFAULT_PLAYBOOK_COMPLETE_HOLD_SECONDS",
    "DEFAULT_PLAYBOOK_DECIDE_COOLDOWN_SECONDS",
    "DEFAULT_PLAYBOOK_MAX_MOTION_SKIP_SECONDS",
    "DEFAULT_PLAYBOOK_MOTION_RATIO",
    "DEFAULT_PLAYBOOK_STEP_TIMEOUT_SECONDS",
    "DEFAULT_PLAYBOOK_UI_SETTLE_DELAY_SECONDS",
    "DEFAULT_POLL_INTERVAL_SECONDS",
    "DEFAULT_SCENE_DISMISS_CONFIDENCE",
    "DEFAULT_SCENE_MOTION_RATIO",
    "DEFAULT_SCENE_ROI_MOTION_RATIO",
    "DEFAULT_SCENE_WATCH_DECIDE_COOLDOWN_SECONDS",
    "DEFAULT_SCENE_WATCH_MAX_DURATION_SECONDS",
    "DEFAULT_SCENE_WATCH_MIN_LINGER_SECONDS",
    "OverlayDirector",
]
