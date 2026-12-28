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
import inspect
import time
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from app.agent import (
    AgentBackend,
    AgentPhaseEvent,
    AgentRunRequest,
    ToolActivityEvent,
    create_agent_backend,
    route_outer_agent_request,
)
from app.api.schemas import (
    DEFAULT_TTS_PREVIEW_TEXT_BY_LANGUAGE,
    ApiKeyProvider,
    ChatMode,
    ChatRequest,
    GameWikiBuildRequest,
    GameWikiUpdateRequest,
    ProviderModelsRequest,
    SessionAskRequest,
    SessionStartRequest,
    SettingsUpdateRequest,
    TTSPreviewRequest,
    TestApiKeyRequest,
    VoicePttStartRequest,
    VoiceTestRequest,
)
from app.capture import CaptureConfig, CaptureError, CaptureSource, ProcessCapture
from app.config import (
    AppLanguage,
    DEFAULT_OPENAI_BASE_URL,
    EngineName,
    Settings,
    load_settings,
    normalize_openai_base_url,
    resolve_default_captures_directory,
    resolve_default_games_directory,
)
from app.encode import encode_jpeg
from app.engines import (
    Engine,
    EngineError,
    ReplyDone,
    ReplyResult,
    TextDelta,
    Turn,
    create_engine,
    describe_configured_models,
)
from app.engines.catalog import (
    ProviderCatalogCache,
    ProviderCatalogResult,
    fetch_provider_model_catalog,
    recommend_role_models,
)
from app.events import (
    OutboundSSEEvent,
    build_controller_snapshot_payload,
    build_outbound_event_from_session_event,
    build_outbound_overlay_scene_event,
    build_outbound_tool_activity_event,
    build_overlay_scene_payload,
    build_tts_status_payload,
    build_voice_status_payload,
    format_sse_event,
    format_sse_keepalive,
)
from app.ocr.types import OcrCallable
from app.session import (
    ModelRoute,
    ReplyCancelledEvent,
    ReplyCompletedEvent,
    ReplyOrigin,
    ReplyPhaseEvent,
    ReplyStartedEvent,
    ReplyTextDeltaEvent,
    SessionConfig,
    SessionErrorEvent,
    SessionEvent,
    SessionRecorder,
    SessionStatus,
    UserQuestionEvent,
    WatchSession,
    default_session_log_path,
)
from app.settings_store import (
    MODEL_FIELD_NAMES,
    SECRET_FIELD_NAMES,
    USER_EDITABLE_FIELDS,
    UserSettingsStore,
)
from app.state import (
    DEFAULT_GAME_SLUG,
    atomic_write_text,
    infer_default_pacing,
    load_game_profile,
    resolve_pacing_mode,
    slugify_game_name,
)
from app.tts import (
    AudioOutputDevice,
    AudioPlayer,
    SpeechProvider,
    TTSError,
    create_audio_player,
    create_speech_provider,
    create_tts_config,
    create_tts_consumer,
    list_audio_output_devices,
)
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
    VoiceInputSource,
    VoiceStatusState,
    extract_custom_vocabulary_from_match_state,
)

DEFAULT_KEEPALIVE_INTERVAL_SECONDS = 15.0
DEFAULT_SUBSCRIBER_QUEUE_MAXSIZE = 256
DEFAULT_CHAT_HISTORY_MAX_ITEMS = 100
DEFAULT_CONVERSATION_TURNS_MAX = 16
DEFAULT_LIVE_CAPTURE_FRAME_MAX_SIDE = 1920
DEFAULT_AGENT_VISION_MAX_SIDE = 1920
DEFAULT_AGENT_VISION_JPEG_QUALITY = 85
_TTS_TASK_SHUTDOWN_TIMEOUT_SECONDS = 2.0
_API_KEY_PROBE_TIMEOUT_SECONDS = 10.0

_PROVIDER_SECRET_FIELD: dict[ApiKeyProvider, str] = {
    "gemini": "gemini_api_key",
    "openrouter": "openrouter_api_key",
    "openai": "openai_api_key",
}
_PROVIDER_DISPLAY_NAMES: dict[ApiKeyProvider, str] = {
    "gemini": "Google Gemini",
    "openrouter": "OpenRouter",
    "openai": "OpenAI",
}


async def _probe_provider_api_key(
    provider: ApiKeyProvider,
    api_key: str,
    *,
    base_url: str | None = None,
) -> tuple[bool, float, str]:
    """Run a lightweight zero-token read-only connectivity check for ``provider``.

    API keys are always transmitted via HTTP headers (never URL query strings)
    and redacted from every returned message.
    """
    import httpx2

    started_at = time.perf_counter()
    if provider == "gemini":
        url = "https://generativelanguage.googleapis.com/v1beta/models?pageSize=1"
        headers = {"x-goog-api-key": api_key}
    elif provider == "openrouter":
        url = "https://openrouter.ai/api/v1/auth/key"
        headers = {"Authorization": f"Bearer {api_key}"}
    elif provider == "openai":
        normalized_base_url = (
            normalize_openai_base_url(base_url) or DEFAULT_OPENAI_BASE_URL
        )
        url = f"{normalized_base_url}/models"
        headers = {"Authorization": f"Bearer {api_key}"}
    else:
        raise ValueError(f"Unsupported provider: {provider!r}.")

    display_name = _PROVIDER_DISPLAY_NAMES[provider]
    timeout = httpx2.Timeout(_API_KEY_PROBE_TIMEOUT_SECONDS)

    try:
        async with httpx2.AsyncClient(timeout=timeout) as http_client:
            response = await http_client.get(url, headers=headers)
    except httpx2.TimeoutException:
        elapsed = max(0.0, time.perf_counter() - started_at)
        return False, elapsed, f"{display_name} 连接超时，请检查本机网络或代理设置。"
    except Exception as error:
        elapsed = max(0.0, time.perf_counter() - started_at)
        safe_detail = str(error).replace(api_key, "[REDACTED]")
        return False, elapsed, f"{display_name} 连接失败：{safe_detail}"

    elapsed = max(0.0, time.perf_counter() - started_at)
    if response.status_code == 200:
        detail = f"{display_name} 连接成功，密钥验证通过。"
        if provider == "openrouter":
            try:
                body = response.json()
                key_data = body.get("data") if isinstance(body, dict) else None
                if isinstance(key_data, dict):
                    label = str(key_data.get("label") or "").strip()
                    if label:
                        detail = f"{display_name} 连接成功（{label}）。"
            except Exception:
                pass
        return True, elapsed, detail

    if response.status_code in (401, 403):
        return (
            False,
            elapsed,
            f"{display_name} 拒绝了该 API Key（HTTP {response.status_code}），请检查是否复制完整或已失效。",
        )

    if response.status_code == 429:
        return (
            True,
            elapsed,
            f"{display_name} 密钥有效，但当前触发了限流（HTTP 429）。",
        )

    raw_snippet = response.text.strip().replace(api_key, "[REDACTED]")
    if len(raw_snippet) > 160:
        raw_snippet = raw_snippet[:157] + "..."
    return (
        False,
        elapsed,
        f"{display_name} 返回异常状态 HTTP {response.status_code}"
        + (f"：{raw_snippet}" if raw_snippet else "。"),
    )


class SessionConflictError(Exception):
    """Raised when an operation conflicts with the current session lifecycle state."""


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
        updates["fast_model_spec"] = None
        updates["medium_model_spec"] = None
        updates["strong_model_spec"] = None
        updates["utility_model_spec"] = None

    if request_body.fast_model:
        updates["fast_model_spec"] = None
    if request_body.utility_model:
        updates["utility_model_spec"] = None
    if request_body.medium_model:
        updates["medium_model_spec"] = None
    if request_body.strong_model:
        updates["strong_model_spec"] = None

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


def _put_tts_event_nowait(
    event_queue: asyncio.Queue[SessionEvent | None],
    item: SessionEvent | None,
) -> None:
    """Push one ``SessionEvent`` onto a bounded TTS queue without blocking."""
    try:
        event_queue.put_nowait(item)
        return
    except asyncio.QueueFull:
        pass

    try:
        dropped = event_queue.get_nowait()
        if dropped is None:
            with contextlib.suppress(asyncio.QueueFull):
                event_queue.put_nowait(None)
            return
    except asyncio.QueueEmpty:
        pass

    with contextlib.suppress(asyncio.QueueFull):
        event_queue.put_nowait(item)


async def _consume_event_queue(
    event_queue: asyncio.Queue[SessionEvent | None],
) -> AsyncIterator[SessionEvent]:
    """Yield ``SessionEvent`` items from ``event_queue`` until a ``None`` sentinel arrives."""
    while True:
        item = await event_queue.get()
        if item is None:
            break
        yield item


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
    target_hwnd: int | None = None
    speech_consumer: Any | None = None
    tts_enabled: bool = False
    tts_status_reason: str = "idle"
    external_tts_queue: asyncio.Queue[SessionEvent | None] | None = None
    session_recorder: SessionRecorder | None = None
    event_pump_task: asyncio.Task[None] | None = None
    tts_task: asyncio.Task[None] | None = None
    final_snapshot_payload: dict[str, Any] | None = None
    question_texts_by_id: dict[int, str] = field(default_factory=dict)


def _find_reply_history_item(
    chat_history: deque[dict[str, Any]],
    reply_id: int,
) -> dict[str, Any] | None:
    """Locate the assistant chat history entry matching ``reply_id`` from newest first."""
    target_item_id = f"r-{reply_id}"
    for entry in reversed(chat_history):
        if entry.get("item_id") == target_item_id:
            return entry
    return None


def _upsert_tool_activity_history(
    chat_history: deque[dict[str, Any]],
    *,
    reply_id: int,
    activity_payload: dict[str, Any],
) -> None:
    """Attach or update one ``tool_activity`` record on the matching assistant item."""
    entry = _find_reply_history_item(chat_history, reply_id)
    if entry is None:
        return
    activities = entry.setdefault("tool_activities", [])
    activity_record = {
        "call_id": activity_payload["call_id"],
        "tool_name": activity_payload["tool_name"],
        "status": activity_payload["status"],
        "sub_step": activity_payload.get("sub_step"),
        "arguments_summary": activity_payload["arguments_summary"],
        "result_summary": activity_payload["result_summary"],
        "latency_seconds": activity_payload["latency_seconds"],
    }
    for index, existing in enumerate(activities):
        if existing.get("call_id") == activity_record["call_id"]:
            activities[index] = activity_record
            return
    activities.append(activity_record)


