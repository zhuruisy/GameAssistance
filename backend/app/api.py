"""FastAPI REST control surface, persistent SSE stream, and ``SessionController``.

Together with ``app.main``, this is the only module in the backend that imports
FastAPI. Inner layers (``capture``, ``session``, ``engines``, ``tts``,
``state``, ``events``) remain completely framework-free.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.capture import CaptureConfig, CaptureError, CaptureSource, ProcessCapture
from app.config import EngineName, Settings, load_settings
from app.engines import Engine, EngineError, create_engine, describe_configured_models
from app.events import (
    OutboundSSEEvent,
    build_controller_snapshot_payload,
    build_outbound_event_from_session_event,
    build_tts_status_payload,
    format_sse_event,
    format_sse_keepalive,
)
from app.session import (
    SESSIONS_LOG_DIR,
    SessionConfig,
    SessionRecorder,
    SessionStatus,
    VideoEscalationMode,
    WatchSession,
    default_session_log_path,
)
from app.state import (
    DEFAULT_GAME_SLUG,
    GAMES_DIR,
    load_game_profile,
    resolve_pacing_mode,
    slugify_game_name,
)
from app.tts import TTSError, create_tts_consumer

DEFAULT_KEEPALIVE_INTERVAL_SECONDS = 15.0
DEFAULT_SUBSCRIBER_QUEUE_MAXSIZE = 256
_TTS_TASK_SHUTDOWN_TIMEOUT_SECONDS = 2.0


class SessionConflictError(Exception):
    """Raised when an operation conflicts with the current session lifecycle state."""


class SessionStartRequest(BaseModel):
    """Validated JSON request body for ``POST /api/session/start``.

    Privacy rule: callers supply an explicit ``window_name`` substring or
    ``window_hwnd`` handle; the backend never enumerates arbitrary open windows.
    """

    model_config = ConfigDict(extra="forbid")

    window_name: str | None = None
    window_hwnd: int | None = Field(default=None, gt=0)
    game_name: str | None = None
    pacing: Literal["auto", "fast", "balanced", "strategy"] = "auto"
    interval_seconds: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    cooldown_seconds: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    video_mode: VideoEscalationMode = VideoEscalationMode.DUAL_FRAME
    enable_motion_gate: bool = True
    engine: EngineName | None = None
    fast_model: str | None = None
    utility_model: str | None = None
    medium_model: str | None = None
    strong_model: str | None = None
    enable_tts: bool = True
    tts_voice: str | None = None
    tts_speed: float | None = Field(default=None, ge=0.25, le=4.0, allow_inf_nan=False)
    enable_session_log: bool = True
    dry_run: bool = False

    @field_validator(
        "window_hwnd",
        "interval_seconds",
        "cooldown_seconds",
        "tts_speed",
        mode="before",
    )
    @classmethod
    def _reject_boolean_numbers(cls, value: Any) -> Any:
        if isinstance(value, bool):
            raise ValueError("Boolean values are not valid numeric parameters.")
        return value

    @model_validator(mode="after")
    def _validate_target_and_strings(self) -> SessionStartRequest:
        if self.window_name is not None:
            stripped_window = self.window_name.strip()
            if not stripped_window:
                raise ValueError("window_name must not be empty.")
            self.window_name = stripped_window

        has_window_name = self.window_name is not None
        has_window_hwnd = self.window_hwnd is not None
        if has_window_name == has_window_hwnd:
            raise ValueError("Specify exactly one of window_name or window_hwnd.")

        for field_name in (
            "game_name",
            "fast_model",
            "utility_model",
            "medium_model",
            "strong_model",
            "tts_voice",
        ):
            raw_value = getattr(self, field_name)
            if raw_value is not None:
                stripped = raw_value.strip()
                setattr(self, field_name, stripped if stripped else None)

        return self


class MuteRequest(BaseModel):
    """Validated JSON request body for ``POST /api/session/mute``."""

    model_config = ConfigDict(extra="forbid")

    muted: bool | None = None


def _redact_secrets(message: str, settings: Settings | None) -> str:
    """Scrub any configured API key literals from an error string before returning it."""
    sanitized = message
    if settings is None:
        return sanitized
    for secret_holder in (
        settings.gemini_api_key,
        settings.openai_api_key,
        settings.openrouter_api_key,
    ):
        if secret_holder is None:
            continue
        secret_value = secret_holder.get_secret_value()
        if secret_value:
            sanitized = sanitized.replace(secret_value, "[REDACTED]")
    return sanitized


def _apply_request_settings_overrides(
    settings: Settings,
    request_body: SessionStartRequest,
) -> Settings:
    """Apply per-request engine and tier model overrides without mutating ``.env``."""
    updates: dict[str, Any] = {}
    target_engine: EngineName = (
        request_body.engine if request_body.engine is not None else settings.engine
    )
    if request_body.engine is not None:
        updates["engine"] = request_body.engine

    if target_engine == "openrouter":
        if request_body.fast_model:
            updates["openrouter_model"] = request_body.fast_model
        if request_body.utility_model:
            updates["openrouter_utility_model"] = request_body.utility_model
        if request_body.medium_model:
            updates["openrouter_medium_model"] = request_body.medium_model
        if request_body.strong_model:
            updates["openrouter_strong_model"] = request_body.strong_model
    elif target_engine == "openai":
        if request_body.fast_model:
            updates["openai_model"] = request_body.fast_model
        if request_body.medium_model:
            updates["openai_medium_model"] = request_body.medium_model
        if request_body.strong_model:
            updates["openai_strong_model"] = request_body.strong_model
    else:
        if request_body.fast_model:
            updates["gemini_model"] = request_body.fast_model
        if request_body.utility_model:
            updates["gemini_utility_model"] = request_body.utility_model
        if request_body.medium_model:
            updates["gemini_medium_model"] = request_body.medium_model
        if request_body.strong_model:
            updates["gemini_strong_model"] = request_body.strong_model

    return settings.model_copy(update=updates) if updates else settings


def _put_outbound_nowait(
    subscriber_queue: asyncio.Queue[OutboundSSEEvent | None],
    item: OutboundSSEEvent | None,
) -> None:
    """Push ``item`` into a bounded subscriber queue, dropping oldest if congested."""
    try:
        subscriber_queue.put_nowait(item)
        return
    except asyncio.QueueFull:
        pass

    try:
        dropped = subscriber_queue.get_nowait()
        if dropped is None:
            # Preserve an existing shutdown sentinel so subscribers still exit cleanly.
            with contextlib.suppress(asyncio.QueueFull):
                subscriber_queue.put_nowait(None)
            return
    except asyncio.QueueEmpty:
        pass

    with contextlib.suppress(asyncio.QueueFull):
        subscriber_queue.put_nowait(item)


@dataclass
class _SessionRun:
    """Per-session runtime state managed by ``SessionController``."""

    session_id: int
    session: WatchSession
    target_label: str
    engine_name: str
    models_summary: dict[str, Any]
    dry_run: bool
    settings: Settings
    speech_consumer: Any | None = None
    tts_enabled: bool = False
    tts_status_reason: str = "idle"
    session_recorder: SessionRecorder | None = None
    event_pump_task: asyncio.Task[None] | None = None
    tts_task: asyncio.Task[None] | None = None
    final_snapshot_payload: dict[str, Any] | None = None


class SessionController:
    """Server-lifetime manager bridging repeated ``WatchSession`` runs and SSE clients.

    SSE subscribers connected to ``GET /api/events`` live on this controller
    rather than on any single ``WatchSession`` so UI tabs remain connected
    across repeated ``start -> pause/resume/cancel/mute -> stop / window_closed
    -> start`` cycles.
    """

    def __init__(
        self,
        *,
        settings_loader: Callable[[], Settings] = load_settings,
        capture_factory: Callable[[CaptureConfig], CaptureSource] = ProcessCapture,
        engine_factory: Callable[[Settings], Engine] = create_engine,
        tts_consumer_factory: Callable[..., Any] = create_tts_consumer,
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

        self._settings_loader = settings_loader
        self._capture_factory = capture_factory
        self._engine_factory = engine_factory
        self._tts_consumer_factory = tts_consumer_factory
        self._keepalive_interval_seconds = float(keepalive_interval_seconds)
        self._subscriber_queue_maxsize = subscriber_queue_maxsize
        self._games_directory = games_directory
        self._sessions_log_directory = sessions_log_directory

        self._lifecycle_lock = asyncio.Lock()
        self._subscribers: set[asyncio.Queue[OutboundSSEEvent | None]] = set()
        self._next_event_id = 0
        self._next_session_id = 0
        self._active_run: _SessionRun | None = None
        self._preferred_muted = False
        self._shutdown_called = False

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

    def _build_run_tts_status(self, run: _SessionRun | None) -> dict[str, Any]:
        if run is None:
            return build_tts_status_payload(
                enabled=False,
                status_reason="idle",
                muted=self._preferred_muted,
            )
        if not run.tts_enabled or run.speech_consumer is None:
            return build_tts_status_payload(
                enabled=False,
                status_reason=run.tts_status_reason,
                muted=self._preferred_muted,
            )
        consumer = run.speech_consumer
        return build_tts_status_payload(
            enabled=True,
            status_reason=run.tts_status_reason,
            muted=bool(consumer.is_muted),
            config=getattr(consumer, "config", None),
            stats=consumer.stats(),
        )

    def _build_snapshot_for_run(
        self,
        run: _SessionRun | None,
        *,
        active: bool | None = None,
    ) -> dict[str, Any]:
        if run is None:
            return build_controller_snapshot_payload(
                active=False,
                tts_status=self._build_run_tts_status(None),
                subscribers_count=len(self._subscribers),
                last_event_id=self._next_event_id,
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
            engine_name=run.engine_name,
            models=run.models_summary,
            dry_run=run.dry_run,
            session_log_path=log_path,
            tts_status=self._build_run_tts_status(run),
            subscribers_count=len(self._subscribers),
            last_event_id=self._next_event_id,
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

    async def _setup_tts_consumer(
        self,
        request_body: SessionStartRequest,
        settings: Settings,
    ) -> tuple[Any | None, bool, str]:
        """Create and warm up ``SpeechConsumer`` with graceful text-only fallback."""
        if request_body.dry_run:
            return None, False, "dry_run"
        if not request_body.enable_tts:
            return None, False, "disabled_by_request"
        if (
            self._tts_consumer_factory is create_tts_consumer
            and settings.openrouter_api_key is None
        ):
            return None, False, "missing_api_key"

        def on_tts_error(message: str) -> None:
            sanitized = _redact_secrets(message, settings)
            self._broadcast_event(
                "session_error",
                {
                    "stage": "tts",
                    "message": sanitized,
                    "recoverable": True,
                },
            )
            if self._active_run is not None:
                self._broadcast_event(
                    "tts_status",
                    self._build_run_tts_status(self._active_run),
                )

        try:
            speech_consumer = self._tts_consumer_factory(
                settings,
                voice=request_body.tts_voice,
                speed=request_body.tts_speed,
                on_error=on_tts_error,
            )
        except TTSError as error:
            reason = (
                "missing_api_key"
                if "OPENROUTER_API_KEY" in str(error)
                else "tts_unavailable"
            )
            return None, False, reason

        try:
            speech_consumer.warmup_player()
        except TTSError:
            with contextlib.suppress(Exception):
                await speech_consumer.aclose()
            return None, False, "audio_device_unavailable"

        if self._preferred_muted:
            await speech_consumer.set_muted(True)

        return speech_consumer, True, "active"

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
                self._broadcast_outbound(outbound)
        finally:
            await self._cleanup_run_after_stream(run)

    async def _cleanup_run_after_stream(self, run: _SessionRun) -> None:
        """Finalize TTS, recorder, and detach ``run`` once its event stream ends."""
        try:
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

            base_settings = self._settings_loader()
            settings = _apply_request_settings_overrides(base_settings, request_body)
            models_summary: dict[str, Any] = dict(describe_configured_models(settings))

            capture_config = CaptureConfig(
                window_name=request_body.window_name,
                window_hwnd=request_body.window_hwnd,
            )

            raw_game_name = (
                request_body.game_name
                or request_body.window_name
                or DEFAULT_GAME_SLUG
            )
            game_slug = slugify_game_name(raw_game_name)
            games_dir = (
                self._games_directory
                if self._games_directory is not None
                else GAMES_DIR
            )
            profile = load_game_profile(game_slug, games_directory=games_dir)
            pacing_mode = resolve_pacing_mode(request_body.pacing, profile)

            config_overrides: dict[str, Any] = dict(profile.tuning_overrides_dict)
            config_overrides.update(
                {
                    "game_name": game_slug,
                    "games_directory": games_dir,
                    "video_escalation_mode": request_body.video_mode,
                    "enable_motion_gate": request_body.enable_motion_gate,
                    "enable_reply": not request_body.dry_run,
                    "enable_state_updates": not request_body.dry_run,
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
                if request_body.window_name is not None
                else f"HWND {request_body.window_hwnd}"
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
                    sessions_dir = (
                        self._sessions_log_directory
                        if self._sessions_log_directory is not None
                        else SESSIONS_LOG_DIR
                    )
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
                run = _SessionRun(
                    session_id=self._next_session_id,
                    session=session,
                    target_label=target_label,
                    engine_name=settings.engine,
                    models_summary=models_summary,
                    dry_run=request_body.dry_run,
                    settings=settings,
                    speech_consumer=speech_consumer,
                    tts_enabled=tts_enabled,
                    tts_status_reason=tts_status_reason,
                    session_recorder=session_recorder,
                )

                event_pump_task = asyncio.create_task(
                    self._pump_session_events(run),
                    name=f"api-event-pump-{run.session_id}",
                )
                run.event_pump_task = event_pump_task
                if speech_consumer is not None:
                    tts_task = asyncio.create_task(
                        speech_consumer.run(session.events()),
                        name=f"api-tts-consumer-{run.session_id}",
                    )
                    run.tts_task = tts_task

                # Yield once so both subscribers register on session.events()
                # before session.start() emits the initial RUNNING status event.
                await asyncio.sleep(0)

                self._active_run = run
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

    async def cancel(self) -> dict[str, bool]:
        """Unified interrupt cancelling any in-flight reply and trailing TTS playback."""
        run = self._active_run
        if run is None or run.session.status not in (
            SessionStatus.RUNNING,
            SessionStatus.PAUSED,
        ):
            return {
                "reply_cancelled": False,
                "tts_interrupted": False,
            }

        reply_cancelled = await run.session.cancel_reply()
        tts_interrupted = (
            await run.speech_consumer.interrupt(reason="user_cancel")
            if run.speech_consumer is not None
            else False
        )
        return {
            "reply_cancelled": bool(reply_cancelled),
            "tts_interrupted": bool(tts_interrupted),
        }

    async def mute(self, muted: bool | None = None) -> dict[str, Any]:
        """Toggle or explicitly set TTS mute and broadcast ``tts_status`` to all clients."""
        async with self._lifecycle_lock:
            run = self._active_run
            if run is not None and run.speech_consumer is not None:
                if muted is None:
                    new_muted = await run.speech_consumer.toggle_mute()
                else:
                    await run.speech_consumer.set_muted(muted)
                    new_muted = bool(muted)
                self._preferred_muted = bool(new_muted)
            else:
                self._preferred_muted = (
                    (not self._preferred_muted) if muted is None else bool(muted)
                )

            tts_payload = self._build_run_tts_status(run)
            self._broadcast_event("tts_status", tts_payload)
            return tts_payload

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
        """Stop any active session and cleanly close all open SSE streams."""
        await self.stop(reason="server_shutdown")
        self._shutdown_called = True
        for subscriber_queue in tuple(self._subscribers):
            _put_outbound_nowait(subscriber_queue, None)


def get_session_controller(request: Request) -> SessionController:
    """FastAPI dependency returning the app's ``SessionController`` instance."""
    controller = getattr(request.app.state, "session_controller", None)
    if not isinstance(controller, SessionController):
        raise RuntimeError("SessionController is not attached to app.state.")
    return controller


