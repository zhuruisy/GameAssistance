"""AgentRuntimePort adapter bridging outer-agent tools to SessionController."""

from __future__ import annotations

import contextlib
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from app.api.controller.helpers import (
    DEFAULT_AGENT_VISION_JPEG_QUALITY,
    DEFAULT_AGENT_VISION_MAX_SIDE,
)
from app.api.schemas import SessionStartRequest
from app.capture import CaptureError
from app.encode import encode_jpeg
from app.engines import Engine
from app.state import slugify_game_name

if TYPE_CHECKING:
    from app.api.controller.core import SessionController


class _ControllerAgentRuntimePort:
    """``AgentRuntimePort`` adapter exposing controller and active watch capabilities to tools."""

    def __init__(self, controller: SessionController) -> None:
        self._controller = controller

    @property
    def games_directory(self) -> Path:
        return self._controller._resolved_games_directory()

    @property
    def model_engine(self) -> Engine | None:
        run = self._controller._active_run
        if run is None or not self._controller.is_active:
            return None
        return run.session.model_engine

    def get_status_and_state(self) -> dict[str, Any]:
        return self._controller.snapshot_payload()

    def read_latest_session_log_summary(
        self,
        *,
        game_slug: str | None = None,
    ) -> dict[str, Any] | None:
        run = self._controller._active_run
        if run is not None and run.session_recorder is not None:
            with contextlib.suppress(Exception):
                run.session_recorder.flush()
        from app.agent.tools import summarize_latest_session_log

        return summarize_latest_session_log(
            self._controller._resolved_sessions_log_directory(),
            game_slug=game_slug,
        )

    async def start_watch(
        self,
        *,
        window_name: str,
        game_name: str | None = None,
        pacing: str = "auto",
    ) -> dict[str, Any]:
        normalized_pacing: Literal["auto", "fast", "balanced", "strategy"] = (
            pacing
            if pacing in ("auto", "fast", "balanced", "strategy")
            else "auto"
        )
        start_request = SessionStartRequest(
            window_name=window_name,
            game_name=game_name,
            pacing=normalized_pacing,
        )
        snapshot = await self._controller.start(start_request)
        self._controller._guard_active_run_if_agent_turn_in_progress()
        return snapshot

    async def stop_watch(self) -> dict[str, Any]:
        return await self._controller.stop(reason="agent_stop")

    async def pause_watch(self) -> dict[str, Any]:
        return await self._controller.pause()

    async def resume_watch(self) -> dict[str, Any]:
        return await self._controller.resume()

    async def set_mute(self, *, muted: bool) -> dict[str, Any]:
        return await self._controller.mute(muted=muted)

    def get_live_frame_jpeg(self) -> bytes | None:
        run = self._controller._active_run
        if run is None or not self._controller.is_active:
            return None
        try:
            frame = run.session.capture_source.latest_frame()
        except CaptureError:
            return None
        if frame is None:
            return None
        return encode_jpeg(
            frame.image_bgr,
            max_side=max(
                run.session.config.jpeg_max_side,
                DEFAULT_AGENT_VISION_MAX_SIDE,
            ),
            quality=max(
                run.session.config.jpeg_quality,
                DEFAULT_AGENT_VISION_JPEG_QUALITY,
            ),
        )

    def get_live_frame_bgr(self) -> Any | None:
        run = self._controller._active_run
        if run is None or not self._controller.is_active:
            return None
        try:
            frame = run.session.capture_source.latest_frame()
        except CaptureError:
            return None
        return frame.image_bgr if frame is not None else None

    async def get_recent_mp4(self, *, duration_seconds: float = 8.0) -> bytes | None:
        run = self._controller._active_run
        if run is None or not self._controller.is_active:
            return None
        try:
            clip = await run.session.capture_source.recent_mp4(duration_seconds)
        except (CaptureError, NotImplementedError):
            return None
        if clip.frame_count < 1 or not clip.mp4_bytes:
            return None
        return clip.mp4_bytes

    async def bootstrap_match(self, *, force: bool = True) -> dict[str, Any]:
        run = self._controller._active_run
        if run is None or not self._controller.is_active:
            return {
                "ok": False,
                "reason": "no_active_session",
                "message": "当前没有运行中的观战会话，请先连接游戏窗口。",
            }
        result = await run.session.bootstrap_match(force=force)
        if result is None:
            return {
                "ok": False,
                "reason": "bootstrap_failed",
                "message": "开局建档未能完成，请稍后重试。",
            }
        return {
            "ok": True,
            "model": result.model,
            "match_phase": result.match_phase,
            "is_final_in_game_roster": result.is_final_in_game_roster,
            "latency_seconds": round(result.latency_seconds, 3),
            "summary_note": result.summary_note,
            "anchored_fields": [
                {
                    "field_name": field_item.field_name,
                    "label": field_item.label,
                    "value": field_item.value,
                    "confidence": round(field_item.confidence, 3),
                }
                for field_item in result.anchored_fields
            ],
        }

    def reload_active_profile(
        self,
        *,
        game_slug: str | None = None,
    ) -> dict[str, Any]:
        run = self._controller._active_run
        if run is None or not self._controller.is_active:
            return {"reloaded": False, "game_slug": game_slug}
        if game_slug and slugify_game_name(game_slug) != run.session.profile.game_slug:
            return {
                "reloaded": False,
                "game_slug": run.session.profile.game_slug,
            }
        updated_profile = run.session.reload_profile()
        return {
            "reloaded": True,
            "game_slug": updated_profile.game_slug,
            "has_custom_wiki": updated_profile.has_custom_wiki,
            "hud_regions_count": len(updated_profile.hud_regions),
        }

    async def present_overlay_scene(
        self,
        scene_input: Any,
    ) -> dict[str, Any]:
        return await self._controller._present_overlay_scene_from_agent(scene_input)

    async def present_overlay_playbook(
        self,
        playbook_input: Any,
    ) -> dict[str, Any]:
        return await self._controller._present_overlay_playbook_from_agent(playbook_input)

    def report_tool_sub_step(
        self,
        *,
        tool_name: str,
        sub_step: str,
        detail: str = "",
    ) -> None:
        self._controller._emit_active_tool_sub_step(
            tool_name=tool_name,
            sub_step=sub_step,
            detail=detail,
        )
