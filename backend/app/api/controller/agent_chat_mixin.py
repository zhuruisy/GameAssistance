"""Direct ask, outer LangChain agent chat, routing, and cancellation mixin."""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import Any, Literal

from app.agent import (
    AgentBackend,
    AgentPhaseEvent,
    AgentRunRequest,
    ToolActivityEvent,
    route_outer_agent_request,
)
from app.api.controller.chat_history import (
    _record_chat_history_event,
    _upsert_tool_activity_history,
)
from app.api.controller.helpers import (
    DEFAULT_AGENT_STATIC_WIKI_MAX_CHARS,
    DEFAULT_AGENT_VISION_JPEG_QUALITY,
    DEFAULT_AGENT_VISION_MAX_SIDE,
    SessionConflictError,
    _put_tts_event_nowait,
    _redact_secrets,
    trim_conversation_turns_in_blocks,
)
from app.api.schemas import ChatRequest, SessionAskRequest
from app.capture import CaptureError
from app.config import AppLanguage, Settings
from app.encode import encode_jpeg
from app.engines import (
    EngineError,
    ReplyDone,
    ReplyResult,
    TextDelta,
    Turn,
    create_engine,
)
from app.events import (
    OutboundSSEEvent,
    build_outbound_event_from_session_event,
    build_outbound_tool_activity_event,
)
from app.session import (
    ModelRoute,
    ReplyCancelledEvent,
    ReplyCompletedEvent,
    ReplyOrigin,
    ReplyPhaseEvent,
    ReplyStartedEvent,
    ReplyTextDeltaEvent,
    SessionErrorEvent,
    SessionEvent,
    SessionStatus,
    UserQuestionEvent,
)
from app.state import load_game_profile, slugify_game_name
from app.voice import VoiceInputSource


