"""Engine that streams vision/chat completions from OpenRouter's unified API.

Talks directly to ``POST https://openrouter.ai/api/v1/chat/completions`` over a
persistent ``httpx2.AsyncClient`` connection pool so open-weights and
third-party multimodal models (such as ``qwen/qwen3-vl-*``, ``qwen/qwen4-*``,
``deepseek/deepseek-v4.1-flash``, and ``meta-llama/llama-4-*``) work through
the exact same provider-neutral ``Engine`` protocol as Gemini and OpenAI.

Every call is stateless: system prompt, text-only conversation history, current
prompt text, and base64 data-URI media are sent in full on each request.
"""

from __future__ import annotations

import base64
import json
import time
from collections.abc import AsyncIterator, Mapping, Sequence
from typing import Any

import httpx2

from app.config import Settings
from app.engines.base import (
    EngineError,
    EngineEvent,
    EngineRequest,
    ReplyDone,
    ReplyResult,
    TextDelta,
    Tier,
    Turn,
    collect_stream,
)

OPENROUTER_CHAT_COMPLETIONS_URL = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_TIMEOUT_SECONDS = 60.0
_MAX_ERROR_BODY_CHARS = 320


def api_key_from(settings: Settings) -> str:
    """Return the OpenRouter key, or raise ``EngineError`` if .env has none."""
    if settings.openrouter_api_key is None:
        raise EngineError("OPENROUTER_API_KEY is missing. Add it to .env.")
    value = settings.openrouter_api_key.get_secret_value().strip()
    if not value:
        raise EngineError("OPENROUTER_API_KEY is empty. Check .env.")
    return value


def _redact_secret(text: str, api_key: str) -> str:
    """Strip ``api_key`` from any error text before logging or raising."""
    if api_key and api_key in text:
        return text.replace(api_key, "[REDACTED]")
    return text


def build_messages(
    system_prompt: str,
    user_text: str,
    *,
    images: Sequence[bytes] = (),
    history: Sequence[Turn] = (),
    mime_type: str = "image/jpeg",
) -> list[dict[str, Any]]:
    """Build OpenAI-compatible Chat Completions ``messages`` for OpenRouter."""
    messages: list[dict[str, Any]] = []
    if system_prompt.strip():
        messages.append({"role": "system", "content": system_prompt})

    for turn in history:
        messages.append({"role": turn.role, "content": turn.text})

    if not images:
        messages.append({"role": "user", "content": user_text})
        return messages

    content_blocks: list[dict[str, Any]] = []
    media_block_type = "video_url" if mime_type.startswith("video/") else "image_url"
    for media_bytes in images:
        encoded = base64.b64encode(media_bytes).decode("ascii")
        data_uri = f"data:{mime_type};base64,{encoded}"
        content_blocks.append({ "type": media_block_type, media_block_type: {"url": data_uri}})
    content_blocks.append({"type": "text", "text": user_text})
    messages.append({"role": "user", "content": content_blocks})
    return messages


def _extract_delta_text(delta_content: Any) -> str:
    """Normalize string or content-part-list delta payloads into plain text."""
    if isinstance(delta_content, str):
        return delta_content
    if isinstance(delta_content, list):
        parts: list[str] = []
        for item in delta_content:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                parts.append(item["text"])
        return "".join(parts)
    return ""


def _summarize_error_body(raw_body: bytes, api_key: str) -> str:
    """Extract a concise, secret-redacted message from an HTTP error body."""
    decoded = raw_body.decode("utf-8", errors="replace").strip()
    if not decoded:
        return "empty error response"
    try:
        parsed = json.loads(decoded)
        if isinstance(parsed, dict):
            error_obj = parsed.get("error")
            if isinstance(error_obj, dict) and error_obj.get("message"):
                decoded = str(error_obj["message"])
            elif isinstance(error_obj, str):
                decoded = error_obj
    except json.JSONDecodeError:
        pass
    redacted = _redact_secret(decoded, api_key)
    if len(redacted) > _MAX_ERROR_BODY_CHARS:
        return redacted[:_MAX_ERROR_BODY_CHARS] + "..."
    return redacted


