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
    ThinkingDelta,
    Tier,
    Turn,
    collect_stream,
)

OPENROUTER_CHAT_COMPLETIONS_URL = "https://openrouter.ai/api/v1/chat/completions"
OPENROUTER_DECISIONS_URL = "https://openrouter.ai/api/v1/decisions"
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


def openai_compatible_api_key_from(settings: Settings) -> str:
    """Return the OpenAI / OpenAI-Compatible key, or raise ``EngineError`` if absent."""
    if settings.openai_api_key is None:
        raise EngineError("OPENAI_API_KEY is missing. Add it to .env.")
    value = settings.openai_api_key.get_secret_value().strip()
    if not value:
        raise EngineError("OPENAI_API_KEY is empty. Check .env.")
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
        include_reasoning_parameter: bool = True,
        provider_label: str = "OpenRouter",
        api_key_env_hint: str = "OPENROUTER_API_KEY",
        endpoint_url: str = OPENROUTER_CHAT_COMPLETIONS_URL,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        http_client: httpx2.AsyncClient | None = None,
    ) -> None:
        if not api_key or not api_key.strip():
            raise EngineError(f"{api_key_env_hint} is missing. Add it to .env.")
        self._api_key = api_key.strip()
        self.fast_model = fast_model
        self.utility_model = utility_model or fast_model
        self.medium_model = medium_model
        self.strong_model = strong_model
        self.reasoning_enabled = reasoning_enabled
        self._include_reasoning_parameter = include_reasoning_parameter
        self._provider_label = provider_label
        self._api_key_env_hint = api_key_env_hint
        self._models_without_reasoning: set[str] = set()
        self._models_without_response_format: set[str] = set()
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
        """Resolve the configured model ID for ``tier``."""
        if tier == "strong":
            return self.strong_model
        if tier == "medium":
            return self.medium_model
        if tier == "utility":
            return self.utility_model
        return self.fast_model

    async def _stream_with_options(
        self,
        request: EngineRequest,
        *,
        response_format: Mapping[str, Any] | None = None,
    ) -> AsyncIterator[EngineEvent]:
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

        include_reasoning_field = (
            self._include_reasoning_parameter
            and model not in self._models_without_reasoning
        )
        include_response_format = (
            response_format is not None
            and model not in self._models_without_response_format
        )
        for attempt in range(3):
            payload: dict[str, Any] = {
                "model": model,
                "messages": messages,
                "stream": True,
                "stream_options": {"include_usage": True},
            }
            if request.max_output_tokens is not None:
                payload["max_tokens"] = request.max_output_tokens
            if include_reasoning_field:
                payload["reasoning"] = {
                    "enabled": (
                        False
                        if request.prefer_minimal_thinking
                        else self.reasoning_enabled
                    )
                }
            if include_response_format and response_format is not None:
                payload["response_format"] = dict(response_format)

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
                                f"{self._provider_label} rejected the API key. "
                                f"Check {self._api_key_env_hint} in .env."
                            ) from None
                        detail = _summarize_error_body(error_body, self._api_key)
                        lowered_detail = detail.lower()
                        if (
                            response.status_code == 400
                            and attempt < 2
                            and include_reasoning_field
                            and "reasoning" in lowered_detail
                        ):
                            self._models_without_reasoning.add(model)
                            include_reasoning_field = False
                            continue
                        if (
                            response.status_code == 400
                            and attempt < 2
                            and include_response_format
                            and (
                                "response_format" in lowered_detail
                                or "json_object" in lowered_detail
                            )
                        ):
                            self._models_without_response_format.add(model)
                            include_response_format = False
                            continue
                        raise EngineError(
                            f"{self._provider_label} request failed ({response.status_code}): {detail}"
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
                                f"{self._provider_label} stream error: {error_detail}"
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
                                    reasoning_piece = _extract_delta_text(
                                        delta.get("reasoning")
                                    ) or _extract_delta_text(
                                        delta.get("reasoning_content")
                                    )
                                    if reasoning_piece:
                                        yield ThinkingDelta(text=reasoning_piece)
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
                    f"{self._provider_label} request failed ({type(error).__name__}): {safe_text}"
                ) from None

            full_text = "".join(chunks)
            if not full_text and finish_reason == "length":
                raise EngineError(
                    f"{self._provider_label} returned no visible text (finish_reason=length on {resolved_model})."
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

    async def stream(self, request: EngineRequest) -> AsyncIterator[EngineEvent]:
        """Stream one stateless Chat Completions request via SSE."""
        async for event in self._stream_with_options(request):
            yield event

    async def generate_json(
        self,
        request: EngineRequest,
        *,
        response_json_schema: Mapping[str, Any] | None = None,
    ) -> ReplyResult:
        """Collect one JSON response with automatic ``response_format`` 400 fallback."""
        del response_json_schema
        return await collect_stream(
            self._stream_with_options(
                request,
                response_format={"type": "json_object"},
            )
        )

    async def aclose(self) -> None:
        """Close the owned async HTTP client."""
        if self._owns_client:
            await self._http_client.aclose()


class OpenRouterDecisionClient:
    """Dedicated ``DecisionCapable`` client for OpenRouter ``POST /api/v1/decisions``.

    Talks directly to OpenRouter's native System-1 Decisions API (supporting
    ``google/gemini-decision-2``, ``typesafe/jev-1.16``, ``liquid/d1.3``,
    ``microsoft/microsoft-decision-1.1``, etc.) and returns the native
    ``answers`` payload consumed by ``app.session.prompts.parse_decision_outcome``.
    """

    def __init__(
        self,
        api_key: str,
        *,
        decision_model: str = "google/gemini-decision-2",
        endpoint_url: str = OPENROUTER_DECISIONS_URL,
        timeout_seconds: float = 20.0,
        http_client: httpx2.AsyncClient | None = None,
    ) -> None:
        if not api_key or not api_key.strip():
            raise EngineError("OPENROUTER_API_KEY is missing. Add it to .env.")
        self._api_key = api_key.strip()
        self.decision_model = decision_model.strip() or "google/gemini-decision-2"
        self._endpoint_url = endpoint_url
        self._owns_client = http_client is None
        self._http_client = (
            http_client
            if http_client is not None
            else httpx2.AsyncClient(
                timeout=httpx2.Timeout(timeout_seconds, connect=10.0)
            )
        )

    async def decide(
        self,
        *,
        text: str,
        questions: Mapping[str, Any],
        images: Sequence[bytes] = (),
        mime_type: str = "image/jpeg",
        resolution: str = "medium",
    ) -> dict[str, Any]:
        """Evaluate typed ``noul`` / ``choice`` questions via OpenRouter Decisions API."""
        del resolution
        state_blocks: list[dict[str, Any]] = [{"type": "text", "text": text}]
        media_block_type = (
            "video_url" if mime_type.startswith("video/") else "image_url"
        )
        for media_bytes in images:
            encoded = base64.b64encode(media_bytes).decode("ascii")
            data_uri = f"data:{mime_type};base64,{encoded}"
            state_blocks.append(
                {
                    "type": media_block_type,
                    media_block_type: {"url": data_uri},
                }
            )

        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        payload: dict[str, Any] = {
            "model": self.decision_model,
            "state": state_blocks,
            "questions": dict(questions),
        }

        started = time.perf_counter()
        try:
            response = await self._http_client.post(
                self._endpoint_url,
                headers=headers,
                json=payload,
            )
        except Exception as error:
            safe_text = _redact_secret(str(error), self._api_key)
            raise EngineError(
                f"OpenRouter Decisions request failed ({type(error).__name__}): {safe_text}"
            ) from None

        elapsed = max(0.0, time.perf_counter() - started)
        if response.status_code != 200:
            if response.status_code in (401, 403):
                raise EngineError(
                    "OpenRouter rejected the API key. Check OPENROUTER_API_KEY in .env."
                ) from None
            detail = _summarize_error_body(response.content, self._api_key)
            raise EngineError(
                f"OpenRouter Decisions request failed ({response.status_code}): {detail}"
            )

        try:
            body = response.json()
        except ValueError:
            raise EngineError(
                "OpenRouter Decisions returned invalid JSON."
            ) from None

        if not isinstance(body, dict) or not isinstance(body.get("answers"), Mapping):
            raise EngineError(
                "OpenRouter Decisions response is missing an 'answers' object."
            )

        usage = body.get("usage") if isinstance(body.get("usage"), Mapping) else {}
        input_tokens = int(usage.get("input_tokens") or 0)
        return {
            "answers": dict(body["answers"]),
            "model": str(body.get("model") or self.decision_model),
            "latency_seconds": elapsed,
            "input_tokens": input_tokens,
            "image_tokens": 0,
        }

    async def aclose(self) -> None:
        """Close the owned async HTTP client."""
        if self._owns_client:
            await self._http_client.aclose()