def _upsert_overlay_scene_history(
    chat_history: deque[dict[str, Any]],
    *,
    reply_id: int,
    scene_payload: dict[str, Any],
) -> None:
    """Attach or replace the structured ``overlay_scene`` payload on an assistant item."""
    entry = _find_reply_history_item(chat_history, reply_id)
    if entry is None:
        return
    entry["overlay_scene"] = dict(scene_payload)


def _record_chat_history_event(
    chat_history: deque[dict[str, Any]],
    event: SessionEvent,
    outbound: OutboundSSEEvent,
) -> None:
    """Update the controller's bounded UI chat history from one ``SessionEvent``."""
    envelope = outbound.to_dict()
    timestamp_epoch = envelope["timestamp_epoch"]
    timestamp_iso = envelope["timestamp_iso"]

    if isinstance(event, UserQuestionEvent):
        chat_history.append(
            {
                "item_id": f"q-{event.question_id}",
                "kind": "user",
                "question_id": event.question_id,
                "text": event.text,
                "tier": event.tier,
                "frame_sequence": event.frame_sequence,
                "input_source": event.input_source,
                "timestamp_epoch": timestamp_epoch,
                "timestamp_iso": timestamp_iso,
            }
        )
        return

    if isinstance(event, ReplyStartedEvent):
        chat_history.append(
            {
                "item_id": f"r-{event.reply_id}",
                "kind": "assistant",
                "reply_id": event.reply_id,
                "origin": event.origin.value,
                "question_id": event.question_id,
                "route": event.route.value,
                "tier": event.tier,
                "frame_sequence": event.frame_sequence,
                "text": "",
                "status": "streaming",
                "model": None,
                "used_video_escalation": event.used_video_escalation,
                "scene_to_first_text_seconds": None,
                "llm_total_seconds": None,
                "tool_activities": [],
                "overlay_scene": None,
                "timestamp_epoch": timestamp_epoch,
                "timestamp_iso": timestamp_iso,
            }
        )
        return

    if isinstance(event, ReplyTextDeltaEvent):
        entry = _find_reply_history_item(chat_history, event.reply_id)
        if entry is not None:
            entry["text"] = f"{entry.get('text', '')}{event.text}"
        return

    if isinstance(event, ReplyCompletedEvent):
        entry = _find_reply_history_item(chat_history, event.reply_id)
        payload = envelope["payload"]
        if entry is not None:
            entry["status"] = "completed"
            entry["text"] = event.result.text
            entry["model"] = event.result.model
            entry["scene_to_first_text_seconds"] = payload[
                "scene_to_first_text_seconds"
            ]
            entry["llm_total_seconds"] = payload["llm_total_seconds"]
        return

    if isinstance(event, ReplyCancelledEvent):
        entry = _find_reply_history_item(chat_history, event.reply_id)
        if entry is not None:
            entry["status"] = "cancelled"
            entry["text"] = event.partial_text


def _clone_chat_history(
    chat_history: deque[dict[str, Any]],
) -> tuple[dict[str, Any], ...]:
    """Return a shallow JSON-safe snapshot copy of ``chat_history`` entries."""
    cloned: list[dict[str, Any]] = []
    for entry in chat_history:
        copied = dict(entry)
        if "tool_activities" in copied and isinstance(copied["tool_activities"], list):
            copied["tool_activities"] = [
                dict(activity) for activity in copied["tool_activities"]
            ]
        if isinstance(copied.get("overlay_scene"), dict):
            copied["overlay_scene"] = dict(copied["overlay_scene"])
        cloned.append(copied)
    return tuple(cloned)


class _ControllerAgentRuntimePort:
    """``AgentRuntimePort`` adapter exposing controller and active watch capabilities to tools."""

    def __init__(self, controller: SessionController) -> None:
        self._controller = controller

    @property
    def games_directory(self) -> Path:
        return self._controller._resolved_games_directory()

    @property
    def model_engine(self) -> Engine | None:
        run = self._controller._active_run
        if run is None or not self._controller.is_active:
            return None
        return run.session.model_engine

    def get_status_and_state(self) -> dict[str, Any]:
        return self._controller.snapshot_payload()

    def read_latest_session_log_summary(
        self,
        *,
        game_slug: str | None = None,
    ) -> dict[str, Any] | None:
        run = self._controller._active_run
        if run is not None and run.session_recorder is not None:
            with contextlib.suppress(Exception):
                run.session_recorder.flush()
        from app.agent.tools import summarize_latest_session_log

        return summarize_latest_session_log(
            self._controller._resolved_sessions_log_directory(),
            game_slug=game_slug,
        )

    async def start_watch(
        self,
        *,
        window_name: str,
        game_name: str | None = None,
        pacing: str = "auto",
    ) -> dict[str, Any]:
        normalized_pacing: Literal["auto", "fast", "balanced", "strategy"] = (
            pacing
            if pacing in ("auto", "fast", "balanced", "strategy")
            else "auto"
        )
        start_request = SessionStartRequest(
            window_name=window_name,
            game_name=game_name,
            pacing=normalized_pacing,
        )
        snapshot = await self._controller.start(start_request)
        self._controller._guard_active_run_if_agent_turn_in_progress()
        return snapshot

    async def stop_watch(self) -> dict[str, Any]:
        return await self._controller.stop(reason="agent_stop")

    async def pause_watch(self) -> dict[str, Any]:
        return await self._controller.pause()

    async def resume_watch(self) -> dict[str, Any]:
        return await self._controller.resume()

    async def set_mute(self, *, muted: bool) -> dict[str, Any]:
        return await self._controller.mute(muted=muted)

    def get_live_frame_jpeg(self) -> bytes | None:
        run = self._controller._active_run
        if run is None or not self._controller.is_active:
            return None
        try:
            frame = run.session.capture_source.latest_frame()
        except CaptureError:
            return None
        if frame is None:
            return None
        return encode_jpeg(
            frame.image_bgr,
            max_side=max(
                run.session.config.jpeg_max_side,
                DEFAULT_AGENT_VISION_MAX_SIDE,
            ),
            quality=max(
                run.session.config.jpeg_quality,
                DEFAULT_AGENT_VISION_JPEG_QUALITY,
            ),
        )

    def get_live_frame_bgr(self) -> Any | None:
        run = self._controller._active_run
        if run is None or not self._controller.is_active:
            return None
        try:
            frame = run.session.capture_source.latest_frame()
        except CaptureError:
            return None
        return frame.image_bgr if frame is not None else None

    async def get_recent_mp4(self, *, duration_seconds: float = 8.0) -> bytes | None:
        run = self._controller._active_run
        if run is None or not self._controller.is_active:
            return None
        try:
            clip = await run.session.capture_source.recent_mp4(duration_seconds)
        except (CaptureError, NotImplementedError):
            return None
        if clip.frame_count < 1 or not clip.mp4_bytes:
            return None
        return clip.mp4_bytes

    async def bootstrap_match(self, *, force: bool = True) -> dict[str, Any]:
        run = self._controller._active_run
        if run is None or not self._controller.is_active:
            return {
                "ok": False,
                "reason": "no_active_session",
                "message": "当前没有运行中的观战会话，请先连接游戏窗口。",
            }
        result = await run.session.bootstrap_match(force=force)
        if result is None:
            return {
                "ok": False,
                "reason": "bootstrap_failed",
                "message": "开局建档未能完成，请稍后重试。",
            }
        return {
            "ok": True,
            "model": result.model,
            "match_phase": result.match_phase,
            "is_final_in_game_roster": result.is_final_in_game_roster,
            "latency_seconds": round(result.latency_seconds, 3),
            "summary_note": result.summary_note,
            "anchored_fields": [
                {
                    "field_name": field_item.field_name,
                    "label": field_item.label,
                    "value": field_item.value,
                    "confidence": round(field_item.confidence, 3),
                }
                for field_item in result.anchored_fields
            ],
        }

    def reload_active_profile(
        self,
        *,
        game_slug: str | None = None,
    ) -> dict[str, Any]:
        run = self._controller._active_run
        if run is None or not self._controller.is_active:
            return {"reloaded": False, "game_slug": game_slug}
        if game_slug and slugify_game_name(game_slug) != run.session.profile.game_slug:
            return {
                "reloaded": False,
                "game_slug": run.session.profile.game_slug,
            }
        updated_profile = run.session.reload_profile()
        return {
            "reloaded": True,
            "game_slug": updated_profile.game_slug,
            "has_custom_wiki": updated_profile.has_custom_wiki,
            "hud_regions_count": len(updated_profile.hud_regions),
        }

    async def present_overlay_scene(
        self,
        scene_input: Any,
    ) -> dict[str, Any]:
        return await self._controller._present_overlay_scene_from_agent(scene_input)

    def report_tool_sub_step(
        self,
        *,
        tool_name: str,
        sub_step: str,
        detail: str = "",
    ) -> None:
        self._controller._emit_active_tool_sub_step(
            tool_name=tool_name,
            sub_step=sub_step,
            detail=detail,
        )


