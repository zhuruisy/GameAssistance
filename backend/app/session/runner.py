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
from pathlib import Path
from types import TracebackType
from typing import Any, Literal, Self

from app.capture.base import CapturedFrame, CaptureError, CaptureSource
from app.config import AppLanguage
from app.encode import encode_jpeg
from app.engines.base import (
    Engine,
    EngineError,
    EngineRequest,
    ReplyDone,
    ReplyResult,
    StructuredJsonCapable,
    TextDelta,
    ThinkingDelta,
    Tier,
    Turn,
    collect_stream,
)
from app.ocr.types import HudOcrReading, OcrCallable
from app.session.bootstrap import MatchBootstrapResult, run_match_bootstrap
from app.session.gating import (
    FrameMotionGate,
    RouteResolution,
    resolve_effective_route,
    should_update_match_notes,
)
from app.session.prompts import (
    UNIVERSAL_DECISION_QUESTIONS,
    build_decision_input_text,
    build_fallback_decision_outcome,
    build_reply_request,
    build_state_update_request,
    build_user_ask_request,
    parse_decision_outcome,
)
from app.session.types import (
    DecisionCapable,
    DecisionEvent,
    DecisionOutcome,
    ModelRoute,
    ReplyCancelledEvent,
    ReplyCompletedEvent,
    ReplyOrigin,
    ReplyPhaseEvent,
    ReplyPhaseKind,
    ReplyStartedEvent,
    ReplyTextDeltaEvent,
    SessionConfig,
    SessionErrorEvent,
    SessionEvent,
    SessionSnapshot,
    SessionStatus,
    SessionStatusEvent,
    StateUpdatedEvent,
    TickSkippedEvent,
    UserAskOutcome,
    UserQuestionEvent,
    VideoEscalationMode,
)
from app.state import (
    DEFAULT_GAME_SLUG,
    GameProfile,
    MatchState,
    StateSource,
    load_game_profile,
    save_match_state,
)

_MAX_EMPTY_IN_GAME_BOOTSTRAP_ATTEMPTS = 2
_MAX_AUTO_BOOTSTRAP_ATTEMPTS_PER_MATCH = 8


_ASK_TIER_TO_ROUTE: dict[Tier, ModelRoute] = {
    "fast": ModelRoute.FAST_COMPANION,
    "medium": ModelRoute.TACTICAL_ADVICE,
    "strong": ModelRoute.STRONG_ADVICE,
}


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


