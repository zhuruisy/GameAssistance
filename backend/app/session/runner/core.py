"""WatchSession runtime: lifecycle, multi-subscriber events, controls, and loop.

This module orchestrates the inner real-time game companion loop in pure
Python + ``asyncio`` (no agent framework). It depends only on narrow protocols
(``CaptureSource``, ``Engine``, and optional ``DecisionCapable``), the state
layer (``app.state``), and the pure contracts/helpers in ``app.session.types``
and ``app.session.prompts``.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections import deque
from collections.abc import AsyncIterator, Callable
from dataclasses import replace
from types import TracebackType
from typing import Any, Self

from app.capture.base import CaptureSource
from app.config import AppLanguage
from app.engines.base import Engine, ReplyResult, Turn
from app.ocr.types import OcrCallable
from app.session.bootstrap import MatchBootstrapResult
from app.session.gating import FrameMotionGate
from app.session.runner.perception_mixin import WatchPerceptionMixin
from app.session.runner.reply_mixin import WatchReplyMixin
from app.session.runner.tick_mixin import WatchTickMixin
from app.session.types import (
    DecisionOutcome,
    SessionConfig,
    SessionErrorEvent,
    SessionEvent,
    SessionSnapshot,
    SessionStatus,
    SessionStatusEvent,
)
from app.state import GameProfile, MatchState, load_game_profile


def _put_event_nowait(
    subscriber_queue: asyncio.Queue[SessionEvent | None],
    item: SessionEvent | None,
) -> None:
    """Enqueue ``item`` without blocking; drop the oldest entry if the queue is full."""
    try:
        subscriber_queue.put_nowait(item)
    except asyncio.QueueFull:
        try:
            subscriber_queue.get_nowait()
        except asyncio.QueueEmpty:
            pass
        try:
            subscriber_queue.put_nowait(item)
        except asyncio.QueueFull:
            pass


class WatchSession(WatchPerceptionMixin, WatchReplyMixin, WatchTickMixin):
    """Single-track async Watch Loop controller with multi-subscriber events.

    Exposes a clean control surface (``start``, ``stop``, ``pause``, ``resume``,
    ``cancel_reply``, ``snapshot``, and ``events``) so terminal CLI (Task 007c),
    FastAPI (Task 009), OpenRouter TTS (Task 011), and a future outer
    Interactive Agent (Task 012) can all mount onto the same runtime cleanly.
    """

    def __init__(
        self,
        capture_source: CaptureSource,
        model_engine: Engine,
        config: SessionConfig | None = None,
        *,
        owns_capture: bool = True,
        owns_engine: bool = False,
        monotonic_clock: Callable[[], float] = time.monotonic,
        ocr_callable: OcrCallable | None = None,
        reply_id_allocator: Callable[[], int] | None = None,
        question_id_allocator: Callable[[], int] | None = None,
        persona_prompt: str | None = None,
    ) -> None:
        self._capture_source = capture_source
        self._model_engine = model_engine
        self._config = config or SessionConfig()
        self._owns_capture = owns_capture
        self._owns_engine = owns_engine
        self._monotonic_clock = monotonic_clock
        self._ocr_callable = ocr_callable
        self._reply_id_allocator = reply_id_allocator
        self._question_id_allocator = question_id_allocator
        self._persona_prompt: str | None = (
            persona_prompt.strip()
            if isinstance(persona_prompt, str) and persona_prompt.strip()
            else None
        )
        self._engine_active_calls: dict[int, int] = {}
        self._retired_engines: dict[int, Engine] = {}

        self._reply_language: AppLanguage = self._config.reply_language
        self._profile = load_game_profile(
            self._config.game_name,
            games_directory=self._config.games_directory,
            default_language=self._reply_language,
        )
        self._hud_ocr_runtime: Any | None = None
        self._rebuild_hud_ocr_runtime()
        self._match_state = MatchState(
            game_slug=self._profile.game_slug,
            max_notes_chars=self._config.max_notes_chars,
        )

        self._status: SessionStatus = SessionStatus.IDLE
        self._started_at_epoch: float | None = None
        self._stop_signal = asyncio.Event()
        self._not_paused_signal = asyncio.Event()
        self._not_paused_signal.set()
        self._stop_reason = "user_stop"
        self._finalized = False

        self._loop_task: asyncio.Task[None] | None = None
        self._active_reply_task: asyncio.Task[ReplyResult | None] | None = None
        self._active_reply_id: int | None = None
        self._next_reply_id = 1
        self._next_question_id = 1
        self._pending_user_asks = 0
        self._external_turns_active = 0
        self._reply_turn_lock = asyncio.Lock()
        self._cancelled_reply_ids: set[int] = set()
        self._active_state_task: asyncio.Task[ReplyResult] | None = None
        self._active_bootstrap_task: asyncio.Task[MatchBootstrapResult] | None = None
        self._active_ocr_calibration_task: asyncio.Task[Any] | None = None
        self._bootstrap_completed = False
        self._last_bootstrap_result: MatchBootstrapResult | None = None
        self._last_bootstrap_attempt_monotonic: float | None = None
        self._auto_bootstrap_attempts = 0
        self._empty_in_game_bootstrap_attempts = 0
        self._inactive_gameplay_since_monotonic: float | None = None
        self._auto_ocr_calibration_attempted = False

        self._subscribers: set[asyncio.Queue[SessionEvent | None]] = set()
        self._events_closed = False

        self._recent_turns: deque[Turn] = deque(maxlen=self._config.max_history_turns)
        self._motion_gate = FrameMotionGate(
            pixel_delta_threshold=self._config.motion_pixel_delta_threshold,
            min_changed_pixel_ratio=self._config.motion_min_changed_pixel_ratio,
            max_motion_skip_seconds=self._config.max_motion_skip_seconds,
        )
        self._ticks_completed = 0
        self._ticks_skipped = 0
        self._motion_ticks_skipped = 0
        self._decisions_made = 0
        self._replies_completed = 0
        self._replies_cancelled = 0
        self._routes_downgraded = 0
        self._video_escalations = 0
        self._state_updates_completed = 0
        self._errors_count = 0
        self._last_frame_sequence: int | None = None
        self._last_reply_monotonic: float | None = None
        self._last_tactical_reply_monotonic: float | None = None
        self._last_strong_reply_monotonic: float | None = None
        self._last_state_update_monotonic: float | None = None
        self._last_state_persist_monotonic: float | None = None
        self._match_state_disk_dirty = False
        self._state_persist_count = 0
        self._last_decision: DecisionOutcome | None = None

    @property
    def config(self) -> SessionConfig:
        """Immutable configuration used by this session."""
        return self._config

    @property
    def profile(self) -> GameProfile:
        """Static game profile loaded from ``games/<slug>/``."""
        return self._profile

    @property
    def match_state(self) -> MatchState:
        """Live layered match state owned by this session."""
        return self._match_state

    @property
    def status(self) -> SessionStatus:
        """Current lifecycle status of the session."""
        return self._status

    @property
    def capture_source(self) -> CaptureSource:
        """Underlying continuous capture source owned or borrowed by this session."""
        return self._capture_source

    @property
    def model_engine(self) -> Engine:
        """Underlying vision/decision engine used by this session."""
        return self._model_engine

    @property
    def reply_language(self) -> AppLanguage:
        """Active output language used for replies, notes, and match bootstrap."""
        return self._reply_language

    @property
    def persona_prompt(self) -> str | None:
        """Optional user-defined personality/tone prompt applied to replies and asks."""
        return self._persona_prompt

    def set_persona_prompt(self, persona_prompt: str | None) -> None:
        """Hot-update the LLM personality/speaking tone prompt without restarting."""
        self._persona_prompt = (
            persona_prompt.strip()
            if isinstance(persona_prompt, str) and persona_prompt.strip()
            else None
        )

    def set_proactive_reply_enabled(self, enabled: bool) -> None:
        """Hot-toggle proactive background commentary without restarting capture."""
        self._config = replace(self._config, enable_reply=bool(enabled))

    @contextlib.asynccontextmanager
    async def _borrow_engine(self) -> AsyncIterator[Engine]:
        """Borrow the active engine safely so live swaps never close in-flight clients."""
        active_engine = self._model_engine
        engine_key = id(active_engine)
        self._engine_active_calls[engine_key] = (
            self._engine_active_calls.get(engine_key, 0) + 1
        )
        try:
            yield active_engine
        finally:
            remaining = self._engine_active_calls.get(engine_key, 1) - 1
            if remaining > 0:
                self._engine_active_calls[engine_key] = remaining
            else:
                self._engine_active_calls.pop(engine_key, None)
                retired = self._retired_engines.pop(engine_key, None)
                if retired is not None and self._owns_engine:
                    with contextlib.suppress(Exception):
                        await retired.aclose()

    async def replace_model_engine(self, new_engine: Engine) -> None:
        """Hot-swap the underlying ``Engine`` live without interrupting the Watch Loop.

        In-flight calls finish cleanly on the previous engine, and the previous
        engine is closed automatically once its last caller completes.
        """
        previous_engine = self._model_engine
        if previous_engine is new_engine:
            return
        self._model_engine = new_engine
        if not self._owns_engine:
            return
        previous_key = id(previous_engine)
        if self._engine_active_calls.get(previous_key, 0) > 0:
            self._retired_engines[previous_key] = previous_engine
        else:
            with contextlib.suppress(Exception):
                await previous_engine.aclose()

    def set_reply_language(self, language: AppLanguage) -> None:
        """Hot-switch the active reply language without restarting the Watch Loop."""
        if language not in ("zh-CN", "en"):
            raise ValueError(
                f"reply_language must be 'zh-CN' or 'en' (got {language!r})."
            )
        if language == self._reply_language:
            return
        self._reply_language = language
        if not self._profile.has_custom_template:
            self._profile = load_game_profile(
                self._config.game_name,
                games_directory=self._config.games_directory,
                default_language=self._reply_language,
            )

    @property
    def has_priority_turn_active(self) -> bool:
        """Return ``True`` while a direct user ask or outer agent turn has priority."""
        return self._pending_user_asks > 0 or self._external_turns_active > 0

    def begin_external_turn(self) -> None:
        """Suppress background heartbeat replies while an outer agent turn is active."""
        self._external_turns_active += 1

    def end_external_turn(self) -> None:
        """Release one outer-agent priority turn without blocking."""
        if self._external_turns_active > 0:
            self._external_turns_active -= 1

    def append_external_turn_pair(
        self,
        user_text: str,
        assistant_text: str,
    ) -> None:
        """Record a completed outer-agent Q&A pair in ``_recent_turns`` for shared context."""
        cleaned_user = user_text.strip()
        cleaned_assistant = assistant_text.strip()
        if cleaned_user:
            self._recent_turns.append(Turn(role="user", text=cleaned_user))
        if cleaned_assistant:
            self._recent_turns.append(Turn(role="assistant", text=cleaned_assistant))

    def _allocate_reply_id(self) -> int:
        if self._reply_id_allocator is not None:
            return self._reply_id_allocator()
        allocated = self._next_reply_id
        self._next_reply_id += 1
        return allocated

    def _allocate_question_id(self) -> int:
        if self._question_id_allocator is not None:
            return self._question_id_allocator()
        allocated = self._next_question_id
        self._next_question_id += 1
        return allocated

    def _emit(self, event: SessionEvent) -> None:
        """Broadcast ``event`` to every active subscriber without blocking."""
        if self._events_closed:
            return
        for subscriber_queue in tuple(self._subscribers):
            _put_event_nowait(subscriber_queue, event)

    def _close_subscribers(self) -> None:
        """Signal end-of-stream (``None`` sentinel) to every active subscriber."""
        if self._events_closed:
            return
        self._events_closed = True
        for subscriber_queue in tuple(self._subscribers):
            _put_event_nowait(subscriber_queue, None)

    async def events(self) -> AsyncIterator[SessionEvent]:
        """Subscribe to this session's unified event stream until it stops.

        Multiple consumers (such as CLI/FastAPI UI and TTS) can iterate
        ``session.events()`` concurrently without interfering with one another.
        """
        if self._events_closed:
            return
        subscriber_queue: asyncio.Queue[SessionEvent | None] = asyncio.Queue(
            maxsize=self._config.event_queue_maxsize
        )
        self._subscribers.add(subscriber_queue)
        try:
            while True:
                item = await subscriber_queue.get()
                if item is None:
                    break
                yield item
        finally:
            self._subscribers.discard(subscriber_queue)

    def _elapsed_since(
        self, timestamp_monotonic: float | None, now_monotonic: float
    ) -> float | None:
        """Return non-negative elapsed seconds since ``timestamp_monotonic``, or ``None``."""
        if timestamp_monotonic is None:
            return None
        return max(0.0, now_monotonic - timestamp_monotonic)

    def _last_reply_age_seconds(self, now_monotonic: float) -> float | None:
        """Return non-negative seconds since the last completed reply, or ``None``."""
        return self._elapsed_since(self._last_reply_monotonic, now_monotonic)

    def snapshot(self, *, now_monotonic: float | None = None) -> SessionSnapshot:
        """Return an immutable point-in-time snapshot of runtime and match state."""
        current_monotonic = (
            self._monotonic_clock() if now_monotonic is None else now_monotonic
        )
        last_reply_age_seconds = self._last_reply_age_seconds(current_monotonic)
        return SessionSnapshot(
            status=self._status,
            game_slug=self._profile.game_slug,
            started_at_epoch=self._started_at_epoch,
            ticks_completed=self._ticks_completed,
            ticks_skipped=self._ticks_skipped,
            decisions_made=self._decisions_made,
            replies_completed=self._replies_completed,
            replies_cancelled=self._replies_cancelled,
            state_updates_completed=self._state_updates_completed,
            errors_count=self._errors_count,
            last_frame_sequence=self._last_frame_sequence,
            last_reply_age_seconds=last_reply_age_seconds,
            last_decision=self._last_decision,
            recent_turns=tuple(self._recent_turns),
            match_state=self._match_state.to_dict(now_monotonic=current_monotonic),
            context_markdown=self._match_state.render_context_markdown(
                now_monotonic=current_monotonic
            ),
            motion_ticks_skipped=self._motion_ticks_skipped,
            routes_downgraded=self._routes_downgraded,
            video_escalations=self._video_escalations,
            pacing_mode=self._config.pacing_mode,
            bootstrap_completed=self._bootstrap_completed,
        )

    async def start(self) -> None:
        """Start capture (if needed) and launch the background Watch Loop task."""
        if self._status is not SessionStatus.IDLE:
            raise RuntimeError(
                f"Cannot start WatchSession from status {self._status!r}."
            )

        try:
            if not self._capture_source.is_alive:
                await self._capture_source.start()
        except BaseException:
            self._finalized = True
            try:
                if self._owns_engine:
                    retired_engines = list(self._retired_engines.values())
                    self._retired_engines.clear()
                    for retired in retired_engines:
                        with contextlib.suppress(Exception):
                            await retired.aclose()
                    await self._model_engine.aclose()
            finally:
                self._status = SessionStatus.STOPPED
                self._emit(
                    SessionStatusEvent(
                        status=SessionStatus.STOPPED,
                        reason="start_failed",
                        timestamp_epoch=time.time(),
                    )
                )
                self._close_subscribers()
            raise

        self._started_at_epoch = time.time()
        self._status = SessionStatus.RUNNING
        self._emit(
            SessionStatusEvent(
                status=SessionStatus.RUNNING,
                reason="started",
                timestamp_epoch=self._started_at_epoch,
            )
        )
        self._loop_task = asyncio.create_task(
            self._run_loop(), name=f"watch-session-{self._profile.game_slug}"
        )

    def pause(self) -> None:
        """Pause Watch Loop ticks while keeping the capture worker running."""
        if self._status is not SessionStatus.RUNNING:
            return
        self._status = SessionStatus.PAUSED
        self._not_paused_signal.clear()
        self._emit(
            SessionStatusEvent(
                status=SessionStatus.PAUSED,
                reason="user_pause",
                timestamp_epoch=time.time(),
            )
        )

    def resume(self) -> None:
        """Resume Watch Loop ticks immediately after ``pause()``."""
        if self._status is not SessionStatus.PAUSED:
            return
        self._motion_gate.reset()
        self._status = SessionStatus.RUNNING
        self._not_paused_signal.set()
        self._emit(
            SessionStatusEvent(
                status=SessionStatus.RUNNING,
                reason="user_resume",
                timestamp_epoch=time.time(),
            )
        )

    async def stop(self, *, reason: str = "user_stop") -> None:
        """Gracefully stop the Watch Loop, cancel any active reply, and release resources."""
        if self._status is SessionStatus.STOPPED and self._finalized:
            return

        if self._status is SessionStatus.IDLE:
            self._stop_signal.set()
            await self._finalize_stop(reason=reason)
            return

        if self._status is not SessionStatus.STOPPING:
            self._stop_reason = reason
            self._status = SessionStatus.STOPPING
            self._emit(
                SessionStatusEvent(
                    status=SessionStatus.STOPPING,
                    reason=reason,
                    timestamp_epoch=time.time(),
                )
            )

        self._stop_signal.set()
        await self.cancel_reply()

        state_task = self._active_state_task
        if state_task is not None and not state_task.done():
            state_task.cancel()

        bootstrap_task = self._active_bootstrap_task
        if bootstrap_task is not None and not bootstrap_task.done():
            bootstrap_task.cancel()

        ocr_calibration_task = self._active_ocr_calibration_task
        if ocr_calibration_task is not None and not ocr_calibration_task.done():
            ocr_calibration_task.cancel()

        loop_task = self._loop_task
        if loop_task is not None and asyncio.current_task() is not loop_task:
            try:
                await loop_task
            except asyncio.CancelledError:
                pass
        self._loop_task = None

        await self._finalize_stop(reason=self._stop_reason)

    async def _finalize_stop(self, *, reason: str) -> None:
        """Release owned capture/engine resources and close event subscribers once."""
        if self._finalized:
            return
        self._finalized = True

        try:
            if self._match_state_disk_dirty:
                await self._persist_match_state(stage="shutdown_flush", force=True)
            if self._owns_capture:
                await self._capture_source.stop()
        finally:
            try:
                if self._owns_engine:
                    retired_engines = list(self._retired_engines.values())
                    self._retired_engines.clear()
                    for retired in retired_engines:
                        with contextlib.suppress(Exception):
                            await retired.aclose()
                    await self._model_engine.aclose()
            finally:
                self._status = SessionStatus.STOPPED
                self._emit(
                    SessionStatusEvent(
                        status=SessionStatus.STOPPED,
                        reason=reason,
                        timestamp_epoch=time.time(),
                    )
                )
                self._close_subscribers()

    def _record_error(
        self,
        *,
        stage: str,
        message: str,
        recoverable: bool = True,
    ) -> None:
        """Increment error counter and broadcast a ``SessionErrorEvent``."""
        self._errors_count += 1
        self._emit(
            SessionErrorEvent(
                stage=stage,
                message=message,
                recoverable=recoverable,
                timestamp_epoch=time.time(),
            )
        )

    def _check_capture_alive(self) -> bool:
        """Return ``True`` while capture is healthy; record stop reason if closed/dead."""
        if self._capture_source.window_closed or not self._capture_source.is_alive:
            self._stop_reason = (
                "window_closed"
                if self._capture_source.window_closed
                else "capture_stopped"
            )
            return False
        return True

    async def __aenter__(self) -> Self:
        await self.start()
        return self

    async def __aexit__(
        self,
        exception_type: type[BaseException] | None,
        exception_value: BaseException | None,
        exception_traceback: TracebackType | None,
    ) -> None:
        await self.stop()