class SessionController:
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
        self._conversation_turns: deque[Turn] = deque(
            maxlen=DEFAULT_CONVERSATION_TURNS_MAX
        )

        # Outer-agent turn tracking & cancellation fencing.
        self._runtime_port = _ControllerAgentRuntimePort(self)
        self._active_agent_task: asyncio.Task[tuple[ReplyResult | None, list[dict[str, Any]]]] | None = None
        self._active_agent_reply_id: int | None = None
        self._active_agent_question_id: int | None = None
        self._active_agent_needs_fine_grounding = False
        self._active_agent_route_decision: Any | None = None
        self._active_tool_calls: list[dict[str, Any]] = []
        self._cancelled_agent_reply_ids: set[int] = set()
        self._guarded_external_sessions: set[WatchSession] = set()
        self._cached_idle_decision_engine: Engine | None = None
        self._cached_idle_decision_cache_key: tuple[str, str] | None = None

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

        try:
            speech_consumer = self._tts_consumer_factory(
                settings,
                on_error=on_idle_tts_error,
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

    async def _cancel_active_agent_turn(self) -> bool:
        """Cancel any in-flight outer agent stream without cancelling the current task."""
        agent_task = self._active_agent_task
        reply_id = self._active_agent_reply_id
        if (
            agent_task is None
            or agent_task.done()
            or reply_id is None
            or asyncio.current_task() is agent_task
        ):
            return False

        self._cancelled_agent_reply_ids.add(reply_id)
        agent_task.cancel()
        try:
            await agent_task
        except asyncio.CancelledError:
            if agent_task.cancelled():
                return True
            self._cancelled_agent_reply_ids.discard(reply_id)
            raise
        except Exception:
            self._cancelled_agent_reply_ids.discard(reply_id)
            return False

        self._cancelled_agent_reply_ids.discard(reply_id)
        return False

    async def _cancel_active_reply_and_tts(
        self,
        *,
        reason: str = "user_cancel",
    ) -> tuple[bool, bool]:
        """Cancel active agent turn, watch reply, and all TTS without stopping mic recording."""
        agent_cancelled = await self._cancel_active_agent_turn()

        run = self._active_run
        session_cancelled = False
        if run is not None and run.session.status in (
            SessionStatus.RUNNING,
            SessionStatus.PAUSED,
        ):
            session_cancelled = await run.session.cancel_reply()

        tts_interrupted = await self._interrupt_all_tts(reason=reason)
        return bool(agent_cancelled or session_cancelled), bool(tts_interrupted)

    async def cancel(self, *, from_hotkey: bool = False) -> dict[str, bool]:
        """Unified interrupt cancelling voice capture/STT, watch reply, outer agent, and TTS."""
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
        self._broadcast_event(
            "overlay_dismiss",
            {"reason": "hotkey_cancel" if from_hotkey else "user_cancel"},
        )
        if from_hotkey:
            self._play_voice_cue("hotkey_ack")
        return {
            "reply_cancelled": reply_cancelled,
            "tts_interrupted": tts_interrupted,
            "voice_cancelled": voice_cancelled,
        }

    async def _run_direct_session_ask(
        self,
        *,
        question_text: str,
        tier: Literal["fast", "medium", "strong"],
        input_source: VoiceInputSource = "text",
    ) -> dict[str, Any]:
        """Delegate a direct screenshot-grounded question onto the active ``WatchSession``."""
        run = self._active_run
        if run is None or run.session.status not in (
            SessionStatus.RUNNING,
            SessionStatus.PAUSED,
        ):
            raise SessionConflictError(
                "No active watch session. Start watching a game window before asking."
            )

        await self._cancel_active_agent_turn()
        if run.speech_consumer is not None:
            await run.speech_consumer.interrupt(reason="user_ask")

        try:
            outcome = await run.session.ask(
                question_text,
                tier=tier,
                input_source=input_source,
            )
        except RuntimeError as error:
            raise SessionConflictError(str(error)) from None
        except CaptureError as error:
            raise CaptureError(_redact_secrets(str(error), run.settings)) from None
        except ValueError as error:
            raise ValueError(_redact_secrets(str(error), run.settings)) from None
        except EngineError as error:
            raise EngineError(_redact_secrets(str(error), run.settings)) from None
        except TimeoutError as error:
            redacted = _redact_secrets(
                str(error) or "Model request timed out while answering question.",
                run.settings,
            )
            raise TimeoutError(redacted) from None

        # Yield once so _pump_session_events drains final reply events into
        # controller chat_history and SSE subscriber queues before returning.
        await asyncio.sleep(0)

        if not outcome.cancelled and outcome.result is not None and outcome.result.text.strip():
            with contextlib.suppress(Exception):
                from app.overlay import (
                    IconAssetResolver,
                    build_deterministic_overlay_scene_for_direct_ask,
                )

                resolver = IconAssetResolver(
                    games_directory=self._resolved_games_directory()
                )
                direct_scene = await build_deterministic_overlay_scene_for_direct_ask(
                    reply_id=outcome.reply_id,
                    question_id=outcome.question_id,
                    game_slug=run.session.profile.game_slug,
                    question_text=question_text,
                    reply_text=outcome.result.text,
                    resolver=resolver,
                    language=run.settings.app_language,
                    allow_network=False,
                )
                if direct_scene is not None:
                    self.emit_overlay_scene(direct_scene)

        return {
            "question_id": outcome.question_id,
            "reply_id": outcome.reply_id,
            "frame_sequence": outcome.frame_sequence,
            "tier": outcome.tier,
            "cancelled": outcome.cancelled,
            "text": outcome.result.text if outcome.result is not None else "",
            "model": outcome.result.model if outcome.result is not None else None,
        }

    async def ask(self, request_body: SessionAskRequest) -> dict[str, Any]:
        """Preempt any ongoing reply/TTS and answer a user question with the live frame."""
        return await self._run_direct_session_ask(
            question_text=request_body.text,
            tier=request_body.tier,
        )

    def _build_agent_instructions(
        self,
        *,
        game_name_hint: str | None,
        speak_tts: bool = True,
        language: AppLanguage = "zh-CN",
        persona_prompt: str | None = None,
    ) -> str:
        from app.agent.tools import get_outer_agent_system_prompt

        is_english = language == "en"
        sections: list[str] = [get_outer_agent_system_prompt(language)]
        cleaned_persona = (
            persona_prompt.strip()
            if isinstance(persona_prompt, str) and persona_prompt.strip()
            else None
        )
        if cleaned_persona:
            if is_english:
                sections.append(
                    "## Player's Custom Personality & Speaking Tone (High Priority)\n"
                    f"Adopt this persona and speaking style naturally in every reply: {cleaned_persona}\n"
                    "Stay crisp and human-sounding, and still stick strictly to verified facts and tool results."
                )
            else:
                sections.append(
                    "## 玩家自定义性格与说话语气（高优先级）\n"
                    f"请自然地用以下性格和口吻组织台词与措辞：{cleaned_persona}\n"
                    "同时保持真人短口语、不啰嗦，依然严格基于真实画面和工具结果回答。"
                )
        if speak_tts and not self._preferred_muted:
            if is_english:
                sections.append(
                    "## Voice Playback Style Hint\n"
                    "This reply will be spoken aloud via real-time English TTS: keep answers short and direct like real voice chat "
                    "(lead with the core answer in 1–2 crisp sentences unless asked for a detailed list), "
                    "and avoid reciting file extensions (.md/.json), snake_case identifiers, table pipes, or raw code tokens."
                )
            else:
                sections.append(
                    "## 语音播报风格提示\n"
                    "本条回复会同步进行实时中文语音朗读：像真实开黑语音一样简短直给（除非玩家要求展开，默认 1–2 句直说结论与理由），"
                    "不要铺垫套话，也不要念路径扩展名（.md/.json）、下划线标识符、表格竖线或裸代码符号。"
                )
        run = self._active_run
        if run is not None and self.is_active:
            session_snapshot = run.session.snapshot()
            if is_english:
                sections.append(
                    "## Current Runtime Context\n"
                    f"- Watch status: `{session_snapshot.status.value}` (window: `{run.target_label}`, game: `{session_snapshot.game_slug}`)\n"
                    f"- Match roster anchor bootstrap: `{'completed' if session_snapshot.bootstrap_completed else 'pending'}`\n"
                    "- The latest live game frame is attached to this turn (you can also call `inspect_live_game_media` for a fresh frame or recent clip).\n\n"
                    f"{session_snapshot.context_markdown.strip()}"
                )
            else:
                sections.append(
                    "## 当前运行时上下文\n"
                    f"- 观战状态：`{session_snapshot.status.value}`（窗口：`{run.target_label}`，游戏：`{session_snapshot.game_slug}`）\n"
                    f"- 开局阵容锚点锁死：`{'已完成' if session_snapshot.bootstrap_completed else '尚未完成'}`\n"
                    f"- 实时画面帧已随本轮消息附上（如有需要可再调用 `inspect_live_game_media` 看最新单帧或回看最近录屏）。\n\n"
                    f"{session_snapshot.context_markdown.strip()}"
                )
        else:
            if is_english:
                hint_line = (
                    f"- Player-mentioned / active game hint: `{game_name_hint}`\n"
                    if game_name_hint
                    else ""
                )
                sections.append(
                    "## Current Runtime Context\n"
                    "- Watch status: `idle` (no game window connected yet; currently in always-on chat / pre-match prep / post-match review mode).\n"
                    f"{hint_line}"
                    "- Before starting watch mode, always confirm an explicit game window title provided by the player before calling `control_watch_session(action=\"start\")`."
                )
            else:
                hint_line = (
                    f"- 玩家提及/当前倾向的游戏：`{game_name_hint}`\n"
                    if game_name_hint
                    else ""
                )
                sections.append(
                    "## 当前运行时上下文\n"
                    "- 观战状态：`idle`（当前未连接游戏窗口，处于全时段自由聊天/开局前准备/赛后复盘模式）。\n"
                    f"{hint_line}"
                    "- 如需启动观战，必须先确认玩家明确提供的游戏窗口标题，再调用 `control_watch_session(action=\"start\")`。"
                )
        return "\n\n".join(sections)

    async def _capture_optional_agent_frame(
        self,
    ) -> tuple[tuple[bytes, ...], int | None]:
        """Capture a fresh JPEG frame off-thread when a watch session is active."""
        run = self._active_run
        if run is None or not self.is_active:
            return (), None
        try:
            frame = run.session.capture_source.latest_frame()
        except CaptureError:
            return (), None
        if frame is None:
            return (), None
        try:
            jpeg_bytes = await asyncio.to_thread(
                encode_jpeg,
                frame.image_bgr,
                max_side=max(
                    run.session.config.jpeg_max_side,
                    DEFAULT_AGENT_VISION_MAX_SIDE,
                ),
                quality=max(
                    run.session.config.jpeg_quality,
                    DEFAULT_AGENT_VISION_JPEG_QUALITY,
                ),
            )
        except (RuntimeError, ValueError):
            return (), None
        return (jpeg_bytes,), frame.sequence

    def _emit_controller_session_event(
        self,
        event: SessionEvent,
        *,
        settings: Settings | None = None,
    ) -> OutboundSSEEvent:
        """Broadcast one controller-originated ``SessionEvent`` and update ``chat_history``."""
        run = self._active_run
        if run is not None and run.session_recorder is not None:
            with contextlib.suppress(Exception):
                run.session_recorder.record_event(
                    event,
                    match_state_snapshot=run.session.match_state.to_dict(),
                )
        outbound = build_outbound_event_from_session_event(
            event,
            event_id=self._allocate_event_id(),
        )
        if isinstance(event, SessionErrorEvent) and settings is not None:
            redacted = _redact_secrets(outbound.payload["message"], settings)
            if redacted != outbound.payload["message"]:
                outbound = OutboundSSEEvent(
                    event_id=outbound.event_id,
                    event_type=outbound.event_type,
                    timestamp_epoch=outbound.timestamp_epoch,
                    payload={**outbound.payload, "message": redacted},
                )
        _record_chat_history_event(self._chat_history, event, outbound)
        return self._broadcast_outbound(outbound)

    def _format_overlay_spatial_memory_footnote(
        self,
        reply_id: int,
    ) -> str:
        """Build a compact internal coordinate summary for multi-turn overlay corrections.

        Because ``windows-capture`` captures only the game window and not our
        external transparent Overlay window, recording emitted coordinates in
        internal ``Turn`` history lets follow-up corrections ("标错了，往右一格")
        avoid repeating the wrong tile without polluting visible chat text or TTS.
        """
        history_entry = _find_reply_history_item(self._chat_history, reply_id)
        if history_entry is None:
            return ""
        scene_payload = history_entry.get("overlay_scene")
        if not isinstance(scene_payload, dict):
            return ""

        parts: list[str] = []
        raw_annotations = scene_payload.get("annotations")
        if isinstance(raw_annotations, list):
            for annotation in raw_annotations[:6]:
                if not isinstance(annotation, dict):
                    continue
                label = str(annotation.get("label") or "").strip()
                box_2d = annotation.get("box_2d")
                if label and isinstance(box_2d, (list, tuple)) and len(box_2d) == 4:
                    parts.append(f"{label}@{list(box_2d)}")
        raw_paths = scene_payload.get("paths")
        if isinstance(raw_paths, list):
            for path_entry in raw_paths[:4]:
                if not isinstance(path_entry, dict):
                    continue
                label = str(path_entry.get("label") or "route").strip()
                points = path_entry.get("points")
                if isinstance(points, list) and len(points) >= 2:
                    parts.append(f"path:{label}({len(points)}pts)")
        raw_text_overlays = scene_payload.get("text_overlays")
        if isinstance(raw_text_overlays, list):
            for text_entry in raw_text_overlays[:4]:
                if not isinstance(text_entry, dict):
                    continue
                box_2d = text_entry.get("box_2d")
                if isinstance(box_2d, (list, tuple)) and len(box_2d) == 4:
                    parts.append(f"text@{list(box_2d)}")
        raw_zones = scene_payload.get("zones")
        if isinstance(raw_zones, list):
            for zone_entry in raw_zones[:4]:
                if not isinstance(zone_entry, dict):
                    continue
                label = str(zone_entry.get("label") or "zone").strip()
                box_2d = zone_entry.get("box_2d")
                if isinstance(box_2d, (list, tuple)) and len(box_2d) == 4:
                    parts.append(f"zone:{label}@{list(box_2d)}")

        if not parts:
            return ""
        return f"\n[上次 Overlay 标注坐标: {', '.join(parts)}]"

    async def _close_cached_idle_decision_engine(self) -> None:
        engine = self._cached_idle_decision_engine
        self._cached_idle_decision_engine = None
        self._cached_idle_decision_cache_key = None
        if engine is not None:
            with contextlib.suppress(Exception):
                await engine.aclose()

    async def _resolve_agent_decision_callable(
        self,
        settings: Settings,
    ) -> Callable[..., Awaitable[Any]] | None:
        """Return a ``decide`` callable for the outer-agent entrance router if available."""
        run = self._active_run
        if run is not None and self.is_active:
            decide_method = getattr(run.session.model_engine, "decide", None)
            if callable(decide_method):
                return decide_method
            return None

        # Keep offline unit tests injecting fake engine_factory lambdas network-free.
        if self._engine_factory is not create_engine:
            return None

        from app.engines.routing import has_configured_api_key, resolve_effective_model_routes

        routes = resolve_effective_model_routes(settings)
        if routes.decision.disabled or routes.decision.provider is None:
            return None
        if not has_configured_api_key(settings, routes.decision.provider):
            return None

        cache_key = (
            routes.decision.spec,
            settings.gemini_api_key.get_secret_value()
            if settings.gemini_api_key is not None and routes.decision.provider == "gemini"
            else settings.openrouter_api_key.get_secret_value()
            if settings.openrouter_api_key is not None and routes.decision.provider == "openrouter"
            else "",
        )
        if (
            self._cached_idle_decision_engine is not None
            and self._cached_idle_decision_cache_key == cache_key
        ):
            decide_method = getattr(self._cached_idle_decision_engine, "decide", None)
            return decide_method if callable(decide_method) else None

        await self._close_cached_idle_decision_engine()
        try:
            idle_engine = self._engine_factory(settings)
        except Exception:
            return None
        self._cached_idle_decision_engine = idle_engine
        self._cached_idle_decision_cache_key = cache_key
        decide_method = getattr(idle_engine, "decide", None)
        return decide_method if callable(decide_method) else None

    def _emit_active_tool_sub_step(
        self,
        *,
        tool_name: str,
        sub_step: str,
        detail: str = "",
    ) -> None:
        """Broadcast a deduplicated intermediate ``tool_activity(status='progress')`` update."""
        reply_id = self._active_agent_reply_id
        if reply_id is None or reply_id in self._cancelled_agent_reply_ids:
            return
        cleaned_sub_step = sub_step.strip()
        if not cleaned_sub_step:
            return

        matched_call: dict[str, Any] | None = None
        for candidate in reversed(self._active_tool_calls):
            if candidate.get("tool_name") == tool_name:
                matched_call = candidate
                break
        if matched_call is None and self._active_tool_calls:
            matched_call = self._active_tool_calls[-1]
        if matched_call is None:
            return

        if (
            matched_call.get("last_sub_step") == cleaned_sub_step
            and matched_call.get("last_detail") == detail
        ):
            return
        matched_call["last_sub_step"] = cleaned_sub_step
        matched_call["last_detail"] = detail

        outbound_tool = build_outbound_tool_activity_event(
            event_id=self._allocate_event_id(),
            reply_id=reply_id,
            question_id=self._active_agent_question_id,
            call_id=str(matched_call["call_id"]),
            tool_name=str(matched_call["tool_name"]),
            status="progress",
            sub_step=cleaned_sub_step,
            arguments_summary=str(matched_call.get("arguments_summary") or ""),
            result_summary=detail.strip() or None,
        )
        _upsert_tool_activity_history(
            self._chat_history,
            reply_id=reply_id,
            activity_payload=outbound_tool.payload,
        )
        active_recorder_run = self._active_run
        if (
            active_recorder_run is not None
            and active_recorder_run.session_recorder is not None
        ):
            with contextlib.suppress(Exception):
                active_recorder_run.session_recorder.record_tool_activity(
                    reply_id, outbound_tool.payload
                )
        self._broadcast_outbound(outbound_tool)

    def emit_overlay_scene(
        self,
        scene: Any,
    ) -> OutboundSSEEvent | None:
        """Validate, store in history, and broadcast one ``overlay_scene`` SSE event."""
        scene_payload = build_overlay_scene_payload(scene)
        reply_id = int(scene_payload["reply_id"])
        if reply_id in self._cancelled_agent_reply_ids:
            return None
        history_entry = _find_reply_history_item(self._chat_history, reply_id)
        if history_entry is not None and history_entry.get("status") == "cancelled":
            return None
        _upsert_overlay_scene_history(
            self._chat_history,
            reply_id=reply_id,
            scene_payload=scene_payload,
        )
        run = self._active_run
        if run is not None and run.session_recorder is not None:
            with contextlib.suppress(Exception):
                run.session_recorder.record_overlay_scene(reply_id, scene_payload)
        outbound = build_outbound_overlay_scene_event(
            event_id=self._allocate_event_id(),
            scene=scene_payload,
        )
        return self._broadcast_outbound(outbound)

    async def _present_overlay_scene_from_agent(
        self,
        scene_input: Any,
    ) -> dict[str, Any]:
        """Hydrate icons / optional auto-located boxes and broadcast an ``overlay_scene``."""
        from app.overlay import (
            IconAssetResolver,
            OverlayScenePayload,
            extract_grounded_boxes_with_engine,
            refine_small_annotations_with_zoom,
        )

        reply_id = self._active_agent_reply_id
        if reply_id is None:
            return {
                "ok": False,
                "reason": "no_active_reply",
            }

        question_id = self._active_agent_question_id
        raw_input = dict(scene_input) if isinstance(scene_input, dict) else {}
        card_payload = raw_input.get("card")
        annotations_list = list(raw_input.get("annotations") or [])
        paths_list = list(raw_input.get("paths") or [])
        text_overlays_list = list(raw_input.get("text_overlays") or [])
        zones_list = list(raw_input.get("zones") or [])
        auto_locate_targets = list(raw_input.get("auto_locate_targets") or [])
        spoken_summary = raw_input.get("spoken_summary")

        run = self._active_run
        live_frame_bgr: Any | None = None
        game_slug: str | None = None
        settings = self._load_settings_safely()
        if run is not None and self.is_active:
            game_slug = run.session.profile.game_slug
            try:
                frame = run.session.capture_source.latest_frame()
                live_frame_bgr = frame.image_bgr if frame is not None else None
            except CaptureError:
                live_frame_bgr = None

        grounding_tier: Literal["medium", "strong"] = (
            "strong" if self._active_agent_needs_fine_grounding else "medium"
        )
        app_language: AppLanguage = (
            settings.app_language if settings is not None else "zh-CN"
        )
        if auto_locate_targets and live_frame_bgr is not None and run is not None:
            self._emit_active_tool_sub_step(
                tool_name="present_smart_overlay",
                sub_step="locating_targets",
                detail=", ".join(str(target) for target in auto_locate_targets[:3]),
            )
            located = await extract_grounded_boxes_with_engine(
                live_frame_bgr,
                auto_locate_targets,
                model_engine=run.session.model_engine,
                language=app_language,
                grounding_tier=grounding_tier,
                enable_zoom_refinement=True,
                on_zoom_refine=lambda target_label: self._emit_active_tool_sub_step(
                    tool_name="present_smart_overlay",
                    sub_step="zoom_refining",
                    detail=str(target_label),
                ),
            )
            annotations_list.extend(
                item.to_dict() if hasattr(item, "to_dict") else item.model_dump()
                for item in located
            )
            annotations_list = annotations_list[:6]
        elif (
            self._active_agent_needs_fine_grounding
            and annotations_list
            and live_frame_bgr is not None
            and run is not None
        ):
            self._emit_active_tool_sub_step(
                tool_name="present_smart_overlay",
                sub_step="zoom_refining",
                detail=f"{len(annotations_list)}",
            )
            annotations_list = await refine_small_annotations_with_zoom(
                live_frame_bgr,
                annotations_list,
                model_engine=run.session.model_engine,
                language=app_language,
                grounding_tier="strong",
            )

        has_any_spatial = bool(
            annotations_list or paths_list or text_overlays_list or zones_list
        )
        if card_payload is None and not has_any_spatial:
            return {
                "ok": False,
                "reason": "empty_visual_scene",
                "message": "Provide card content or at least one spatial layer (annotations, paths, text_overlays, or zones).",
            }

        scene = OverlayScenePayload.model_validate(
            {
                "reply_id": reply_id,
                "question_id": question_id,
                "game_slug": game_slug,
                "spoken_summary": spoken_summary,
                "card": card_payload,
                "annotations": annotations_list,
                "paths": paths_list,
                "text_overlays": text_overlays_list,
                "zones": zones_list,
            }
        )
        self._emit_active_tool_sub_step(
            tool_name="present_smart_overlay",
            sub_step="hydrating_overlay",
            detail="",
        )
        resolver = IconAssetResolver(games_directory=self._resolved_games_directory())
        hydrated = await resolver.hydrate_overlay_scene(
            scene,
            live_frame_bgr=live_frame_bgr,
            game_slug=game_slug,
            allow_network=False,
        )
        outbound = self.emit_overlay_scene(hydrated)
        return {
            "ok": outbound is not None,
            "reply_id": reply_id,
            "card_type": hydrated.card.card_type if hydrated.card is not None else None,
            "annotations_count": len(hydrated.annotations),
            "paths_count": len(hydrated.paths),
            "text_overlays_count": len(hydrated.text_overlays),
            "zones_count": len(hydrated.zones),
            "resolved_annotations": [
                {
                    "annotation_id": item.annotation_id,
                    "label": item.label,
                    "box_2d": list(item.box_2d),
                }
                for item in hydrated.annotations
            ],
        }

    async def _emit_agent_tts_event(
        self,
        event: SessionEvent,
        *,
        speak_tts: bool,
        settings: Settings,
        started_event: ReplyStartedEvent,
        started_tts_targets: set[int],
    ) -> None:
        """Forward outer-agent reply events to active-session TTS or lazy idle TTS."""
        if not speak_tts or self._preferred_muted:
            return

        run = self._active_run
        if (
            run is not None
            and run.tts_enabled
            and run.external_tts_queue is not None
            and run.speech_consumer is not None
        ):
            target_queue = run.external_tts_queue
            target_id = id(target_queue)
            if target_id not in started_tts_targets and not isinstance(
                event, ReplyStartedEvent
            ):
                _put_tts_event_nowait(target_queue, started_event)
            started_tts_targets.add(target_id)
            _put_tts_event_nowait(target_queue, event)
            return

        if run is None:
            idle_consumer = await self._ensure_idle_tts_consumer(settings)
            if idle_consumer is not None and self._idle_tts_queue is not None:
                target_queue = self._idle_tts_queue
                target_id = id(target_queue)
                if target_id not in started_tts_targets and not isinstance(
                    event, ReplyStartedEvent
                ):
                    _put_tts_event_nowait(target_queue, started_event)
                started_tts_targets.add(target_id)
                _put_tts_event_nowait(target_queue, event)

    async def chat(
        self,
        request_body: ChatRequest,
        *,
        input_source: VoiceInputSource = "text",
    ) -> dict[str, Any]:
        """Handle always-on ``POST /api/chat`` across ``IDLE`` and active sessions."""
        if self._shutdown_called:
            raise SessionConflictError("Server is shutting down.")

        # In-game fast/medium/strong direct single-shot vision path.
        if self.is_active and request_body.mode in ("fast", "medium", "strong"):
            ask_result = await self._run_direct_session_ask(
                question_text=request_body.text,
                tier=request_body.mode,
                input_source=input_source,
            )
            return {
                "question_id": ask_result["question_id"],
                "reply_id": ask_result["reply_id"],
                "mode": request_body.mode,
                "origin": ReplyOrigin.USER_ASK.value,
                "frame_sequence": ask_result["frame_sequence"],
                "cancelled": ask_result["cancelled"],
                "text": ask_result["text"],
                "model": ask_result["model"],
                "tool_activities": [],
            }

        # Outer LangChain Agent path (IDLE or in-game mode="agent").
        await self._cancel_active_agent_turn()
        active_run = self._active_run
        if active_run is not None and active_run.session.status in (
            SessionStatus.RUNNING,
            SessionStatus.PAUSED,
        ):
            await active_run.session.cancel_reply()
        await self._interrupt_all_tts(reason="agent_chat")

        async with self._agent_turn_lock:
            settings = self._settings_loader()
            guarded_sessions = self._guarded_external_sessions
            guarded_sessions.clear()

            current_run = self._active_run
            if current_run is not None and self.is_active:
                current_run.session.begin_external_turn()
                guarded_sessions.add(current_run.session)

            searcher: Any | None = None
            agent_backend: AgentBackend | None = None
            try:
                question_id = self._allocate_question_id()
                reply_id = self._allocate_reply_id()
                self._active_agent_reply_id = reply_id
                self._active_agent_question_id = question_id
                self._active_tool_calls.clear()

                now_epoch = time.time()
                user_event = UserQuestionEvent(
                    question_id=question_id,
                    text=request_body.text,
                    tier="agent",
                    frame_sequence=None,
                    timestamp_epoch=now_epoch,
                    input_source=input_source,
                )
                self._emit_controller_session_event(user_event, settings=settings)

                started_event = ReplyStartedEvent(
                    reply_id=reply_id,
                    route=ModelRoute.TACTICAL_ADVICE,
                    tier="agent",
                    frame_sequence=0,
                    timestamp_epoch=time.time(),
                    media_count=0,
                    used_video_escalation=False,
                    origin=ReplyOrigin.AGENT_CHAT,
                    question_id=question_id,
                )
                self._emit_controller_session_event(started_event, settings=settings)

                if current_run is not None and self.is_active:
                    self._emit_controller_session_event(
                        ReplyPhaseEvent(
                            reply_id=reply_id,
                            question_id=question_id,
                            phase="capturing_frame",
                            timestamp_epoch=time.time(),
                        ),
                        settings=settings,
                    )
                images, frame_sequence = await self._capture_optional_agent_frame()
                if frame_sequence is not None:
                    for entry in reversed(self._chat_history):
                        if entry.get("item_id") == f"q-{question_id}":
                            entry["frame_sequence"] = frame_sequence
                        elif entry.get("item_id") == f"r-{reply_id}":
                            entry["frame_sequence"] = frame_sequence

                instructions = self._build_agent_instructions(
                    game_name_hint=request_body.game_name,
                    speak_tts=request_body.speak_tts,
                    language=settings.app_language,
                    persona_prompt=settings.assistant_persona_prompt,
                )
                history_snapshot = tuple(self._conversation_turns)

                from app.agent.tools import build_agent_tools
                from app.agent.wiki import GroundedWebSearcher

                searcher = (
                    self._web_searcher_factory(settings)
                    if self._web_searcher_factory is not None
                    else GroundedWebSearcher(settings)
                )
                tools = build_agent_tools(
                    self._runtime_port,
                    settings=settings,
                    searcher=searcher,
                    engine_factory=self._engine_factory,
                    ocr_callable=self._ocr_callable,
                    reply_language=settings.app_language,
                )
                active_game_slug = (
                    current_run.session.profile.game_slug
                    if current_run is not None and self.is_active
                    else (
                        slugify_game_name(request_body.game_name)
                        if request_body.game_name
                        else None
                    )
                )
                self._emit_controller_session_event(
                    ReplyPhaseEvent(
                        reply_id=reply_id,
                        question_id=question_id,
                        phase="routing",
                        timestamp_epoch=time.time(),
                    ),
                    settings=settings,
                )
                decision_callable = await self._resolve_agent_decision_callable(
                    settings
                )
                route_decision = await route_outer_agent_request(
                    user_text=request_body.text,
                    settings=settings,
                    decision_callable=decision_callable,
                    active_game_slug=active_game_slug,
                    watch_active=bool(current_run is not None and self.is_active),
                    recent_history=history_snapshot,
                )
                route_decision_payload = route_decision.to_dict()
                self._active_agent_needs_fine_grounding = (
                    route_decision.needs_fine_grounding
                )
                self._active_agent_route_decision = route_decision_payload
                if current_run is not None and current_run.session_recorder is not None:
                    with contextlib.suppress(Exception):
                        current_run.session_recorder.record_agent_route(
                            reply_id, route_decision_payload
                        )
                agent_backend = self._agent_backend_factory(
                    settings,
                    tools=tools,
                    model_override=route_decision.resolved_model_spec,
                )

                started_tts_targets: set[int] = set()
                await self._emit_agent_tts_event(
                    started_event,
                    speak_tts=request_body.speak_tts,
                    settings=settings,
                    started_event=started_event,
                    started_tts_targets=started_tts_targets,
                )

                agent_request = AgentRunRequest(
                    instructions=instructions,
                    user_text=request_body.text,
                    history=history_snapshot,
                    images=images,
                    mime_type="image/jpeg",
                    tools=tools,
                    reply_language=settings.app_language,
                )

                async def _consume_agent_stream() -> tuple[
                    ReplyResult | None, list[dict[str, Any]]
                ]:
                    partial_chunks: list[str] = []
                    recorded_activities: list[dict[str, Any]] = []
                    completed_result: ReplyResult | None = None
                    try:
                        async for agent_event in agent_backend.stream(agent_request):
                            if isinstance(agent_event, AgentPhaseEvent):
                                self._emit_controller_session_event(
                                    ReplyPhaseEvent(
                                        reply_id=reply_id,
                                        question_id=question_id,
                                        phase=agent_event.phase,
                                        detail=agent_event.detail,
                                        timestamp_epoch=time.time(),
                                    ),
                                    settings=settings,
                                )
                            elif isinstance(agent_event, ToolActivityEvent):
                                if agent_event.status == "started":
                                    self._active_tool_calls.append(
                                        {
                                            "call_id": agent_event.call_id,
                                            "tool_name": agent_event.tool_name,
                                            "arguments_summary": agent_event.arguments_summary,
                                            "last_sub_step": None,
                                            "last_detail": "",
                                        }
                                    )
                                elif agent_event.status in ("completed", "failed"):
                                    self._active_tool_calls = [
                                        call_item
                                        for call_item in self._active_tool_calls
                                        if call_item.get("call_id") != agent_event.call_id
                                    ]
                                outbound_tool = build_outbound_tool_activity_event(
                                    event_id=self._allocate_event_id(),
                                    reply_id=reply_id,
                                    question_id=question_id,
                                    call_id=agent_event.call_id,
                                    tool_name=agent_event.tool_name,
                                    status=agent_event.status,
                                    sub_step=agent_event.sub_step,
                                    arguments_summary=agent_event.arguments_summary,
                                    result_summary=agent_event.result_summary,
                                    latency_seconds=agent_event.latency_seconds,
                                )
                                _upsert_tool_activity_history(
                                    self._chat_history,
                                    reply_id=reply_id,
                                    activity_payload=outbound_tool.payload,
                                )
                                active_recorder_run = self._active_run
                                if (
                                    active_recorder_run is not None
                                    and active_recorder_run.session_recorder is not None
                                ):
                                    with contextlib.suppress(Exception):
                                        active_recorder_run.session_recorder.record_tool_activity(
                                            reply_id, outbound_tool.payload
                                        )
                                recorded_activities.append(dict(outbound_tool.payload))
                                self._broadcast_outbound(outbound_tool)
                            elif isinstance(agent_event, TextDelta):
                                partial_chunks.append(agent_event.text)
                                delta_event = ReplyTextDeltaEvent(
                                    reply_id=reply_id,
                                    text=agent_event.text,
                                )
                                self._emit_controller_session_event(
                                    delta_event,
                                    settings=settings,
                                )
                                await self._emit_agent_tts_event(
                                    delta_event,
                                    speak_tts=request_body.speak_tts,
                                    settings=settings,
                                    started_event=started_event,
                                    started_tts_targets=started_tts_targets,
                                )
                            elif isinstance(agent_event, ReplyDone):
                                completed_result = agent_event.result
                    except asyncio.CancelledError:
                        cancelled_event = ReplyCancelledEvent(
                            reply_id=reply_id,
                            partial_text="".join(partial_chunks),
                            timestamp_epoch=time.time(),
                        )
                        self._emit_controller_session_event(
                            cancelled_event,
                            settings=settings,
                        )
                        await self._emit_agent_tts_event(
                            cancelled_event,
                            speak_tts=request_body.speak_tts,
                            settings=settings,
                            started_event=started_event,
                            started_tts_targets=started_tts_targets,
                        )
                        raise
                    except (EngineError, TimeoutError) as error:
                        cancelled_event = ReplyCancelledEvent(
                            reply_id=reply_id,
                            partial_text="".join(partial_chunks),
                            timestamp_epoch=time.time(),
                        )
                        self._emit_controller_session_event(
                            cancelled_event,
                            settings=settings,
                        )
                        await self._emit_agent_tts_event(
                            cancelled_event,
                            speak_tts=request_body.speak_tts,
                            settings=settings,
                            started_event=started_event,
                            started_tts_targets=started_tts_targets,
                        )
                        redacted_message = _redact_secrets(
                            str(error) or "Outer agent request failed.",
                            settings,
                        )
                        self._emit_controller_session_event(
                            SessionErrorEvent(
                                stage="agent_chat",
                                message=redacted_message,
                                recoverable=True,
                                timestamp_epoch=time.time(),
                            ),
                            settings=settings,
                        )
                        if isinstance(error, TimeoutError):
                            raise TimeoutError(redacted_message) from None
                        raise EngineError(redacted_message) from None

                    if completed_result is None:
                        raise EngineError(
                            "Outer agent stream ended without a final ReplyDone event."
                        )

                    completed_event = ReplyCompletedEvent(
                        reply_id=reply_id,
                        route=ModelRoute.TACTICAL_ADVICE,
                        tier="agent",
                        frame_sequence=frame_sequence or 0,
                        result=completed_result,
                        timestamp_epoch=time.time(),
                        media_count=len(images),
                        used_video_escalation=False,
                        origin=ReplyOrigin.AGENT_CHAT,
                        question_id=question_id,
                    )
                    self._emit_controller_session_event(
                        completed_event,
                        settings=settings,
                    )
                    await self._emit_agent_tts_event(
                        completed_event,
                        speak_tts=request_body.speak_tts,
                        settings=settings,
                        started_event=started_event,
                        started_tts_targets=started_tts_targets,
                    )

                    cleaned_text = completed_result.text.strip()
                    if cleaned_text:
                        spatial_memory_footnote = (
                            self._format_overlay_spatial_memory_footnote(reply_id)
                        )
                        assistant_history_text = (
                            f"{cleaned_text}{spatial_memory_footnote}"
                        )
                        self._conversation_turns.append(
                            Turn(role="user", text=request_body.text)
                        )
                        self._conversation_turns.append(
                            Turn(role="assistant", text=assistant_history_text)
                        )
                        active_after = self._active_run
                        if active_after is not None and self.is_active:
                            active_after.session.append_external_turn_pair(
                                request_body.text,
                                assistant_history_text,
                            )

                    return completed_result, recorded_activities

                agent_task = asyncio.create_task(
                    _consume_agent_stream(),
                    name=f"api-agent-chat-{reply_id}",
                )
                self._active_agent_task = agent_task
                self._active_agent_reply_id = reply_id
                self._active_agent_question_id = question_id

                was_cancelled = False
                final_result: ReplyResult | None = None
                recorded_activities: list[dict[str, Any]] = []
                try:
                    final_result, recorded_activities = await agent_task
                except asyncio.CancelledError:
                    if reply_id in self._cancelled_agent_reply_ids:
                        was_cancelled = True
                    else:
                        if not agent_task.done():
                            agent_task.cancel()
                            await asyncio.gather(agent_task, return_exceptions=True)
                        raise
                finally:
                    if self._active_agent_task is agent_task:
                        self._active_agent_task = None
                    if self._active_agent_reply_id == reply_id:
                        self._active_agent_reply_id = None
                    if self._active_agent_question_id == question_id:
                        self._active_agent_question_id = None
                    self._active_tool_calls.clear()
                    self._active_agent_needs_fine_grounding = False
                    self._active_agent_route_decision = None
                    self._cancelled_agent_reply_ids.discard(reply_id)

                # Yield twice so queued TTS events drain through forwarder tasks before returning.
                await asyncio.sleep(0)
                await asyncio.sleep(0)

                return {
                    "question_id": question_id,
                    "reply_id": reply_id,
                    "mode": "agent",
                    "origin": ReplyOrigin.AGENT_CHAT.value,
                    "frame_sequence": frame_sequence,
                    "cancelled": was_cancelled,
                    "text": final_result.text if final_result is not None else "",
                    "model": final_result.model if final_result is not None else None,
                    "agent_route": route_decision_payload,
                    "tool_activities": recorded_activities,
                }
            finally:
                for guarded_session in tuple(guarded_sessions):
                    guarded_session.end_external_turn()
                guarded_sessions.clear()
                if agent_backend is not None:
                    with contextlib.suppress(Exception):
                        await agent_backend.aclose()
                if searcher is not None and hasattr(searcher, "aclose"):
                    with contextlib.suppress(Exception):
                        await searcher.aclose()

    async def clear_chat(self) -> dict[str, Any]:
        """Clear controller-lifetime ``chat_history`` and text-only ``conversation_turns``."""
        await self._cancel_active_agent_turn()
        self._chat_history.clear()
        self._conversation_turns.clear()
        return {
            "cleared": True,
            "chat_history": [],
        }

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

    def get_settings_payload(self) -> dict[str, Any]:
        """Return the safe, secret-free App Settings Center payload."""
        if self._settings_store is not None:
            public_view = self._settings_store.build_public_view()
        else:
            # Read-only fallback for tests that inject a custom settings_loader only.
            transient_store = UserSettingsStore(
                settings_path=Path(f"__nonexistent_settings_{id(self)}__.json"),
                base_settings_factory=self._settings_loader,
            )
            public_view = transient_store.build_public_view()
        return {
            **public_view,
            "active_session_running": self.is_active,
        }

    async def update_settings(
        self,
        request_body: SettingsUpdateRequest,
    ) -> dict[str, Any]:
        """Persist sparse settings updates, hot-reload live TTS, and broadcast SSE."""
        if self._shutdown_called:
            raise SessionConflictError("Server is shutting down.")
        if self._settings_store is None:
            raise SessionConflictError(
                "User settings persistence is disabled for this controller instance."
            )

        patch = request_body.to_patch_dict()
        reset_fields = list(request_body.reset_fields)

        async with self._lifecycle_lock:
            previous_settings = self._settings_loader()
            new_settings = self._settings_store.update(
                patch,
                reset_fields=reset_fields,
            )

            previous_openrouter_key = (
                previous_settings.openrouter_api_key.get_secret_value()
                if previous_settings.openrouter_api_key is not None
                else ""
            )
            new_openrouter_key = (
                new_settings.openrouter_api_key.get_secret_value()
                if new_settings.openrouter_api_key is not None
                else ""
            )
            openrouter_key_changed = previous_openrouter_key != new_openrouter_key

            volume_changed = new_settings.tts_volume != previous_settings.tts_volume
            language_changed = (
                new_settings.app_language != previous_settings.app_language
            )
            persona_changed = (
                new_settings.assistant_persona_prompt
                != previous_settings.assistant_persona_prompt
            )
            proactive_changed = (
                new_settings.proactive_commentary_enabled
                != previous_settings.proactive_commentary_enabled
            )
            tts_config_changed = any(
                getattr(new_settings, field_name) != getattr(previous_settings, field_name)
                for field_name in (
                    "tts_model",
                    "tts_voice",
                    "tts_speed",
                    "tts_volume",
                    "tts_output_device",
                    "tts_instructions",
                )
            )
            model_settings_changed = any(
                field_name in patch or field_name in reset_fields
                for field_name in (*MODEL_FIELD_NAMES, *SECRET_FIELD_NAMES)
            )

            volume_applied_live = False
            tts_config_applied = False
            language_applied_live = False
            persona_applied_live = False
            proactive_applied_live = False
            models_applied_live = False
            requires_session_restart_for_models = False
            updated_tts_config = create_tts_config(new_settings)

            run = self._active_run
            if run is not None and language_changed:
                set_reply_language = getattr(
                    run.session, "set_reply_language", None
                )
                if callable(set_reply_language):
                    set_reply_language(new_settings.app_language)
                    language_applied_live = True
            if run is not None and persona_changed:
                set_persona = getattr(run.session, "set_persona_prompt", None)
                if callable(set_persona):
                    set_persona(new_settings.assistant_persona_prompt)
                    persona_applied_live = True
            if run is not None and self.is_active and proactive_changed and not run.dry_run:
                set_proactive = getattr(
                    run.session, "set_proactive_reply_enabled", None
                )
                if callable(set_proactive):
                    set_proactive(new_settings.proactive_commentary_enabled)
                    proactive_applied_live = True
                    if not new_settings.proactive_commentary_enabled:
                        cancel_reply = getattr(run.session, "cancel_reply", None)
                        if callable(cancel_reply):
                            await cancel_reply()
            if run is not None and self.is_active and model_settings_changed:
                replace_engine = getattr(run.session, "replace_model_engine", None)
                if callable(replace_engine):
                    try:
                        new_engine = self._engine_factory(new_settings)
                    except (EngineError, ValueError):
                        requires_session_restart_for_models = True
                    else:
                        await replace_engine(new_engine)
                        run.settings = new_settings
                        run.engine_name = new_settings.engine
                        updated_models_summary = dict(
                            describe_configured_models(new_settings)
                        )
                        updated_models_summary["tts"] = run.models_summary.get("tts")
                        run.models_summary = updated_models_summary
                        models_applied_live = True
                        self._broadcast_event(
                            "snapshot",
                            self._build_snapshot_for_run(run),
                        )
                else:
                    requires_session_restart_for_models = True
            if run is not None and run.speech_consumer is not None:
                if tts_config_changed:
                    update_method = getattr(run.speech_consumer, "update_config", None)
                    if callable(update_method):
                        update_method(updated_tts_config)
                        tts_config_applied = True
                        volume_applied_live = volume_changed
                    elif volume_changed:
                        set_vol = getattr(run.speech_consumer, "set_volume", None)
                        if callable(set_vol):
                            set_vol(new_settings.tts_volume)
                            volume_applied_live = True

            if self._idle_speech_consumer is not None:
                if openrouter_key_changed:
                    await self._teardown_idle_tts_consumer()
                    if new_settings.openrouter_api_key is None:
                        self._idle_tts_status_reason = "missing_api_key"
                elif tts_config_changed:
                    update_method = getattr(
                        self._idle_speech_consumer, "update_config", None
                    )
                    if callable(update_method):
                        update_method(updated_tts_config)
                        tts_config_applied = True
                        volume_applied_live = volume_applied_live or volume_changed
                    elif volume_changed:
                        set_vol = getattr(
                            self._idle_speech_consumer, "set_volume", None
                        )
                        if callable(set_vol):
                            set_vol(new_settings.tts_volume)
                            volume_applied_live = True
            elif run is None and openrouter_key_changed:
                if new_settings.openrouter_api_key is not None:
                    if self._idle_tts_status_reason == "missing_api_key":
                        self._idle_tts_status_reason = "idle"
                else:
                    self._idle_tts_status_reason = "missing_api_key"

            # Also update an active voice preview player's volume immediately if playing.
            if volume_changed and self._active_preview_player is not None:
                set_preview_volume = getattr(
                    self._active_preview_player, "set_volume", None
                )
                if callable(set_preview_volume):
                    set_preview_volume(new_settings.tts_volume)
                    volume_applied_live = True

            if tts_config_changed or openrouter_key_changed:
                self._broadcast_event(
                    "tts_status",
                    self._build_run_tts_status(run),
                )

            voice_settings_changed = any(
                getattr(new_settings, field_name) != getattr(previous_settings, field_name)
                for field_name in (
                    "voice_trigger_mode",
                    "voice_input_device",
                    "voice_stt_provider",
                    "voice_stt_model",
                    "openai_base_url",
                )
            )
            if (
                previous_settings.gemini_api_key != new_settings.gemini_api_key
                or "gemini_api_key" in patch
                or "gemini_api_key" in reset_fields
            ):
                self._catalog_cache.clear_provider("gemini")
            if openrouter_key_changed or "openrouter_api_key" in reset_fields:
                self._catalog_cache.clear_provider("openrouter")
            if (
                previous_settings.openai_api_key != new_settings.openai_api_key
                or previous_settings.openai_base_url != new_settings.openai_base_url
                or "openai_api_key" in patch
                or "openai_api_key" in reset_fields
                or "openai_base_url" in reset_fields
            ):
                self._catalog_cache.clear_provider("openai")
            if voice_settings_changed or any(
                field_name in patch or field_name in reset_fields
                for field_name in SECRET_FIELD_NAMES
            ):
                await self._close_cached_stt_provider()
            if voice_settings_changed:
                self._broadcast_voice_status()

            settings_payload = self.get_settings_payload()
            self._broadcast_event("settings_updated", settings_payload)

            return {
                "settings": settings_payload,
                "hot_reload": {
                    "volume_applied_live": volume_applied_live,
                    "tts_config_applied": tts_config_applied,
                    "language_applied_live": language_applied_live or language_changed,
                    "persona_applied_live": persona_applied_live or persona_changed,
                    "proactive_commentary_applied_live": proactive_applied_live,
                    "models_applied_live": models_applied_live,
                    "requires_session_restart_for_models": requires_session_restart_for_models,
                },
            }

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
            mode_override = self._voice_recording_mode_override
            self._voice_recording_mode_override = None
            settings = self._settings_loader()

            if recorded is None or recorded.duration_seconds < DEFAULT_MIN_RECORDING_SECONDS:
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

    async def _fetch_single_catalog_internal(
        self,
        provider: ApiKeyProvider,
        *,
        api_key: str,
        base_url: str | None,
        use_cache: bool,
        refresh: bool,
        language: AppLanguage,
    ) -> ProviderCatalogResult:
        effective_base_url = (
            normalize_openai_base_url(base_url) or DEFAULT_OPENAI_BASE_URL
            if provider == "openai"
            else None
        )
        if use_cache and not refresh:
            cached_result = self._catalog_cache.get(
                provider,
                api_key=api_key,
                base_url=effective_base_url,
            )
            if cached_result is not None:
                return cached_result

        fetcher = self._catalog_fetcher or fetch_provider_model_catalog
        result = await fetcher(
            provider,
            api_key=api_key,
            base_url=effective_base_url,
            language=language,
        )
        safe_detail = self._redact_all_secrets(
            result.detail.replace(api_key, "[REDACTED]")
        )
        sanitized = ProviderCatalogResult(
            provider=result.provider,
            ok=result.ok,
            latency_seconds=result.latency_seconds,
            detail=safe_detail,
            base_url=result.base_url or effective_base_url,
            models=result.models,
            cached=result.cached,
        )
        if use_cache and sanitized.ok:
            self._catalog_cache.put(
                provider,
                api_key=api_key,
                base_url=effective_base_url,
                result=sanitized,
            )
        return sanitized

    async def list_all_provider_models(
        self,
        *,
        refresh: bool = False,
    ) -> dict[str, Any]:
        """Fetch live normalized model catalogs for all configured providers."""
        effective_settings = self._settings_loader()
        language: AppLanguage = effective_settings.app_language
        openai_base_url = normalize_openai_base_url(
            effective_settings.openai_base_url
        )

        catalogs: dict[EngineName, ProviderCatalogResult] = {}
        fetch_tasks: dict[ApiKeyProvider, Awaitable[ProviderCatalogResult]] = {}

        for provider in ("gemini", "openrouter", "openai"):
            secret_field = _PROVIDER_SECRET_FIELD[provider]
            secret_holder = getattr(effective_settings, secret_field)
            api_key = (
                secret_holder.get_secret_value().strip()
                if secret_holder is not None
                else ""
            )
            if not api_key:
                catalogs[provider] = ProviderCatalogResult(
                    provider=provider,
                    ok=False,
                    latency_seconds=0.0,
                    detail=(
                        f"尚未配置 {_PROVIDER_DISPLAY_NAMES[provider]} 的 API Key。"
                        if language == "zh-CN"
                        else f"{_PROVIDER_DISPLAY_NAMES[provider]} API key is not configured."
                    ),
                    base_url=openai_base_url if provider == "openai" else None,
                    models=(),
                )
                continue
            fetch_tasks[provider] = self._fetch_single_catalog_internal(
                provider,
                api_key=api_key,
                base_url=openai_base_url if provider == "openai" else None,
                use_cache=True,
                refresh=refresh,
                language=language,
            )

        if fetch_tasks:
            providers_order = list(fetch_tasks.keys())
            results = await asyncio.gather(
                *(fetch_tasks[name] for name in providers_order)
            )
            for name, catalog in zip(providers_order, results, strict=True):
                catalogs[name] = catalog

        return {
            "providers": {
                provider: catalogs[provider].to_dict()
                for provider in ("gemini", "openrouter", "openai")
            },
            "recommended": recommend_role_models(catalogs),
        }

    async def fetch_provider_models(
        self,
        request_body: ProviderModelsRequest,
    ) -> dict[str, Any]:
        """Verify credentials and fetch one provider's normalized model catalog."""
        provider = request_body.provider
        effective_settings = self._settings_loader()
        language: AppLanguage = effective_settings.app_language
        using_draft_key = request_body.api_key is not None
        using_draft_base_url = (
            provider == "openai" and request_body.base_url is not None
        )

        api_key = request_body.api_key or ""
        if not api_key:
            secret_field = _PROVIDER_SECRET_FIELD[provider]
            secret_holder = getattr(effective_settings, secret_field)
            api_key = (
                secret_holder.get_secret_value().strip()
                if secret_holder is not None
                else ""
            )

        raw_base_url: str | None = None
        if provider == "openai":
            raw_base_url = (
                request_body.base_url
                if request_body.base_url is not None
                else effective_settings.openai_base_url
            )
        normalized_base_url = (
            normalize_openai_base_url(raw_base_url) if provider == "openai" else None
        )

        if not api_key:
            empty_catalog = ProviderCatalogResult(
                provider=provider,
                ok=False,
                latency_seconds=0.0,
                detail=(
                    f"尚未配置 {_PROVIDER_DISPLAY_NAMES[provider]} 的 API Key。"
                    if language == "zh-CN"
                    else f"{_PROVIDER_DISPLAY_NAMES[provider]} API key is not configured."
                ),
                base_url=normalized_base_url,
                models=(),
            )
            return {
                "catalog": empty_catalog.to_dict(),
                "recommended": recommend_role_models({}),
            }

        catalog = await self._fetch_single_catalog_internal(
            provider,
            api_key=api_key,
            base_url=normalized_base_url,
            use_cache=not (using_draft_key or using_draft_base_url),
            refresh=request_body.refresh,
            language=language,
        )
        return {
            "catalog": catalog.to_dict(),
            "recommended": recommend_role_models({provider: catalog}),
        }

    async def test_api_key(self, request_body: TestApiKeyRequest) -> dict[str, Any]:
        """Validate a draft or saved API key using a lightweight zero-token probe."""
        provider = request_body.provider
        effective_settings = self._settings_loader()
        api_key = request_body.api_key
        if not api_key:
            secret_field = _PROVIDER_SECRET_FIELD[provider]
            secret_holder = getattr(effective_settings, secret_field)
            api_key = (
                secret_holder.get_secret_value().strip()
                if secret_holder is not None
                else ""
            )

        normalized_base_url: str | None = None
        if provider == "openai":
            raw_base_url = (
                request_body.base_url
                if request_body.base_url is not None
                else effective_settings.openai_base_url
            )
            normalized_base_url = normalize_openai_base_url(raw_base_url)

        if not api_key:
            return {
                "provider": provider,
                "ok": False,
                "latency_seconds": 0.0,
                "detail": f"尚未配置 {_PROVIDER_DISPLAY_NAMES[provider]} 的 API Key。",
            }

        if self._api_key_tester is None:
            ok, latency_seconds, detail = await _probe_provider_api_key(
                provider,
                api_key,
                base_url=normalized_base_url,
            )
        else:
            tester_parameters = inspect.signature(self._api_key_tester).parameters
            if "base_url" in tester_parameters:
                ok, latency_seconds, detail = await self._api_key_tester(
                    provider,
                    api_key,
                    base_url=normalized_base_url,
                )
            else:
                ok, latency_seconds, detail = await self._api_key_tester(
                    provider,
                    api_key,
                )
        safe_detail = self._redact_all_secrets(
            detail.replace(api_key, "[REDACTED]")
        )
        return {
            "provider": provider,
            "ok": bool(ok),
            "latency_seconds": round(max(0.0, float(latency_seconds)), 3),
            "detail": safe_detail,
        }

    def get_game_wiki(self, game_name: str | None = None) -> dict[str, Any]:
        """List local game profiles and return the selected game's ``wiki.md`` contents."""
        import json
        from datetime import datetime

        games_directory = self._resolved_games_directory()
        settings = self._load_settings_safely()
        default_language: AppLanguage = (
            settings.app_language if settings is not None else "en"
        )

        available_games: list[dict[str, Any]] = []
        if games_directory.is_dir():
            for entry in sorted(games_directory.iterdir(), key=lambda item: item.name):
                if not entry.is_dir() or entry.name.startswith("."):
                    continue
                profile = load_game_profile(
                    entry.name,
                    games_directory=games_directory,
                    default_language=default_language,
                )
                profile_json_path = entry / "profile.json"
                display_name = entry.name
                if profile_json_path.is_file():
                    with contextlib.suppress(OSError, json.JSONDecodeError, UnicodeDecodeError):
                        parsed_profile = json.loads(
                            profile_json_path.read_text(encoding="utf-8")
                        )
                        if isinstance(parsed_profile, dict) and isinstance(
                            parsed_profile.get("game_name"), str
                        ):
                            raw_name = parsed_profile["game_name"].strip()
                            if raw_name:
                                display_name = raw_name
                wiki_path = entry / "wiki.md"
                updated_at_iso: str | None = None
                if wiki_path.is_file():
                    with contextlib.suppress(OSError):
                        updated_at_iso = (
                            datetime.fromtimestamp(wiki_path.stat().st_mtime)
                            .astimezone()
                            .isoformat(timespec="seconds")
                        )
                available_games.append(
                    {
                        "game_slug": profile.game_slug,
                        "game_name": display_name,
                        "pacing": profile.pacing.value if profile.pacing is not None else None,
                        "has_custom_wiki": profile.has_custom_wiki,
                        "hud_regions_count": len(profile.hud_regions),
                        "updated_at_iso": updated_at_iso,
                    }
                )

        selected_slug: str
        if game_name and game_name.strip():
            selected_slug = slugify_game_name(game_name)
        elif self._active_run is not None and self.is_active:
            selected_slug = self._active_run.session.profile.game_slug
        else:
            first_custom = next(
                (item["game_slug"] for item in available_games if item["has_custom_wiki"]),
                None,
            )
            if first_custom is not None:
                selected_slug = str(first_custom)
            elif any(item["game_slug"] == "dota-2" for item in available_games):
                selected_slug = "dota-2"
            elif available_games:
                selected_slug = str(available_games[0]["game_slug"])
            else:
                selected_slug = DEFAULT_GAME_SLUG

        selected_profile = load_game_profile(
            selected_slug,
            games_directory=games_directory,
            default_language=default_language,
        )
        matching_summary = next(
            (item for item in available_games if item["game_slug"] == selected_profile.game_slug),
            None,
        )
        selected_game_name = (
            str(matching_summary["game_name"])
            if matching_summary is not None
            else (game_name.strip() if game_name and game_name.strip() else selected_profile.game_slug)
        )
        updated_at_iso = (
            matching_summary["updated_at_iso"] if matching_summary is not None else None
        )
        return {
            "game_slug": selected_profile.game_slug,
            "game_name": selected_game_name,
            "pacing": (
                selected_profile.pacing.value
                if selected_profile.pacing is not None
                else infer_default_pacing(selected_profile.game_slug).value
            ),
            "has_custom_wiki": selected_profile.has_custom_wiki,
            "hud_regions_count": len(selected_profile.hud_regions),
            "updated_at_iso": updated_at_iso,
            "wiki_markdown": selected_profile.wiki_markdown or "",
            "state_template_markdown": selected_profile.state_template_markdown,
            "available_games": available_games,
        }

    async def update_game_wiki(
        self,
        request_body: GameWikiUpdateRequest,
    ) -> dict[str, Any]:
        """Atomically persist edited ``wiki.md`` / template / pacing and hot-reload."""
        import json

        games_directory = self._resolved_games_directory()
        game_slug = slugify_game_name(request_body.game_name)
        target_directory = games_directory / game_slug
        wiki_path = target_directory / "wiki.md"
        atomic_write_text(wiki_path, request_body.wiki_markdown.rstrip() + "\n")

        if request_body.state_template_markdown is not None:
            template_path = target_directory / "state_template.md"
            atomic_write_text(
                template_path,
                request_body.state_template_markdown.rstrip() + "\n",
            )

        if request_body.pacing is not None and request_body.pacing != "auto":
            profile_path = target_directory / "profile.json"
            profile_payload: dict[str, Any] = {}
            if profile_path.is_file():
                with contextlib.suppress(OSError, json.JSONDecodeError, UnicodeDecodeError):
                    parsed = json.loads(profile_path.read_text(encoding="utf-8"))
                    if isinstance(parsed, dict):
                        profile_payload = parsed
            profile_payload["schema_version"] = 1
            profile_payload["game_name"] = request_body.game_name.strip()
            profile_payload["pacing"] = request_body.pacing
            atomic_write_text(
                profile_path,
                json.dumps(profile_payload, ensure_ascii=False, indent=2) + "\n",
            )

        self._runtime_port.reload_active_profile(game_slug=game_slug)
        return self.get_game_wiki(game_slug)

    async def build_game_wiki(
        self,
        request_body: GameWikiBuildRequest,
    ) -> dict[str, Any]:
        """Run grounded web search + Wiki generation and hot-reload active session."""
        from app.agent.wiki import GroundedWebSearcher, build_game_wiki_files

        settings = self._settings_loader()
        searcher = (
            self._web_searcher_factory(settings)
            if self._web_searcher_factory is not None
            else GroundedWebSearcher(settings)
        )
        temporary_engine: Engine | None = None
        try:
            active_engine = self._runtime_port.model_engine
            if active_engine is not None:
                model_engine = active_engine
            else:
                temporary_engine = self._engine_factory(settings)
                model_engine = temporary_engine
            build_result = await build_game_wiki_files(
                game_name=request_body.game_name,
                focus_topic=request_body.focus_topic,
                searcher=searcher,
                model_engine=model_engine,
                games_directory=self._resolved_games_directory(),
                language=settings.app_language,
            )
        except EngineError as error:
            raise EngineError(self._redact_all_secrets(str(error), settings)) from None
        finally:
            if temporary_engine is not None:
                with contextlib.suppress(Exception):
                    await temporary_engine.aclose()
            if hasattr(searcher, "aclose"):
                with contextlib.suppress(Exception):
                    await searcher.aclose()

        self._runtime_port.reload_active_profile(game_slug=build_result["game_slug"])
        view_payload = self.get_game_wiki(build_result["game_slug"])
        return {
            **view_payload,
            "build_summary": build_result,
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


__all__ = [
    "DEFAULT_CHAT_HISTORY_MAX_ITEMS",
    "DEFAULT_CONVERSATION_TURNS_MAX",
    "DEFAULT_KEEPALIVE_INTERVAL_SECONDS",
    "DEFAULT_SUBSCRIBER_QUEUE_MAXSIZE",
    "SessionConflictError",
    "SessionController",
]
