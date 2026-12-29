"""Shared constants, dataclasses, error types, and queue helpers for SessionController."""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any

from app.api.schemas import ApiKeyProvider, SessionStartRequest
from app.config import (
    DEFAULT_OPENAI_BASE_URL,
    EngineName,
    Settings,
    normalize_openai_base_url,
)
from app.events import OutboundSSEEvent
from app.engines.base import Turn
from app.session import SessionEvent, SessionRecorder, WatchSession

DEFAULT_KEEPALIVE_INTERVAL_SECONDS = 15.0

DEFAULT_SUBSCRIBER_QUEUE_MAXSIZE = 256

DEFAULT_CHAT_HISTORY_MAX_ITEMS = 100

DEFAULT_CONVERSATION_TURNS_MAX = 16

DEFAULT_CONVERSATION_TRIM_BLOCK_TURNS = 8

DEFAULT_AGENT_STATIC_WIKI_MAX_CHARS = 4500


def trim_conversation_turns_in_blocks(
    turns: list[Turn],
    *,
    max_turns: int = DEFAULT_CONVERSATION_TURNS_MAX,
    trim_block_turns: int = DEFAULT_CONVERSATION_TRIM_BLOCK_TURNS,
) -> None:
    """Compact conversation history in coarse blocks to preserve prompt prefix cache.

    Unlike a rolling ``deque(maxlen=N)`` that shifts ``history[0]`` on every
    turn past ``N``, dropping a full block keeps the leading turns identical
    for several consecutive turns so implicit prefix caches stay warm.
    """
    if max_turns <= 0:
        turns.clear()
        return
    if len(turns) <= max_turns:
        return
    target_keep = max(2, max_turns - max(2, trim_block_turns) + 2)
    drop_count = max(1, len(turns) - target_keep)
    del turns[:drop_count]
    while turns and turns[0].role != "user":
        del turns[0]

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


def _supports_keyword_argument(
    callable_target: Callable[..., Any],
    parameter_name: str,
) -> bool:
    """Return ``True`` when ``callable_target`` accepts ``parameter_name`` as a kwarg."""
    try:
        signature = inspect.signature(callable_target)
    except (TypeError, ValueError):
        return False
    for parameter in signature.parameters.values():
        if parameter.kind is inspect.Parameter.VAR_KEYWORD:
            return True
        if (
            parameter.name == parameter_name
            and parameter.kind
            in (
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
                inspect.Parameter.KEYWORD_ONLY,
            )
        ):
            return True
    return False


@dataclass(frozen=True)
class _PendingPttCursorSnapshot:
    """Frozen cursor trajectory and keyframes captured at PTT release."""

    samples: tuple[Any, ...]
    keyframes_by_sequence: dict[int, Any]
    fallback_frame: Any | None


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