class WatchSession:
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

    def _rebuild_hud_ocr_runtime(self) -> None:
        """Initialize or clear ``HudOcrRuntime`` according to ``_profile.hud_regions``."""
        if self._config.enable_hud_ocr and self._profile.hud_regions:
            from app.ocr.runtime import HudOcrRuntime

            self._hud_ocr_runtime = HudOcrRuntime(
                self._profile.hud_regions,
                ocr_callable=self._ocr_callable,
                max_side=self._config.jpeg_max_side,
            )
        else:
            self._hud_ocr_runtime = None

    def reload_profile(self) -> GameProfile:
        """Reload ``games/<slug>/`` static files and refresh local HUD OCR regions."""
        self._profile = load_game_profile(
            self._config.game_name,
            games_directory=self._config.games_directory,
            default_language=self._reply_language,
        )
        self._rebuild_hud_ocr_runtime()
        return self._profile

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

    async def cancel_reply(self) -> bool:
        """Immediately preempt any in-flight reply stream without polluting history.

        Returns ``True`` if an active reply stream was cancelled, else ``False``.
        """
        reply_task = self._active_reply_task
        reply_id = self._active_reply_id
        if reply_task is None or reply_task.done() or reply_id is None:
            return False

        self._cancelled_reply_ids.add(reply_id)
        reply_task.cancel()
        try:
            await reply_task
        except asyncio.CancelledError:
            if reply_task.cancelled():
                return True
            self._cancelled_reply_ids.discard(reply_id)
            raise
        except Exception:
            # The reply task failed before cancellation took effect;
            # _stream_reply() owns reporting that error inside the Watch Loop.
            self._cancelled_reply_ids.discard(reply_id)
            return False

        self._cancelled_reply_ids.discard(reply_id)
        return False

    async def ask(
        self,
        question_text: str,
        *,
        tier: Tier = "medium",
        input_source: Literal["text", "voice"] = "text",
    ) -> UserAskOutcome:
        """Preempt any ongoing reply and answer an in-game question with the live frame."""
        stripped_question = question_text.strip()
        if not stripped_question:
            raise ValueError("question_text must not be empty.")
        route = _ASK_TIER_TO_ROUTE.get(tier)
        if route is None:
            raise ValueError(
                f"User ask tier must be 'fast', 'medium', or 'strong' (got {tier!r})."
            )
        if (
            self._status not in (SessionStatus.RUNNING, SessionStatus.PAUSED)
            or self._stop_signal.is_set()
        ):
            raise RuntimeError("WatchSession is not active.")

        self._pending_user_asks += 1
        try:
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

            async with self._reply_turn_lock:
                if (
                    self._status not in (SessionStatus.RUNNING, SessionStatus.PAUSED)
                    or self._stop_signal.is_set()
                ):
                    raise RuntimeError("WatchSession is not active.")
                if not self._check_capture_alive():
                    raise CaptureError("Target game window is closed.")

                frame = self._capture_source.latest_frame()
                if not self._check_capture_alive():
                    raise CaptureError("Target game window is closed.")
                if frame is None:
                    raise CaptureError("No captured game frame is available yet.")

                jpeg_bytes = await asyncio.to_thread(
                    encode_jpeg,
                    frame.image_bgr,
                    max_side=self._config.jpeg_max_side,
                    quality=self._config.jpeg_quality,
                )

                if (
                    self._status not in (SessionStatus.RUNNING, SessionStatus.PAUSED)
                    or self._stop_signal.is_set()
                ):
                    raise RuntimeError("WatchSession is not active.")

                question_id = self._allocate_question_id()
                reply_id = self._allocate_reply_id()

                self._emit(
                    UserQuestionEvent(
                        question_id=question_id,
                        text=stripped_question,
                        tier=tier,
                        frame_sequence=frame.sequence,
                        timestamp_epoch=time.time(),
                        input_source=input_source,
                    )
                )

                context_notes_for_reply = self._match_state.notes_markdown
                ask_request = build_user_ask_request(
                    question_text=stripped_question,
                    tier=tier,
                    profile=self._profile,
                    match_state=self._match_state,
                    recent_turns=tuple(self._recent_turns),
                    jpeg_bytes=jpeg_bytes,
                    now_monotonic=self._monotonic_clock(),
                    language=self._reply_language,
                    persona_prompt=self._persona_prompt,
                )
                try:
                    result, was_cancelled = await self._stream_reply(
                        reply_id=reply_id,
                        route=route,
                        frame_sequence=frame.sequence,
                        request=ask_request,
                        frame_captured_at_monotonic=frame.captured_at,
                        context_notes_markdown=context_notes_for_reply,
                        origin=ReplyOrigin.USER_ASK,
                        question_id=question_id,
                        user_question_text=stripped_question,
                    )
                except (EngineError, TimeoutError) as error:
                    error_message = str(error) or type(error).__name__
                    self._record_error(
                        stage="user_ask",
                        message=error_message,
                        recoverable=True,
                    )
                    raise

                return UserAskOutcome(
                    question_id=question_id,
                    reply_id=reply_id,
                    frame_sequence=frame.sequence,
                    tier=tier,
                    cancelled=was_cancelled,
                    result=result,
                )
        finally:
            self._pending_user_asks -= 1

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

    async def _consume_reply_stream(
        self,
        *,
        reply_id: int,
        route: ModelRoute,
        tier: Tier,
        frame_sequence: int,
        request: EngineRequest,
        frame_captured_at_monotonic: float | None = None,
        context_notes_markdown: str = "",
        media_count: int = 1,
        used_video_escalation: bool = False,
        origin: ReplyOrigin = ReplyOrigin.PROACTIVE,
        question_id: int | None = None,
        user_question_text: str | None = None,
        allow_self_skip: bool = False,
    ) -> ReplyResult | None:
        """Consume ``model_engine.stream(request)``, emitting delta and final events.

        When ``allow_self_skip`` is ``True`` (Plan B no-decision fallback), a
        tiny prefix buffer suppresses ``[SKIP]`` replies before emitting
        ``ReplyStartedEvent`` so chat UI and TTS stay completely silent while
        normal speech begins streaming with zero extra latency.
        """
        skip_token = "[SKIP]"
        partial_chunks: list[str] = []
        buffered_chunks: list[str] = []
        reply_started_emitted = False
        last_emitted_phase: ReplyPhaseKind | None = None
        completed_result: ReplyResult | None = None
        reply_started_monotonic = self._monotonic_clock()
        scene_age_at_start_seconds = (
            max(0.0, reply_started_monotonic - frame_captured_at_monotonic)
            if frame_captured_at_monotonic is not None
            else None
        )

        def _emit_reply_phase(phase: ReplyPhaseKind, detail: str = "") -> None:
            nonlocal last_emitted_phase
            if not reply_started_emitted or phase == last_emitted_phase:
                return
            last_emitted_phase = phase
            self._emit(
                ReplyPhaseEvent(
                    reply_id=reply_id,
                    phase=phase,
                    timestamp_epoch=time.time(),
                    question_id=question_id,
                    detail=detail,
                )
            )

        def _emit_reply_started() -> None:
            nonlocal reply_started_emitted
            if reply_started_emitted:
                return
            reply_started_emitted = True
            self._emit(
                ReplyStartedEvent(
                    reply_id=reply_id,
                    route=route,
                    tier=tier,
                    frame_sequence=frame_sequence,
                    timestamp_epoch=time.time(),
                    scene_age_at_start_seconds=scene_age_at_start_seconds,
                    media_count=media_count,
                    used_video_escalation=used_video_escalation,
                    origin=origin,
                    question_id=question_id,
                )
            )
            _emit_reply_phase(
                "thinking",
                detail="video_escalation" if used_video_escalation else "",
            )

        def _could_still_match_skip(candidate_text: str) -> bool:
            trimmed = candidate_text.lstrip()
            if not trimmed:
                return True
            upper_trimmed = trimmed.upper()
            if len(upper_trimmed) < len(skip_token):
                return skip_token.startswith(upper_trimmed)
            return upper_trimmed.startswith(skip_token)

        if not allow_self_skip:
            _emit_reply_started()

        try:
            async with self._borrow_engine() as active_engine:
                async for engine_event in active_engine.stream(request):
                    if isinstance(engine_event, ThinkingDelta):
                        if reply_started_emitted and not partial_chunks:
                            _emit_reply_phase("reasoning")
                        continue
                    if isinstance(engine_event, TextDelta):
                        partial_chunks.append(engine_event.text)
                        if not reply_started_emitted:
                            buffered_chunks.append(engine_event.text)
                            combined = "".join(buffered_chunks)
                            if not _could_still_match_skip(combined):
                                _emit_reply_started()
                                _emit_reply_phase("streaming_text")
                                for buffered_piece in buffered_chunks:
                                    self._emit(
                                        ReplyTextDeltaEvent(
                                            reply_id=reply_id,
                                            text=buffered_piece,
                                        )
                                    )
                                buffered_chunks.clear()
                        else:
                            _emit_reply_phase("streaming_text")
                            self._emit(
                                ReplyTextDeltaEvent(
                                    reply_id=reply_id,
                                    text=engine_event.text,
                                )
                            )
                    elif isinstance(engine_event, ReplyDone):
                        completed_result = engine_event.result
        except asyncio.CancelledError:
            self._replies_cancelled += 1
            if reply_started_emitted:
                self._emit(
                    ReplyCancelledEvent(
                        reply_id=reply_id,
                        partial_text="".join(partial_chunks),
                        timestamp_epoch=time.time(),
                    )
                )
            raise

        if completed_result is None:
            raise EngineError("Engine stream ended without a final ReplyDone event.")

        if allow_self_skip and not reply_started_emitted:
            final_text_trimmed = (completed_result.text or "".join(buffered_chunks)).lstrip()
            if final_text_trimmed.upper().startswith(skip_token):
                self._ticks_skipped += 1
                self._emit(
                    TickSkippedEvent(
                        reason="fallback_self_skip",
                        frame_sequence=frame_sequence,
                        timestamp_epoch=time.time(),
                    )
                )
                return None
            _emit_reply_started()
            _emit_reply_phase("streaming_text")
            for buffered_piece in buffered_chunks:
                self._emit(
                    ReplyTextDeltaEvent(reply_id=reply_id, text=buffered_piece)
                )
            buffered_chunks.clear()

        self._replies_completed += 1
        completed_monotonic = self._monotonic_clock()
        self._last_reply_monotonic = completed_monotonic
        if route is ModelRoute.TACTICAL_ADVICE:
            self._last_tactical_reply_monotonic = completed_monotonic
        elif route is ModelRoute.STRONG_ADVICE:
            self._last_strong_reply_monotonic = completed_monotonic
        cleaned_reply_text = completed_result.text.strip()
        if cleaned_reply_text:
            if origin is ReplyOrigin.USER_ASK:
                cleaned_question = (user_question_text or "").strip()
                if cleaned_question:
                    self._recent_turns.append(
                        Turn(role="user", text=cleaned_question)
                    )
            self._recent_turns.append(
                Turn(role="assistant", text=cleaned_reply_text)
            )
        scene_to_first_text_seconds = (
            scene_age_at_start_seconds + completed_result.ttft_s
            if scene_age_at_start_seconds is not None
            and completed_result.ttft_s is not None
            else None
        )
        scene_to_done_seconds = (
            max(0.0, completed_monotonic - frame_captured_at_monotonic)
            if frame_captured_at_monotonic is not None
            else None
        )
        self._emit(
            ReplyCompletedEvent(
                reply_id=reply_id,
                route=route,
                tier=tier,
                frame_sequence=frame_sequence,
                result=completed_result,
                timestamp_epoch=time.time(),
                scene_age_at_start_seconds=scene_age_at_start_seconds,
                scene_to_first_text_seconds=scene_to_first_text_seconds,
                scene_to_done_seconds=scene_to_done_seconds,
                context_notes_markdown=context_notes_markdown,
                media_count=media_count,
                used_video_escalation=used_video_escalation,
                origin=origin,
                question_id=question_id,
            )
        )
        return completed_result

    async def _stream_reply(
        self,
        *,
        route: ModelRoute,
        frame_sequence: int,
        request: EngineRequest,
        frame_captured_at_monotonic: float | None = None,
        context_notes_markdown: str = "",
        media_count: int = 1,
        used_video_escalation: bool = False,
        reply_id: int | None = None,
        origin: ReplyOrigin = ReplyOrigin.PROACTIVE,
        question_id: int | None = None,
        user_question_text: str | None = None,
        allow_self_skip: bool = False,
    ) -> tuple[ReplyResult | None, bool]:
        """Run one cancellable reply task; returns ``(result, was_cancelled)``."""
        target_tier = route.target_tier
        if target_tier is None:
            return None, False

        if reply_id is None:
            reply_id = self._allocate_reply_id()
        reply_task = asyncio.create_task(
            self._consume_reply_stream(
                reply_id=reply_id,
                route=route,
                tier=target_tier,
                frame_sequence=frame_sequence,
                request=request,
                frame_captured_at_monotonic=frame_captured_at_monotonic,
                context_notes_markdown=context_notes_markdown,
                media_count=media_count,
                used_video_escalation=used_video_escalation,
                origin=origin,
                question_id=question_id,
                user_question_text=user_question_text,
                allow_self_skip=allow_self_skip,
            ),
            name=f"watch-reply-{reply_id}",
        )
        self._active_reply_task = reply_task
        self._active_reply_id = reply_id
        try:
            result = await reply_task
            return result, False
        except asyncio.CancelledError:
            if reply_id in self._cancelled_reply_ids:
                return None, True
            if not reply_task.done():
                reply_task.cancel()
                await asyncio.gather(reply_task, return_exceptions=True)
            raise
        finally:
            self._active_reply_task = None
            self._active_reply_id = None
            self._cancelled_reply_ids.discard(reply_id)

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

    async def _persist_match_state(self, *, stage: str) -> tuple[Path, Path] | None:
        """Atomically persist ``current_state.md`` and ``current_state.json`` off-thread."""
        try:
            return await asyncio.to_thread(
                save_match_state,
                self._match_state,
                self._profile,
            )
        except OSError as error:
            self._record_error(
                stage=stage,
                message=f"Failed to save match state: {error}",
                recoverable=True,
            )
            return None

    async def _evaluate_decision(
        self,
        *,
        frame_sequence: int,
        jpeg_bytes: bytes,
        now_monotonic: float,
        frame_captured_at_monotonic: float | None = None,
    ) -> tuple[DecisionOutcome, RouteResolution] | None:
        """Evaluate routing via Decisions API (or fallback) and apply L1 gating."""
        context_notes_snapshot = self._match_state.notes_markdown
        frame_age_at_decision = (
            max(0.0, now_monotonic - frame_captured_at_monotonic)
            if frame_captured_at_monotonic is not None
            else None
        )
        async with self._borrow_engine() as active_engine:
            if self._config.enable_decision and isinstance(
                active_engine, DecisionCapable
            ):
                decision_text = build_decision_input_text(
                    profile=self._profile,
                    match_state=self._match_state,
                    recent_turns=tuple(self._recent_turns),
                    last_reply_age_seconds=self._last_reply_age_seconds(now_monotonic),
                    now_monotonic=now_monotonic,
                )
                try:
                    raw_decision = await active_engine.decide(
                        text=decision_text,
                        questions=UNIVERSAL_DECISION_QUESTIONS,
                        images=[jpeg_bytes],
                        mime_type="image/jpeg",
                        resolution=self._config.decision_resolution,
                    )
                except (EngineError, TimeoutError) as error:
                    error_message = str(error) or "Decision request timed out."
                    self._record_error(
                        stage="decision",
                        message=error_message,
                        recoverable=True,
                    )
                    return None

                if self._stop_signal.is_set():
                    return None

                outcome = parse_decision_outcome(raw_decision)
                decision_completed_monotonic = self._monotonic_clock()
                previous_field = self._match_state.get_field("gameplay_active")
                field_written = self._match_state.set_field(
                    "gameplay_active",
                    outcome.gameplay_active,
                    label="Gameplay Active",
                    source=StateSource.DECISION,
                    frame_sequence=frame_sequence,
                    confidence=outcome.gameplay_active_confidence,
                    min_confidence=self._config.decision_min_confidence,
                    updated_at=decision_completed_monotonic,
                )
                if field_written:
                    current_field = self._match_state.get_field("gameplay_active")
                    field_changed = previous_field is None or (
                        current_field is not None and current_field.has_previous_value
                    )
                    if field_changed:
                        await self._persist_match_state(stage="state_persist")

                await self._track_multi_match_bootstrap_reset(
                    outcome,
                    frame_sequence=frame_sequence,
                    now_monotonic=decision_completed_monotonic,
                )
            else:
                outcome = build_fallback_decision_outcome(
                    needs_state_update=self._config.enable_state_updates
                )

        resolution_monotonic = self._monotonic_clock()
        route_resolution = self._resolve_route(
            outcome, now_monotonic=resolution_monotonic
        )

        self._decisions_made += 1
        self._last_decision = outcome
        self._emit(
            DecisionEvent(
                frame_sequence=frame_sequence,
                outcome=outcome,
                timestamp_epoch=time.time(),
                effective_route=route_resolution.effective_route,
                route_reason=route_resolution.reason,
                frame_captured_at_monotonic=frame_captured_at_monotonic,
                frame_age_at_decision_seconds=frame_age_at_decision,
                context_notes_markdown=context_notes_snapshot,
            )
        )
        return outcome, route_resolution

    def _resolve_route(
        self,
        outcome: DecisionOutcome,
        *,
        now_monotonic: float,
    ) -> RouteResolution:
        """Apply L1 confidence, notable-event, and per-tier cooldown/downgrade gates."""
        if self._stop_signal.is_set() or not self._not_paused_signal.is_set():
            return RouteResolution(
                requested_route=outcome.model_route,
                effective_route=ModelRoute.NONE_SILENT,
                was_downgraded=False,
                reason="session_paused_or_stopping",
            )
        return resolve_effective_route(
            outcome,
            config=self._config,
            last_reply_age_seconds=self._elapsed_since(
                self._last_reply_monotonic, now_monotonic
            ),
            last_tactical_reply_age_seconds=self._elapsed_since(
                self._last_tactical_reply_monotonic, now_monotonic
            ),
            last_strong_reply_age_seconds=self._elapsed_since(
                self._last_strong_reply_monotonic, now_monotonic
            ),
        )

    def _should_update_notes(
        self, outcome: DecisionOutcome, *, now_monotonic: float
    ) -> bool:
        """Check whether this tick should refresh ``notes_markdown`` via ``utility`` tier."""
        if self._stop_signal.is_set() or not self._not_paused_signal.is_set():
            return False
        return should_update_match_notes(
            outcome,
            config=self._config,
            has_existing_notes=bool(self._match_state.notes_markdown),
            last_state_update_age_seconds=self._elapsed_since(
                self._last_state_update_monotonic, now_monotonic
            ),
        )

    async def _resolve_reply_media(
        self,
        *,
        route: ModelRoute,
        outcome: DecisionOutcome,
        frame: CapturedFrame,
        current_jpeg_bytes: bytes,
    ) -> tuple[list[bytes], str, str | None]:
        """Attach optional ``BEFORE+AFTER`` pair or MP4 clip when ``needs_video`` fires.

        When ``video_escalation_fast_only`` is enabled (the default), thinking
        coach routes (``tactical_advice`` / ``strong_advice``) stay on one
        crisp latest JPEG to avoid 850-1,260 token dual-frame thinking spikes.
        """
        mode = self._config.video_escalation_mode
        if (
            mode is VideoEscalationMode.OFF
            or not outcome.needs_video
            or outcome.needs_video_confidence < self._config.video_min_confidence
            or (
                self._config.video_escalation_fast_only
                and route is not ModelRoute.FAST_COMPANION
            )
        ):
            return [current_jpeg_bytes], "image/jpeg", None

        if mode is VideoEscalationMode.DUAL_FRAME:
            try:
                recent_frames = await self._capture_source.recent_frames(
                    self._config.video_window_seconds
                )
            except (CaptureError, NotImplementedError):
                return [current_jpeg_bytes], "image/jpeg", None

            for candidate in recent_frames:
                gap_seconds = frame.captured_at - candidate.captured_at
                if (
                    candidate.jpeg_bytes
                    and gap_seconds >= self._config.video_min_frame_gap_seconds
                ):
                    self._video_escalations += 1
                    temporal_note = (
                        f"Two chronological screenshots are attached: frame 1 is from about {gap_seconds:.1f}s ago, "
                        "and frame 2 is the latest live frame. React naturally to the sequence and change between them."
                        if self._reply_language == "en"
                        else (
                            f"随附了 2 张按时间顺序排列的截图：第 1 张是约 {gap_seconds:.1f} 秒前的参考旧帧，"
                            "第 2 张是最新当前帧，请结合前后动作与变化自然反应。"
                        )
                    )
                    return (
                        [candidate.jpeg_bytes, current_jpeg_bytes],
                        "image/jpeg",
                        temporal_note,
                    )
            return [current_jpeg_bytes], "image/jpeg", None

        # VideoEscalationMode.MP4
        try:
            clip = await self._capture_source.recent_mp4(
                self._config.video_window_seconds
            )
        except (CaptureError, NotImplementedError):
            return [current_jpeg_bytes], "image/jpeg", None

        if clip.frame_count >= 2 and clip.mp4_bytes:
            self._video_escalations += 1
            temporal_note = (
                f"A {clip.duration_seconds:.1f}-second gameplay clip is attached. "
                "React naturally to the action that just unfolded."
                if self._reply_language == "en"
                else (
                    f"随附了最近 {clip.duration_seconds:.1f} 秒的连续短视频，"
                    "请结合刚刚发生的动作因果自然反应。"
                )
            )
            return [clip.mp4_bytes], "video/mp4", temporal_note
        return [current_jpeg_bytes], "image/jpeg", None

    def _prepare_frame_and_ocr(
        self, frame: CapturedFrame, *, now_monotonic: float
    ) -> tuple[bytes | None, tuple[HudOcrReading, ...], str | None]:
        """Run L0 motion gate, JPEG encode, and optional local HUD OCR off-thread."""
        if self._config.enable_motion_gate:
            motion_result = self._motion_gate.evaluate(
                frame.image_bgr, now_monotonic=now_monotonic
            )
            if not motion_result.should_evaluate:
                return None, (), None

        jpeg_bytes = encode_jpeg(
            frame.image_bgr,
            max_side=self._config.jpeg_max_side,
            quality=self._config.jpeg_quality,
        )
        if self._hud_ocr_runtime is None:
            return jpeg_bytes, (), None

        try:
            readings = tuple(
                self._hud_ocr_runtime.read_changed_regions(frame.image_bgr)
            )
            return jpeg_bytes, readings, None
        except Exception as error:  # noqa: BLE001
            return jpeg_bytes, (), (str(error) or type(error).__name__)

    async def _apply_ocr_readings(
        self,
        *,
        frame_sequence: int,
        readings: tuple[HudOcrReading, ...],
    ) -> None:
        """Apply validated local OCR readings into ``MatchState`` and persist changes."""
        if not readings:
            return
        updated_monotonic = self._monotonic_clock()
        any_changed = False
        for reading in readings:
            previous_field = self._match_state.get_field(reading.field_name)
            written = self._match_state.set_field(
                reading.field_name,
                reading.value,
                label=reading.label,
                source=StateSource.OCR,
                frame_sequence=frame_sequence,
                confidence=reading.confidence,
                updated_at=updated_monotonic,
            )
            if written:
                current_field = self._match_state.get_field(reading.field_name)
                if previous_field is None or (
                    current_field is not None and current_field.has_previous_value
                ):
                    any_changed = True
        if not any_changed:
            return

        persisted_paths = await self._persist_match_state(stage="ocr")
        if persisted_paths is None:
            return
        markdown_path, _ = persisted_paths
        self._emit(
            StateUpdatedEvent(
                frame_sequence=frame_sequence,
                notes_markdown=self._match_state.notes_markdown,
                markdown_path=markdown_path,
                latency_seconds=0.0,
                input_tokens=0,
                output_tokens=0,
                timestamp_epoch=time.time(),
                match_state=self._match_state.to_dict(now_monotonic=updated_monotonic),
            )
        )

    async def _track_multi_match_bootstrap_reset(
        self,
        outcome: DecisionOutcome,
        *,
        frame_sequence: int,
        now_monotonic: float,
    ) -> None:
        """Reset completed match anchors after sustained non-gameplay lobby/menu time."""
        if outcome.gameplay_active_confidence < self._config.decision_min_confidence:
            return
        if outcome.gameplay_active:
            self._inactive_gameplay_since_monotonic = None
            return

        if self._inactive_gameplay_since_monotonic is None:
            self._inactive_gameplay_since_monotonic = now_monotonic
            return

        reset_threshold = self._config.bootstrap_reset_inactive_seconds
        if reset_threshold <= 0.0 or not self._bootstrap_completed:
            return

        inactive_duration = max(
            0.0, now_monotonic - self._inactive_gameplay_since_monotonic
        )
        if inactive_duration < reset_threshold:
            return

        self._bootstrap_completed = False
        self._last_bootstrap_result = None
        self._last_bootstrap_attempt_monotonic = None
        self._auto_bootstrap_attempts = 0
        self._empty_in_game_bootstrap_attempts = 0
        self._inactive_gameplay_since_monotonic = None
        removed_fields = self._match_state.clear_fields_by_source(StateSource.BOOTSTRAP)
        if not removed_fields:
            return

        persisted_paths = await self._persist_match_state(stage="bootstrap_reset")
        if persisted_paths is None:
            return
        markdown_path, _ = persisted_paths
        self._emit(
            StateUpdatedEvent(
                frame_sequence=frame_sequence,
                notes_markdown=self._match_state.notes_markdown,
                markdown_path=markdown_path,
                latency_seconds=0.0,
                input_tokens=0,
                output_tokens=0,
                timestamp_epoch=time.time(),
                match_state=self._match_state.to_dict(now_monotonic=now_monotonic),
            )
        )

    def _should_auto_calibrate_hud_ocr(self, outcome: DecisionOutcome) -> bool:
        """Check whether this tick should auto-calibrate missing ``hud_regions.json``."""
        return (
            self._config.enable_hud_ocr
            and self._config.enable_auto_hud_ocr_calibration
            and self._config.enable_state_updates
            and self._profile.game_slug != DEFAULT_GAME_SLUG
            and not self._profile.hud_regions
            and not self._auto_ocr_calibration_attempted
            and (self._bootstrap_completed or not self._config.enable_match_bootstrap)
            and outcome.gameplay_active
            and outcome.gameplay_active_confidence
            >= self._config.bootstrap_min_gameplay_confidence
            and not self._stop_signal.is_set()
            and self._not_paused_signal.is_set()
            and isinstance(self._model_engine, StructuredJsonCapable)
        )

    async def _auto_calibrate_hud_ocr(
        self,
        *,
        frame: CapturedFrame,
        frame_sequence: int,
    ) -> None:
        """Auto-calibrate ``hud_regions.json`` once on confirmed live gameplay and hot-mount OCR."""
        from app.ocr.calibrator import calibrate_hud_regions

        async with self._borrow_engine() as active_engine:
            calibration_task = asyncio.create_task(
                calibrate_hud_regions(
                    frame.image_bgr,
                    profile=self._profile,
                    model_engine=active_engine,
                    ocr_callable=self._ocr_callable,
                    max_side=self._config.jpeg_max_side,
                    save_empty=False,
                    language=self._reply_language,
                ),
                name=f"watch-auto-ocr-calibration-{frame_sequence}",
            )
            self._active_ocr_calibration_task = calibration_task
            try:
                calibration_result = await asyncio.wait_for(
                    calibration_task,
                    timeout=self._config.auto_hud_ocr_calibration_timeout_seconds,
                )
            except asyncio.CancelledError:
                if not calibration_task.done():
                    calibration_task.cancel()
                await asyncio.gather(calibration_task, return_exceptions=True)
                if self._stop_signal.is_set():
                    return
                current_task = asyncio.current_task()
                if current_task is not None and current_task.cancelling() > 0:
                    raise
                return
            except TimeoutError:
                self._auto_ocr_calibration_attempted = True
                self._record_error(
                    stage="ocr_calibration",
                    message=(
                        "Auto HUD OCR calibration timed out after "
                        f"{self._config.auto_hud_ocr_calibration_timeout_seconds:.1f}s."
                    ),
                    recoverable=True,
                )
                return
            except Exception as error:  # noqa: BLE001
                self._auto_ocr_calibration_attempted = True
                self._record_error(
                    stage="ocr_calibration",
                    message=f"Auto HUD OCR calibration failed: {error or type(error).__name__}",
                    recoverable=True,
                )
                return
            finally:
                self._active_ocr_calibration_task = None

        self._auto_ocr_calibration_attempted = True
        if self._stop_signal.is_set() or not calibration_result.regions:
            return

        self.reload_profile()
        if self._hud_ocr_runtime is None:
            return

        try:
            immediate_readings = tuple(
                await asyncio.to_thread(
                    self._hud_ocr_runtime.read_changed_regions,
                    frame.image_bgr,
                )
            )
        except Exception as error:  # noqa: BLE001
            self._record_error(
                stage="ocr",
                message=f"Local HUD OCR failed: {error or type(error).__name__}",
                recoverable=True,
            )
            return

        if immediate_readings and not self._stop_signal.is_set():
            await self._apply_ocr_readings(
                frame_sequence=frame_sequence,
                readings=immediate_readings,
            )

    def _should_auto_bootstrap(
        self, outcome: DecisionOutcome, *, now_monotonic: float
    ) -> bool:
        """Check whether this tick should automatically lock durable match anchors."""
        if (
            not self._config.enable_match_bootstrap
            or not self._config.enable_state_updates
            or self._bootstrap_completed
            or self._auto_bootstrap_attempts >= _MAX_AUTO_BOOTSTRAP_ATTEMPTS_PER_MATCH
            or self._stop_signal.is_set()
            or not self._not_paused_signal.is_set()
            or not isinstance(self._model_engine, StructuredJsonCapable)
        ):
            return False
        if (
            not outcome.gameplay_active
            or outcome.gameplay_active_confidence
            < self._config.bootstrap_min_gameplay_confidence
        ):
            return False
        if self._last_bootstrap_attempt_monotonic is not None:
            elapsed = max(0.0, now_monotonic - self._last_bootstrap_attempt_monotonic)
            if elapsed < self._config.bootstrap_retry_cooldown_seconds:
                return False
        return True

    async def bootstrap_match(
        self,
        *,
        force: bool = False,
        jpeg_bytes: bytes | None = None,
        frame_sequence: int | None = None,
    ) -> MatchBootstrapResult | None:
        """Lock durable match-level anchors (e.g. 5v5 roster & player identity)."""
        if self._bootstrap_completed and not force:
            return self._last_bootstrap_result

        resolved_jpeg = jpeg_bytes
        resolved_frame_sequence = frame_sequence
        if resolved_jpeg is None:
            if not self._check_capture_alive():
                raise CaptureError("Target game window is closed.")
            frame = self._capture_source.latest_frame()
            if not self._check_capture_alive():
                raise CaptureError("Target game window is closed.")
            if frame is None:
                raise CaptureError("No captured game frame is available yet.")
            resolved_frame_sequence = frame.sequence
            resolved_jpeg = await asyncio.to_thread(
                encode_jpeg,
                frame.image_bgr,
                max_side=self._config.jpeg_max_side,
                quality=self._config.jpeg_quality,
            )
        if resolved_frame_sequence is None:
            resolved_frame_sequence = (
                self._last_frame_sequence if self._last_frame_sequence is not None else 0
            )

        async with self._borrow_engine() as active_engine:
            bootstrap_task = asyncio.create_task(
                run_match_bootstrap(
                    profile=self._profile,
                    match_state=self._match_state,
                    jpeg_bytes=resolved_jpeg,
                    model_engine=active_engine,
                    now_monotonic=self._monotonic_clock(),
                    language=self._reply_language,
                ),
                name=f"watch-match-bootstrap-{resolved_frame_sequence}",
            )
            self._active_bootstrap_task = bootstrap_task
            try:
                result = await asyncio.wait_for(
                    bootstrap_task,
                    timeout=self._config.bootstrap_timeout_seconds,
                )
            except asyncio.CancelledError:
                if not bootstrap_task.done():
                    bootstrap_task.cancel()
                await asyncio.gather(bootstrap_task, return_exceptions=True)
                if self._stop_signal.is_set():
                    return None
                current_task = asyncio.current_task()
                if current_task is not None and current_task.cancelling() > 0:
                    raise
                return None
            except TimeoutError:
                self._last_bootstrap_attempt_monotonic = self._monotonic_clock()
                self._record_error(
                    stage="bootstrap",
                    message=(
                        "Match bootstrap timed out after "
                        f"{self._config.bootstrap_timeout_seconds:.1f}s."
                    ),
                    recoverable=True,
                )
                return None
            except (EngineError, ValueError) as error:
                self._last_bootstrap_attempt_monotonic = self._monotonic_clock()
                self._record_error(
                    stage="bootstrap",
                    message=str(error) or type(error).__name__,
                    recoverable=True,
                )
                return None
            finally:
                self._active_bootstrap_task = None

        if self._stop_signal.is_set():
            return None

        updated_monotonic = self._monotonic_clock()
        self._last_bootstrap_attempt_monotonic = updated_monotonic
        if not force:
            self._auto_bootstrap_attempts += 1
        written_field_names: set[str] = set()
        for anchor in result.anchored_fields:
            written = self._match_state.set_field(
                anchor.field_name,
                anchor.value,
                label=anchor.label,
                source=StateSource.BOOTSTRAP,
                frame_sequence=resolved_frame_sequence,
                confidence=anchor.confidence,
                min_confidence=self._config.bootstrap_min_field_confidence,
                updated_at=updated_monotonic,
                force=True,
            )
            if written:
                written_field_names.add(anchor.field_name)

        written_count = len(written_field_names)
        removed_draft_fields: list[str] = []
        if result.is_final_in_game_roster and written_count > 0:
            removed_draft_fields = self._match_state.clear_fields_by_source(
                StateSource.BOOTSTRAP,
                keep_fields=written_field_names,
            )
            self._empty_in_game_bootstrap_attempts = 0
            self._bootstrap_completed = True
        elif result.is_final_in_game_roster:
            # Minimal-HUD / single-player games may legitimately have zero durable
            # text anchors on screen; allow one retry for loading transitions, then
            # mark bootstrap complete so strong-tier calls do not loop every 60s.
            self._empty_in_game_bootstrap_attempts += 1
            if (
                self._empty_in_game_bootstrap_attempts
                >= _MAX_EMPTY_IN_GAME_BOOTSTRAP_ATTEMPTS
            ):
                self._bootstrap_completed = True
        else:
            self._empty_in_game_bootstrap_attempts = 0
            self._bootstrap_completed = False
        self._last_bootstrap_result = result

        if written_count > 0 or removed_draft_fields or force:
            persisted_paths = await self._persist_match_state(stage="bootstrap")
            if persisted_paths is not None:
                markdown_path, _ = persisted_paths
                self._emit(
                    StateUpdatedEvent(
                        frame_sequence=resolved_frame_sequence,
                        notes_markdown=self._match_state.notes_markdown,
                        markdown_path=markdown_path,
                        latency_seconds=result.latency_seconds,
                        input_tokens=result.input_tokens,
                        output_tokens=result.output_tokens,
                        timestamp_epoch=time.time(),
                        match_state=self._match_state.to_dict(
                            now_monotonic=updated_monotonic
                        ),
                    )
                )
        return result

    async def _update_match_notes(
        self,
        *,
        frame_sequence: int,
        jpeg_bytes: bytes,
    ) -> bool:
        """Refresh ``notes_markdown`` with ``utility`` tier and persist atomically.

        Returns ``False`` only when interrupted by ``stop()``, else ``True``.
        """
        state_request = build_state_update_request(
            profile=self._profile,
            match_state=self._match_state,
            jpeg_bytes=jpeg_bytes,
            now_monotonic=self._monotonic_clock(),
            language=self._reply_language,
        )
        started_monotonic = time.perf_counter()
        async with self._borrow_engine() as active_engine:
            state_task = asyncio.create_task(
                collect_stream(active_engine.stream(state_request)),
                name=f"watch-state-update-{frame_sequence}",
            )
            self._active_state_task = state_task
            try:
                result = await asyncio.wait_for(
                    state_task,
                    timeout=self._config.state_update_timeout_seconds,
                )
            except asyncio.CancelledError:
                if not state_task.done():
                    state_task.cancel()
                await asyncio.gather(state_task, return_exceptions=True)
                if self._stop_signal.is_set():
                    return False
                current_task = asyncio.current_task()
                if current_task is not None and current_task.cancelling() > 0:
                    raise
                # Preempted cleanly by WatchSession.ask() while loop stays alive.
                return True
            except TimeoutError:
                self._last_state_update_monotonic = self._monotonic_clock()
                self._record_error(
                    stage="state_update",
                    message=(
                        "State update timed out after "
                        f"{self._config.state_update_timeout_seconds:.1f}s."
                    ),
                    recoverable=True,
                )
                return True
            except EngineError as error:
                self._last_state_update_monotonic = self._monotonic_clock()
                self._record_error(
                    stage="state_update",
                    message=str(error),
                    recoverable=True,
                )
                return True
            finally:
                self._active_state_task = None

        if self._stop_signal.is_set():
            return False

        if not result.text.strip():
            self._last_state_update_monotonic = self._monotonic_clock()
            self._record_error(
                stage="state_update",
                message="State updater returned empty notes.",
                recoverable=True,
            )
            return True

        updated_monotonic = self._monotonic_clock()
        updated_notes = self._match_state.update_notes(
            result.text,
            frame_sequence=frame_sequence,
            updated_at=updated_monotonic,
        )
        persisted_paths = await self._persist_match_state(stage="state_update")
        if persisted_paths is None:
            return True
        markdown_path, _ = persisted_paths

        latency_seconds = max(0.0, time.perf_counter() - started_monotonic)
        self._last_state_update_monotonic = updated_monotonic
        self._state_updates_completed += 1
        self._emit(
            StateUpdatedEvent(
                frame_sequence=frame_sequence,
                notes_markdown=updated_notes,
                markdown_path=markdown_path,
                latency_seconds=latency_seconds,
                input_tokens=result.input_tokens,
                output_tokens=result.output_tokens,
                timestamp_epoch=time.time(),
                match_state=self._match_state.to_dict(now_monotonic=updated_monotonic),
            )
        )
        return True

    async def _wait_while_paused(self) -> bool:
        """Suspend while paused, waking immediately on either ``resume()`` or ``stop()``."""
        while not self._not_paused_signal.is_set() and not self._stop_signal.is_set():
            resume_waiter = asyncio.create_task(self._not_paused_signal.wait())
            stop_waiter = asyncio.create_task(self._stop_signal.wait())
            try:
                _, pending = await asyncio.wait(
                    (resume_waiter, stop_waiter),
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for pending_task in pending:
                    pending_task.cancel()
                await asyncio.gather(*pending, return_exceptions=True)
            except BaseException:
                resume_waiter.cancel()
                stop_waiter.cancel()
                await asyncio.gather(
                    resume_waiter, stop_waiter, return_exceptions=True
                )
                raise
        return not self._stop_signal.is_set()

    async def _wait_interval_or_stop(self) -> bool:
        """Wait ``interval_seconds`` after a tick finishes, or wake immediately on stop."""
        try:
            await asyncio.wait_for(
                self._stop_signal.wait(),
                timeout=self._config.interval_seconds,
            )
            return False
        except TimeoutError:
            return not self._stop_signal.is_set()

    async def _run_one_tick(self) -> bool:
        """Execute one serial Watch Loop tick; returns ``False`` to exit the loop."""
        if not self._check_capture_alive():
            return False

        if self.has_priority_turn_active:
            return self._check_capture_alive() and not self._stop_signal.is_set()

        try:
            frame = self._capture_source.latest_frame()
        except CaptureError as error:
            self._record_error(stage="capture", message=str(error), recoverable=True)
            return self._check_capture_alive() and not self._stop_signal.is_set()

        if not self._check_capture_alive():
            return False

        if frame is None:
            self._ticks_skipped += 1
            self._emit(
                TickSkippedEvent(
                    reason="no_frame",
                    frame_sequence=None,
                    timestamp_epoch=time.time(),
                )
            )
            return True

        if frame.sequence == self._last_frame_sequence:
            self._ticks_skipped += 1
            self._emit(
                TickSkippedEvent(
                    reason="same_frame",
                    frame_sequence=frame.sequence,
                    timestamp_epoch=time.time(),
                )
            )
            return True

        self._last_frame_sequence = frame.sequence

        try:
            jpeg_bytes, ocr_readings, ocr_error_message = await asyncio.to_thread(
                self._prepare_frame_and_ocr,
                frame,
                now_monotonic=self._monotonic_clock(),
            )
        except (RuntimeError, ValueError) as error:
            self._record_error(stage="encode", message=str(error), recoverable=True)
            return not self._stop_signal.is_set()

        if self._stop_signal.is_set():
            return False

        if jpeg_bytes is None:
            self._ticks_skipped += 1
            self._motion_ticks_skipped += 1
            self._emit(
                TickSkippedEvent(
                    reason="low_motion",
                    frame_sequence=frame.sequence,
                    timestamp_epoch=time.time(),
                )
            )
            return True

        if ocr_error_message:
            self._record_error(
                stage="ocr",
                message=f"Local HUD OCR failed: {ocr_error_message}",
                recoverable=True,
            )
        elif ocr_readings:
            await self._apply_ocr_readings(
                frame_sequence=frame.sequence,
                readings=ocr_readings,
            )

        if self.has_priority_turn_active:
            return self._check_capture_alive() and not self._stop_signal.is_set()

        decision_monotonic = self._monotonic_clock()
        evaluated = await self._evaluate_decision(
            frame_sequence=frame.sequence,
            jpeg_bytes=jpeg_bytes,
            now_monotonic=decision_monotonic,
            frame_captured_at_monotonic=frame.captured_at,
        )
        if self._stop_signal.is_set():
            return False
        if evaluated is None:
            return self._check_capture_alive()
        if self.has_priority_turn_active:
            return self._check_capture_alive() and not self._stop_signal.is_set()
        outcome, route_resolution = evaluated

        reply_was_cancelled = False
        reply_failed = False
        effective_route = route_resolution.effective_route
        if (
            effective_route is not ModelRoute.NONE_SILENT
            and not self.has_priority_turn_active
            and not self._stop_signal.is_set()
            and self._not_paused_signal.is_set()
        ):
            async with self._reply_turn_lock:
                if (
                    not self.has_priority_turn_active
                    and not self._stop_signal.is_set()
                    and self._not_paused_signal.is_set()
                ):
                    if route_resolution.was_downgraded:
                        self._routes_downgraded += 1
                    reply_monotonic = self._monotonic_clock()
                    media_bytes, media_mime_type, temporal_note = (
                        await self._resolve_reply_media(
                            route=effective_route,
                            outcome=outcome,
                            frame=frame,
                            current_jpeg_bytes=jpeg_bytes,
                        )
                    )
                    context_notes_for_reply = self._match_state.notes_markdown
                    used_video_escalation = (
                        media_mime_type != "image/jpeg" or len(media_bytes) > 1
                    )
                    allow_self_skip = not outcome.used_decision_api
                    reply_request = build_reply_request(
                        route=effective_route,
                        profile=self._profile,
                        match_state=self._match_state,
                        recent_turns=tuple(self._recent_turns),
                        jpeg_bytes=jpeg_bytes,
                        now_monotonic=reply_monotonic,
                        media_bytes=media_bytes,
                        media_mime_type=media_mime_type,
                        temporal_context_note=temporal_note,
                        language=self._reply_language,
                        allow_self_skip=allow_self_skip,
                        persona_prompt=self._persona_prompt,
                    )
                    try:
                        _, reply_was_cancelled = await self._stream_reply(
                            route=effective_route,
                            frame_sequence=frame.sequence,
                            request=reply_request,
                            frame_captured_at_monotonic=frame.captured_at,
                            context_notes_markdown=context_notes_for_reply,
                            media_count=len(media_bytes),
                            used_video_escalation=used_video_escalation,
                            allow_self_skip=allow_self_skip,
                        )
                    except (EngineError, TimeoutError) as error:
                        reply_failed = True
                        error_message = str(error) or type(error).__name__
                        self._record_error(
                            stage="reply",
                            message=error_message,
                            recoverable=True,
                        )

        if self._stop_signal.is_set():
            return False

        if (
            not self.has_priority_turn_active
            and not reply_was_cancelled
            and self._should_auto_bootstrap(
                outcome, now_monotonic=self._monotonic_clock()
            )
        ):
            await self.bootstrap_match(
                force=False,
                jpeg_bytes=jpeg_bytes,
                frame_sequence=frame.sequence,
            )
            if self._stop_signal.is_set():
                return False

        if (
            not self.has_priority_turn_active
            and not reply_was_cancelled
            and self._should_auto_calibrate_hud_ocr(outcome)
        ):
            await self._auto_calibrate_hud_ocr(
                frame=frame,
                frame_sequence=frame.sequence,
            )
            if self._stop_signal.is_set():
                return False

        if (
            not self.has_priority_turn_active
            and not reply_was_cancelled
            and not reply_failed
            and self._should_update_notes(
                outcome, now_monotonic=self._monotonic_clock()
            )
        ):
            keep_running = await self._update_match_notes(
                frame_sequence=frame.sequence,
                jpeg_bytes=jpeg_bytes,
            )
            if not keep_running or self._stop_signal.is_set():
                return False

        self._ticks_completed += 1
        return self._check_capture_alive() and not self._stop_signal.is_set()

    async def _run_loop(self) -> None:
        """Single-track serial heartbeat loop (zero tick accumulation)."""
        try:
            while not self._stop_signal.is_set():
                if not await self._wait_while_paused():
                    break
                if not await self._run_one_tick():
                    break
                if not await self._wait_interval_or_stop():
                    break
        finally:
            if self._status not in (SessionStatus.STOPPING, SessionStatus.STOPPED):
                self._status = SessionStatus.STOPPING
                self._emit(
                    SessionStatusEvent(
                        status=SessionStatus.STOPPING,
                        reason=self._stop_reason,
                        timestamp_epoch=time.time(),
                    )
                )
            await self._finalize_stop(reason=self._stop_reason)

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
