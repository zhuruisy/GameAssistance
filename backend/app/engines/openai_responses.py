"""Engine that talks to OpenAI models through the official SDK's Responses API."""

import base64
import time
from collections.abc import AsyncIterator, Mapping, Sequence
from typing import Any, Literal

import openai
from openai import AsyncOpenAI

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

ImageDetail = Literal["low", "high", "auto", "original"]
ReasoningEffort = Literal["none", "minimal", "low", "medium", "high", "xhigh", "max"]


def api_key_from(settings: Settings) -> str:
    """Return the OpenAI key, or raise ``EngineError`` if .env has none."""
    if settings.openai_api_key is None:
        raise EngineError("OPENAI_API_KEY is missing. Add it to .env.")
    return settings.openai_api_key.get_secret_value()


def default_effort_for(model: str) -> ReasoningEffort:
    """Pick the fastest supported reasoning effort for a GPT-6 family model.

    ``gpt-6.1-terra`` and ``gpt-6-luna`` default to ``medium`` on the server,
    so we explicitly pass ``none`` for low latency. ``gpt-6.2-sol`` and
    ``gpt-6.2-astra`` reject ``none``, so their fastest setting is ``low``.
    """
    if "luna" in model or "terra" in model:
        return "none"
    return "low"


def build_input(
    developer_prompt: str,
    user_text: str,
    *,
    images: Sequence[bytes] = (),
    history: Sequence[Turn] = (),
    mime_type: str = "image/jpeg",
    detail: ImageDetail = "high",
) -> list[dict[str, Any]]:
    """Build the Responses API ``input`` list with the developer prompt first.

    Putting fixed instructions in the leading ``developer`` message (instead of
    top-level ``instructions``) keeps the stable prefix at the front for
    GPT-6.2 prompt caching. History is text-only so old frames are never
    replayed.
    """
    payload: list[dict[str, Any]] = [
        {
            "role": "developer",
            "content": [{"type": "input_text", "text": developer_prompt}],
        }
    ]
    for turn in history:
        content_type = "output_text" if turn.role == "assistant" else "input_text"
        payload.append(
            {
                "role": turn.role,
                "content": [{"type": content_type, "text": turn.text}],
            }
        )

    user_content: list[dict[str, Any]] = [{"type": "input_text", "text": user_text}]
    for data in images:
        b64 = base64.b64encode(data).decode("ascii")
        user_content.append(
            {
                "type": "input_image",
                "image_url": f"data:{mime_type};base64,{b64}",
                "detail": detail,
            }
        )
    payload.append({"role": "user", "content": user_content})
    return payload


def _reply_from_response(
    *,
    chunks: list[str],
    final_response: Any,
    ttft_s: float | None,
    total_s: float,
) -> ReplyResult:
    if final_response is None:
        raise EngineError("OpenAI stream ended without a completed response.")

    usage = final_response.usage
    input_tokens = usage.input_tokens if usage else 0
    output_tokens = usage.output_tokens if usage else 0
    reasoning_tokens = (
        usage.output_tokens_details.reasoning_tokens
        if usage and usage.output_tokens_details
        else 0
    )
    cached_tokens = (
        usage.input_tokens_details.cached_tokens
        if usage and usage.input_tokens_details
        else 0
    )
    cache_write_tokens = (
        usage.input_tokens_details.cache_write_tokens
        if usage and usage.input_tokens_details
        else 0
    )

    return ReplyResult(
        text="".join(chunks) or final_response.output_text,
        model=final_response.model,
        ttft_s=ttft_s,
        total_s=total_s,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        reasoning_tokens=reasoning_tokens,
        cached_tokens=cached_tokens,
        cache_write_tokens=cache_write_tokens,
    )


