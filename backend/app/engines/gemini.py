"""Engine that talks to Gemini models through Google's official google-genai SDK.

It uses the Gemini Developer API with a Google AI Studio API key, not Vertex
AI. Every call is stateless: the system prompt, text-only history, current text
and optional images are sent in full each time, and the SDK keeps no
conversation between calls.

Two surfaces are exposed on ``GeminiEngine``:

- ``stream(request)`` implements the provider-agnostic async ``Engine``
  protocol over ``generate_content_stream`` (``v1``), routing across 4 tiers:
  ``"utility"`` -> ``gemini-4-helium`` (``minimal`` thinking for accurate,
  non-hallucinating match notes), ``"fast"`` -> ``gemini-3.6-flash``
  (``minimal`` / 0 thinking for fast emotional companion reactions),
  ``"medium"`` -> ``gemini-4-helium`` (``low`` thinking for in-game tactical
  suggestions), and ``"strong"`` -> ``gemini-4-neon`` (``low`` thinking for
  deep macro coaching).
- ``decide(...)`` calls the Gemini Decisions API (``v1beta``,
  ``gemini-decision-2``), returning calibrated probabilities with 0 output
  tokens for routing, state-update and capture-mode checks.

Data use depends on the key's tier, not on a request option. Google's
pricing page says content sent on the free tier is used to improve its
products, and content sent on the paid tier is not.
"""

import base64
import time
from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from google import genai
from google.genai import errors, types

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
)

ThinkingLevel = Literal["minimal", "low", "medium", "high", "xhigh"]
MediaResolution = Literal["low", "medium", "high", "ultra_high"]


@dataclass
class DecisionResult:
    """One completed Gemini Decisions API call (0 output tokens)."""

    answers: dict[str, Any]
    model: str
    total_s: float
    input_tokens: int
    image_tokens: int
    output_tokens: int = 0


def api_key_from(settings: Settings) -> str:
    """Return the Gemini key, or raise ``EngineError`` if .env has none."""
    if settings.gemini_api_key is None:
        raise EngineError("GEMINI_API_KEY is missing. Add it to .env.")
    return settings.gemini_api_key.get_secret_value()


def default_thinking_for(model: str) -> ThinkingLevel:
    """Pick the default lightweight thinking level for a Gemini 3 or 4 model.

    ``minimal`` is used for Flash-Lite and most Flash models. Gemini 4 models
    (including ``gemini-4-helium``, which supports ``minimal``..``xhigh``),
    Pro, ``gemini-3.7-flash`` and ``gemini-3.8-flash`` default to ``low`` for
    the best balance of latency and visual accuracy; callers can still pass
    ``fast_thinking="minimal"`` explicitly for ``gemini-4-helium``.
    """
    if (
        model.startswith("gemini-4")
        or "pro" in model
        or "3.7-flash" in model
        or "3.8-flash" in model
    ):
        return "low"
    return "minimal"


def minimal_thinking_for(model: str) -> ThinkingLevel:
    """Pick the lightest thinking level accepted by ``model`` for utility tasks.

    ``gemini-4-helium`` and most Flash / Flash-Lite models accept ``minimal``
    (fastest and cheapest for state extraction). Models that reject ``minimal``
    (other Gemini 4 variants, Pro, ``3.7-flash``, ``3.8-flash``) fall back to
    ``low``.
    """
    if "helium" in model:
        return "minimal"
    return default_thinking_for(model)


def _resolve_effective_max_output_tokens(
    model: str,
    thinking: ThinkingLevel,
    requested: int | None,
) -> int | None:
    """Prevent thinking-capable Gemini models from hitting empty MAX_TOKENS on small caps.

    Gemini counts hidden thinking tokens together with visible output tokens
    under ``max_output_tokens``. Tiny ceilings like 120 work for 0-thinking
    models (such as ``gemini-3.6-flash``), but starve Gemini 4 / thinking
    models before emitting any visible text.
    """
    if requested is None:
        return None
    if thinking != "minimal":
        return max(requested, 2048)
    lowered = model.lower()
    if lowered.startswith("gemini-4") or "pro" in lowered:
        return max(requested, 1024)
    return requested