router = APIRouter(prefix="/api")


@router.get("/health")
async def get_health(
    controller: SessionController = Depends(get_session_controller),
) -> dict[str, Any]:
    """Lightweight server liveness and current session state summary."""
    return controller.health_payload()


@router.get("/session")
async def get_session(
    controller: SessionController = Depends(get_session_controller),
) -> dict[str, Any]:
    """Return the current uniform session, match-state, and TTS snapshot."""
    return controller.snapshot_payload()


@router.post("/session/start")
async def start_session(
    request_body: SessionStartRequest,
    controller: SessionController = Depends(get_session_controller),
) -> dict[str, Any]:
    """Start watching the requested game window."""
    try:
        return await controller.start(request_body)
    except SessionConflictError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(error),
        ) from None
    except (CaptureError, ValueError) as error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(error),
        ) from None
    except EngineError as error:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(error),
        ) from None


@router.post("/session/stop")
async def stop_session(
    controller: SessionController = Depends(get_session_controller),
) -> dict[str, Any]:
    """Stop the active session if any (idempotent)."""
    return await controller.stop(reason="user_stop")


@router.post("/session/pause")
async def pause_session(
    controller: SessionController = Depends(get_session_controller),
) -> dict[str, Any]:
    """Pause Watch Loop ticks and interrupt trailing TTS audio."""
    try:
        return await controller.pause()
    except SessionConflictError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(error),
        ) from None


