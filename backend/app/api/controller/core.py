"""Framework-free server-lifetime ``SessionController`` and SSE fan-out hub.

This module intentionally does **not** import FastAPI, Starlette, or Uvicorn.
It acts as the unified coordinator for both:

1. **Inner Watch Loop (``WatchSession``):** continuous game capture, L0/L1
   gating, proactive commentary, Match Bootstrap, local HUD OCR, and
   ultra-low-latency direct screenshot asks (``fast`` / ``medium`` / ``strong``).
2. **Outer Interactive Agent (``LangChainAgentBackend``):** always-on chat in
   both ``IDLE`` and active states, live ``tool_activity`` SSE pills, grounded
   web search / Wiki building, post-match log review, and privacy-safe watch
   session control.

Conversation history (``chat_history`` and text-only ``conversation_turns``)
and persistent SSE subscribers live on the controller across repeated
``IDLE -> start -> window_closed -> post-match review`` cycles.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Any, Literal

from app.agent import AgentBackend, create_agent_backend
from app.api.controller.agent_chat_mixin import ControllerAgentChatMixin
from app.api.controller.chat_history import (
    _clone_chat_history,
    _record_chat_history_event,
)
from app.api.controller.helpers import (
    DEFAULT_AGENT_STATIC_WIKI_MAX_CHARS,
    DEFAULT_CHAT_HISTORY_MAX_ITEMS,
    DEFAULT_CONVERSATION_TRIM_BLOCK_TURNS,
    DEFAULT_CONVERSATION_TURNS_MAX,
    DEFAULT_KEEPALIVE_INTERVAL_SECONDS,
    DEFAULT_LIVE_CAPTURE_FRAME_MAX_SIDE,
    DEFAULT_SUBSCRIBER_QUEUE_MAXSIZE,
    _TTS_TASK_SHUTDOWN_TIMEOUT_SECONDS,
    SessionConflictError,
    _PendingPttCursorSnapshot,
    _SessionRun,
    _apply_request_settings_overrides,
    _put_outbound_nowait,
    _put_tts_event_nowait,
    _redact_secrets,
    trim_conversation_turns_in_blocks,
)
from app.api.controller.overlay_mixin import ControllerOverlayMixin
from app.api.controller.runtime_port import _ControllerAgentRuntimePort
from app.api.controller.settings_catalog_wiki_mixin import (
    ControllerSettingsCatalogWikiMixin,
)
from app.api.controller.tts_mixin import ControllerTtsMixin
from app.api.controller.voice_mixin import ControllerVoiceMixin
from app.api.schemas import ChatMode, SessionStartRequest
from app.capture import CaptureConfig, CaptureError, CaptureSource, ProcessCapture
from app.config import (
    Settings,
    load_settings,
    resolve_default_captures_directory,
    resolve_default_games_directory,
)
from app.engines import (
    Engine,
    EngineError,
    ReplyResult,
    Turn,
    create_engine,
    describe_configured_models,
)
from app.engines.catalog import ProviderCatalogCache, ProviderCatalogResult
from app.events import (
    OutboundSSEEvent,
    build_controller_snapshot_payload,
    build_outbound_event_from_session_event,
    format_sse_event,
    format_sse_keepalive,
)
from app.ocr.types import OcrCallable
from app.session import (
    ReplyCompletedEvent,
    ReplyOrigin,
    ReplyStartedEvent,
    SessionConfig,
    SessionErrorEvent,
    SessionEvent,
    SessionRecorder,
    SessionStatus,
    UserQuestionEvent,
    WatchSession,
    default_session_log_path,
)
from app.settings_store import UserSettingsStore
from app.state import (
    DEFAULT_GAME_SLUG,
    load_game_profile,
    resolve_pacing_mode,
    slugify_game_name,
)
from app.tts import (
    AudioOutputDevice,
    AudioPlayer,
    SpeechProvider,
    create_audio_player,
    create_speech_provider,
    create_tts_consumer,
    list_audio_output_devices,
)
from app.voice import (
    AudioInputDevice,
    AudioRecorder,
    SpeechToTextProvider,
    VoiceStatusState,
)


class SessionController(
    ControllerTtsMixin,
    ControllerVoiceMixin,
    ControllerOverlayMixin,
    ControllerAgentChatMixin,
    ControllerSettingsCatalogWikiMixin,
):
    """Server-lifetime coordinator bridging ``WatchSession``, Outer Agent, TTS, and SSE.

    SSE subscribers connected to ``GET /api/events`` and conversation history
    live on this controller rather than on any single ``WatchSession`` so UI
    tabs stay continuous across ``IDLE -> start -> window_closed -> post-match
    review -> start`` cycles.
    """

    def __init__(
        self,
        *,
        settings_loader: Callable[[], Settings] = load_settings,
        settings_store: UserSettingsStore | None = None,
        capture_factory: Callable[[CaptureConfig], CaptureSource] = ProcessCapture,
        engine_factory: Callable[[Settings], Engine] = create_engine,
        tts_consumer_factory: Callable[..., Any] = create_tts_consumer,
        speech_provider_factory: Callable[[Settings], SpeechProvider] = create_speech_provider,
        audio_player_factory: Callable[..., AudioPlayer] = create_audio_player,
        audio_devices_lister: Callable[[], list[AudioOutputDevice]] = list_audio_output_devices,
        audio_input_devices_lister: Callable[[], list[AudioInputDevice]] | None = None,
        audio_recorder_factory: Callable[[], AudioRecorder] | None = None,
        stt_provider_factory: Callable[..., SpeechToTextProvider] | None = None,
        cue_player: Callable[..., None] | None = None,
        api_key_tester: Callable[..., Awaitable[tuple[bool, float, str]]] | None = None,
        catalog_fetcher: Callable[..., Awaitable[ProviderCatalogResult]] | None = None,
        agent_backend_factory: Callable[..., AgentBackend] = create_agent_backend,
        web_searcher_factory: Callable[[Settings], Any] | None = None,
        ocr_callable: OcrCallable | None = None,
        cursor_provider: Callable[[], tuple[tuple[float, float] | None, int | None]] | None = None,
        keepalive_interval_seconds: float = DEFAULT_KEEPALIVE_INTERVAL_SECONDS,
        subscriber_queue_maxsize: int = DEFAULT_SUBSCRIBER_QUEUE_MAXSIZE,
        games_directory: Path | None = None,
        sessions_log_directory: Path | None = None,
    ) -> None:
        if keepalive_interval_seconds <= 0:
            raise ValueError(
                "keepalive_interval_seconds must be positive "
                f"(got {keepalive_interval_seconds!r})."
            )
        if subscriber_queue_maxsize < 1:
            raise ValueError(
                "subscriber_queue_maxsize must be at least 1 "
                f"(got {subscriber_queue_maxsize!r})."
            )

        if settings_store is not None:
            self._settings_store: UserSettingsStore | None = settings_store
            self._settings_loader = (
                settings_store.load_effective_settings
                if settings_loader is load_settings
                else settings_loader
            )
        elif settings_loader is load_settings:
            self._settings_store = UserSettingsStore()
            self._settings_loader = self._settings_store.load_effective_settings
        else:
            self._settings_store = None
            self._settings_loader = settings_loader

        self._capture_factory = capture_factory
        self._engine_factory = engine_factory
        self._tts_consumer_factory = tts_consumer_factory
        self._speech_provider_factory = speech_provider_factory
        self._audio_player_factory = audio_player_factory
        self._audio_devices_lister = audio_devices_lister
        self._audio_input_devices_lister = audio_input_devices_lister
        self._audio_recorder_factory = audio_recorder_factory
        self._stt_provider_factory = stt_provider_factory
        self._cue_player = cue_player
        self._api_key_tester = api_key_tester
        self._catalog_fetcher = catalog_fetcher
        self._catalog_cache = ProviderCatalogCache()
        self._agent_backend_factory = agent_backend_factory
        self._web_searcher_factory = web_searcher_factory
        self._ocr_callable = ocr_callable
        self._cursor_provider = cursor_provider
        self._keepalive_interval_seconds = float(keepalive_interval_seconds)
        self._subscriber_queue_maxsize = subscriber_queue_maxsize
        self._games_directory = games_directory
        self._sessions_log_directory = sessions_log_directory

        self._lifecycle_lock = asyncio.Lock()
        self._agent_turn_lock = asyncio.Lock()
        self._subscribers: set[asyncio.Queue[OutboundSSEEvent | None]] = set()
        self._next_event_id = 0
        self._next_session_id = 0
        self._next_reply_id = 1
        self._next_question_id = 1

        self._active_run: _SessionRun | None = None
        self._preferred_muted = False
        self._shutdown_called = False

        # Controller-lifetime conversation history surviving across sessions.
        self._chat_history: deque[dict[str, Any]] = deque(
            maxlen=DEFAULT_CHAT_HISTORY_MAX_ITEMS
        )
        self._conversation_turns: list[Turn] = []

        # Outer-agent turn tracking & cancellation fencing.
        self._runtime_port = _ControllerAgentRuntimePort(self)
        self._active_agent_task: asyncio.Task[tuple[ReplyResult | None, list[dict[str, Any]]]] | None = None
        self._active_agent_reply_id: int | None = None
        self._active_agent_question_id: int | None = None
        self._active_agent_needs_fine_grounding = False
        self._active_agent_is_overlay_correction = False
        self._active_agent_user_text = ""
        self._active_agent_route_decision: Any | None = None
        self._active_turn_frame_bgr: Any | None = None
        self._active_tool_calls: list[dict[str, Any]] = []
        self._cancelled_agent_reply_ids: set[int] = set()
        self._active_agent_speak_tts: bool = False
        self._active_agent_started_event: ReplyStartedEvent | None = None
        self._active_agent_started_tts_targets: set[int] = set()
        self._active_agent_has_streamed_text: bool = False
        self._early_spoken_reply_ids: set[int] = set()
        self._early_spoken_summaries: dict[int, str] = {}
        self._guarded_external_sessions: set[WatchSession] = set()
        self._cached_idle_decision_engine: Engine | None = None
        self._cached_idle_decision_cache_key: tuple[str, str] | None = None

        # Smart Overlay 2.0 background lifecycle & guided playbook executor.
        from app.overlay.director import OverlayDirector

        self._overlay_director = OverlayDirector(
            frame_provider=self._get_active_captured_frame,
            decision_callable_provider=self._resolve_director_decision_callable,
            grounding_engine_provider=self._get_active_grounding_engine,
            emit_scene_callback=self.emit_overlay_scene,
            dismiss_callback=self._emit_overlay_dismiss_from_director,
            games_directory_provider=self._resolved_games_directory,
            language_provider=self._get_active_app_language,
            is_busy_callback=self._is_overlay_director_busy,
        )
        self._ptt_cursor_sampler: Any | None = None
        self._pending_ptt_cursor_snapshot: _PendingPttCursorSnapshot | None = None

        # On-demand idle TTS consumer (used for IDLE outer-agent chat replies).
        self._idle_speech_consumer: Any | None = None
        self._idle_tts_queue: asyncio.Queue[SessionEvent | None] | None = None
        self._idle_tts_task: asyncio.Task[None] | None = None
        self._idle_tts_enabled = False
        self._idle_tts_status_reason = "idle"

        # Dedicated short-lived TTS preview playback tracking.
        self._active_preview_task: asyncio.Task[None] | None = None
        self._active_preview_player: AudioPlayer | None = None

        # Push-to-Talk microphone capture, STT pipeline, and live voice status.
        self._voice_lock = asyncio.Lock()
        self._voice_recorder: AudioRecorder | None = None
        self._active_voice_task: asyncio.Task[None] | None = None
        self._voice_recording_mode_override: ChatMode | None = None
        self._voice_recording_source: Literal["hotkey", "ui"] = "ui"
        self._voice_state: VoiceStatusState = "idle"
        self._voice_started_at_epoch: float | None = None
        self._voice_duration_seconds: float | None = None
        self._voice_rms_level: float | None = None
        self._voice_last_transcript: str | None = None
        self._voice_last_stt_latency_seconds: float | None = None
        self._voice_last_stt_model: str | None = None
        self._voice_error_message: str | None = None
        self._voice_active_device_name: str | None = None
        self._cached_stt_provider: SpeechToTextProvider | None = None
        self._cached_stt_cache_key: tuple[str, str, str] | None = None

    def _resolved_games_directory(self) -> Path:
        return (
            self._games_directory
            if self._games_directory is not None
            else resolve_default_games_directory()
        )

    def _resolved_sessions_log_directory(self) -> Path:
        return (
            self._sessions_log_directory
            if self._sessions_log_directory is not None
            else resolve_default_captures_directory() / "sessions"
        )

    @property
    def subscribers_count(self) -> int:
        """Number of currently open ``GET /api/events`` SSE streams."""
        return len(self._subscribers)

    @property
    def last_event_id(self) -> int:
        """Most recently allocated monotonic SSE ``event_id`` (``0`` if none yet)."""
        return self._next_event_id

    @property
    def is_active(self) -> bool:
        """Return ``True`` while a ``WatchSession`` is running or paused."""
        run = self._active_run
        return run is not None and run.session.status in (
            SessionStatus.RUNNING,
            SessionStatus.PAUSED,
            SessionStatus.STOPPING,
        )

    def _allocate_event_id(self) -> int:
        self._next_event_id += 1
        return self._next_event_id

    def _allocate_reply_id(self) -> int:
        allocated = self._next_reply_id
        self._next_reply_id += 1
        return allocated

    def _allocate_question_id(self) -> int:
        allocated = self._next_question_id
        self._next_question_id += 1
        return allocated

    def _guard_active_run_if_agent_turn_in_progress(self) -> None:
        """Suppress heartbeat ticks on a newly started session while an agent turn is active."""
        if self._active_agent_task is None or self._active_agent_task.done():
            return
        run = self._active_run
        if run is None:
            return
        if run.session not in self._guarded_external_sessions:
            run.session.begin_external_turn()
            self._guarded_external_sessions.add(run.session)

    def _broadcast_outbound(self, outbound: OutboundSSEEvent) -> OutboundSSEEvent:
        if self._shutdown_called:
            return outbound
        for subscriber_queue in tuple(self._subscribers):
            _put_outbound_nowait(subscriber_queue, outbound)
        return outbound

    def _broadcast_event(
        self,
        event_type: str,
        payload: dict[str, Any],
        *,
        timestamp_epoch: float | None = None,
    ) -> OutboundSSEEvent:
        outbound = OutboundSSEEvent(
            event_id=self._allocate_event_id(),
            event_type=event_type,
            timestamp_epoch=(
                time.time() if timestamp_epoch is None else timestamp_epoch
            ),
            payload=payload,
        )
        return self._broadcast_outbound(outbound)

    def _load_settings_safely(self) -> Settings | None:
        try:
            return self._settings_loader()
        except Exception:
            return None

    def _redact_all_secrets(
        self,
        message: str,
        settings: Settings | None = None,
    ) -> str:
        sanitized = _redact_secrets(message, settings)
        latest = self._load_settings_safely()
        if latest is not None and latest is not settings:
            sanitized = _redact_secrets(sanitized, latest)
        return sanitized

    def _build_snapshot_for_run(
        self,
        run: _SessionRun | None,
        *,
        active: bool | None = None,
    ) -> dict[str, Any]:
        serialized_history = _clone_chat_history(self._chat_history)
        voice_status = self._build_voice_status()
        if run is None:
            return build_controller_snapshot_payload(
                active=False,
                agent_backend="langchain",
                tts_status=self._build_run_tts_status(None),
                voice_status=voice_status,
                subscribers_count=len(self._subscribers),
                last_event_id=self._next_event_id,
                chat_history=serialized_history,
            )
        session_snapshot = run.session.snapshot()
        resolved_active = (
            session_snapshot.status
            in (SessionStatus.RUNNING, SessionStatus.PAUSED, SessionStatus.STOPPING)
            if active is None
            else active
        )
        log_path = (
            run.session_recorder.output_path
            if run.session_recorder is not None
            else None
        )
        return build_controller_snapshot_payload(
            active=resolved_active,
            session_id=run.session_id,
            session_snapshot=session_snapshot,
            target_label=run.target_label,
            target_hwnd=run.target_hwnd,
            engine_name=run.engine_name,
            agent_backend="langchain",
            models=run.models_summary,
            dry_run=run.dry_run,
            session_log_path=log_path,
            tts_status=self._build_run_tts_status(run),
            voice_status=voice_status,
            subscribers_count=len(self._subscribers),
            last_event_id=self._next_event_id,
            chat_history=serialized_history,
        )

    def health_payload(self) -> dict[str, Any]:
        """Return lightweight liveness info for ``GET /api/health``."""
        run = self._active_run
        session_status = (
            run.session.status.value
            if run is not None
            else SessionStatus.IDLE.value
        )
        return {
            "status": "ok",
            "session_active": self.is_active,
            "session_status": session_status,
            "subscribers_count": len(self._subscribers),
        }

    def snapshot_payload(self) -> dict[str, Any]:
        """Return the current uniform controller snapshot for ``GET /api/session``."""
        return self._build_snapshot_for_run(self._active_run)

    async def _pump_session_events(self, run: _SessionRun) -> None:
        """Forward all ``WatchSession`` events to SSE subscribers and clean up on exit."""
        try:
            async for event in run.session.events():
                if run.session_recorder is not None:
                    run.session_recorder.record_event(
                        event,
                        match_state_snapshot=run.session.match_state.to_dict(),
                    )
                outbound = build_outbound_event_from_session_event(
                    event,
                    event_id=self._allocate_event_id(),
                )
                if isinstance(event, SessionErrorEvent):
                    redacted_message = _redact_secrets(
                        outbound.payload["message"], run.settings
                    )
                    if redacted_message != outbound.payload["message"]:
                        outbound = OutboundSSEEvent(
                            event_id=outbound.event_id,
                            event_type=outbound.event_type,
                            timestamp_epoch=outbound.timestamp_epoch,
                            payload={**outbound.payload, "message": redacted_message},
                        )

                if isinstance(event, UserQuestionEvent):
                    run.question_texts_by_id[event.question_id] = event.text
                elif isinstance(event, ReplyCompletedEvent):
                    cleaned_reply = event.result.text.strip()
                    if cleaned_reply:
                        if (
                            event.origin is ReplyOrigin.USER_ASK
                            and event.question_id is not None
                        ):
                            question_text = run.question_texts_by_id.pop(
                                event.question_id, ""
                            ).strip()
                            if question_text:
                                self._conversation_turns.append(
                                    Turn(role="user", text=question_text)
                                )
                        self._conversation_turns.append(
                            Turn(role="assistant", text=cleaned_reply)
                        )
                        trim_conversation_turns_in_blocks(self._conversation_turns)

                _record_chat_history_event(self._chat_history, event, outbound)
                self._broadcast_outbound(outbound)
        finally:
            await self._cleanup_run_after_stream(run)

    async def _cleanup_run_after_stream(self, run: _SessionRun) -> None:
        """Finalize TTS, recorder, and detach ``run`` once its event stream ends."""
        try:
            if run.external_tts_queue is not None:
                _put_tts_event_nowait(run.external_tts_queue, None)

            if run.tts_task is not None and not run.tts_task.done():
                try:
                    await asyncio.wait_for(
                        asyncio.shield(run.tts_task),
                        timeout=_TTS_TASK_SHUTDOWN_TIMEOUT_SECONDS,
                    )
                except TimeoutError:
                    run.tts_task.cancel()
                    await asyncio.gather(run.tts_task, return_exceptions=True)
                except BaseException:
                    await asyncio.gather(run.tts_task, return_exceptions=True)

            tts_stats = (
                run.speech_consumer.stats()
                if run.speech_consumer is not None
                else None
            )

            if run.speech_consumer is not None:
                with contextlib.suppress(Exception):
                    await run.speech_consumer.aclose()

            if run.session_recorder is not None:
                with contextlib.suppress(Exception):
                    run.session_recorder.finalize(
                        run.session.snapshot(),
                        tts_stats=tts_stats,
                    )
        finally:
            run.final_snapshot_payload = self._build_snapshot_for_run(
                run,
                active=False,
            )
            if self._active_run is run:
                self._active_run = None

    async def start(self, request_body: SessionStartRequest) -> dict[str, Any]:
        """Start a new ``WatchSession`` run guarded by ``_lifecycle_lock``."""
        async with self._lifecycle_lock:
            if self._shutdown_called:
                raise SessionConflictError("Server is shutting down.")

            existing_run = self._active_run
            if existing_run is not None:
                if existing_run.session.status in (
                    SessionStatus.RUNNING,
                    SessionStatus.PAUSED,
                ):
                    raise SessionConflictError(
                        "A watch session is already active. Stop it before starting a new one."
                    )
                # Previous run already entered STOPPING/STOPPED (e.g. window_closed);
                # wait for its pump task to finish releasing resources before starting.
                if (
                    existing_run.event_pump_task is not None
                    and not existing_run.event_pump_task.done()
                ):
                    await asyncio.gather(
                        existing_run.event_pump_task,
                        return_exceptions=True,
                    )
                if self._active_run is existing_run:
                    self._active_run = None

            # Release any idle TTS audio stream before opening the session's TTS stream.
            await self._teardown_idle_tts_consumer()

            base_settings = self._settings_loader()
            settings = _apply_request_settings_overrides(base_settings, request_body)
            models_summary: dict[str, Any] = dict(describe_configured_models(settings))

            capture_config = CaptureConfig(
                window_name=request_body.window_name,
                window_hwnd=request_body.window_hwnd,
                frame_max_side=DEFAULT_LIVE_CAPTURE_FRAME_MAX_SIDE,
            )

            raw_game_name = (
                request_body.game_name
                or request_body.window_name
                or DEFAULT_GAME_SLUG
            )
            game_slug = slugify_game_name(raw_game_name)
            games_dir = self._resolved_games_directory()
            profile = load_game_profile(
                game_slug,
                games_directory=games_dir,
                default_language=settings.app_language,
            )
            pacing_mode = resolve_pacing_mode(request_body.pacing, profile)

            config_overrides: dict[str, Any] = dict(profile.tuning_overrides_dict)
            proactive_reply_enabled = (not request_body.dry_run) and (
                settings.proactive_commentary_enabled
                if request_body.enable_proactive_commentary is None
                else request_body.enable_proactive_commentary
            )
            config_overrides.update(
                {
                    "game_name": game_slug,
                    "games_directory": games_dir,
                    "reply_language": settings.app_language,
                    "video_escalation_mode": request_body.video_mode,
                    "enable_motion_gate": request_body.enable_motion_gate,
                    "enable_reply": proactive_reply_enabled,
                    "enable_state_updates": not request_body.dry_run,
                    "enable_match_bootstrap": not request_body.dry_run,
                }
            )
            if request_body.interval_seconds is not None:
                config_overrides["interval_seconds"] = request_body.interval_seconds
            if request_body.cooldown_seconds is not None:
                config_overrides["min_reply_interval_seconds"] = (
                    request_body.cooldown_seconds
                )
            session_config = SessionConfig.for_pacing(pacing_mode, **config_overrides)

            target_label = (
                request_body.window_name
                or request_body.game_name
                or f"HWND {request_body.window_hwnd}"
            )

            model_engine: Engine | None = None
            capture_source: CaptureSource | None = None
            session: WatchSession | None = None
            speech_consumer: Any | None = None
            event_pump_task: asyncio.Task[None] | None = None
            tts_task: asyncio.Task[None] | None = None

            try:
                try:
                    model_engine = self._engine_factory(settings)
                except EngineError as error:
                    raise EngineError(_redact_secrets(str(error), settings)) from None

                try:
                    capture_source = self._capture_factory(capture_config)
                except CaptureError as error:
                    raise CaptureError(_redact_secrets(str(error), settings)) from None
                session = WatchSession(
                    capture_source,
                    model_engine,
                    session_config,
                    owns_capture=True,
                    owns_engine=True,
                    ocr_callable=self._ocr_callable,
                    reply_id_allocator=self._allocate_reply_id,
                    question_id_allocator=self._allocate_question_id,
                    persona_prompt=settings.assistant_persona_prompt,
                )

                speech_consumer, tts_enabled, tts_status_reason = (
                    await self._setup_tts_consumer(request_body, settings)
                )
                models_summary["tts"] = (
                    speech_consumer.config.model
                    if (tts_enabled and speech_consumer is not None)
                    else None
                )

                session_recorder: SessionRecorder | None = None
                if request_body.enable_session_log:
                    sessions_dir = self._resolved_sessions_log_directory()
                    log_path = default_session_log_path(
                        game_slug=session.profile.game_slug,
                        sessions_directory=sessions_dir,
                    )
                    session_recorder = SessionRecorder(
                        log_path,
                        target_label=target_label,
                        game_slug=session.profile.game_slug,
                        engine_name=settings.engine,
                        models_metadata=models_summary,
                        session_config=session.config,
                    )

                self._next_session_id += 1
                external_tts_queue: asyncio.Queue[SessionEvent | None] | None = (
                    asyncio.Queue(maxsize=256)
                    if speech_consumer is not None
                    else None
                )
                run = _SessionRun(
                    session_id=self._next_session_id,
                    session=session,
                    target_label=target_label,
                    target_hwnd=request_body.window_hwnd,
                    engine_name=settings.engine,
                    models_summary=models_summary,
                    dry_run=request_body.dry_run,
                    settings=settings,
                    speech_consumer=speech_consumer,
                    tts_enabled=tts_enabled,
                    tts_status_reason=tts_status_reason,
                    external_tts_queue=external_tts_queue,
                    session_recorder=session_recorder,
                )

                event_pump_task = asyncio.create_task(
                    self._pump_session_events(run),
                    name=f"api-event-pump-{run.session_id}",
                )
                run.event_pump_task = event_pump_task
                if speech_consumer is not None:
                    tts_task = asyncio.create_task(
                        speech_consumer.run(self._merged_run_tts_events(run)),
                        name=f"api-tts-consumer-{run.session_id}",
                    )
                    run.tts_task = tts_task

                # Yield twice so both _pump_session_events and the merged TTS
                # forwarder register on session.events() before session.start().
                await asyncio.sleep(0)
                await asyncio.sleep(0)

                self._active_run = run
                self._guard_active_run_if_agent_turn_in_progress()
                try:
                    await session.start()
                except CaptureError as error:
                    raise CaptureError(
                        _redact_secrets(str(error), settings)
                    ) from None
                except EngineError as error:
                    raise EngineError(
                        _redact_secrets(str(error), settings)
                    ) from None

                if session_recorder is not None:
                    session_recorder.flush()

                self._broadcast_event(
                    "tts_status",
                    self._build_run_tts_status(run),
                )
                return self._build_snapshot_for_run(run)
            except BaseException:
                if session is not None:
                    with contextlib.suppress(Exception):
                        await session.stop(reason="start_failed")
                else:
                    if capture_source is not None:
                        with contextlib.suppress(Exception):
                            await capture_source.stop()
                    if model_engine is not None:
                        with contextlib.suppress(Exception):
                            await model_engine.aclose()

                if event_pump_task is not None and not event_pump_task.done():
                    event_pump_task.cancel()
                    await asyncio.gather(event_pump_task, return_exceptions=True)

                if tts_task is not None and not tts_task.done():
                    tts_task.cancel()
                    await asyncio.gather(tts_task, return_exceptions=True)

                if speech_consumer is not None:
                    with contextlib.suppress(Exception):
                        await speech_consumer.aclose()

                if (
                    self._active_run is not None
                    and self._active_run.session is session
                ):
                    self._active_run = None
                raise

    async def stop(self, *, reason: str = "user_stop") -> dict[str, Any]:
        """Stop the active session if any (idempotent) and return final status."""
        await self._overlay_director.cancel_active_watcher()
        await self._stop_ptt_cursor_sampler_discard()
        async with self._lifecycle_lock:
            run = self._active_run
            if run is None:
                return self.snapshot_payload()

            await run.session.stop(reason=reason)
            if run.event_pump_task is not None and not run.event_pump_task.done():
                await asyncio.gather(run.event_pump_task, return_exceptions=True)

            if self._active_run is run:
                self._active_run = None

            if run.final_snapshot_payload is not None:
                return run.final_snapshot_payload
            return self._build_snapshot_for_run(run, active=False)

    async def pause(self) -> dict[str, Any]:
        """Pause the active session and silence any trailing TTS audio."""
        async with self._lifecycle_lock:
            run = self._active_run
            if run is None or run.session.status not in (
                SessionStatus.RUNNING,
                SessionStatus.PAUSED,
            ):
                raise SessionConflictError("No active session to pause.")

            if run.session.status is SessionStatus.RUNNING:
                run.session.pause()
            if run.speech_consumer is not None:
                await run.speech_consumer.interrupt(reason="session_pause")
            return self._build_snapshot_for_run(run)

    async def resume(self) -> dict[str, Any]:
        """Resume a paused session."""
        async with self._lifecycle_lock:
            run = self._active_run
            if run is None or run.session.status not in (
                SessionStatus.RUNNING,
                SessionStatus.PAUSED,
            ):
                raise SessionConflictError("No active session to resume.")

            if run.session.status is SessionStatus.PAUSED:
                run.session.resume()
            return self._build_snapshot_for_run(run)

    async def toggle_pause(self, *, from_hotkey: bool = False) -> dict[str, Any]:
        """Atomically toggle an active session between ``running`` and ``paused``."""
        async with self._lifecycle_lock:
            run = self._active_run
            if run is None or run.session.status not in (
                SessionStatus.RUNNING,
                SessionStatus.PAUSED,
            ):
                if from_hotkey:
                    self._play_voice_cue("ptt_error")
                raise SessionConflictError("No active session to pause or resume.")

            if run.session.status is SessionStatus.RUNNING:
                run.session.pause()
                if run.speech_consumer is not None:
                    await run.speech_consumer.interrupt(reason="session_pause")
            else:
                run.session.resume()

            if from_hotkey:
                self._play_voice_cue("hotkey_ack")
            return self._build_snapshot_for_run(run)

    async def cancel(self, *, from_hotkey: bool = False) -> dict[str, bool]:
        """Unified interrupt cancelling voice capture/STT, watch reply, outer agent, and TTS."""
        await self._overlay_director.cancel_active_watcher()
        await self._stop_ptt_cursor_sampler_discard()
        voice_cancelled = False
        async with self._voice_lock:
            if self._voice_recorder is not None and self._voice_recorder.is_recording:
                voice_cancelled = bool(
                    await asyncio.to_thread(self._voice_recorder.cancel)
                )
            if await self._cancel_active_voice_task():
                voice_cancelled = True
            if voice_cancelled or self._voice_state in ("recording", "transcribing"):
                self._voice_state = "idle"
                self._voice_started_at_epoch = None
                self._voice_error_message = None
                self._broadcast_voice_status()

        reply_cancelled, tts_interrupted = await self._cancel_active_reply_and_tts(
            reason="user_cancel"
        )
        dismiss_reason = "hotkey_cancel" if from_hotkey else "user_cancel"
        run_for_dismiss = self._active_run
        if run_for_dismiss is not None and run_for_dismiss.session_recorder is not None:
            with contextlib.suppress(Exception):
                run_for_dismiss.session_recorder.record_overlay_dismiss(dismiss_reason)
        self._broadcast_event(
            "overlay_dismiss",
            {"reason": dismiss_reason},
        )
        if from_hotkey:
            self._play_voice_cue("hotkey_ack")
        return {
            "reply_cancelled": reply_cancelled,
            "tts_interrupted": tts_interrupted,
            "voice_cancelled": voice_cancelled,
        }

    async def subscribe_sse(
        self,
        *,
        keepalive_interval_seconds: float | None = None,
    ) -> AsyncIterator[str]:
        """Yield an initial ``snapshot`` SSE frame followed by live events and keepalives."""
        if self._shutdown_called:
            return

        effective_keepalive = (
            self._keepalive_interval_seconds
            if keepalive_interval_seconds is None
            else float(keepalive_interval_seconds)
        )
        if effective_keepalive <= 0:
            raise ValueError(
                "keepalive_interval_seconds must be positive "
                f"(got {effective_keepalive!r})."
            )

        subscriber_queue: asyncio.Queue[OutboundSSEEvent | None] = asyncio.Queue(
            maxsize=self._subscriber_queue_maxsize
        )
        self._subscribers.add(subscriber_queue)
        try:
            initial_event_id = self._allocate_event_id()
            initial_snapshot_payload = self.snapshot_payload()
            initial_event = OutboundSSEEvent(
                event_id=initial_event_id,
                event_type="snapshot",
                timestamp_epoch=time.time(),
                payload=initial_snapshot_payload,
            )
            yield format_sse_event(initial_event)

            while True:
                try:
                    outbound = await asyncio.wait_for(
                        subscriber_queue.get(),
                        timeout=effective_keepalive,
                    )
                except TimeoutError:
                    yield format_sse_keepalive()
                    continue

                if outbound is None:
                    break
                yield format_sse_event(outbound)
        finally:
            self._subscribers.discard(subscriber_queue)

    async def shutdown(self) -> None:
        """Cancel active voice/agent turns, stop any session, close audio/TTS, and close SSE."""
        await self._overlay_director.cancel_active_watcher()
        await self._stop_ptt_cursor_sampler_discard()
        await self._cancel_active_voice_task()
        if self._voice_recorder is not None:
            with contextlib.suppress(Exception):
                await asyncio.to_thread(self._voice_recorder.close)
        await self._close_cached_stt_provider()
        await self._close_cached_idle_decision_engine()
        await self._cancel_active_preview()
        await self._cancel_active_agent_turn()
        await self.stop(reason="server_shutdown")
        await self._teardown_idle_tts_consumer()
        self._shutdown_called = True
        for subscriber_queue in tuple(self._subscribers):
            _put_outbound_nowait(subscriber_queue, None)