def build_contents(
    user_text: str,
    *,
    images: Sequence[bytes] = (),
    history: Sequence[Turn] = (),
    mime_type: str = "image/jpeg",
    media_resolution: MediaResolution | None = None,
) -> list[types.Content]:
    """Build Gemini ``contents``: text-only history, then images + current text.

    Google's guide recommends putting images before the text in the user turn.
    ``media_resolution`` sets how many tokens each image costs. On Gemini 3
    and 4 that is low ~264, medium ~527, high ~1100 and ultra_high ~2205, and
    ``None`` leaves it to the server (~1100). Unlike OpenAI, the count does
    not depend on the image's pixel size.
    """
    contents: list[types.Content] = []
    for turn in history:
        gemini_role = "model" if turn.role == "assistant" else "user"
        contents.append(
            types.Content(role=gemini_role, parts=[types.Part.from_text(text=turn.text)])
        )

    parts: list[types.Part] = []
    level = f"MEDIA_RESOLUTION_{media_resolution.upper()}" if media_resolution else None
    for data in images:
        parts.append(
            types.Part.from_bytes(data=data, mime_type=mime_type, media_resolution=level)
        )
    parts.append(types.Part.from_text(text=user_text))
    contents.append(types.Content(role="user", parts=parts))
    return contents


def _describe_api_error(err: errors.APIError) -> str:
    """Turn a Gemini APIError into one readable line.

    Google's error replies do not repeat the API key (checked on 2026-12-02
    with a fake key), so the server's own message is safe to show. A bad key
    comes back as 400 INVALID_ARGUMENT with the reason API_KEY_INVALID.
    """
    if "API_KEY_INVALID" in str(err.details):
        return "Gemini rejected the API key. Check GEMINI_API_KEY in .env."
    return f"Gemini request failed: {err.code} {err.status}: {err.message}"


def _describe_unexpected_error(err: Exception) -> str:
    """Turn a network or v1beta SDK error into a safe readable message."""
    text = str(err)
    if "API_KEY_INVALID" in text:
        return "Gemini rejected the API key. Check GEMINI_API_KEY in .env."
    return f"Gemini request failed ({type(err).__name__}): {text}"


def _reply_from_stream_state(
    *,
    chunks: list[str],
    model: str,
    model_version: str | None,
    ttft_s: float | None,
    total_s: float,
    usage: types.GenerateContentResponseUsageMetadata | None,
    finish_reason: types.FinishReason | None,
) -> ReplyResult:
    text = "".join(chunks)
    if not text and finish_reason != types.FinishReason.STOP:
        raise EngineError(f"Gemini returned no text (finish reason: {finish_reason}).")

    if usage is None:
        usage = types.GenerateContentResponseUsageMetadata()
    thinking_tokens = usage.thoughts_token_count or 0
    image_tokens = sum(
        detail.token_count or 0
        for detail in usage.prompt_tokens_details or []
        if detail.modality == types.MediaModality.IMAGE
    )

    return ReplyResult(
        text=text,
        model=model_version or model,
        ttft_s=ttft_s,
        total_s=total_s,
        input_tokens=usage.prompt_token_count or 0,
        output_tokens=(usage.candidates_token_count or 0) + thinking_tokens,
        reasoning_tokens=thinking_tokens,
        cached_tokens=usage.cached_content_token_count or 0,
        image_tokens=image_tokens,
    )


