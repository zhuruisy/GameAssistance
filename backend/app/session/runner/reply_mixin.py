"""Reply streaming, cancellation, user ask, and video-escalation mixin."""

from __future__ import annotations

import asyncio
import time
from typing import Literal

from app.capture.base import CapturedFrame, CaptureError
from app.encode import encode_jpeg
from app.engines.base import (
    EngineError,
    EngineRequest,
    ReplyDone,
    ReplyResult,
    TextDelta,
    ThinkingDelta,
    Tier,
    Turn,
)
from app.session.prompts import build_user_ask_request
from app.session.types import (
    DecisionOutcome,
    ModelRoute,
    ReplyCancelledEvent,
    ReplyCompletedEvent,
    ReplyOrigin,
    ReplyPhaseEvent,
    ReplyPhaseKind,
    ReplyStartedEvent,
    ReplyTextDeltaEvent,
    SessionStatus,
    TickSkippedEvent,
    UserAskOutcome,
    UserQuestionEvent,
    VideoEscalationMode,
)

_ASK_TIER_TO_ROUTE: dict[Tier, ModelRoute] = {
    "fast": ModelRoute.FAST_COMPANION,
    "medium": ModelRoute.TACTICAL_ADVICE,
    "strong": ModelRoute.STRONG_ADVICE,
}


class WatchReplyMixin:
    """Direct ask, reply cancellation, streaming, and media-escalation methods."""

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