class ControllerAgentChatMixin:
    """Direct screenshot asks, outer-agent chat streaming, and turn cancellation."""

    async def _cancel_active_agent_turn(self) -> bool:
        """Cancel any in-flight outer agent stream without cancelling the current task."""
        agent_task = self._active_agent_task
        reply_id = self._active_agent_reply_id
        if (
            agent_task is None
            or agent_task.done()
            or reply_id is None
            or asyncio.current_task() is agent_task
        ):
            return False

        self._cancelled_agent_reply_ids.add(reply_id)
        agent_task.cancel()
        try:
            await agent_task
        except asyncio.CancelledError:
            if agent_task.cancelled():
                return True
            self._cancelled_agent_reply_ids.discard(reply_id)
            raise
        except Exception:
            self._cancelled_agent_reply_ids.discard(reply_id)
            return False

        self._cancelled_agent_reply_ids.discard(reply_id)
        return False

    async def _cancel_active_reply_and_tts(
        self,
        *,
        reason: str = "user_cancel",
    ) -> tuple[bool, bool]:
        """Cancel active agent turn, watch reply, and all TTS without stopping mic recording."""
        agent_cancelled = await self._cancel_active_agent_turn()

        run = self._active_run
        session_cancelled = False
        if run is not None and run.session.status in (
            SessionStatus.RUNNING,
            SessionStatus.PAUSED,
        ):
            session_cancelled = await run.session.cancel_reply()

        tts_interrupted = await self._interrupt_all_tts(reason=reason)
        return bool(agent_cancelled or session_cancelled), bool(tts_interrupted)

    async def _run_direct_session_ask(
        self,
        *,
        question_text: str,
        tier: Literal["fast", "medium", "strong"],
        input_source: VoiceInputSource = "text",
    ) -> dict[str, Any]:
        """Delegate a direct screenshot-grounded question onto the active ``WatchSession``."""
        run = self._active_run
        if run is None or run.session.status not in (
            SessionStatus.RUNNING,
            SessionStatus.PAUSED,
        ):
            raise SessionConflictError(
                "No active watch session. Start watching a game window before asking."
            )

        await self._cancel_active_agent_turn()
        if run.speech_consumer is not None:
            await run.speech_consumer.interrupt(reason="user_ask")

        try:
            outcome = await run.session.ask(
                question_text,
                tier=tier,
                input_source=input_source,
            )
        except RuntimeError as error:
            raise SessionConflictError(str(error)) from None
        except CaptureError as error:
            raise CaptureError(_redact_secrets(str(error), run.settings)) from None
        except ValueError as error:
            raise ValueError(_redact_secrets(str(error), run.settings)) from None
        except EngineError as error:
            raise EngineError(_redact_secrets(str(error), run.settings)) from None
        except TimeoutError as error:
            redacted = _redact_secrets(
                str(error) or "Model request timed out while answering question.",
                run.settings,
            )
            raise TimeoutError(redacted) from None

        # Yield once so _pump_session_events drains final reply events into
        # controller chat_history and SSE subscriber queues before returning.
        await asyncio.sleep(0)

        if not outcome.cancelled and outcome.result is not None and outcome.result.text.strip():
            with contextlib.suppress(Exception):
                from app.overlay import (
                    IconAssetResolver,
                    build_deterministic_overlay_scene_for_direct_ask,
                )

                resolver = IconAssetResolver(
                    games_directory=self._resolved_games_directory()
                )
                direct_scene = await build_deterministic_overlay_scene_for_direct_ask(
                    reply_id=outcome.reply_id,
                    question_id=outcome.question_id,
                    game_slug=run.session.profile.game_slug,
                    question_text=question_text,
                    reply_text=outcome.result.text,
                    resolver=resolver,
                    language=run.settings.app_language,
                    allow_network=False,
                )
                if direct_scene is not None:
                    self.emit_overlay_scene(direct_scene)

        return {
            "question_id": outcome.question_id,
            "reply_id": outcome.reply_id,
            "frame_sequence": outcome.frame_sequence,
            "tier": outcome.tier,
            "cancelled": outcome.cancelled,
            "text": outcome.result.text if outcome.result is not None else "",
            "model": outcome.result.model if outcome.result is not None else None,
        }

    async def ask(self, request_body: SessionAskRequest) -> dict[str, Any]:
        """Preempt any ongoing reply/TTS and answer a user question with the live frame."""
        return await self._run_direct_session_ask(
            question_text=request_body.text,
            tier=request_body.tier,
        )

    def _resolve_static_wiki_for_agent(
        self,
        *,
        game_name_hint: str | None,
    ) -> tuple[str, str] | None:
        """Return ``(game_slug, wiki_text)`` for the static prompt prefix when available."""
        run = self._active_run
        profile = None
        if run is not None and self.is_active:
            profile = run.session.profile
        elif game_name_hint and game_name_hint.strip():
            with contextlib.suppress(Exception):
                profile = load_game_profile(
                    game_name_hint.strip(),
                    games_directory=self._resolved_games_directory(),
                )
        if profile is None or not profile.wiki_markdown:
            return None
        wiki_text = profile.wiki_markdown.strip()
        if not wiki_text:
            return None
        if len(wiki_text) > DEFAULT_AGENT_STATIC_WIKI_MAX_CHARS:
            wiki_text = (
                wiki_text[: DEFAULT_AGENT_STATIC_WIKI_MAX_CHARS - 3].rstrip() + "..."
            )
        return profile.game_slug, wiki_text

    def _build_agent_instructions(
        self,
        *,
        game_name_hint: str | None,
        language: AppLanguage = "zh-CN",
        persona_prompt: str | None = None,
    ) -> str:
        """Build the 100% match-static system prompt prefix for implicit cache hits.

        Per-turn volatile text (``MatchState`` ages/notes, TTS hint, Smart Cursor,
        and overlay visual-echo notes) belongs in ``_build_agent_dynamic_context``.
        """
        from app.agent.tools import get_outer_agent_system_prompt

        is_english = language == "en"
        sections: list[str] = [get_outer_agent_system_prompt(language)]
        static_wiki = self._resolve_static_wiki_for_agent(
            game_name_hint=game_name_hint
        )
        if static_wiki is not None:
            wiki_slug, wiki_text = static_wiki
            heading = (
                f"## Game Background Knowledge ({wiki_slug})"
                if is_english
                else f"## 游戏背景知识（{wiki_slug}）"
            )
            sections.append(f"{heading}\n{wiki_text}")

        cleaned_persona = (
            persona_prompt.strip()
            if isinstance(persona_prompt, str) and persona_prompt.strip()
            else None
        )
        if cleaned_persona:
            if is_english:
                sections.append(
                    "## Player's Custom Personality & Speaking Tone (High Priority)\n"
                    f"Adopt this persona and speaking style naturally in every reply: {cleaned_persona}\n"
                    "Stay crisp and human-sounding, and still stick strictly to verified facts and tool results."
                )
            else:
                sections.append(
                    "## 玩家自定义性格与说话语气（高优先级）\n"
                    f"请自然地用以下性格和口吻组织台词与措辞：{cleaned_persona}\n"
                    "同时保持真人短口语、不啰嗦，依然严格基于真实画面和工具结果回答。"
                )
        return "\n\n".join(sections)

    def _build_agent_dynamic_context(
        self,
        *,
        game_name_hint: str | None,
        speak_tts: bool = True,
        language: AppLanguage = "zh-CN",
        visual_turn_context: str = "",
    ) -> str:
        """Build per-turn volatile context appended to the tail ``HumanMessage``."""
        is_english = language == "en"
        sections: list[str] = []
        if speak_tts and not self._preferred_muted:
            if is_english:
                sections.append(
                    "## Voice Playback Style Hint\n"
                    "This reply will be spoken aloud via real-time English TTS: keep answers short and direct like real voice chat "
                    "(lead with the core answer in 1–2 crisp sentences unless asked for a detailed list), "
                    "and avoid reciting file extensions (.md/.json), snake_case identifiers, table pipes, or raw code tokens."
                )
            else:
                sections.append(
                    "## 语音播报风格提示\n"
                    "本条回复会同步进行实时中文语音朗读：像真实开黑语音一样简短直给（除非玩家要求展开，默认 1–2 句直说结论与理由），"
                    "不要铺垫套话，也不要念路径扩展名（.md/.json）、下划线标识符、表格竖线或裸代码符号。"
                )
        run = self._active_run
        if run is not None and self.is_active:
            session_snapshot = run.session.snapshot()
            if is_english:
                sections.append(
                    "## Current Runtime Context\n"
                    f"- Watch status: `{session_snapshot.status.value}` (window: `{run.target_label}`, game: `{session_snapshot.game_slug}`)\n"
                    f"- Match roster anchor bootstrap: `{'completed' if session_snapshot.bootstrap_completed else 'pending'}`\n"
                    "- The latest live game frame is attached to this turn (you can also call `inspect_live_game_media` for a fresh frame or recent clip).\n\n"
                    f"{session_snapshot.context_markdown.strip()}"
                )
            else:
                sections.append(
                    "## 当前运行时上下文\n"
                    f"- 观战状态：`{session_snapshot.status.value}`（窗口：`{run.target_label}`，游戏：`{session_snapshot.game_slug}`）\n"
                    f"- 开局阵容锚点锁死：`{'已完成' if session_snapshot.bootstrap_completed else '尚未完成'}`\n"
                    f"- 实时画面帧已随本轮消息附上（如有需要可再调用 `inspect_live_game_media` 看最新单帧或回看最近录屏）。\n\n"
                    f"{session_snapshot.context_markdown.strip()}"
                )
        else:
            if is_english:
                hint_line = (
                    f"- Player-mentioned / active game hint: `{game_name_hint}`\n"
                    if game_name_hint
                    else ""
                )
                sections.append(
                    "## Current Runtime Context\n"
                    "- Watch status: `idle` (no game window connected yet; currently in always-on chat / pre-match prep / post-match review mode).\n"
                    f"{hint_line}"
                    "- Before starting watch mode, always confirm an explicit game window title provided by the player before calling `control_watch_session(action=\"start\")`."
                )
            else:
                hint_line = (
                    f"- 玩家提及/当前倾向的游戏：`{game_name_hint}`\n"
                    if game_name_hint
                    else ""
                )
                sections.append(
                    "## 当前运行时上下文\n"
                    "- 观战状态：`idle`（当前未连接游戏窗口，处于全时段自由聊天/开局前准备/赛后复盘模式）。\n"
                    f"{hint_line}"
                    "- 如需启动观战，必须先确认玩家明确提供的游戏窗口标题，再调用 `control_watch_session(action=\"start\")`。"
                )
        if visual_turn_context.strip():
            sections.append(visual_turn_context.strip())
        return "\n\n".join(sections)

    async def _capture_optional_agent_frame(
        self,
    ) -> tuple[tuple[bytes, ...], int | None]:
        """Capture a fresh JPEG frame off-thread when a watch session is active."""
        run = self._active_run
        if run is None or not self.is_active:
            return (), None
        try:
            frame = run.session.capture_source.latest_frame()
        except CaptureError:
            return (), None
        if frame is None:
            return (), None
        try:
            jpeg_bytes = await asyncio.to_thread(
                encode_jpeg,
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
        except (RuntimeError, ValueError):
            return (), None
        return (jpeg_bytes,), frame.sequence

    def _emit_controller_session_event(
        self,
        event: SessionEvent,
        *,
        settings: Settings | None = None,
    ) -> OutboundSSEEvent:
        """Broadcast one controller-originated ``SessionEvent`` and update ``chat_history``."""
        run = self._active_run
        if run is not None and run.session_recorder is not None:
            with contextlib.suppress(Exception):
                run.session_recorder.record_event(
                    event,
                    match_state_snapshot=run.session.match_state.to_dict(),
                )
        outbound = build_outbound_event_from_session_event(
            event,
            event_id=self._allocate_event_id(),
        )
        if isinstance(event, SessionErrorEvent) and settings is not None:
            redacted = _redact_secrets(outbound.payload["message"], settings)
            if redacted != outbound.payload["message"]:
                outbound = OutboundSSEEvent(
                    event_id=outbound.event_id,
                    event_type=outbound.event_type,
                    timestamp_epoch=outbound.timestamp_epoch,
                    payload={**outbound.payload, "message": redacted},
                )
        _record_chat_history_event(self._chat_history, event, outbound)
        return self._broadcast_outbound(outbound)

    async def _close_cached_idle_decision_engine(self) -> None:
        engine = self._cached_idle_decision_engine
        self._cached_idle_decision_engine = None
        self._cached_idle_decision_cache_key = None
        if engine is not None:
            with contextlib.suppress(Exception):
                await engine.aclose()

    async def _resolve_agent_decision_callable(
        self,
        settings: Settings,
    ) -> Callable[..., Awaitable[Any]] | None:
        """Return a ``decide`` callable for the outer-agent entrance router if available."""
        run = self._active_run
        if run is not None and self.is_active:
            decide_method = getattr(run.session.model_engine, "decide", None)
            if callable(decide_method):
                return decide_method
            return None

        # Keep offline unit tests injecting fake engine_factory lambdas network-free.
        if self._engine_factory is not create_engine:
            return None

        from app.engines.routing import has_configured_api_key, resolve_effective_model_routes

        routes = resolve_effective_model_routes(settings)
        if routes.decision.disabled or routes.decision.provider is None:
            return None
        if not has_configured_api_key(settings, routes.decision.provider):
            return None

        cache_key = (
            routes.decision.spec,
            settings.gemini_api_key.get_secret_value()
            if settings.gemini_api_key is not None and routes.decision.provider == "gemini"
            else settings.openrouter_api_key.get_secret_value()
            if settings.openrouter_api_key is not None and routes.decision.provider == "openrouter"
            else "",
        )
        if (
            self._cached_idle_decision_engine is not None
            and self._cached_idle_decision_cache_key == cache_key
        ):
            decide_method = getattr(self._cached_idle_decision_engine, "decide", None)
            return decide_method if callable(decide_method) else None

        await self._close_cached_idle_decision_engine()
        try:
            idle_engine = self._engine_factory(settings)
        except Exception:
            return None
        self._cached_idle_decision_engine = idle_engine
        self._cached_idle_decision_cache_key = cache_key
        decide_method = getattr(idle_engine, "decide", None)
        return decide_method if callable(decide_method) else None

    async def _emit_agent_tts_event(
        self,
        event: SessionEvent,
        *,
        speak_tts: bool,
        settings: Settings,
        started_event: ReplyStartedEvent,
        started_tts_targets: set[int],
    ) -> None:
        """Forward outer-agent reply events to active-session TTS or lazy idle TTS."""
        if not speak_tts or self._preferred_muted:
            return

        run = self._active_run
        if (
            run is not None
            and run.tts_enabled
            and run.external_tts_queue is not None
            and run.speech_consumer is not None
        ):
            target_queue = run.external_tts_queue
            target_id = id(target_queue)
            if target_id not in started_tts_targets and not isinstance(
                event, ReplyStartedEvent
            ):
                _put_tts_event_nowait(target_queue, started_event)
            started_tts_targets.add(target_id)
            _put_tts_event_nowait(target_queue, event)
            return

        if run is None:
            idle_consumer = await self._ensure_idle_tts_consumer(settings)
            if idle_consumer is not None and self._idle_tts_queue is not None:
                target_queue = self._idle_tts_queue
                target_id = id(target_queue)
                if target_id not in started_tts_targets and not isinstance(
                    event, ReplyStartedEvent
                ):
                    _put_tts_event_nowait(target_queue, started_event)
                started_tts_targets.add(target_id)
                _put_tts_event_nowait(target_queue, event)

    async def chat(
        self,
        request_body: ChatRequest,
        *,
        input_source: VoiceInputSource = "text",
    ) -> dict[str, Any]:
        """Handle always-on ``POST /api/chat`` across ``IDLE`` and active sessions."""
        if self._shutdown_called:
            raise SessionConflictError("Server is shutting down.")

        # In-game fast/medium/strong direct single-shot vision path.
        if self.is_active and request_body.mode in ("fast", "medium", "strong"):
            ask_result = await self._run_direct_session_ask(
                question_text=request_body.text,
                tier=request_body.mode,
                input_source=input_source,
            )
            return {
                "question_id": ask_result["question_id"],
                "reply_id": ask_result["reply_id"],
                "mode": request_body.mode,
                "origin": ReplyOrigin.USER_ASK.value,
                "frame_sequence": ask_result["frame_sequence"],
                "cancelled": ask_result["cancelled"],
                "text": ask_result["text"],
                "model": ask_result["model"],
                "tool_activities": [],
            }

        # Outer LangChain Agent path (IDLE or in-game mode="agent").
        await self._overlay_director.cancel_active_watcher()
        await self._cancel_active_agent_turn()
        active_run = self._active_run
        if active_run is not None and active_run.session.status in (
            SessionStatus.RUNNING,
            SessionStatus.PAUSED,
        ):
            await active_run.session.cancel_reply()
        await self._interrupt_all_tts(reason="agent_chat")

        async with self._agent_turn_lock:
            settings = self._settings_loader()
            guarded_sessions = self._guarded_external_sessions
            guarded_sessions.clear()

            current_run = self._active_run
            if current_run is not None and self.is_active:
                current_run.session.begin_external_turn()
                guarded_sessions.add(current_run.session)

            searcher: Any | None = None
            agent_backend: AgentBackend | None = None
            try:
                question_id = self._allocate_question_id()
                reply_id = self._allocate_reply_id()
                self._active_agent_reply_id = reply_id
                self._active_agent_question_id = question_id
                self._active_tool_calls.clear()

                now_epoch = time.time()
                user_event = UserQuestionEvent(
                    question_id=question_id,
                    text=request_body.text,
                    tier="agent",
                    frame_sequence=None,
                    timestamp_epoch=now_epoch,
                    input_source=input_source,
                )
                self._emit_controller_session_event(user_event, settings=settings)

                started_event = ReplyStartedEvent(
                    reply_id=reply_id,
                    route=ModelRoute.TACTICAL_ADVICE,
                    tier="agent",
                    frame_sequence=0,
                    timestamp_epoch=time.time(),
                    media_count=0,
                    used_video_escalation=False,
                    origin=ReplyOrigin.AGENT_CHAT,
                    question_id=question_id,
                )
                self._emit_controller_session_event(started_event, settings=settings)

                pending_cursor_snapshot = self._pending_ptt_cursor_snapshot
                self._pending_ptt_cursor_snapshot = None
                history_snapshot = tuple(self._conversation_turns)
                active_game_slug = (
                    current_run.session.profile.game_slug
                    if current_run is not None and self.is_active
                    else (
                        slugify_game_name(request_body.game_name)
                        if request_body.game_name
                        else None
                    )
                )

                self._emit_controller_session_event(
                    ReplyPhaseEvent(
                        reply_id=reply_id,
                        question_id=question_id,
                        phase="routing",
                        timestamp_epoch=time.time(),
                    ),
                    settings=settings,
                )
                decision_callable = await self._resolve_agent_decision_callable(
                    settings
                )
                route_decision = await route_outer_agent_request(
                    user_text=request_body.text,
                    settings=settings,
                    decision_callable=decision_callable,
                    active_game_slug=active_game_slug,
                    watch_active=bool(current_run is not None and self.is_active),
                    recent_history=history_snapshot,
                )
                route_decision_payload = route_decision.to_dict()
                self._active_agent_needs_fine_grounding = (
                    route_decision.needs_fine_grounding
                )
                self._active_agent_route_decision = route_decision_payload
                if current_run is not None and current_run.session_recorder is not None:
                    with contextlib.suppress(Exception):
                        current_run.session_recorder.record_agent_route(
                            reply_id, route_decision_payload
                        )

                if current_run is not None and self.is_active:
                    self._emit_controller_session_event(
                        ReplyPhaseEvent(
                            reply_id=reply_id,
                            question_id=question_id,
                            phase="capturing_frame",
                            timestamp_epoch=time.time(),
                        ),
                        settings=settings,
                    )

                from app.agent.router import (
                    has_crosshair_intent,
                    has_overlay_correction_intent,
                )
                from app.overlay.cursor_tracker import (
                    CursorSample,
                    analyze_cursor_trajectory,
                    build_smart_cursor_bundle,
                )

                self._active_agent_user_text = request_body.text
                self._active_agent_is_overlay_correction = has_overlay_correction_intent(
                    request_body.text
                )
                allow_center_locked = has_crosshair_intent(request_body.text)
                images: tuple[bytes, ...] = ()
                frame_sequence: int | None = None
                smart_cursor_context = ""

                ptt_gesture: Any | None = None
                if (
                    input_source == "voice"
                    and pending_cursor_snapshot is not None
                    and pending_cursor_snapshot.samples
                ):
                    ptt_gesture = analyze_cursor_trajectory(
                        pending_cursor_snapshot.samples,
                        allow_center_locked=allow_center_locked,
                    )

                should_attach_cursor = bool(
                    route_decision.uses_cursor_pointing
                    or (
                        ptt_gesture is not None
                        and ptt_gesture.gesture_kind == "region_lasso"
                    )
                )

                if (
                    should_attach_cursor
                    and input_source == "voice"
                    and pending_cursor_snapshot is not None
                    and ptt_gesture is not None
                    and ptt_gesture.gesture_kind != "none"
                    and current_run is not None
                    and self.is_active
                ):
                    cursor_bundle = await asyncio.to_thread(
                        build_smart_cursor_bundle,
                        ptt_gesture,
                        keyframes_by_sequence=pending_cursor_snapshot.keyframes_by_sequence,
                        fallback_frame=pending_cursor_snapshot.fallback_frame,
                        max_side=max(
                            current_run.session.config.jpeg_max_side,
                            DEFAULT_AGENT_VISION_MAX_SIDE,
                        ),
                        jpeg_quality=max(
                            current_run.session.config.jpeg_quality,
                            DEFAULT_AGENT_VISION_JPEG_QUALITY,
                        ),
                    )
                    images = cursor_bundle.images_jpeg
                    frame_sequence = cursor_bundle.primary_frame_sequence
                    self._active_turn_frame_bgr = cursor_bundle.primary_frame_bgr
                    smart_cursor_context = (
                        cursor_bundle.prompt_context_en
                        if settings.app_language == "en"
                        else cursor_bundle.prompt_context_zh
                    )
                elif (
                    should_attach_cursor
                    and current_run is not None
                    and self.is_active
                ):
                    probed_cursor: tuple[float, float] | None = None
                    if self._cursor_provider is not None:
                        probed_cursor, _ = self._probe_target_cursor()
                    else:
                        probed_cursor, _ = await asyncio.to_thread(
                            self._probe_target_cursor
                        )
                    latest_frame = self._get_active_captured_frame()
                    if probed_cursor is not None and latest_frame is not None:
                        single_gesture = analyze_cursor_trajectory(
                            (
                                CursorSample(
                                    monotonic_seconds=time.monotonic(),
                                    normalized_x=probed_cursor[0],
                                    normalized_y=probed_cursor[1],
                                    frame_sequence=getattr(latest_frame, "sequence", None),
                                ),
                            ),
                            allow_center_locked=allow_center_locked,
                        )
                        if single_gesture.gesture_kind != "none":
                            instant_bundle = await asyncio.to_thread(
                                build_smart_cursor_bundle,
                                single_gesture,
                                fallback_frame=latest_frame,
                                max_side=max(
                                    current_run.session.config.jpeg_max_side,
                                    DEFAULT_AGENT_VISION_MAX_SIDE,
                                ),
                                jpeg_quality=max(
                                    current_run.session.config.jpeg_quality,
                                    DEFAULT_AGENT_VISION_JPEG_QUALITY,
                                ),
                            )
                            images = instant_bundle.images_jpeg
                            frame_sequence = instant_bundle.primary_frame_sequence
                            self._active_turn_frame_bgr = instant_bundle.primary_frame_bgr
                            smart_cursor_context = (
                                instant_bundle.prompt_context_en
                                if settings.app_language == "en"
                                else instant_bundle.prompt_context_zh
                            )

                if not images:
                    if (
                        input_source == "voice"
                        and pending_cursor_snapshot is not None
                        and pending_cursor_snapshot.fallback_frame is not None
                        and current_run is not None
                        and self.is_active
                    ):
                        frozen_frame = pending_cursor_snapshot.fallback_frame
                        frozen_bgr = getattr(frozen_frame, "image_bgr", None)
                        if frozen_bgr is not None:
                            try:
                                single_jpeg_bytes = await asyncio.to_thread(
                                    encode_jpeg,
                                    frozen_bgr,
                                    max_side=max(
                                        current_run.session.config.jpeg_max_side,
                                        DEFAULT_AGENT_VISION_MAX_SIDE,
                                    ),
                                    quality=max(
                                        current_run.session.config.jpeg_quality,
                                        DEFAULT_AGENT_VISION_JPEG_QUALITY,
                                    ),
                                )
                                images = (single_jpeg_bytes,)
                                frame_sequence = getattr(frozen_frame, "sequence", None)
                                self._active_turn_frame_bgr = frozen_bgr
                            except (RuntimeError, ValueError):
                                pass
                    if not images:
                        latest_frame = self._get_active_captured_frame()
                        images, frame_sequence = await self._capture_optional_agent_frame()
                        if latest_frame is not None:
                            self._active_turn_frame_bgr = getattr(
                                latest_frame, "image_bgr", None
                            )

                if frame_sequence is not None:
                    for entry in reversed(self._chat_history):
                        if entry.get("item_id") == f"q-{question_id}":
                            entry["frame_sequence"] = frame_sequence
                        elif entry.get("item_id") == f"r-{reply_id}":
                            entry["frame_sequence"] = frame_sequence

                overlay_correction_context = ""
                if (
                    self._active_agent_is_overlay_correction
                    and self._active_turn_frame_bgr is not None
                ):
                    previous_scene = self._find_latest_active_overlay_scene()
                    if previous_scene is not None:
                        from app.overlay.vision import render_overlay_reference_jpeg

                        reference_jpeg = await asyncio.to_thread(
                            render_overlay_reference_jpeg,
                            self._active_turn_frame_bgr,
                            previous_scene,
                        )
                        if reference_jpeg is not None:
                            images = (*images, reference_jpeg)
                            if settings.app_language == "en":
                                overlay_correction_context = (
                                    "[Previous Overlay Visual Echo] The last attached image draws your "
                                    "previous turn's overlay marks (magenta line with P1..Pn waypoints / #1..#n boxes) "
                                    "on top of the live screenshot. Inspect the exact offset and fix it cleanly."
                                )
                            else:
                                overlay_correction_context = (
                                    "[上一轮 Overlay 视觉回显] 最后一张附图已在当前画面副本上用亮洋红标出了你上一轮画的"
                                    "路线（P1..Pn 航点）或高亮框（#1..#n）。请直接对照偏差修正坐标。"
                                )

                combined_visual_context = "\n\n".join(
                    part for part in (smart_cursor_context, overlay_correction_context) if part
                )
                instructions = self._build_agent_instructions(
                    game_name_hint=request_body.game_name,
                    language=settings.app_language,
                    persona_prompt=settings.assistant_persona_prompt,
                )
                dynamic_context = self._build_agent_dynamic_context(
                    game_name_hint=request_body.game_name,
                    speak_tts=request_body.speak_tts,
                    language=settings.app_language,
                    visual_turn_context=combined_visual_context,
                )

                from app.agent.tools import build_agent_tools
                from app.agent.wiki import GroundedWebSearcher

                searcher = (
                    self._web_searcher_factory(settings)
                    if self._web_searcher_factory is not None
                    else GroundedWebSearcher(settings)
                )
                tools = build_agent_tools(
                    self._runtime_port,
                    settings=settings,
                    searcher=searcher,
                    engine_factory=self._engine_factory,
                    ocr_callable=self._ocr_callable,
                    reply_language=settings.app_language,
                )
                agent_backend = self._agent_backend_factory(
                    settings,
                    tools=tools,
                    model_override=route_decision.resolved_model_spec,
                )

                started_tts_targets: set[int] = set()
                self._active_agent_speak_tts = bool(request_body.speak_tts)
                self._active_agent_started_event = started_event
                self._active_agent_started_tts_targets = started_tts_targets
                self._active_agent_has_streamed_text = False
                self._early_spoken_reply_ids.discard(reply_id)
                self._early_spoken_summaries.pop(reply_id, None)
                await self._emit_agent_tts_event(
                    started_event,
                    speak_tts=request_body.speak_tts,
                    settings=settings,
                    started_event=started_event,
                    started_tts_targets=started_tts_targets,
                )

                agent_request = AgentRunRequest(
                    instructions=instructions,
                    user_text=request_body.text,
                    dynamic_context=dynamic_context,
                    history=history_snapshot,
                    images=images,
                    mime_type="image/jpeg",
                    tools=tools,
                    reply_language=settings.app_language,
                )

                async def _consume_agent_stream() -> tuple[
                    ReplyResult | None, list[dict[str, Any]]
                ]:
                    partial_chunks: list[str] = []
                    recorded_activities: list[dict[str, Any]] = []
                    completed_result: ReplyResult | None = None
                    try:
                        async for agent_event in agent_backend.stream(agent_request):
                            if isinstance(agent_event, AgentPhaseEvent):
                                self._emit_controller_session_event(
                                    ReplyPhaseEvent(
                                        reply_id=reply_id,
                                        question_id=question_id,
                                        phase=agent_event.phase,
                                        detail=agent_event.detail,
                                        timestamp_epoch=time.time(),
                                    ),
                                    settings=settings,
                                )
                            elif isinstance(agent_event, ToolActivityEvent):
                                if agent_event.status == "started":
                                    self._active_tool_calls.append(
                                        {
                                            "call_id": agent_event.call_id,
                                            "tool_name": agent_event.tool_name,
                                            "arguments_summary": agent_event.arguments_summary,
                                            "last_sub_step": None,
                                            "last_detail": "",
                                        }
                                    )
                                elif agent_event.status in ("completed", "failed"):
                                    self._active_tool_calls = [
                                        call_item
                                        for call_item in self._active_tool_calls
                                        if call_item.get("call_id") != agent_event.call_id
                                    ]
                                outbound_tool = build_outbound_tool_activity_event(
                                    event_id=self._allocate_event_id(),
                                    reply_id=reply_id,
                                    question_id=question_id,
                                    call_id=agent_event.call_id,
                                    tool_name=agent_event.tool_name,
                                    status=agent_event.status,
                                    sub_step=agent_event.sub_step,
                                    arguments_summary=agent_event.arguments_summary,
                                    result_summary=agent_event.result_summary,
                                    latency_seconds=agent_event.latency_seconds,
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
                                recorded_activities.append(dict(outbound_tool.payload))
                                self._broadcast_outbound(outbound_tool)
                            elif isinstance(agent_event, TextDelta):
                                self._active_agent_has_streamed_text = True
                                partial_chunks.append(agent_event.text)
                                delta_event = ReplyTextDeltaEvent(
                                    reply_id=reply_id,
                                    text=agent_event.text,
                                )
                                self._emit_controller_session_event(
                                    delta_event,
                                    settings=settings,
                                )
                                if reply_id not in self._early_spoken_reply_ids:
                                    await self._emit_agent_tts_event(
                                        delta_event,
                                        speak_tts=request_body.speak_tts,
                                        settings=settings,
                                        started_event=started_event,
                                        started_tts_targets=started_tts_targets,
                                    )
                            elif isinstance(agent_event, ReplyDone):
                                completed_result = agent_event.result
                    except asyncio.CancelledError:
                        if reply_id in self._early_spoken_reply_ids:
                            await self._interrupt_all_tts(reason="agent_turn_cancelled")
                        cancelled_event = ReplyCancelledEvent(
                            reply_id=reply_id,
                            partial_text="".join(partial_chunks),
                            timestamp_epoch=time.time(),
                        )
                        self._emit_controller_session_event(
                            cancelled_event,
                            settings=settings,
                        )
                        await self._emit_agent_tts_event(
                            cancelled_event,
                            speak_tts=request_body.speak_tts,
                            settings=settings,
                            started_event=started_event,
                            started_tts_targets=started_tts_targets,
                        )
                        raise
                    except (EngineError, TimeoutError) as error:
                        if reply_id in self._early_spoken_reply_ids:
                            await self._interrupt_all_tts(reason="agent_turn_cancelled")
                        cancelled_event = ReplyCancelledEvent(
                            reply_id=reply_id,
                            partial_text="".join(partial_chunks),
                            timestamp_epoch=time.time(),
                        )
                        self._emit_controller_session_event(
                            cancelled_event,
                            settings=settings,
                        )
                        await self._emit_agent_tts_event(
                            cancelled_event,
                            speak_tts=request_body.speak_tts,
                            settings=settings,
                            started_event=started_event,
                            started_tts_targets=started_tts_targets,
                        )
                        redacted_message = _redact_secrets(
                            str(error) or "Outer agent request failed.",
                            settings,
                        )
                        self._emit_controller_session_event(
                            SessionErrorEvent(
                                stage="agent_chat",
                                message=redacted_message,
                                recoverable=True,
                                timestamp_epoch=time.time(),
                            ),
                            settings=settings,
                        )
                        if isinstance(error, TimeoutError):
                            raise TimeoutError(redacted_message) from None
                        raise EngineError(redacted_message) from None

                    if completed_result is None:
                        raise EngineError(
                            "Outer agent stream ended without a final ReplyDone event."
                        )

                    if (
                        not completed_result.text.strip()
                        and reply_id in self._early_spoken_summaries
                    ):
                        fallback_text = self._early_spoken_summaries[reply_id]
                        self._emit_controller_session_event(
                            ReplyTextDeltaEvent(
                                reply_id=reply_id,
                                text=fallback_text,
                            ),
                            settings=settings,
                        )
                        completed_result = replace(completed_result, text=fallback_text)

                    completed_event = ReplyCompletedEvent(
                        reply_id=reply_id,
                        route=ModelRoute.TACTICAL_ADVICE,
                        tier="agent",
                        frame_sequence=frame_sequence or 0,
                        result=completed_result,
                        timestamp_epoch=time.time(),
                        media_count=len(images),
                        used_video_escalation=False,
                        origin=ReplyOrigin.AGENT_CHAT,
                        question_id=question_id,
                    )
                    self._emit_controller_session_event(
                        completed_event,
                        settings=settings,
                    )
                    if reply_id not in self._early_spoken_reply_ids:
                        await self._emit_agent_tts_event(
                            completed_event,
                            speak_tts=request_body.speak_tts,
                            settings=settings,
                            started_event=started_event,
                            started_tts_targets=started_tts_targets,
                        )

                    cleaned_text = completed_result.text.strip()
                    if cleaned_text:
                        spatial_memory_footnote = (
                            self._format_overlay_spatial_memory_footnote(reply_id)
                        )
                        assistant_history_text = (
                            f"{cleaned_text}{spatial_memory_footnote}"
                        )
                        self._conversation_turns.append(
                            Turn(role="user", text=request_body.text)
                        )
                        self._conversation_turns.append(
                            Turn(role="assistant", text=assistant_history_text)
                        )
                        trim_conversation_turns_in_blocks(self._conversation_turns)
                        active_after = self._active_run
                        if active_after is not None and self.is_active:
                            active_after.session.append_external_turn_pair(
                                request_body.text,
                                assistant_history_text,
                            )

                    return completed_result, recorded_activities

                agent_task = asyncio.create_task(
                    _consume_agent_stream(),
                    name=f"api-agent-chat-{reply_id}",
                )
                self._active_agent_task = agent_task
                self._active_agent_reply_id = reply_id
                self._active_agent_question_id = question_id

                was_cancelled = False
                final_result: ReplyResult | None = None
                recorded_activities: list[dict[str, Any]] = []
                try:
                    final_result, recorded_activities = await agent_task
                except asyncio.CancelledError:
                    if reply_id in self._cancelled_agent_reply_ids:
                        was_cancelled = True
                    else:
                        if not agent_task.done():
                            agent_task.cancel()
                            await asyncio.gather(agent_task, return_exceptions=True)
                        raise
                finally:
                    if self._active_agent_task is agent_task:
                        self._active_agent_task = None
                    if self._active_agent_reply_id == reply_id:
                        self._active_agent_reply_id = None
                    if self._active_agent_question_id == question_id:
                        self._active_agent_question_id = None
                    self._active_tool_calls.clear()
                    self._active_agent_needs_fine_grounding = False
                    self._active_agent_is_overlay_correction = False
                    self._active_agent_user_text = ""
                    self._active_agent_route_decision = None
                    self._active_agent_speak_tts = False
                    self._active_agent_started_event = None
                    self._active_agent_started_tts_targets = set()
                    self._active_agent_has_streamed_text = False
                    self._early_spoken_reply_ids.discard(reply_id)
                    self._early_spoken_summaries.pop(reply_id, None)
                    self._cancelled_agent_reply_ids.discard(reply_id)

                # Yield twice so queued TTS events drain through forwarder tasks before returning.
                await asyncio.sleep(0)
                await asyncio.sleep(0)

                return {
                    "question_id": question_id,
                    "reply_id": reply_id,
                    "mode": "agent",
                    "origin": ReplyOrigin.AGENT_CHAT.value,
                    "frame_sequence": frame_sequence,
                    "cancelled": was_cancelled,
                    "text": final_result.text if final_result is not None else "",
                    "model": final_result.model if final_result is not None else None,
                    "agent_route": route_decision_payload,
                    "tool_activities": recorded_activities,
                }
            finally:
                for guarded_session in tuple(guarded_sessions):
                    guarded_session.end_external_turn()
                guarded_sessions.clear()
                self._active_turn_frame_bgr = None
                if agent_backend is not None:
                    with contextlib.suppress(Exception):
                        await agent_backend.aclose()
                if searcher is not None and hasattr(searcher, "aclose"):
                    with contextlib.suppress(Exception):
                        await searcher.aclose()

    async def clear_chat(self) -> dict[str, Any]:
        """Clear controller-lifetime ``chat_history`` and text-only ``conversation_turns``."""
        await self._cancel_active_agent_turn()
        self._chat_history.clear()
        self._conversation_turns.clear()
        return {
            "cleared": True,
            "chat_history": [],
        }