class OpenAIResponsesEngine:
    """Stateless async engine backed by ``AsyncOpenAI`` and the Responses API."""

    def __init__(
        self,
        api_key: str,
        *,
        fast_model: str = "gpt-6-luna",
        medium_model: str | None = None,
        strong_model: str = "gpt-6.2-sol",
        detail: ImageDetail = "high",
        fast_effort: ReasoningEffort | None = None,
        medium_effort: ReasoningEffort | None = None,
        strong_effort: ReasoningEffort | None = None,
        utility_effort: ReasoningEffort | None = None,
    ) -> None:
        self._client = AsyncOpenAI(api_key=api_key)
        self.fast_model = fast_model
        self.medium_model = medium_model or strong_model
        self.strong_model = strong_model
        self.detail = detail
        self.fast_effort = fast_effort
        self.medium_effort = medium_effort
        self.strong_effort = strong_effort
        self.utility_effort = utility_effort

    @classmethod
    def from_settings(cls, settings: Settings) -> "OpenAIResponsesEngine":
        return cls(
            api_key_from(settings),
            fast_model=settings.openai_model,
            medium_model=settings.openai_medium_model,
            strong_model=settings.openai_strong_model,
        )

    def _config_for_tier(self, tier: Tier) -> tuple[str, ReasoningEffort]:
        if tier == "strong":
            model = self.strong_model
            effort = self.strong_effort or default_effort_for(model)
        elif tier == "medium":
            model = self.medium_model
            effort = self.medium_effort or default_effort_for(model)
        elif tier == "utility":
            model = self.fast_model
            effort = self.utility_effort or default_effort_for(model)
        else:
            model = self.fast_model
            effort = self.fast_effort or default_effort_for(model)
        return model, effort

    async def stream(self, request: EngineRequest) -> AsyncIterator[EngineEvent]:
        """Stream one stateless Responses request (``store=False``)."""
        model, effort = self._config_for_tier(request.tier)
        if request.prefer_minimal_thinking:
            effort = "low"
        payload = build_input(
            request.instructions,
            request.text,
            images=request.images,
            history=request.history,
            mime_type=request.mime_type,
            detail=self.detail,
        )

        chunks: list[str] = []
        ttft_s: float | None = None
        final_response = None
        started = time.perf_counter()

        create_kwargs: dict[str, Any] = {
            "model": model,
            "input": payload,
            "reasoning": {"effort": effort},
            "store": False,
            "stream": True,
        }
        if request.max_output_tokens is not None:
            create_kwargs["max_output_tokens"] = request.max_output_tokens

        try:
            response_stream = await self._client.responses.create(**create_kwargs)
            async with response_stream as stream:
                async for event in stream:
                    if event.type == "response.output_text.delta":
                        if ttft_s is None:
                            ttft_s = time.perf_counter() - started
                        chunks.append(event.delta)
                        yield TextDelta(text=event.delta)
                    elif event.type in (
                        "response.reasoning_summary_text.delta",
                        "response.reasoning_text.delta",
                    ):
                        yield ThinkingDelta(text=str(getattr(event, "delta", "") or ""))
                    elif event.type in ("response.completed", "response.incomplete"):
                        final_response = event.response
                    elif event.type == "response.failed":
                        raise EngineError(f"OpenAI response failed: {event.response.error}")
        except EngineError:
            raise
        except openai.AuthenticationError:
            # OpenAI's own message for this error repeats part of the key, so it
            # is replaced with ours. "from None" keeps the original error out of
            # the traceback, so the key fragment does not reach logs either.
            raise EngineError(
                "OpenAI rejected the API key. Check OPENAI_API_KEY in .env."
            ) from None
        except openai.OpenAIError as err:
            raise EngineError(f"OpenAI request failed: {err}") from err

        result = _reply_from_response(
            chunks=chunks,
            final_response=final_response,
            ttft_s=ttft_s,
            total_s=time.perf_counter() - started,
        )
        yield ReplyDone(result=result)

    async def generate_json(
        self,
        request: EngineRequest,
        *,
        response_json_schema: Mapping[str, Any] | None = None,
    ) -> ReplyResult:
        """Collect one JSON response over the stateless OpenAI Responses stream."""
        del response_json_schema
        return await collect_stream(self.stream(request))

    async def aclose(self) -> None:
        """Close the underlying async HTTP client."""
        await self._client.close()
