"""WatchSession runtime: lifecycle, multi-subscriber events, controls, and loop.

This module orchestrates the inner real-time game companion loop in pure
Python + ``asyncio`` (no agent framework). It depends only on narrow protocols
(``CaptureSource``, ``Engine``, and optional ``DecisionCapable``), the state
layer (``app.state``), and the pure contracts/helpers in ``app.session.types``
and ``app.session.prompts``.
"""

from __future__ import annotations

import asyncio
import time
from collections import deque
from collections.abc import AsyncIterator
from pathlib import Path
from types import TracebackType
from typing import Self

from app.capture.base import CaptureError, CaptureSource
from app.encode import encode_jpeg
from app.engines.base import (
    Engine,
    EngineError,
    EngineRequest,
    ReplyDone,
    ReplyResult,
    TextDelta,
    Tier,
    Turn,
    collect_stream,
)
from app.session.prompts import (
    UNIVERSAL_DECISION_QUESTIONS,
    build_decision_input_text,
    build_fallback_decision_outcome,
    build_reply_request,
    build_state_update_request,
    parse_decision_outcome,
)
from app.session.types import (
    DecisionCapable,
    DecisionEvent,
    DecisionOutcome,
    ModelRoute,
    ReplyCancelledEvent,
    ReplyCompletedEvent,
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
)
from app.state import (
    GameProfile,
    MatchState,
    StateSource,
    load_game_profile,
    save_match_state,
)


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
    ) -> None:
        self._capture_source = capture_source
        self._model_engine = model_engine
        self._config = config or SessionConfig()
        self._owns_capture = owns_capture
        self._owns_engine = owns_engine

        self._profile = load_game_profile(
            self._config.game_name,
            games_directory=self._config.games_directory,
        )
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
        self._active_reply_task: asyncio.Task[ReplyResult] | None = None
        self._active_reply_id: int | None = None
        self._next_reply_id = 1
        self._cancelled_reply_ids: set[int] = set()
        self._active_state_task: asyncio.Task[ReplyResult] | None = None

        self._subscribers: set[asyncio.Queue[SessionEvent | None]] = set()
        self._events_closed = False

        self._recent_turns: deque[Turn] = deque(maxlen=self._config.max_history_turns)
        self._ticks_completed = 0
        self._ticks_skipped = 0
        self._decisions_made = 0
        self._replies_completed = 0
        self._replies_cancelled = 0
        self._state_updates_completed = 0
        self._errors_count = 0
        self._last_frame_sequence: int | None = None
        self._last_reply_monotonic: float | None = None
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

    def _last_reply_age_seconds(self, now_monotonic: float) -> float | None:
        """Return non-negative seconds since the last completed reply, or ``None``."""
        if self._last_reply_monotonic is None:
            return None
        return max(0.0, now_monotonic - self._last_reply_monotonic)

    def snapshot(self, *, now_monotonic: float | None = None) -> SessionSnapshot:
        """Return an immutable point-in-time snapshot of runtime and match state."""
        current_monotonic = time.monotonic() if now_monotonic is None else now_monotonic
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
    ) -> ReplyResult:
        """Consume ``model_engine.stream(request)``, emitting delta and final events."""
        partial_chunks: list[str] = []
        completed_result: ReplyResult | None = None

        self._emit(
            ReplyStartedEvent(
                reply_id=reply_id,
                route=route,
                tier=tier,
                frame_sequence=frame_sequence,
                timestamp_epoch=time.time(),
            )
        )
        try:
            async for engine_event in self._model_engine.stream(request):
                if isinstance(engine_event, TextDelta):
                    partial_chunks.append(engine_event.text)
                    self._emit(
                        ReplyTextDeltaEvent(reply_id=reply_id, text=engine_event.text)
                    )
                elif isinstance(engine_event, ReplyDone):
                    completed_result = engine_event.result
        except asyncio.CancelledError:
            self._replies_cancelled += 1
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

        self._replies_completed += 1
        self._last_reply_monotonic = time.monotonic()
        if completed_result.text.strip():
            self._recent_turns.append(
                Turn(role="assistant", text=completed_result.text.strip())
            )
        self._emit(
            ReplyCompletedEvent(
                reply_id=reply_id,
                route=route,
                tier=tier,
                frame_sequence=frame_sequence,
                result=completed_result,
                timestamp_epoch=time.time(),
            )
        )
        return completed_result

    async def _stream_reply(
        self,
        *,
        route: ModelRoute,
        frame_sequence: int,
        request: EngineRequest,
    ) -> tuple[ReplyResult | None, bool]:
        """Run one cancellable reply task; returns ``(result, was_cancelled)``."""
        target_tier = route.target_tier
        if target_tier is None:
            return None, False

        reply_id = self._next_reply_id
        self._next_reply_id += 1
        reply_task = asyncio.create_task(
            self._consume_reply_stream(
                reply_id=reply_id,
                route=route,
                tier=target_tier,
                frame_sequence=frame_sequence,
                request=request,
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
    ) -> DecisionOutcome | None:
        """Evaluate routing for one frame via Decisions API or provider-neutral fallback."""
        if self._config.enable_decision and isinstance(
            self._model_engine, DecisionCapable
        ):
            decision_text = build_decision_input_text(
                profile=self._profile,
                match_state=self._match_state,
                recent_turns=tuple(self._recent_turns),
                last_reply_age_seconds=self._last_reply_age_seconds(now_monotonic),
                now_monotonic=now_monotonic,
            )
            try:
                raw_decision = await self._model_engine.decide(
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
            previous_field = self._match_state.get_field("gameplay_active")
            field_written = self._match_state.set_field(
                "gameplay_active",
                outcome.gameplay_active,
                label="Gameplay Active",
                source=StateSource.DECISION,
                frame_sequence=frame_sequence,
                confidence=outcome.gameplay_active_confidence,
                min_confidence=self._config.decision_min_confidence,
            )
            if field_written:
                current_field = self._match_state.get_field("gameplay_active")
                field_changed = previous_field is None or (
                    current_field is not None and current_field.has_previous_value
                )
                if field_changed:
                    await self._persist_match_state(stage="state_persist")
        else:
            outcome = build_fallback_decision_outcome(
                needs_state_update=self._config.enable_state_updates
            )

        self._decisions_made += 1
        self._last_decision = outcome
        self._emit(
            DecisionEvent(
                frame_sequence=frame_sequence,
                outcome=outcome,
                timestamp_epoch=time.time(),
            )
        )
        return outcome

    def _should_speak(
        self,
        outcome: DecisionOutcome,
        *,
        now_monotonic: float,
    ) -> bool:
        """Check whether this tick should stream a spoken companion/advice reply."""
        if not self._config.enable_reply:
            return False
        if self._stop_signal.is_set() or not self._not_paused_signal.is_set():
            return False
        if not outcome.gameplay_active or outcome.model_route is ModelRoute.NONE_SILENT:
            return False
        last_reply_age_seconds = self._last_reply_age_seconds(now_monotonic)
        if (
            last_reply_age_seconds is not None
            and last_reply_age_seconds < self._config.min_reply_interval_seconds
        ):
            return False
        return True

    def _should_update_notes(self, outcome: DecisionOutcome) -> bool:
        """Check whether this tick should refresh ``notes_markdown`` via ``utility`` tier."""
        if not self._config.enable_state_updates:
            return False
        if self._stop_signal.is_set() or not self._not_paused_signal.is_set():
            return False
        if not outcome.gameplay_active:
            return False
        return outcome.needs_state_update or not self._match_state.notes_markdown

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
            now_monotonic=time.monotonic(),
        )
        started_monotonic = time.perf_counter()
        state_task = asyncio.create_task(
            collect_stream(self._model_engine.stream(state_request)),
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
            raise
        except TimeoutError:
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
            self._record_error(
                stage="state_update",
                message="State updater returned empty notes.",
                recoverable=True,
            )
            return True

        updated_notes = self._match_state.update_notes(
            result.text,
            frame_sequence=frame_sequence,
        )
        persisted_paths = await self._persist_match_state(stage="state_update")
        if persisted_paths is None:
            return True
        markdown_path, _ = persisted_paths

        latency_seconds = max(0.0, time.perf_counter() - started_monotonic)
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
            jpeg_bytes = await asyncio.to_thread(
                encode_jpeg,
                frame.image_bgr,
                max_side=self._config.jpeg_max_side,
                quality=self._config.jpeg_quality,
            )
        except (RuntimeError, ValueError) as error:
            self._record_error(stage="encode", message=str(error), recoverable=True)
            return not self._stop_signal.is_set()

        if self._stop_signal.is_set():
            return False

        decision_monotonic = time.monotonic()
        outcome = await self._evaluate_decision(
            frame_sequence=frame.sequence,
            jpeg_bytes=jpeg_bytes,
            now_monotonic=decision_monotonic,
        )
        if self._stop_signal.is_set():
            return False
        if outcome is None:
            return self._check_capture_alive()

        reply_was_cancelled = False
        reply_failed = False
        reply_monotonic = time.monotonic()
        if self._should_speak(outcome, now_monotonic=reply_monotonic):
            reply_request = build_reply_request(
                route=outcome.model_route,
                profile=self._profile,
                match_state=self._match_state,
                recent_turns=tuple(self._recent_turns),
                jpeg_bytes=jpeg_bytes,
                now_monotonic=reply_monotonic,
            )
            try:
                _, reply_was_cancelled = await self._stream_reply(
                    route=outcome.model_route,
                    frame_sequence=frame.sequence,
                    request=reply_request,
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
            not reply_was_cancelled
            and not reply_failed
            and self._should_update_notes(outcome)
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