class OpenRouterEngine:
    """Stateless async engine backed by OpenRouter's Chat Completions SSE API."""

    def __init__(
        self,
        api_key: str,
        *,
        fast_model: str = "qwen/qwen3-vl-30b-a3b-instruct",
        utility_model: str | None = None,
        medium_model: str = "qwen/qwen3-vl-235b-a22b-instruct",
        strong_model: str = "qwen/qwen3-vl-235b-a22b-instruct",
        reasoning_enabled: bool = False,
        endpoint_url: str = OPENROUTER_CHAT_COMPLETIONS_URL,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        http_client: httpx2.AsyncClient | None = None,
    ) -> None:
        if not api_key or not api_key.strip():
            raise EngineError("OPENROUTER_API_KEY is missing. Add it to .env.")
        self._api_key = api_key.strip()
        self.fast_model = fast_model
        self.utility_model = utility_model or fast_model
        self.medium_model = medium_model
        self.strong_model = strong_model
        self.reasoning_enabled = reasoning_enabled
        self._models_without_reasoning: set[str] = set()
        self._endpoint_url = endpoint_url
        self._owns_client = http_client is None
        self._http_client = (
            http_client
            if http_client is not None
            else httpx2.AsyncClient(
                timeout=httpx2.Timeout(timeout_seconds, connect=10.0)
            )
        )

    @classmethod
    def from_settings(cls, settings: Settings) -> "OpenRouterEngine":
        return cls(
            api_key_from(settings),
            fast_model=settings.openrouter_model,
            utility_model=settings.openrouter_utility_model,
            medium_model=settings.openrouter_medium_model,
            strong_model=settings.openrouter_strong_model,
            reasoning_enabled=settings.openrouter_reasoning_enabled,
        )

    def model_for_tier(self, tier: Tier) -> str:
        """Resolve the configured OpenRouter model slug for ``tier``."""
        if tier == "strong":
            return self.strong_model
        if tier == "medium":
            return self.medium_model
        if tier == "utility":
            return self.utility_model
        return self.fast_model

    async def stream(self, request: EngineRequest) -> AsyncIterator[EngineEvent]:
        """Stream one stateless Chat Completions request via SSE."""
        model = self.model_for_tier(request.tier)
        messages = build_messages(
            request.instructions,
            request.text,
            images=request.images,
            history=request.history,
            mime_type=request.mime_type,
        )
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
        }

        include_reasoning_field = model not in self._models_without_reasoning
        for attempt in range(2):
            payload: dict[str, Any] = {
                "model": model,
                "messages": messages,
                "stream": True,
                "stream_options": {"include_usage": True},
            }
            if request.max_output_tokens is not None:
                payload["max_tokens"] = request.max_output_tokens
            if include_reasoning_field:
                payload["reasoning"] = {"enabled": self.reasoning_enabled}

            chunks: list[str] = []
            ttft_s: float | None = None
            resolved_model = model
            finish_reason: str | None = None
            input_tokens = 0
            output_tokens = 0
            reasoning_tokens = 0
            cached_tokens = 0
            started = time.perf_counter()

            try:
                async with self._http_client.stream(
                    "POST",
                    self._endpoint_url,
                    headers=headers,
                    json=payload,
                ) as response:
                    if response.status_code != 200:
                        error_body = await response.aread()
                        if response.status_code in (401, 403):
                            raise EngineError(
                                "OpenRouter rejected the API key. Check OPENROUTER_API_KEY in .env."
                            ) from None
                        detail = _summarize_error_body(error_body, self._api_key)
                        if (
                            response.status_code == 400
                            and attempt == 0
                            and include_reasoning_field
                            and "reasoning" in detail.lower()
                        ):
                            self._models_without_reasoning.add(model)
                            include_reasoning_field = False
                            continue
                        raise EngineError(
                            f"OpenRouter request failed ({response.status_code}): {detail}"
                        )

                    async for raw_line in response.aiter_lines():
                        line = raw_line.strip()
                        if not line or line.startswith(":"):
                            continue
                        if not line.startswith("data:"):
                            continue
                        data_payload = line[5:].strip()
                        if data_payload == "[DONE]":
                            break
                        try:
                            event_json = json.loads(data_payload)
                        except json.JSONDecodeError:
                            continue
                        if not isinstance(event_json, dict):
                            continue

                        if "error" in event_json and event_json["error"]:
                            error_detail = _summarize_error_body(
                                data_payload.encode("utf-8"), self._api_key
                            )
                            raise EngineError(
                                f"OpenRouter stream error: {error_detail}"
                            )

                        chunk_model = event_json.get("model")
                        if isinstance(chunk_model, str) and chunk_model:
                            resolved_model = chunk_model

                        choices = event_json.get("choices")
                        if isinstance(choices, list) and choices:
                            first_choice = choices[0]
                            if isinstance(first_choice, dict):
                                raw_finish = first_choice.get("finish_reason")
                                if isinstance(raw_finish, str) and raw_finish:
                                    finish_reason = raw_finish
                                delta = first_choice.get("delta")
                                if isinstance(delta, dict):
                                    text = _extract_delta_text(delta.get("content"))
                                    if text:
                                        if ttft_s is None:
                                            ttft_s = time.perf_counter() - started
                                        chunks.append(text)
                                        yield TextDelta(text=text)

                        usage = event_json.get("usage")
                        if isinstance(usage, dict):
                            input_tokens = int(usage.get("prompt_tokens") or 0)
                            output_tokens = int(usage.get("completion_tokens") or 0)
                            completion_details = usage.get(
                                "completion_tokens_details"
                            )
                            if isinstance(completion_details, dict):
                                reasoning_tokens = int(
                                    completion_details.get("reasoning_tokens") or 0
                                )
                            prompt_details = usage.get("prompt_tokens_details")
                            if isinstance(prompt_details, dict):
                                cached_tokens = int(
                                    prompt_details.get("cached_tokens") or 0
                                )
            except EngineError:
                raise
            except Exception as error:
                safe_text = _redact_secret(str(error), self._api_key)
                raise EngineError(
                    f"OpenRouter request failed ({type(error).__name__}): {safe_text}"
                ) from None

            full_text = "".join(chunks)
            if not full_text and finish_reason == "length":
                raise EngineError(
                    f"OpenRouter returned no visible text (finish_reason=length on {resolved_model})."
                )

            yield ReplyDone(
                result=ReplyResult(
                    text=full_text,
                    model=resolved_model,
                    ttft_s=ttft_s,
                    total_s=time.perf_counter() - started,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    reasoning_tokens=reasoning_tokens,
                    cached_tokens=cached_tokens,
                )
            )
            return

    async def generate_json(
        self,
        request: EngineRequest,
        *,
        response_json_schema: Mapping[str, Any] | None = None,
    ) -> ReplyResult:
        """Collect one JSON response over the standard stateless OpenRouter stream."""
        del response_json_schema
        return await collect_stream(self.stream(request))

    async def aclose(self) -> None:
        """Close the owned async HTTP client."""
        if self._owns_client:
            await self._http_client.aclose()
