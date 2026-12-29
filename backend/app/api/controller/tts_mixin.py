"""TTS consumer lifecycle, idle speech, mute, and voice preview mixin."""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import AsyncIterator
from typing import Any

from app.api.controller.helpers import (
    _TTS_TASK_SHUTDOWN_TIMEOUT_SECONDS,
    SessionConflictError,
    _SessionRun,
    _consume_event_queue,
    _put_tts_event_nowait,
    _redact_secrets,
    _supports_keyword_argument,
)
from app.api.schemas import (
    DEFAULT_TTS_PREVIEW_TEXT_BY_LANGUAGE,
    SessionStartRequest,
    TTSPreviewRequest,
)
from app.config import Settings
from app.events import build_tts_status_payload
from app.session import SessionEvent
from app.tts import (
    TTSError,
    create_speech_provider,
    create_tts_config,
    create_tts_consumer,
)


class ControllerTtsMixin:
    """Active/idle TTS lifecycle, interruption, mute, and preview methods."""

    def _build_run_tts_status(self, run: _SessionRun | None) -> dict[str, Any]:
        current_settings = self._load_settings_safely()
        configured_volume = (
            current_settings.tts_volume if current_settings is not None else 1.0
        )
        configured_device = (
            current_settings.tts_output_device
            if current_settings is not None
            else None
        )
        if run is None:
            if self._idle_tts_enabled and self._idle_speech_consumer is not None:
                consumer = self._idle_speech_consumer
                return build_tts_status_payload(
                    enabled=True,
                    status_reason=self._idle_tts_status_reason,
                    muted=bool(consumer.is_muted),
                    config=getattr(consumer, "config", None),
                    stats=consumer.stats(),
                )
            return build_tts_status_payload(
                enabled=False,
                status_reason=self._idle_tts_status_reason,
                muted=self._preferred_muted,
                volume=configured_volume,
                output_device=configured_device,
            )
        if not run.tts_enabled or run.speech_consumer is None:
            return build_tts_status_payload(
                enabled=False,
                status_reason=run.tts_status_reason,
                muted=self._preferred_muted,
                volume=configured_volume,
                output_device=configured_device,
            )
        consumer = run.speech_consumer
        return build_tts_status_payload(
            enabled=True,
            status_reason=run.tts_status_reason,
            muted=bool(consumer.is_muted),
            config=getattr(consumer, "config", None),
            stats=consumer.stats(),
        )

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

        def on_tts_speaking_changed(_is_speaking: bool) -> None:
            if self._active_run is not None:
                self._broadcast_event(
                    "tts_status",
                    self._build_run_tts_status(self._active_run),
                )

        factory_kwargs: dict[str, Any] = {
            "voice": request_body.tts_voice,
            "speed": request_body.tts_speed,
            "on_error": on_tts_error,
        }
        if _supports_keyword_argument(
            self._tts_consumer_factory, "on_speaking_changed"
        ):
            factory_kwargs["on_speaking_changed"] = on_tts_speaking_changed

        try:
            speech_consumer = self._tts_consumer_factory(
                settings,
                **factory_kwargs,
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

    async def _ensure_idle_tts_consumer(self, settings: Settings) -> Any | None:
        """Lazily initialize an on-demand ``SpeechConsumer`` for ``IDLE`` outer-agent chat."""
        if self._idle_speech_consumer is not None:
            return self._idle_speech_consumer
        if (
            self._tts_consumer_factory is create_tts_consumer
            and settings.openrouter_api_key is None
        ):
            self._idle_tts_enabled = False
            self._idle_tts_status_reason = "missing_api_key"
            return None

        def on_idle_tts_error(message: str) -> None:
            sanitized = _redact_secrets(message, settings)
            self._broadcast_event(
                "session_error",
                {
                    "stage": "tts",
                    "message": sanitized,
                    "recoverable": True,
                },
            )
            if self._active_run is None:
                self._broadcast_event("tts_status", self._build_run_tts_status(None))

        def on_idle_tts_speaking_changed(_is_speaking: bool) -> None:
            if self._active_run is None:
                self._broadcast_event("tts_status", self._build_run_tts_status(None))

        idle_factory_kwargs: dict[str, Any] = {"on_error": on_idle_tts_error}
        if _supports_keyword_argument(
            self._tts_consumer_factory, "on_speaking_changed"
        ):
            idle_factory_kwargs["on_speaking_changed"] = on_idle_tts_speaking_changed

        try:
            speech_consumer = self._tts_consumer_factory(
                settings,
                **idle_factory_kwargs,
            )
        except TTSError as error:
            self._idle_tts_enabled = False
            self._idle_tts_status_reason = (
                "missing_api_key"
                if "OPENROUTER_API_KEY" in str(error)
                else "tts_unavailable"
            )
            return None

        try:
            speech_consumer.warmup_player()
        except TTSError:
            with contextlib.suppress(Exception):
                await speech_consumer.aclose()
            self._idle_tts_enabled = False
            self._idle_tts_status_reason = "audio_device_unavailable"
            return None

        if self._preferred_muted:
            await speech_consumer.set_muted(True)

        event_queue: asyncio.Queue[SessionEvent | None] = asyncio.Queue(maxsize=256)
        tts_task = asyncio.create_task(
            speech_consumer.run(_consume_event_queue(event_queue)),
            name="api-idle-tts-consumer",
        )
        self._idle_speech_consumer = speech_consumer
        self._idle_tts_queue = event_queue
        self._idle_tts_task = tts_task
        self._idle_tts_enabled = True
        self._idle_tts_status_reason = "active"
        await asyncio.sleep(0)
        self._broadcast_event("tts_status", self._build_run_tts_status(None))
        return speech_consumer

    async def _teardown_idle_tts_consumer(self) -> None:
        """Close the on-demand idle ``SpeechConsumer`` if running."""
        consumer = self._idle_speech_consumer
        event_queue = self._idle_tts_queue
        tts_task = self._idle_tts_task
        self._idle_speech_consumer = None
        self._idle_tts_queue = None
        self._idle_tts_task = None
        self._idle_tts_enabled = False
        self._idle_tts_status_reason = "idle"

        if event_queue is not None:
            _put_tts_event_nowait(event_queue, None)
        if tts_task is not None and not tts_task.done():
            try:
                await asyncio.wait_for(
                    asyncio.shield(tts_task),
                    timeout=_TTS_TASK_SHUTDOWN_TIMEOUT_SECONDS,
                )
            except TimeoutError:
                tts_task.cancel()
                await asyncio.gather(tts_task, return_exceptions=True)
            except BaseException:
                await asyncio.gather(tts_task, return_exceptions=True)
        if consumer is not None:
            with contextlib.suppress(Exception):
                await consumer.aclose()

    async def _cancel_active_preview(self) -> bool:
        """Stop any in-flight voice preview immediately and release its audio stream."""
        preview_task = self._active_preview_task
        preview_player = self._active_preview_player
        had_preview = (
            (preview_task is not None and not preview_task.done())
            or (preview_player is not None and preview_player.is_playing())
        )
        if preview_player is not None:
            with contextlib.suppress(Exception):
                preview_player.clear(new_generation_id=1)
        if preview_task is not None and not preview_task.done():
            preview_task.cancel()
            await asyncio.gather(preview_task, return_exceptions=True)
        self._active_preview_task = None
        self._active_preview_player = None
        return had_preview

    async def _interrupt_all_tts(self, *, reason: str) -> bool:
        """Interrupt active-session TTS, idle TTS, and any voice preview playback."""
        interrupted = False
        if await self._cancel_active_preview():
            interrupted = True
        run = self._active_run
        if run is not None and run.speech_consumer is not None:
            if await run.speech_consumer.interrupt(reason=reason):
                interrupted = True
        if self._idle_speech_consumer is not None:
            if await self._idle_speech_consumer.interrupt(reason=reason):
                interrupted = True
        return interrupted

    async def _merged_run_tts_events(
        self,
        run: _SessionRun,
    ) -> AsyncIterator[SessionEvent]:
        """Merge ``run.session.events()`` and outer-agent TTS events into one stream."""
        merged_queue: asyncio.Queue[SessionEvent | None] = asyncio.Queue(maxsize=256)
        external_queue = run.external_tts_queue

        async def _forward_session() -> None:
            try:
                async for event in run.session.events():
                    _put_tts_event_nowait(merged_queue, event)
            finally:
                _put_tts_event_nowait(merged_queue, None)

        async def _forward_external() -> None:
            if external_queue is None:
                return
            while True:
                event = await external_queue.get()
                if event is None:
                    break
                _put_tts_event_nowait(merged_queue, event)

        session_forwarder = asyncio.create_task(
            _forward_session(),
            name=f"api-tts-forward-session-{run.session_id}",
        )
        external_forwarder = asyncio.create_task(
            _forward_external(),
            name=f"api-tts-forward-external-{run.session_id}",
        )
        try:
            while True:
                event = await merged_queue.get()
                if event is None:
                    break
                yield event
        finally:
            for task in (session_forwarder, external_forwarder):
                if not task.done():
                    task.cancel()
            await asyncio.gather(
                session_forwarder,
                external_forwarder,
                return_exceptions=True,
            )

    async def mute(
        self,
        muted: bool | None = None,
        *,
        from_hotkey: bool = False,
    ) -> dict[str, Any]:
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
            elif run is None and self._idle_speech_consumer is not None:
                if muted is None:
                    new_muted = await self._idle_speech_consumer.toggle_mute()
                else:
                    await self._idle_speech_consumer.set_muted(muted)
                    new_muted = bool(muted)
                self._preferred_muted = bool(new_muted)
            else:
                self._preferred_muted = (
                    (not self._preferred_muted) if muted is None else bool(muted)
                )

            tts_payload = self._build_run_tts_status(run)
            self._broadcast_event("tts_status", tts_payload)
            if from_hotkey:
                self._play_voice_cue("hotkey_ack")
            return tts_payload

    async def preview_tts(self, request_body: TTSPreviewRequest) -> dict[str, Any]:
        """Synthesize and play one short voice sample using current or unsaved overrides."""
        if self._shutdown_called:
            raise SessionConflictError("Server is shutting down.")

        settings = self._settings_loader()
        if (
            self._speech_provider_factory is create_speech_provider
            and settings.openrouter_api_key is None
        ):
            raise TTSError(
                "Configure an OpenRouter API Key in Settings -> API Keys before previewing voice output."
                if settings.app_language == "en"
                else "请先在「API 密钥」中配置 OpenRouter Key，再试听语音。"
            )

        preview_text = (
            request_body.text
            if request_body.text is not None
            else DEFAULT_TTS_PREVIEW_TEXT_BY_LANGUAGE[settings.app_language]
        )

        preview_output_device = (
            request_body.output_device
            if "output_device" in request_body.model_fields_set
            else settings.tts_output_device
        )
        preview_instructions = (
            request_body.instructions
            if "instructions" in request_body.model_fields_set
            else settings.tts_instructions
        )
        preview_config = create_tts_config(
            settings,
            model=request_body.model,
            voice=request_body.voice,
            speed=request_body.speed,
            volume=request_body.volume,
            output_device=preview_output_device,
            instructions=preview_instructions,
        )

        await self._interrupt_all_tts(reason="tts_preview")

        started_at = time.perf_counter()
        speech_provider = self._speech_provider_factory(settings)
        audio_player = self._audio_player_factory(
            initial_volume=preview_config.volume,
            output_device_name=preview_config.output_device,
        )
        pcm_stream = None
        handed_off_to_task = False

        try:
            pcm_stream = await speech_provider.synthesize_stream(
                preview_text,
                preview_config,
            )
            audio_player.start(pcm_stream.audio_spec)

            first_chunk: bytes | None = None
            async for chunk_bytes in pcm_stream.chunks:
                if chunk_bytes:
                    first_chunk = chunk_bytes
                    break

            ttfa_seconds = max(0.0, time.perf_counter() - started_at)
            if first_chunk is not None:
                audio_player.enqueue(first_chunk, generation_id=0)
            else:
                raise TTSError(
                    "Voice preview returned no audio data. Check the TTS model or voice ID."
                    if settings.app_language == "en"
                    else "语音试听未返回任何音频数据，请检查模型或音色 ID。"
                )

            async def _drain_preview_playback() -> None:
                try:
                    async with contextlib.aclosing(pcm_stream.chunks):
                        async for remaining_chunk in pcm_stream.chunks:
                            if remaining_chunk:
                                accepted = audio_player.enqueue(
                                    remaining_chunk, generation_id=0
                                )
                                if not accepted:
                                    return
                    mark_complete = getattr(
                        audio_player, "mark_utterance_complete", None
                    )
                    if callable(mark_complete):
                        mark_complete(generation_id=0)
                    while audio_player.is_playing():
                        await asyncio.sleep(0.04)
                except asyncio.CancelledError:
                    with contextlib.suppress(Exception):
                        audio_player.clear(new_generation_id=1)
                    raise
                except Exception:
                    pass
                finally:
                    with contextlib.suppress(Exception):
                        audio_player.close()
                    with contextlib.suppress(Exception):
                        await speech_provider.aclose()
                    if self._active_preview_player is audio_player:
                        self._active_preview_player = None
                    if self._active_preview_task is asyncio.current_task():
                        self._active_preview_task = None

            self._active_preview_player = audio_player
            self._active_preview_task = asyncio.create_task(
                _drain_preview_playback(),
                name="api-tts-preview",
            )
            handed_off_to_task = True
            return {
                "ok": True,
                "model": preview_config.model,
                "voice": preview_config.voice,
                "speed": round(preview_config.speed, 3),
                "volume": round(preview_config.volume, 3),
                "output_device": getattr(audio_player, "device_name", None)
                or preview_config.output_device,
                "ttfa_seconds": round(ttfa_seconds, 3),
            }
        except TTSError as error:
            raise TTSError(self._redact_all_secrets(str(error), settings)) from None
        finally:
            if not handed_off_to_task:
                if pcm_stream is not None:
                    aclose_chunks = getattr(pcm_stream.chunks, "aclose", None)
                    if callable(aclose_chunks):
                        with contextlib.suppress(Exception):
                            await aclose_chunks()
                with contextlib.suppress(Exception):
                    audio_player.close()
                with contextlib.suppress(Exception):
                    await speech_provider.aclose()