@router.post("/session/resume")
async def resume_session(
    controller: SessionController = Depends(get_session_controller),
) -> dict[str, Any]:
    """Resume a paused Watch Loop session."""
    try:
        return await controller.resume()
    except SessionConflictError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(error),
        ) from None


@router.post("/session/cancel")
async def cancel_reply(
    controller: SessionController = Depends(get_session_controller),
) -> dict[str, bool]:
    """Cancel any in-flight model reply and interrupt trailing TTS playback."""
    return await controller.cancel()


@router.post("/session/mute")
async def mute_tts(
    request_body: MuteRequest | None = None,
    controller: SessionController = Depends(get_session_controller),
) -> dict[str, Any]:
    """Toggle or set TTS mute state and broadcast ``tts_status`` to SSE clients."""
    requested_muted = request_body.muted if request_body is not None else None
    return await controller.mute(muted=requested_muted)


@router.get("/events")
async def stream_events(
    controller: SessionController = Depends(get_session_controller),
) -> StreamingResponse:
    """Persistent native JSON Server-Sent Events (SSE) stream."""
    return StreamingResponse(
        controller.subscribe_sse(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


__all__ = [
    "DEFAULT_KEEPALIVE_INTERVAL_SECONDS",
    "DEFAULT_SUBSCRIBER_QUEUE_MAXSIZE",
    "MuteRequest",
    "SessionConflictError",
    "SessionController",
    "SessionStartRequest",
    "get_session_controller",
    "router",
]
