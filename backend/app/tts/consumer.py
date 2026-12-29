"""Dual-coroutine TTS event consumer with generation-gated instant interrupt.

Subscribes to ``WatchSession.events()`` independently alongside ``cli.py`` (and
future FastAPI UI) without modifying ``app.session`` or ``app.engines``:

- **Task A (``_listen_loop``):** Never blocks on HTTP or audio I/O. Feeds
  ``ReplyTextDeltaEvent`` chunks into ``SentenceChunker``, pushes complete
  spoken clauses onto a bounded ``sentence_queue``, flushes trailing text on
  ``ReplyCompletedEvent``, and triggers triple-step ``interrupt()`` immediately
  on ``ReplyCancelledEvent``, ``PAUSED``, ``STOPPING``/``STOPPED``, or a new
  ``ReplyStartedEvent`` when ``interrupt_on_new_reply=True``.
- **Task B (``_synthesis_loop``):** Pulls clauses sequentially so sentences
  always speak in order, verifies ``generation_id``, applies gentle buffer
  backpressure, streams aligned PCM chunks from ``SpeechProvider`` directly into
  ``AudioPlayer``, and isolates synthesis errors so one transient failure never
  crashes the Watch Loop.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, replace

from app.session.types import (
    ReplyCancelledEvent,
    ReplyCompletedEvent,
    ReplyStartedEvent,
    ReplyTextDeltaEvent,
    SessionEvent,
    SessionStatus,
    SessionStatusEvent,
)
from app.tts.base import (
    AudioPlayer,
    SpeechProvider,
    TTSConfig,
    TTSError,
    TTSStats,
)
from app.tts.chunker import SentenceChunker

_BACKPRESSURE_SLEEP_SECONDS = 0.05


@dataclass(frozen=True)
class _SentenceJob:
    """One spoken clause queued from Task A to Task B with generation fencing."""

    reply_id: int
    generation_id: int
    text: str


class SpeechConsumer:
    """Parallel ``WatchSession.events()`` consumer driving streaming TTS playback."""

    def __init__(
        self,
        speech_provider: SpeechProvider,
        audio_player: AudioPlayer,
        config: TTSConfig | None = None,
        *,
        owns_provider: bool = True,
        owns_player: bool = True,
        on_error: Callable[[str], None] | None = None,
        on_speaking_changed: Callable[[bool], None] | None = None,
        chunker: SentenceChunker | None = None,
    ) -> None:
        self._speech_provider = speech_provider
        self._audio_player = audio_player
        self._config = config if config is not None else TTSConfig()
        self._owns_provider = owns_provider
        self._owns_player = owns_player
        self._on_error = on_error
        self._on_speaking_changed = on_speaking_changed
        self._last_reported_speaking: bool = False
        self._chunker = chunker if chunker is not None else SentenceChunker()

        self._sentence_queue: asyncio.Queue[_SentenceJob | None] = asyncio.Queue(
            maxsize=self._config.sentence_queue_maxsize
        )
        self._generation_id: int = 0
        self._active_reply_id: int | None = None
        self._is_muted: bool = False
        self._closed: bool = False

        self._synthesis_loop_task: asyncio.Task[None] | None = None
        self._active_synthesis_task: asyncio.Task[None] | None = None

        self._sentences_enqueued: int = 0
        self._sentences_synthesized: int = 0
        self._sentences_cancelled: int = 0
        self._interrupts_count: int = 0
        self._errors_count: int = 0
        self._bytes_played: int = 0
        self._last_ttfa_seconds: float | None = None

    @property
    def config(self) -> TTSConfig:
        return self._config

    @property
    def volume(self) -> float:
        return self._config.volume

    @property
    def is_muted(self) -> bool:
        return self._is_muted

    @property
    def generation_id(self) -> int:
        return self._generation_id

    def set_volume(self, volume: float) -> float:
        """Update playback volume immediately (~20 ms) on the active audio player."""
        updated_config = replace(self._config, volume=volume)
        self._config = updated_config
        set_player_volume = getattr(self._audio_player, "set_volume", None)
        if callable(set_player_volume):
            set_player_volume(updated_config.volume)
        return updated_config.volume

    def update_config(self, new_config: TTSConfig) -> TTSConfig:
        """Hot-update ``TTSConfig`` so volume updates immediately and voice/speed apply next clause."""
        if not isinstance(new_config, TTSConfig):
            raise TypeError(
                f"new_config must be a TTSConfig (got {type(new_config).__name__})."
            )
        previous_config = self._config
        self._config = new_config

        if new_config.volume != previous_config.volume:
            set_player_volume = getattr(self._audio_player, "set_volume", None)
            if callable(set_player_volume):
                set_player_volume(new_config.volume)

        if new_config.output_device != previous_config.output_device:
            set_player_device = getattr(self._audio_player, "set_output_device", None)
            if callable(set_player_device):
                set_player_device(new_config.output_device)

        return self._config

    def warmup_player(self) -> None:
        """Open the persistent output stream upfront using ``config.fallback_audio_spec``."""
        self._audio_player.start(self._config.fallback_audio_spec)

    def stats(self) -> TTSStats:
        """Return an immutable snapshot of live counters and speaking state."""
        active_synthesis = (
            self._active_synthesis_task is not None
            and not self._active_synthesis_task.done()
        )
        has_queued_clauses = (
            not self._closed
            and not self._is_muted
            and not self._sentence_queue.empty()
            and self._synthesis_loop_task is not None
            and not self._synthesis_loop_task.done()
        )
        is_speaking = (
            self._audio_player.is_playing()
            or active_synthesis
            or has_queued_clauses
        )
        return TTSStats(
            sentences_enqueued=self._sentences_enqueued,
            sentences_synthesized=self._sentences_synthesized,
            sentences_cancelled=self._sentences_cancelled,
            interrupts_count=self._interrupts_count,
            errors_count=self._errors_count,
            bytes_played=self._bytes_played,
            last_ttfa_seconds=self._last_ttfa_seconds,
            is_speaking=is_speaking,
            is_muted=self._is_muted,
        )

    def _notify_speaking_state(self, *, force_false: bool = False) -> None:
        current_speaking = (
            False if (force_false or self._closed) else self.stats().is_speaking
        )
        if current_speaking == self._last_reported_speaking:
            return
        self._last_reported_speaking = current_speaking
        if self._on_speaking_changed is not None:
            try:
                self._on_speaking_changed(current_speaking)
            except Exception:
                pass

    def _record_error(self, message: str) -> None:
        self._errors_count += 1
        if self._on_error is not None:
            try:
                self._on_error(message)
            except Exception:
                pass

    def _drain_sentence_queue(self) -> int:
        """Drop all queued ``_SentenceJob`` items without blocking; return dropped count."""
        dropped_jobs = 0
        saw_sentinel = False
        while True:
            try:
                queued_item = self._sentence_queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            if queued_item is None:
                saw_sentinel = True
            else:
                dropped_jobs += 1
        if saw_sentinel:
            with contextlib.suppress(asyncio.QueueFull):
                self._sentence_queue.put_nowait(None)
        return dropped_jobs

    def _enqueue_sentence_nowait(self, text: str, *, reply_id: int) -> None:
        """Push one clause onto the bounded queue, dropping oldest if full."""
        job = _SentenceJob(
            reply_id=reply_id,
            generation_id=self._generation_id,
            text=text,
        )
        try:
            self._sentence_queue.put_nowait(job)
        except asyncio.QueueFull:
            try:
                dropped = self._sentence_queue.get_nowait()
                if dropped is not None:
                    self._sentences_cancelled += 1
            except asyncio.QueueEmpty:
                pass
            with contextlib.suppress(asyncio.QueueFull):
                self._sentence_queue.put_nowait(job)
        self._sentences_enqueued += 1

    async def interrupt(self, *, reason: str = "user_interrupt") -> bool:
        """Stop all queued, streaming, and playing audio cleanly (~20 ms).

        Returns ``True`` if there was buffered text, queued/active synthesis, or
        playing audio to interrupt; otherwise ``False``.
        """
        del reason
        active_task = self._active_synthesis_task
        has_active_synthesis = active_task is not None and not active_task.done()
        has_buffered_text = bool(self._chunker.pending_text)
        has_queued_jobs = not self._sentence_queue.empty()
        has_playing_audio = self._audio_player.is_playing()

        was_active = (
            has_active_synthesis
            or has_buffered_text
            or has_queued_jobs
            or has_playing_audio
        )
        if not was_active:
            self._chunker.reset()
            return False

        # Step 1: Advance generation, discard buffered text, drain queue.
        self._generation_id += 1
        new_generation_id = self._generation_id
        self._chunker.reset()
        dropped_jobs = self._drain_sentence_queue()
        self._sentences_cancelled += dropped_jobs
        self._interrupts_count += 1

        # Step 2: Silence player immediately with new generation_id so late HTTP
        # chunks are dropped and speaker fade-out starts on the very next callback.
        self._audio_player.clear(new_generation_id=new_generation_id)

        # Step 3: Cancel in-flight HTTP synthesis task and await clean socket teardown.
        if active_task is not None and not active_task.done():
            active_task.cancel()
            await asyncio.gather(active_task, return_exceptions=True)

        self._notify_speaking_state(force_false=True)
        return True

    async def set_muted(self, muted: bool) -> None:
        """Mute or unmute TTS; muting immediately interrupts active playback."""
        target_muted = bool(muted)
        self._is_muted = target_muted
        if target_muted:
            self._active_reply_id = None
            await self.interrupt(reason="muted")

    async def toggle_mute(self) -> bool:
        """Toggle mute state and return the new ``is_muted`` value."""
        await self.set_muted(not self._is_muted)
        return self._is_muted

    async def run(self, events: AsyncIterator[SessionEvent]) -> None:
        """Subscribe to ``events`` and run Task A (listener) + Task B (synthesizer)."""
        if self._closed:
            return

        try:
            self.warmup_player()
        except TTSError as error:
            self._record_error(str(error))

        synthesis_loop_task = asyncio.create_task(
            self._synthesis_loop(),
            name="tts-synthesis-loop",
        )
        self._synthesis_loop_task = synthesis_loop_task

        try:
            await self._listen_loop(events)
        except asyncio.CancelledError:
            await self.interrupt(reason="consumer_cancelled")
            if not synthesis_loop_task.done():
                synthesis_loop_task.cancel()
                await asyncio.gather(synthesis_loop_task, return_exceptions=True)
            raise
        else:
            # Signal Task B to exit cleanly once any valid queued sentences finish.
            await self._put_shutdown_sentinel()
            await asyncio.gather(synthesis_loop_task, return_exceptions=True)
        finally:
            if self._synthesis_loop_task is synthesis_loop_task:
                self._synthesis_loop_task = None

    async def _put_shutdown_sentinel(self) -> None:
        try:
            self._sentence_queue.put_nowait(None)
        except asyncio.QueueFull:
            dropped = self._drain_sentence_queue()
            self._sentences_cancelled += dropped
            with contextlib.suppress(asyncio.QueueFull):
                self._sentence_queue.put_nowait(None)

    async def _listen_loop(self, events: AsyncIterator[SessionEvent]) -> None:
        """Task A: consume ``WatchSession`` events without blocking on network/audio."""
        async for event in events:
            if self._closed:
                break

            if isinstance(event, ReplyStartedEvent):
                if self._config.interrupt_on_new_reply:
                    await self.interrupt(reason="new_reply")
                self._active_reply_id = event.reply_id
                self._chunker.reset()
                continue

            if isinstance(event, ReplyTextDeltaEvent):
                if self._is_muted or event.reply_id != self._active_reply_id:
                    continue
                for sentence in self._chunker.push_delta(event.text):
                    self._enqueue_sentence_nowait(sentence, reply_id=event.reply_id)
                continue

            if isinstance(event, ReplyCompletedEvent):
                if event.reply_id != self._active_reply_id:
                    continue
                if self._is_muted:
                    self._chunker.reset()
                else:
                    for sentence in self._chunker.flush():
                        self._enqueue_sentence_nowait(sentence, reply_id=event.reply_id)
                self._active_reply_id = None
                continue

            if isinstance(event, ReplyCancelledEvent):
                if event.reply_id == self._active_reply_id:
                    self._active_reply_id = None
                    await self.interrupt(reason="reply_cancelled")
                continue

            if isinstance(event, SessionStatusEvent):
                if event.status is SessionStatus.PAUSED:
                    self._active_reply_id = None
                    await self.interrupt(reason="session_paused")
                elif event.status in (SessionStatus.STOPPING, SessionStatus.STOPPED):
                    self._active_reply_id = None
                    await self.interrupt(reason="session_stopped")

    async def _synthesis_loop(self) -> None:
        """Task B: sequentially synthesize queued clauses and feed ``AudioPlayer``."""
        while True:
            while self._last_reported_speaking and self._sentence_queue.empty():
                try:
                    job = await asyncio.wait_for(
                        self._sentence_queue.get(),
                        timeout=0.06,
                    )
                    break
                except TimeoutError:
                    self._notify_speaking_state()
            else:
                job = await self._sentence_queue.get()
            if job is None:
                self._notify_speaking_state(force_false=True)
                return
            if (
                self._closed
                or self._is_muted
                or job.generation_id != self._generation_id
            ):
                self._notify_speaking_state()
                continue

            # Gentle backpressure so we do not pre-buffer unbounded PCM in RAM.
            aborted = False
            while (
                self._audio_player.buffered_seconds()
                > self._config.max_buffered_seconds
            ):
                if (
                    self._closed
                    or self._is_muted
                    or job.generation_id != self._generation_id
                ):
                    aborted = True
                    break
                await asyncio.sleep(_BACKPRESSURE_SLEEP_SECONDS)
            if aborted:
                self._notify_speaking_state()
                continue

            synthesis_task = asyncio.create_task(
                self._synthesize_and_enqueue_job(job),
                name=f"tts-synth-r{job.reply_id}-g{job.generation_id}",
            )
            self._active_synthesis_task = synthesis_task
            self._notify_speaking_state()
            try:
                await synthesis_task
            except asyncio.CancelledError:
                if not synthesis_task.done():
                    synthesis_task.cancel()
                    await asyncio.gather(synthesis_task, return_exceptions=True)
                current_task = asyncio.current_task()
                if self._closed or (
                    current_task is not None and current_task.cancelling() > 0
                ):
                    raise
                # Only the inner synthesis_task was cancelled by interrupt(): keep Task B alive.
                self._sentences_cancelled += 1
            finally:
                if self._active_synthesis_task is synthesis_task:
                    self._active_synthesis_task = None
                self._notify_speaking_state()

    async def _synthesize_and_enqueue_job(self, job: _SentenceJob) -> None:
        """Stream one clause from ``SpeechProvider`` into ``AudioPlayer``."""
        started_at = time.perf_counter()
        active_config = self._config
        try:
            pcm_stream = await self._speech_provider.synthesize_stream(
                job.text,
                active_config,
            )
        except TTSError as error:
            self._record_error(str(error))
            return
        except Exception as error:
            self._record_error(
                f"Unexpected TTS synthesis error ({type(error).__name__}): {error}"
            )
            return

        if (
            self._closed
            or self._is_muted
            or job.generation_id != self._generation_id
        ):
            aclose_chunks = getattr(pcm_stream.chunks, "aclose", None)
            if callable(aclose_chunks):
                await aclose_chunks()
            return

        try:
            self._audio_player.start(pcm_stream.audio_spec)
        except TTSError as error:
            aclose_chunks = getattr(pcm_stream.chunks, "aclose", None)
            if callable(aclose_chunks):
                await aclose_chunks()
            self._record_error(str(error))
            return

        first_chunk_recorded = False
        stale_dropped = False
        try:
            async with contextlib.aclosing(pcm_stream.chunks):
                async for chunk_bytes in pcm_stream.chunks:
                    if not chunk_bytes:
                        continue
                    if not first_chunk_recorded:
                        self._last_ttfa_seconds = max(
                            0.0, time.perf_counter() - started_at
                        )
                        first_chunk_recorded = True
                    accepted = self._audio_player.enqueue(
                        chunk_bytes,
                        generation_id=job.generation_id,
                    )
                    if accepted:
                        self._bytes_played += len(chunk_bytes)
                    else:
                        stale_dropped = True
                        break
        except TTSError as error:
            self._record_error(str(error))
            return
        except Exception as error:
            self._record_error(
                f"Unexpected TTS stream error ({type(error).__name__}): {error}"
            )
            return

        if not stale_dropped and job.generation_id == self._generation_id:
            mark_complete = getattr(self._audio_player, "mark_utterance_complete", None)
            if callable(mark_complete):
                mark_complete(generation_id=job.generation_id)
            self._sentences_synthesized += 1

    async def aclose(self) -> None:
        """Interrupt active playback, stop Task B, and release owned resources (idempotent)."""
        if self._closed:
            return
        self._closed = True
        await self.interrupt(reason="consumer_closed")

        synthesis_loop_task = self._synthesis_loop_task
        if synthesis_loop_task is not None and not synthesis_loop_task.done():
            synthesis_loop_task.cancel()
            await asyncio.gather(synthesis_loop_task, return_exceptions=True)
        self._synthesis_loop_task = None

        if self._owns_player:
            self._audio_player.close()
        if self._owns_provider:
            await self._speech_provider.aclose()
        self._notify_speaking_state(force_false=True)