class GeminiEngine:
    """Stateless async engine backed by Google's ``google-genai`` SDK."""

    def __init__(
        self,
        api_key: str,
        *,
        fast_model: str = "gemini-3.6-flash",
        utility_model: str | None = "gemini-4-helium",
        medium_model: str = "gemini-4-helium",
        strong_model: str = "gemini-4-neon",
        decision_model: str = "gemini-decision-2",
        fast_resolution: MediaResolution | None = "high",
        medium_resolution: MediaResolution | None = "high",
        strong_resolution: MediaResolution | None = "high",
        fast_thinking: ThinkingLevel | None = None,
        utility_thinking: ThinkingLevel | None = None,
        medium_thinking: ThinkingLevel | None = None,
        strong_thinking: ThinkingLevel | None = None,
    ) -> None:
        self._client = genai.Client(api_key=api_key)
        self.fast_model = fast_model
        self.utility_model = utility_model or fast_model
        self.medium_model = medium_model
        self.strong_model = strong_model
        self.decision_model = decision_model
        self.fast_resolution = fast_resolution
        self.medium_resolution = medium_resolution
        self.strong_resolution = strong_resolution
        self.fast_thinking = fast_thinking
        self.utility_thinking = utility_thinking
        self.medium_thinking = medium_thinking
        self.strong_thinking = strong_thinking

    @classmethod
    def from_settings(cls, settings: Settings) -> "GeminiEngine":
        return cls(
            api_key_from(settings),
            fast_model=settings.gemini_model,
            utility_model=settings.gemini_utility_model,
            medium_model=settings.gemini_medium_model,
            strong_model=settings.gemini_strong_model,
            decision_model=settings.gemini_decision_model,
            fast_resolution=settings.gemini_media_resolution,
            medium_resolution=settings.gemini_medium_media_resolution,
            strong_resolution=settings.gemini_strong_media_resolution,
            fast_thinking=settings.gemini_fast_thinking,
            utility_thinking=settings.gemini_utility_thinking,
            medium_thinking=settings.gemini_medium_thinking,
            strong_thinking=settings.gemini_strong_thinking,
        )

    def _config_for_tier(
        self, tier: Tier
    ) -> tuple[str, MediaResolution | None, ThinkingLevel]:
        if tier == "strong":
            model = self.strong_model
            resolution = self.strong_resolution
            thinking = self.strong_thinking or default_thinking_for(model)
        elif tier == "medium":
            model = self.medium_model
            resolution = self.medium_resolution
            thinking = self.medium_thinking or default_thinking_for(model)
        elif tier == "utility":
            model = self.utility_model
            resolution = self.fast_resolution
            thinking = self.utility_thinking or minimal_thinking_for(model)
        else:
            model = self.fast_model
            resolution = self.fast_resolution
            thinking = self.fast_thinking or minimal_thinking_for(model)
        return model, resolution, thinking

    async def stream(self, request: EngineRequest) -> AsyncIterator[EngineEvent]:
        """Stream one stateless request and finish with a ``ReplyDone`` event."""
        model, resolution, thinking = self._config_for_tier(request.tier)
        if request.prefer_minimal_thinking:
            thinking = minimal_thinking_for(model)
        # Gemma 4 models reject per-part media_resolution with HTTP 400.
        effective_resolution = (
            None
            if not request.images or model.startswith("gemma-")
            else resolution
        )
        contents = build_contents(
            request.text,
            images=request.images,
            history=request.history,
            mime_type=request.mime_type,
            media_resolution=effective_resolution,
        )
        thinking_config_kwargs: dict[str, Any] = {"thinking_level": thinking}
        if not model.startswith("gemma-") and thinking != "minimal":
            thinking_config_kwargs["include_thoughts"] = True
        config_kwargs: dict[str, Any] = {
            "system_instruction": request.instructions,
            "thinking_config": types.ThinkingConfig(**thinking_config_kwargs),
        }
        effective_max_output_tokens = _resolve_effective_max_output_tokens(
            model, thinking, request.max_output_tokens
        )
        if effective_max_output_tokens is not None:
            config_kwargs["max_output_tokens"] = effective_max_output_tokens
        config = types.GenerateContentConfig(**config_kwargs)

        chunks: list[str] = []
        ttft_s: float | None = None
        usage: types.GenerateContentResponseUsageMetadata | None = None
        model_version: str | None = None
        finish_reason: types.FinishReason | None = None
        started = time.perf_counter()

        try:
            response_stream = await self._client.aio.models.generate_content_stream(
                model=model,
                contents=contents,
                config=config,
            )
            async for chunk in response_stream:
                if chunk.prompt_feedback and chunk.prompt_feedback.block_reason:
                    raise EngineError(
                        f"Gemini blocked the prompt: {chunk.prompt_feedback.block_reason}"
                    )
                if chunk.candidates:
                    first_candidate = chunk.candidates[0]
                    candidate_content = getattr(first_candidate, "content", None)
                    candidate_parts = getattr(candidate_content, "parts", None) or ()
                    for part in candidate_parts:
                        if getattr(part, "thought", False) is True:
                            yield ThinkingDelta(
                                text=str(getattr(part, "text", "") or "")
                            )
                # .text joins the chunk's text parts and skips thinking parts.
                text = chunk.text
                if text:
                    if ttft_s is None:
                        ttft_s = time.perf_counter() - started
                    chunks.append(text)
                    yield TextDelta(text=text)
                if chunk.usage_metadata is not None:
                    usage = chunk.usage_metadata
                if chunk.model_version:
                    model_version = chunk.model_version
                if chunk.candidates and chunk.candidates[0].finish_reason:
                    finish_reason = chunk.candidates[0].finish_reason
        except EngineError:
            raise
        except errors.APIError as err:
            raise EngineError(_describe_api_error(err)) from err
        except Exception as err:
            raise EngineError(_describe_unexpected_error(err)) from err

        result = _reply_from_stream_state(
            chunks=chunks,
            model=model,
            model_version=model_version,
            ttft_s=ttft_s,
            total_s=time.perf_counter() - started,
            usage=usage,
            finish_reason=finish_reason,
        )
        yield ReplyDone(result=result)

    async def generate_json(
        self,
        request: EngineRequest,
        *,
        response_json_schema: Mapping[str, Any] | None = None,
    ) -> ReplyResult:
        """Execute one non-streaming structured JSON call via ``generate_content``."""
        model, resolution, thinking = self._config_for_tier(request.tier)
        if request.prefer_minimal_thinking:
            thinking = minimal_thinking_for(model)
        effective_resolution = (
            None
            if not request.images or model.startswith("gemma-")
            else resolution
        )
        contents = build_contents(
            request.text,
            images=request.images,
            history=request.history,
            mime_type=request.mime_type,
            media_resolution=effective_resolution,
        )
        config_kwargs: dict[str, Any] = {
            "system_instruction": request.instructions,
            "thinking_config": types.ThinkingConfig(thinking_level=thinking),
            "response_mime_type": "application/json",
        }
        if response_json_schema is not None:
            config_kwargs["response_json_schema"] = dict(response_json_schema)
        effective_max_output_tokens = _resolve_effective_max_output_tokens(
            model, thinking, request.max_output_tokens
        )
        if effective_max_output_tokens is not None:
            config_kwargs["max_output_tokens"] = effective_max_output_tokens
        config = types.GenerateContentConfig(**config_kwargs)

        started = time.perf_counter()
        try:
            response = await self._client.aio.models.generate_content(
                model=model,
                contents=contents,
                config=config,
            )
        except EngineError:
            raise
        except errors.APIError as err:
            raise EngineError(_describe_api_error(err)) from err
        except Exception as err:
            raise EngineError(_describe_unexpected_error(err)) from err

        if response.prompt_feedback and response.prompt_feedback.block_reason:
            raise EngineError(
                f"Gemini blocked the prompt: {response.prompt_feedback.block_reason}"
            )
        text = response.text or ""
        finish_reason = (
            response.candidates[0].finish_reason
            if response.candidates and response.candidates[0].finish_reason
            else None
        )
        total_seconds = time.perf_counter() - started
        return _reply_from_stream_state(
            chunks=[text] if text else [],
            model=model,
            model_version=response.model_version,
            ttft_s=total_seconds if text else None,
            total_s=total_seconds,
            usage=response.usage_metadata,
            finish_reason=finish_reason,
        )

    async def decide(
        self,
        *,
        text: str,
        questions: Mapping[str, Any],
        images: Sequence[bytes] = (),
        mime_type: str = "image/jpeg",
        resolution: MediaResolution = "medium",
    ) -> DecisionResult:
        """Evaluate parallel closed-set questions via the Decisions API (``v1beta``)."""
        input_blocks: list[dict[str, Any]] = [{"type": "text", "text": text}]
        for data in images:
            input_blocks.append(
                {
                    "type": "image",
                    "data": base64.b64encode(data).decode("ascii"),
                    "mime_type": mime_type,
                    "resolution": resolution,
                }
            )

        started = time.perf_counter()
        try:
            response = await self._client.aio.decisions.create(
                model=self.decision_model,
                input=input_blocks,
                questions=questions,
                api_version="v1beta",
            )
        except errors.APIError as err:
            raise EngineError(_describe_api_error(err)) from err
        except Exception as err:
            raise EngineError(_describe_unexpected_error(err)) from err

        total_s = time.perf_counter() - started
        usage = response.usage
        input_tokens = int(usage.total_input_tokens or 0) if usage else 0
        output_tokens = int(usage.total_output_tokens or 0) if usage else 0
        image_tokens = sum(
            int(mod.tokens or 0)
            for mod in (usage.input_tokens_by_modality or [] if usage else [])
            if mod.modality == "image"
        )
        return DecisionResult(
            answers=dict(response.answers or {}),
            model=self.decision_model,
            total_s=total_s,
            input_tokens=input_tokens,
            image_tokens=image_tokens,
            output_tokens=output_tokens,
        )

    async def aclose(self) -> None:
        """Close the underlying async HTTP client."""
        await self._client.aio.aclose()
