"""Smart Overlay director hooks, cursor probing, and scene presentation mixin."""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import Awaitable, Callable
from typing import Any, Literal

from app.api.controller.chat_history import (
    _find_reply_history_item,
    _upsert_overlay_scene_history,
    _upsert_tool_activity_history,
)
from app.capture import CaptureError
from app.config import AppLanguage
from app.engines import Engine, ReplyResult
from app.events import (
    OutboundSSEEvent,
    build_outbound_overlay_scene_event,
    build_outbound_tool_activity_event,
    build_overlay_scene_payload,
)
from app.session import (
    ModelRoute,
    ReplyCompletedEvent,
    ReplyOrigin,
    ReplyTextDeltaEvent,
)


class ControllerOverlayMixin:
    """Overlay scene emission, playbook launch, cursor probing, and spatial memory."""

    def _get_active_captured_frame(self) -> Any | None:
        run = self._active_run
        if run is None or not self.is_active:
            return None
        try:
            return run.session.capture_source.latest_frame()
        except CaptureError:
            return None

    def _get_active_grounding_engine(self) -> Engine | None:
        run = self._active_run
        if run is None or not self.is_active:
            return None
        return run.session.model_engine

    def _get_active_app_language(self) -> AppLanguage:
        settings = self._load_settings_safely()
        return settings.app_language if settings is not None else "zh-CN"

    async def _resolve_director_decision_callable(
        self,
    ) -> Callable[..., Awaitable[Any]] | None:
        settings = self._load_settings_safely()
        if settings is None:
            return None
        return await self._resolve_agent_decision_callable(settings)

    def _is_overlay_director_busy(self) -> bool:
        if self._active_agent_task is not None and not self._active_agent_task.done():
            return True
        run = self._active_run
        if run is not None and run.speech_consumer is not None:
            if bool(run.speech_consumer.stats().is_speaking):
                return True
        if self._idle_speech_consumer is not None:
            if bool(self._idle_speech_consumer.stats().is_speaking):
                return True
        return False

    def _emit_overlay_dismiss_from_director(self, reason: str) -> None:
        run = self._active_run
        if run is not None and run.session_recorder is not None:
            with contextlib.suppress(Exception):
                run.session_recorder.record_overlay_dismiss(reason)
        self._broadcast_event("overlay_dismiss", {"reason": reason})

    def _probe_target_cursor(self) -> tuple[tuple[float, float] | None, int | None]:
        if self._cursor_provider is not None:
            return self._cursor_provider()
        run = self._active_run
        if run is None or not self.is_active:
            return None, None
        from app.overlay.cursor_tracker import query_game_window_cursor_normalized

        normalized_cursor, resolved_hwnd = query_game_window_cursor_normalized(
            run.target_hwnd,
            target_window_title=run.target_label,
        )
        if run.target_hwnd is None and resolved_hwnd is not None:
            run.target_hwnd = resolved_hwnd
        return normalized_cursor, resolved_hwnd

    async def _stop_ptt_cursor_sampler_discard(self) -> None:
        sampler = self._ptt_cursor_sampler
        self._ptt_cursor_sampler = None
        self._pending_ptt_cursor_snapshot = None
        if sampler is not None:
            with contextlib.suppress(Exception):
                await sampler.stop()

    def _format_overlay_spatial_memory_footnote(
        self,
        reply_id: int,
    ) -> str:
        """Build a compact internal coordinate summary for multi-turn overlay corrections.

        Because ``windows-capture`` captures only the game window and not our
        external transparent Overlay window, recording emitted coordinates in
        internal ``Turn`` history lets follow-up corrections ("标错了，往右一格")
        avoid repeating the wrong tile without polluting visible chat text or TTS.
        """
        history_entry = _find_reply_history_item(self._chat_history, reply_id)
        if history_entry is None:
            return ""
        scene_payload = history_entry.get("overlay_scene")
        if not isinstance(scene_payload, dict):
            return ""

        parts: list[str] = []
        raw_annotations = scene_payload.get("annotations")
        if isinstance(raw_annotations, list):
            for annotation in raw_annotations[:6]:
                if not isinstance(annotation, dict):
                    continue
                label = str(annotation.get("label") or "").strip()
                box_2d = annotation.get("box_2d")
                if label and isinstance(box_2d, (list, tuple)) and len(box_2d) == 4:
                    parts.append(f"{label}@{list(box_2d)}")
        raw_paths = scene_payload.get("paths")
        if isinstance(raw_paths, list):
            for path_entry in raw_paths[:4]:
                if not isinstance(path_entry, dict):
                    continue
                label = str(path_entry.get("label") or "route").strip()
                points = path_entry.get("points")
                if isinstance(points, list) and len(points) >= 2:
                    compact_points = [
                        list(point)
                        for point in points[:10]
                        if isinstance(point, (list, tuple)) and len(point) == 2
                    ]
                    if len(compact_points) >= 2:
                        parts.append(f"path:{label}@{compact_points}")
        raw_text_overlays = scene_payload.get("text_overlays")
        if isinstance(raw_text_overlays, list):
            for text_entry in raw_text_overlays[:4]:
                if not isinstance(text_entry, dict):
                    continue
                box_2d = text_entry.get("box_2d")
                if isinstance(box_2d, (list, tuple)) and len(box_2d) == 4:
                    parts.append(f"text@{list(box_2d)}")
        raw_zones = scene_payload.get("zones")
        if isinstance(raw_zones, list):
            for zone_entry in raw_zones[:4]:
                if not isinstance(zone_entry, dict):
                    continue
                label = str(zone_entry.get("label") or "zone").strip()
                box_2d = zone_entry.get("box_2d")
                if isinstance(box_2d, (list, tuple)) and len(box_2d) == 4:
                    parts.append(f"zone:{label}@{list(box_2d)}")

        if not parts:
            return ""
        return f"\n[上次 Overlay 标注坐标: {', '.join(parts)}]"

    def _emit_active_tool_sub_step(
        self,
        *,
        tool_name: str,
        sub_step: str,
        detail: str = "",
    ) -> None:
        """Broadcast a deduplicated intermediate ``tool_activity(status='progress')`` update."""
        reply_id = self._active_agent_reply_id
        if reply_id is None or reply_id in self._cancelled_agent_reply_ids:
            return
        cleaned_sub_step = sub_step.strip()
        if not cleaned_sub_step:
            return

        matched_call: dict[str, Any] | None = None
        for candidate in reversed(self._active_tool_calls):
            if candidate.get("tool_name") == tool_name:
                matched_call = candidate
                break
        if matched_call is None and self._active_tool_calls:
            matched_call = self._active_tool_calls[-1]
        if matched_call is None:
            return

        if (
            matched_call.get("last_sub_step") == cleaned_sub_step
            and matched_call.get("last_detail") == detail
        ):
            return
        matched_call["last_sub_step"] = cleaned_sub_step
        matched_call["last_detail"] = detail

        outbound_tool = build_outbound_tool_activity_event(
            event_id=self._allocate_event_id(),
            reply_id=reply_id,
            question_id=self._active_agent_question_id,
            call_id=str(matched_call["call_id"]),
            tool_name=str(matched_call["tool_name"]),
            status="progress",
            sub_step=cleaned_sub_step,
            arguments_summary=str(matched_call.get("arguments_summary") or ""),
            result_summary=detail.strip() or None,
        )
        _upsert_tool_activity_history(
            self._chat_history,
            reply_id=reply_id,
            activity_payload=outbound_tool.payload,
        )
        active_recorder_run = self._active_run
        if (
            active_recorder_run is not None
            and active_recorder_run.session_recorder is not None
        ):
            with contextlib.suppress(Exception):
                active_recorder_run.session_recorder.record_tool_activity(
                    reply_id, outbound_tool.payload
                )
        self._broadcast_outbound(outbound_tool)

    def emit_overlay_scene(
        self,
        scene: Any,
    ) -> OutboundSSEEvent | None:
        """Validate, store in history, and broadcast one ``overlay_scene`` SSE event."""
        scene_payload = build_overlay_scene_payload(scene)
        reply_id = int(scene_payload["reply_id"])
        if reply_id in self._cancelled_agent_reply_ids:
            return None
        history_entry = _find_reply_history_item(self._chat_history, reply_id)
        if history_entry is not None and history_entry.get("status") == "cancelled":
            return None
        _upsert_overlay_scene_history(
            self._chat_history,
            reply_id=reply_id,
            scene_payload=scene_payload,
        )
        run = self._active_run
        if run is not None and run.session_recorder is not None:
            with contextlib.suppress(Exception):
                run.session_recorder.record_overlay_scene(reply_id, scene_payload)
        outbound = build_outbound_overlay_scene_event(
            event_id=self._allocate_event_id(),
            scene=scene_payload,
        )
        return self._broadcast_outbound(outbound)

    def _find_latest_active_overlay_scene(self) -> dict[str, Any] | None:
        """Return the newest prior assistant ``overlay_scene`` with spatial layers."""
        for history_entry in reversed(self._chat_history):
            if history_entry.get("kind") != "assistant":
                continue
            if history_entry.get("status") == "cancelled":
                continue
            if (
                self._active_agent_reply_id is not None
                and history_entry.get("reply_id") == self._active_agent_reply_id
            ):
                continue
            scene_payload = history_entry.get("overlay_scene")
            if not isinstance(scene_payload, dict):
                continue
            if (
                scene_payload.get("annotations")
                or scene_payload.get("paths")
                or scene_payload.get("zones")
            ):
                return scene_payload
        return None

    async def _present_overlay_scene_from_agent(
        self,
        scene_input: Any,
    ) -> dict[str, Any]:
        """Hydrate icons / optional auto-located boxes and broadcast an ``overlay_scene``."""
        from app.overlay import (
            IconAssetResolver,
            OverlayScenePayload,
            extract_grounded_boxes_with_engine,
            infer_overlay_persistence_policy,
            refine_small_annotations_with_zoom,
            resolve_and_refine_paths_with_zoom,
        )

        reply_id = self._active_agent_reply_id
        if reply_id is None:
            return {
                "ok": False,
                "reason": "no_active_reply",
            }

        question_id = self._active_agent_question_id
        raw_input = dict(scene_input) if isinstance(scene_input, dict) else {}
        card_payload = raw_input.get("card")
        annotations_list = list(raw_input.get("annotations") or [])
        paths_list = list(raw_input.get("paths") or [])
        text_overlays_list = list(raw_input.get("text_overlays") or [])
        zones_list = list(raw_input.get("zones") or [])
        auto_locate_targets = list(raw_input.get("auto_locate_targets") or [])
        spoken_summary = raw_input.get("spoken_summary")

        run = self._active_run
        live_frame_bgr: Any | None = self._active_turn_frame_bgr
        game_slug: str | None = None
        settings = self._load_settings_safely()
        if run is not None and self.is_active:
            game_slug = run.session.profile.game_slug
            if live_frame_bgr is None:
                try:
                    frame = run.session.capture_source.latest_frame()
                    live_frame_bgr = frame.image_bgr if frame is not None else None
                except CaptureError:
                    live_frame_bgr = None

        previous_scene = (
            self._find_latest_active_overlay_scene()
            if self._active_agent_is_overlay_correction
            else None
        )
        excluded_boxes: list[tuple[str, tuple[int, int, int, int]]] = []
        previous_paths: list[dict[str, Any]] = []
        if isinstance(previous_scene, dict):
            for prev_annotation in previous_scene.get("annotations") or ():
                if not isinstance(prev_annotation, dict):
                    continue
                prev_label = str(prev_annotation.get("label") or "").strip()
                prev_box = prev_annotation.get("box_2d")
                if (
                    prev_label
                    and isinstance(prev_box, (list, tuple))
                    and len(prev_box) == 4
                ):
                    excluded_boxes.append(
                        (
                            prev_label,
                            (
                                int(prev_box[0]),
                                int(prev_box[1]),
                                int(prev_box[2]),
                                int(prev_box[3]),
                            ),
                        )
                    )
            for prev_path in previous_scene.get("paths") or ():
                if isinstance(prev_path, dict):
                    previous_paths.append(prev_path)

        box_grounding_tier: Literal["medium", "strong"] = (
            "strong" if self._active_agent_is_overlay_correction else "medium"
        )
        app_language: AppLanguage = (
            settings.app_language if settings is not None else "zh-CN"
        )
        if auto_locate_targets and live_frame_bgr is not None and run is not None:
            self._emit_active_tool_sub_step(
                tool_name="present_smart_overlay",
                sub_step="locating_targets",
                detail=", ".join(str(target) for target in auto_locate_targets[:3]),
            )
            located = await extract_grounded_boxes_with_engine(
                live_frame_bgr,
                auto_locate_targets,
                model_engine=run.session.model_engine,
                language=app_language,
                grounding_tier=box_grounding_tier,
                enable_zoom_refinement=True,
                excluded_boxes=excluded_boxes,
                on_zoom_refine=lambda target_label: self._emit_active_tool_sub_step(
                    tool_name="present_smart_overlay",
                    sub_step="zoom_refining",
                    detail=str(target_label),
                ),
            )
            annotations_list.extend(
                item.to_dict() if hasattr(item, "to_dict") else item.model_dump()
                for item in located
            )
            annotations_list = annotations_list[:6]
        elif (
            self._active_agent_needs_fine_grounding
            and annotations_list
            and live_frame_bgr is not None
            and run is not None
        ):
            self._emit_active_tool_sub_step(
                tool_name="present_smart_overlay",
                sub_step="zoom_refining",
                detail=f"{len(annotations_list)}",
            )
            annotations_list = await refine_small_annotations_with_zoom(
                live_frame_bgr,
                annotations_list,
                model_engine=run.session.model_engine,
                language=app_language,
                grounding_tier=box_grounding_tier,
                excluded_boxes=excluded_boxes,
            )

        if paths_list:
            paths_list = await resolve_and_refine_paths_with_zoom(
                live_frame_bgr,
                paths_list,
                model_engine=(
                    run.session.model_engine
                    if (run is not None and self.is_active)
                    else None
                ),
                language=app_language,
                grounding_tier="medium",
                previous_paths=(
                    previous_paths if self._active_agent_is_overlay_correction else ()
                ),
                user_correction_hint=(
                    self._active_agent_user_text
                    if self._active_agent_is_overlay_correction
                    else ""
                ),
                on_zoom_refine=lambda target_label: self._emit_active_tool_sub_step(
                    tool_name="present_smart_overlay",
                    sub_step="zoom_refining",
                    detail=str(target_label),
                ),
            )

        has_any_spatial = bool(
            annotations_list or paths_list or text_overlays_list or zones_list
        )
        if card_payload is None and not has_any_spatial:
            return {
                "ok": False,
                "reason": "empty_visual_scene",
                "message": "Provide card content or at least one spatial layer (annotations, paths, text_overlays, or zones).",
            }

        inferred_policy, inferred_auto_fade = infer_overlay_persistence_policy(
            card_payload,
            annotations=annotations_list,
            paths=paths_list,
            text_overlays=text_overlays_list,
            zones=zones_list,
            playbook_step=None,
        )
        effective_policy = raw_input.get("persistence_policy") or inferred_policy
        effective_auto_fade = (
            raw_input["auto_fade_seconds"]
            if raw_input.get("auto_fade_seconds") is not None
            else inferred_auto_fade
        )

        scene = OverlayScenePayload.model_validate(
            {
                "reply_id": reply_id,
                "question_id": question_id,
                "game_slug": game_slug,
                "spoken_summary": spoken_summary,
                "card": card_payload,
                "annotations": annotations_list,
                "paths": paths_list,
                "text_overlays": text_overlays_list,
                "zones": zones_list,
                "persistence_policy": effective_policy,
                "auto_fade_seconds": effective_auto_fade,
            }
        )
        self._emit_active_tool_sub_step(
            tool_name="present_smart_overlay",
            sub_step="hydrating_overlay",
            detail="",
        )
        resolver = IconAssetResolver(games_directory=self._resolved_games_directory())
        hydrated = await resolver.hydrate_overlay_scene(
            scene,
            live_frame_bgr=live_frame_bgr,
            game_slug=game_slug,
            allow_network=False,
        )
        outbound = self.emit_overlay_scene(hydrated)
        if outbound is not None:
            await self._speak_overlay_summary_immediately(
                reply_id=reply_id,
                spoken_summary=hydrated.spoken_summary,
            )
        if (
            outbound is not None
            and hydrated.persistence_policy == "scene_bound"
            and bool(hydrated.annotations)
            and hydrated.playbook_step is None
            and self.is_active
        ):
            await self._overlay_director.watch_scene_bound(
                hydrated,
                initial_frame_bgr=live_frame_bgr,
            )
        return {
            "ok": outbound is not None,
            "reply_id": reply_id,
            "card_type": hydrated.card.card_type if hydrated.card is not None else None,
            "persistence_policy": hydrated.persistence_policy,
            "auto_fade_seconds": hydrated.auto_fade_seconds,
            "annotations_count": len(hydrated.annotations),
            "paths_count": len(hydrated.paths),
            "text_overlays_count": len(hydrated.text_overlays),
            "zones_count": len(hydrated.zones),
            "resolved_annotations": [
                {
                    "annotation_id": item.annotation_id,
                    "label": item.label,
                    "box_2d": list(item.box_2d),
                }
                for item in hydrated.annotations
            ],
        }

    async def _present_overlay_playbook_from_agent(
        self,
        playbook_input: Any,
    ) -> dict[str, Any]:
        """Validate a multi-step guided playbook and launch ``OverlayDirector``."""
        from app.overlay import GuidedOverlayPlaybook

        reply_id = self._active_agent_reply_id
        if reply_id is None:
            return {"ok": False, "reason": "no_active_reply"}
        run = self._active_run
        if run is None or not self.is_active:
            return {
                "ok": False,
                "reason": "no_active_session",
                "message": "Start watching a game window before launching a guided overlay playbook.",
            }
        raw_input = dict(playbook_input) if isinstance(playbook_input, dict) else {}
        playbook = GuidedOverlayPlaybook.model_validate(
            {
                "playbook_id": f"pb-{reply_id}",
                "reply_id": reply_id,
                "question_id": self._active_agent_question_id,
                "game_slug": run.session.profile.game_slug,
                "title": raw_input.get("title") or "Guided Steps",
                "steps": raw_input.get("steps") or [],
                "abort_when": raw_input.get("abort_when"),
                "spoken_summary": raw_input.get("spoken_summary"),
            }
        )
        initial_frame_bgr = self._active_turn_frame_bgr
        if initial_frame_bgr is None:
            latest_frame = self._get_active_captured_frame()
            initial_frame_bgr = (
                getattr(latest_frame, "image_bgr", None)
                if latest_frame is not None
                else None
            )
        start_result = await self._overlay_director.start_playbook(
            playbook,
            initial_frame_bgr=initial_frame_bgr,
        )
        if start_result.get("ok"):
            await self._speak_overlay_summary_immediately(
                reply_id=reply_id,
                spoken_summary=playbook.spoken_summary,
            )
        return start_result

    async def _speak_overlay_summary_immediately(
        self,
        *,
        reply_id: int,
        spoken_summary: str | None,
    ) -> bool:
        """Speak ``spoken_summary`` right as the overlay appears (0 ms desync)."""
        cleaned_summary = (spoken_summary or "").strip()
        if (
            not cleaned_summary
            or not self._active_agent_speak_tts
            or self._preferred_muted
            or reply_id != self._active_agent_reply_id
            or reply_id in self._cancelled_agent_reply_ids
            or self._active_agent_has_streamed_text
            or reply_id in self._early_spoken_reply_ids
        ):
            return False
        started_event = self._active_agent_started_event
        settings = self._load_settings_safely()
        if started_event is None or settings is None:
            return False

        self._early_spoken_reply_ids.add(reply_id)
        self._early_spoken_summaries[reply_id] = cleaned_summary
        delta_event = ReplyTextDeltaEvent(reply_id=reply_id, text=cleaned_summary)
        flush_result = ReplyResult(
            text=cleaned_summary,
            model="overlay-spoken-summary",
            ttft_s=0.0,
            total_s=0.0,
            input_tokens=0,
            output_tokens=0,
            reasoning_tokens=0,
        )
        flush_event = ReplyCompletedEvent(
            reply_id=reply_id,
            route=ModelRoute.TACTICAL_ADVICE,
            tier="agent",
            frame_sequence=started_event.frame_sequence,
            result=flush_result,
            timestamp_epoch=time.time(),
            media_count=0,
            used_video_escalation=False,
            origin=ReplyOrigin.AGENT_CHAT,
            question_id=self._active_agent_question_id,
        )
        await self._emit_agent_tts_event(
            delta_event,
            speak_tts=True,
            settings=settings,
            started_event=started_event,
            started_tts_targets=self._active_agent_started_tts_targets,
        )
        await self._emit_agent_tts_event(
            flush_event,
            speak_tts=True,
            settings=settings,
            started_event=started_event,
            started_tts_targets=self._active_agent_started_tts_targets,
        )
        await asyncio.sleep(0)
        return True
