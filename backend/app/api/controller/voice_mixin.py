"""Push-to-talk microphone capture, STT pipeline, and audio-device mixin."""

from __future__ import annotations

import asyncio
import contextlib
import time
from typing import Any, Literal

from app.api.controller.helpers import (
    SessionConflictError,
    _PendingPttCursorSnapshot,
)
from app.api.schemas import (
    ChatMode,
    ChatRequest,
    VoicePttStartRequest,
    VoiceTestRequest,
)
from app.config import Settings
from app.events import build_voice_status_payload
from app.voice import (
    DEFAULT_MAX_RECORDING_SECONDS,
    DEFAULT_MIN_RECORDING_SECONDS,
    DEFAULT_SILENCE_RMS_THRESHOLD,
    AudioInputDevice,
    AudioRecorder,
    RecordedAudio,
    SpeechToTextProvider,
    TranscriptionRequest,
    VoiceError,
    extract_custom_vocabulary_from_match_state,
)


class ControllerVoiceMixin:
    """Microphone enumeration, PTT capture, STT transcription, and test methods."""

    def _build_voice_status(self) -> dict[str, Any]:
        current_settings = self._load_settings_safely()
        trigger_mode = (
            current_settings.voice_trigger_mode
            if current_settings is not None
            else "hold"
        )
        configured_input_device = (
            self._voice_active_device_name
            or (
                current_settings.voice_input_device
                if current_settings is not None
                else None
            )
        )
        return build_voice_status_payload(
            state=self._voice_state,
            trigger_mode=trigger_mode,
            input_device=configured_input_device,
            started_at_epoch=self._voice_started_at_epoch,
            duration_seconds=self._voice_duration_seconds,
            rms_level=self._voice_rms_level,
            last_transcript=self._voice_last_transcript,
            last_stt_latency_seconds=self._voice_last_stt_latency_seconds,
            last_stt_model=self._voice_last_stt_model,
            error_message=self._voice_error_message,
        )

    def _broadcast_voice_status(self) -> dict[str, Any]:
        payload = self._build_voice_status()
        self._broadcast_event("voice_status", payload)
        return payload

    def _play_voice_cue(
        self,
        cue_kind: Literal["ptt_start", "ptt_stop", "ptt_error", "hotkey_ack"],
        *,
        settings: Settings | None = None,
    ) -> None:
        effective = settings if settings is not None else self._load_settings_safely()
        if effective is not None and not effective.voice_cue_enabled:
            return
        volume = effective.tts_volume if effective is not None else 1.0
        output_device = effective.tts_output_device if effective is not None else None
        if self._cue_player is not None:
            with contextlib.suppress(Exception):
                self._cue_player(
                    cue_kind,
                    volume=volume,
                    output_device_name=output_device,
                    enabled=True,
                )
            return
        from app.voice.cues import play_cue_nonblocking

        play_cue_nonblocking(
            cue_kind,
            volume=volume,
            output_device_name=output_device,
            enabled=True,
        )

    def _ensure_voice_recorder(self) -> AudioRecorder:
        if self._voice_recorder is None:
            if self._audio_recorder_factory is not None:
                self._voice_recorder = self._audio_recorder_factory()
            else:
                from app.voice.recorder import SoundDeviceRecorder

                self._voice_recorder = SoundDeviceRecorder()
        return self._voice_recorder

    async def _close_cached_stt_provider(self) -> None:
        provider = self._cached_stt_provider
        self._cached_stt_provider = None
        self._cached_stt_cache_key = None
        if provider is not None:
            with contextlib.suppress(Exception):
                await provider.aclose()

    async def _get_or_create_stt_provider(
        self,
        settings: Settings,
        *,
        provider_override: str | None = None,
        model_override: str | None = None,
    ) -> tuple[SpeechToTextProvider, bool]:
        """Return ``(provider, is_cached_shared)``; reuses warm client when config matches."""
        if self._stt_provider_factory is not None:
            factory_kwargs: dict[str, Any] = {}
            if provider_override is not None:
                factory_kwargs["provider_override"] = provider_override
            if model_override is not None:
                factory_kwargs["model_override"] = model_override
            return self._stt_provider_factory(settings, **factory_kwargs), False

        from app.voice.transcriber import create_speech_to_text_provider

        if provider_override is not None or model_override is not None:
            return (
                create_speech_to_text_provider(
                    settings,
                    provider_override=provider_override,
                    model_override=model_override,
                ),
                False,
            )

        gemini_key = (
            settings.gemini_api_key.get_secret_value()
            if settings.gemini_api_key is not None
            else ""
        )
        openrouter_key = (
            settings.openrouter_api_key.get_secret_value()
            if settings.openrouter_api_key is not None
            else ""
        )
        openai_key = (
            settings.openai_api_key.get_secret_value()
            if settings.openai_api_key is not None
            else ""
        )
        cache_key = (
            f"{settings.voice_stt_provider}:{settings.voice_stt_model or ''}",
            gemini_key,
            f"{openrouter_key}:{openai_key}",
        )
        if (
            self._cached_stt_provider is not None
            and self._cached_stt_cache_key == cache_key
        ):
            return self._cached_stt_provider, True

        await self._close_cached_stt_provider()
        provider = create_speech_to_text_provider(settings)
        self._cached_stt_provider = provider
        self._cached_stt_cache_key = cache_key
        return provider, True

    async def _cancel_active_voice_task(self) -> bool:
        voice_task = self._active_voice_task
        if (
            voice_task is None
            or voice_task.done()
            or asyncio.current_task() is voice_task
        ):
            return False
        voice_task.cancel()
        with contextlib.suppress(BaseException):
            await voice_task
        if self._active_voice_task is voice_task:
            self._active_voice_task = None
        return True

    async def list_audio_devices(self) -> dict[str, Any]:
        """Enumerate host audio output and input devices off-thread without blocking asyncio."""
        def _resolve_input_devices() -> list[AudioInputDevice]:
            if self._audio_input_devices_lister is not None:
                return self._audio_input_devices_lister()
            from app.voice.recorder import list_audio_input_devices

            return list_audio_input_devices()

        output_devices, input_devices = await asyncio.gather(
            asyncio.to_thread(self._audio_devices_lister),
            asyncio.to_thread(_resolve_input_devices),
        )
        current_settings = self._load_settings_safely()
        selected_output_device = (
            current_settings.tts_output_device
            if current_settings is not None
            else None
        )
        selected_input_device = (
            current_settings.voice_input_device
            if current_settings is not None
            else None
        )
        serialized_outputs = [
            {
                "name": device.name,
                "host_api": device.host_api,
                "is_default": device.is_default,
                "is_wasapi": device.is_wasapi,
            }
            for device in output_devices
        ]
        serialized_inputs = [
            {
                "name": device.name,
                "host_api": device.host_api,
                "is_default": device.is_default,
                "is_wasapi": device.is_wasapi,
                "default_sample_rate_hz": device.default_sample_rate_hz,
                "max_input_channels": device.max_input_channels,
            }
            for device in input_devices
        ]
        return {
            "selected_device": selected_output_device,
            "selected_output_device": selected_output_device,
            "selected_input_device": selected_input_device,
            "devices": serialized_outputs,
            "output_devices": serialized_outputs,
            "input_devices": serialized_inputs,
        }

    def _build_active_voice_vocabulary(self) -> tuple[str, ...]:
        run = self._active_run
        if run is None or not self.is_active:
            return ()
        snapshot = run.session.snapshot()
        return extract_custom_vocabulary_from_match_state(
            game_slug=snapshot.game_slug,
            target_label=run.target_label,
            match_state=snapshot.match_state,
            max_terms=80,
        )

    async def start_voice_ptt(
        self,
        request_body: VoicePttStartRequest | None = None,
    ) -> dict[str, Any]:
        """Interrupt active speech immediately and start in-memory push-to-talk recording."""
        if self._shutdown_called:
            raise SessionConflictError("Server is shutting down.")

        effective_body = (
            request_body if request_body is not None else VoicePttStartRequest()
        )
        async with self._voice_lock:
            recorder = self._ensure_voice_recorder()
            if recorder.is_recording:
                return {
                    "ok": True,
                    "already_recording": True,
                    "voice": self._build_voice_status(),
                }

            await self._overlay_director.cancel_active_watcher()
            await self._stop_ptt_cursor_sampler_discard()
            await self._cancel_active_voice_task()
            await self._cancel_active_reply_and_tts(reason="voice_ptt_start")

            settings = self._settings_loader()
            loop = asyncio.get_running_loop()

            def _on_max_duration() -> None:
                def _schedule_stop() -> None:
                    asyncio.create_task(
                        self.stop_voice_ptt(),
                        name="api-voice-max-duration-stop",
                    )

                with contextlib.suppress(RuntimeError):
                    loop.call_soon_threadsafe(_schedule_stop)

            try:
                resolved_device_name = await asyncio.to_thread(
                    recorder.start,
                    input_device_name=settings.voice_input_device,
                    max_duration_seconds=DEFAULT_MAX_RECORDING_SECONDS,
                    on_max_duration_reached=_on_max_duration,
                )
            except VoiceError as error:
                safe_detail = self._redact_all_secrets(str(error), settings)
                self._voice_state = "error"
                self._voice_started_at_epoch = None
                self._voice_error_message = safe_detail
                self._play_voice_cue("ptt_error", settings=settings)
                self._broadcast_voice_status()
                raise VoiceError(safe_detail) from None

            self._voice_active_device_name = (
                resolved_device_name or settings.voice_input_device
            )
            self._voice_recording_mode_override = effective_body.mode
            self._voice_recording_source = effective_body.source
            if self.is_active:
                from app.overlay.cursor_tracker import PttCursorSampler

                sampler = PttCursorSampler(
                    cursor_provider=self._probe_target_cursor,
                    frame_provider=self._get_active_captured_frame,
                )
                self._ptt_cursor_sampler = sampler
                sampler.start()
            self._voice_state = "recording"
            self._voice_started_at_epoch = time.time()
            self._voice_error_message = None
            self._play_voice_cue("ptt_start", settings=settings)
            voice_payload = self._broadcast_voice_status()
            return {
                "ok": True,
                "already_recording": False,
                "voice": voice_payload,
            }

    async def _transcribe_and_dispatch_voice(
        self,
        *,
        recorded: RecordedAudio,
        mode_override: ChatMode | None,
        settings: Settings,
    ) -> None:
        stt_provider: SpeechToTextProvider | None = None
        is_cached_provider = False
        try:
            stt_provider, is_cached_provider = await self._get_or_create_stt_provider(
                settings
            )
            vocabulary = self._build_active_voice_vocabulary()
            stt_result = await stt_provider.transcribe(
                TranscriptionRequest(
                    wav_bytes=recorded.wav_bytes,
                    mime_type="audio/wav",
                    custom_vocabulary=vocabulary,
                )
            )
            cleaned_transcript = stt_result.text.strip()
            if not cleaned_transcript:
                self._voice_state = "error"
                self._voice_error_message = "未能识别出清晰语音，请靠近麦克风重试。"
                self._play_voice_cue("ptt_error", settings=settings)
                self._broadcast_voice_status()
                return

            self._voice_state = "idle"
            self._voice_last_transcript = cleaned_transcript
            self._voice_last_stt_latency_seconds = stt_result.latency_seconds
            self._voice_last_stt_model = stt_result.model
            self._voice_error_message = None
            self._broadcast_voice_status()

            if not self.is_active:
                resolved_mode: ChatMode = "agent"
            elif mode_override is not None:
                resolved_mode = mode_override
            else:
                resolved_mode = "agent"

            await self.chat(
                ChatRequest(
                    text=cleaned_transcript,
                    mode=resolved_mode,
                    speak_tts=True,
                ),
                input_source="voice",
            )
        except asyncio.CancelledError:
            if self._voice_state == "transcribing":
                self._voice_state = "idle"
                self._voice_error_message = None
                self._broadcast_voice_status()
            raise
        except Exception as error:
            safe_detail = self._redact_all_secrets(
                str(error) or type(error).__name__,
                settings,
            )
            self._voice_state = "error"
            self._voice_error_message = safe_detail
            self._play_voice_cue("ptt_error", settings=settings)
            self._broadcast_voice_status()
            self._broadcast_event(
                "session_error",
                {
                    "stage": "voice",
                    "message": safe_detail,
                    "recoverable": True,
                },
            )
        finally:
            if stt_provider is not None and not is_cached_provider:
                with contextlib.suppress(Exception):
                    await stt_provider.aclose()
            if self._active_voice_task is asyncio.current_task():
                self._active_voice_task = None

    async def stop_voice_ptt(self) -> dict[str, Any]:
        """Stop active push-to-talk recording, run guardrails, and dispatch STT -> chat()."""
        async with self._voice_lock:
            recorder = self._voice_recorder
            if recorder is None or not recorder.is_recording:
                return {
                    "ok": True,
                    "accepted": False,
                    "reason": "not_recording",
                    "voice": self._build_voice_status(),
                }

            recorded = await asyncio.to_thread(recorder.stop)
            sampler = self._ptt_cursor_sampler
            self._ptt_cursor_sampler = None
            captured_cursor_snapshot: _PendingPttCursorSnapshot | None = None
            if sampler is not None:
                samples, keyframes_by_sequence, _ = await sampler.stop()
                fallback_frame = self._get_active_captured_frame()
                captured_cursor_snapshot = _PendingPttCursorSnapshot(
                    samples=tuple(samples),
                    keyframes_by_sequence=dict(keyframes_by_sequence),
                    fallback_frame=fallback_frame,
                )
            mode_override = self._voice_recording_mode_override
            self._voice_recording_mode_override = None
            settings = self._settings_loader()

            if recorded is None or recorded.duration_seconds < DEFAULT_MIN_RECORDING_SECONDS:
                self._pending_ptt_cursor_snapshot = None
                self._voice_state = "idle"
                self._voice_started_at_epoch = None
                self._voice_duration_seconds = (
                    recorded.duration_seconds if recorded is not None else 0.0
                )
                self._voice_rms_level = (
                    recorded.rms_level if recorded is not None else 0.0
                )
                self._voice_error_message = None
                self._play_voice_cue("ptt_error", settings=settings)
                voice_payload = self._broadcast_voice_status()
                return {
                    "ok": True,
                    "accepted": False,
                    "reason": "too_short",
                    "duration_seconds": self._voice_duration_seconds,
                    "rms_level": self._voice_rms_level,
                    "voice": voice_payload,
                }

            if recorded.rms_level < DEFAULT_SILENCE_RMS_THRESHOLD:
                self._pending_ptt_cursor_snapshot = None
                self._voice_state = "error"
                self._voice_started_at_epoch = None
                self._voice_duration_seconds = recorded.duration_seconds
                self._voice_rms_level = recorded.rms_level
                self._voice_error_message = (
                    "未检测到麦克风声音，请检查麦克风是否静音或输入设备选择。"
                )
                self._play_voice_cue("ptt_error", settings=settings)
                voice_payload = self._broadcast_voice_status()
                return {
                    "ok": True,
                    "accepted": False,
                    "reason": "silence",
                    "duration_seconds": recorded.duration_seconds,
                    "rms_level": recorded.rms_level,
                    "voice": voice_payload,
                }

            self._pending_ptt_cursor_snapshot = captured_cursor_snapshot
            self._voice_state = "transcribing"
            self._voice_started_at_epoch = None
            self._voice_duration_seconds = recorded.duration_seconds
            self._voice_rms_level = recorded.rms_level
            self._voice_error_message = None
            self._play_voice_cue("ptt_stop", settings=settings)
            voice_payload = self._broadcast_voice_status()

            self._active_voice_task = asyncio.create_task(
                self._transcribe_and_dispatch_voice(
                    recorded=recorded,
                    mode_override=mode_override,
                    settings=settings,
                ),
                name="api-voice-transcribe-dispatch",
            )
            return {
                "ok": True,
                "accepted": True,
                "reason": "transcribing",
                "duration_seconds": recorded.duration_seconds,
                "rms_level": recorded.rms_level,
                "voice": voice_payload,
            }

    async def toggle_voice_ptt(
        self,
        request_body: VoicePttStartRequest | None = None,
    ) -> dict[str, Any]:
        """Atomically start recording when idle or stop & submit when recording."""
        recorder = self._voice_recorder
        if recorder is not None and recorder.is_recording:
            result = await self.stop_voice_ptt()
            return {"action": "stopped", **result}
        result = await self.start_voice_ptt(request_body)
        return {"action": "started", **result}

    async def cancel_voice_ptt(self) -> dict[str, Any]:
        """Abort active push-to-talk recording or in-flight STT without sending chat."""
        async with self._voice_lock:
            cancelled = False
            if self._voice_recorder is not None and self._voice_recorder.is_recording:
                cancelled = bool(
                    await asyncio.to_thread(self._voice_recorder.cancel)
                )
            if await self._cancel_active_voice_task():
                cancelled = True
            await self._stop_ptt_cursor_sampler_discard()
            self._voice_recording_mode_override = None
            self._voice_state = "idle"
            self._voice_started_at_epoch = None
            self._voice_error_message = None
            voice_payload = self._broadcast_voice_status()
            return {
                "ok": True,
                "cancelled": cancelled,
                "voice": voice_payload,
            }

    async def test_voice_input(
        self,
        request_body: VoiceTestRequest | None = None,
    ) -> dict[str, Any]:
        """Record a short diagnostic mic sample and run STT without touching ``chat_history``."""
        if self._shutdown_called:
            raise SessionConflictError("Server is shutting down.")

        effective_body = (
            request_body if request_body is not None else VoiceTestRequest()
        )
        settings = self._settings_loader()
        target_device = (
            effective_body.input_device
            if "input_device" in effective_body.model_fields_set
            else settings.voice_input_device
        )

        async with self._voice_lock:
            recorder = self._ensure_voice_recorder()
            if recorder.is_recording:
                raise SessionConflictError("当前正在录音，请先结束录音再测试麦克风。")
            await self._cancel_active_voice_task()

            try:
                resolved_device = await asyncio.to_thread(
                    recorder.start,
                    input_device_name=target_device,
                    max_duration_seconds=effective_body.duration_seconds + 2.0,
                )
            except VoiceError as error:
                safe_detail = self._redact_all_secrets(str(error), settings)
                return {
                    "ok": False,
                    "device_name": target_device,
                    "duration_seconds": 0.0,
                    "rms_level": 0.0,
                    "peak_level": 0.0,
                    "silence_detected": True,
                    "transcript": "",
                    "stt_provider": None,
                    "stt_model": None,
                    "stt_latency_seconds": None,
                    "error": safe_detail,
                }

            self._voice_active_device_name = resolved_device or target_device
            self._voice_state = "recording"
            self._voice_started_at_epoch = time.time()
            self._voice_error_message = None
            self._play_voice_cue("ptt_start", settings=settings)
            self._broadcast_voice_status()

            try:
                await asyncio.sleep(effective_body.duration_seconds)
            except asyncio.CancelledError:
                await asyncio.to_thread(recorder.cancel)
                self._voice_state = "idle"
                self._voice_started_at_epoch = None
                self._broadcast_voice_status()
                raise

            recorded = await asyncio.to_thread(recorder.stop)
            self._voice_started_at_epoch = None
            if recorded is None:
                self._voice_state = "idle"
                self._broadcast_voice_status()
                return {
                    "ok": False,
                    "device_name": resolved_device,
                    "duration_seconds": 0.0,
                    "rms_level": 0.0,
                    "peak_level": 0.0,
                    "silence_detected": True,
                    "transcript": "",
                    "stt_provider": None,
                    "stt_model": None,
                    "stt_latency_seconds": None,
                    "error": "未采集到麦克风音频数据。",
                }

            self._voice_duration_seconds = recorded.duration_seconds
            self._voice_rms_level = recorded.rms_level
            silence_detected = recorded.rms_level < DEFAULT_SILENCE_RMS_THRESHOLD
            if silence_detected:
                self._voice_state = "idle"
                self._play_voice_cue("ptt_error", settings=settings)
                self._broadcast_voice_status()
                return {
                    "ok": False,
                    "device_name": recorded.device_name,
                    "duration_seconds": recorded.duration_seconds,
                    "rms_level": recorded.rms_level,
                    "peak_level": recorded.peak_level,
                    "silence_detected": True,
                    "transcript": "",
                    "stt_provider": None,
                    "stt_model": None,
                    "stt_latency_seconds": None,
                    "error": "未检测到麦克风声音，请检查麦克风是否静音或选择了正确的输入设备。",
                }

            self._voice_state = "transcribing"
            self._play_voice_cue("ptt_stop", settings=settings)
            self._broadcast_voice_status()

            stt_provider: SpeechToTextProvider | None = None
            is_cached_provider = False
            try:
                stt_provider, is_cached_provider = await self._get_or_create_stt_provider(
                    settings,
                    provider_override=effective_body.stt_provider,
                    model_override=effective_body.stt_model,
                )
                stt_result = await stt_provider.transcribe(
                    TranscriptionRequest(
                        wav_bytes=recorded.wav_bytes,
                        mime_type="audio/wav",
                        custom_vocabulary=self._build_active_voice_vocabulary(),
                    )
                )
            except Exception as error:
                safe_detail = self._redact_all_secrets(
                    str(error) or type(error).__name__,
                    settings,
                )
                self._voice_state = "idle"
                self._play_voice_cue("ptt_error", settings=settings)
                self._broadcast_voice_status()
                return {
                    "ok": False,
                    "device_name": recorded.device_name,
                    "duration_seconds": recorded.duration_seconds,
                    "rms_level": recorded.rms_level,
                    "peak_level": recorded.peak_level,
                    "silence_detected": False,
                    "transcript": "",
                    "stt_provider": (
                        stt_provider.provider_name if stt_provider is not None else None
                    ),
                    "stt_model": (
                        stt_provider.model_name if stt_provider is not None else None
                    ),
                    "stt_latency_seconds": None,
                    "error": safe_detail,
                }
            finally:
                if stt_provider is not None and not is_cached_provider:
                    with contextlib.suppress(Exception):
                        await stt_provider.aclose()

            self._voice_state = "idle"
            self._voice_last_transcript = stt_result.text or None
            self._voice_last_stt_latency_seconds = stt_result.latency_seconds
            self._voice_last_stt_model = stt_result.model
            self._broadcast_voice_status()
            return {
                "ok": True,
                "device_name": recorded.device_name,
                "duration_seconds": recorded.duration_seconds,
                "rms_level": recorded.rms_level,
                "peak_level": recorded.peak_level,
                "silence_detected": False,
                "transcript": stt_result.text,
                "stt_provider": stt_result.provider,
                "stt_model": stt_result.model,
                "stt_latency_seconds": stt_result.latency_seconds,
                "error": None,
            }
