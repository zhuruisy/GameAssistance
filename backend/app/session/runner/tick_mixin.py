"""Watch Loop decision evaluation, L1 route gating, and tick loop mixin."""

from __future__ import annotations

import asyncio
import time

from app.capture.base import CaptureError
from app.engines.base import EngineError
from app.session.gating import (
    RouteResolution,
    resolve_effective_route,
    should_update_match_notes,
)
from app.session.prompts import (
    UNIVERSAL_DECISION_QUESTIONS,
    build_decision_input_text,
    build_fallback_decision_outcome,
    build_reply_request,
    parse_decision_outcome,
)
from app.session.types import (
    DecisionCapable,
    DecisionEvent,
    DecisionOutcome,
    ModelRoute,
    SessionStatus,
    SessionStatusEvent,
    TickSkippedEvent,
)
from app.state import StateSource


class WatchTickMixin:
    """Decision routing, pause/interval waits, and serial Watch Loop ticks."""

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
                        await self._persist_match_state(stage="state_persist", force=False)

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
