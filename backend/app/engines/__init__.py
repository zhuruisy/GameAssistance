"""Model engines package.

``create_engine`` lazily imports only the configured provider modules so unused
SDKs (or future agent frameworks) do not slow down startup or require
installation. Also supports hybrid routing (for example, OpenRouter open-weights
VLMs paired with Gemini's ``Decision 2`` router, or mixing ``provider/model``
OpenRouter slugs into individual Gemini tiers).
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping, Sequence
from typing import Any

from app.config import GeminiResolution, Settings
from app.engines.base import (
    Engine,
    EngineError,
    EngineEvent,
    EngineRequest,
    ReplyDone,
    ReplyResult,
    StructuredJsonCapable,
    TextDelta,
    Tier,
    Turn,
    collect_stream,
)


class CompositeRoutingEngine:
    """Dispatches ``stream(request)`` per tier across engines and delegates ``decide()``.

    Used when:
    1. ``ENGINE=openrouter`` and ``GEMINI_API_KEY`` is also present (so
       ``gemini-decision-2`` continues providing fast calibrated routing while
       OpenRouter serves all 4 generation tiers), or
    2. ``ENGINE=gemini`` and one or more tier models use an OpenRouter
       ``provider/model`` slug (for example ``--fast-model qwen/qwen3-vl-30b-a3b-instruct``
       paired with ``medium=gemini-4-helium`` and ``strong=gemini-4-neon``).
    """

    def __init__(
        self,
        *,
        tier_engines: Mapping[Tier, Engine],
        decision_engine: Any,
        owned_engines: Sequence[Engine],
    ) -> None:
        self._tier_engines = dict(tier_engines)
        self._decision_engine = decision_engine
        self._owned_engines = tuple(owned_engines)

    async def stream(self, request: EngineRequest) -> AsyncIterator[EngineEvent]:
        target_engine = self._tier_engines[request.tier]
        async for event in target_engine.stream(request):
            yield event

    async def generate_json(
        self,
        request: EngineRequest,
        *,
        response_json_schema: Mapping[str, Any] | None = None,
    ) -> ReplyResult:
        target_engine = self._tier_engines[request.tier]
        if isinstance(target_engine, StructuredJsonCapable):
            return await target_engine.generate_json(
                request,
                response_json_schema=response_json_schema,
            )
        return await collect_stream(target_engine.stream(request))

    async def decide(
        self,
        *,
        text: str,
        questions: Mapping[str, Any],
        images: Sequence[bytes] = (),
        mime_type: str = "image/jpeg",
        resolution: GeminiResolution = "medium",
    ) -> Any:
        return await self._decision_engine.decide(
            text=text,
            questions=questions,
            images=images,
            mime_type=mime_type,
            resolution=resolution,
        )

    async def aclose(self) -> None:
        errors: list[BaseException] = []
        for engine in self._owned_engines:
            try:
                await engine.aclose()
            except BaseException as error:  # noqa: BLE001
                errors.append(error)
        if errors:
            raise errors[0]


def describe_configured_models(settings: Settings) -> dict[str, str | None]:
    """Return a clean summary of active model IDs per role for banners and logs."""
    if settings.engine == "openrouter":
        decision_model = (
            settings.gemini_decision_model
            if settings.gemini_api_key is not None
            else None
        )
        return {
            "decision": decision_model,
            "utility": settings.openrouter_utility_model or settings.openrouter_model,
            "fast": settings.openrouter_model,
            "medium": settings.openrouter_medium_model,
            "strong": settings.openrouter_strong_model,
        }
    if settings.engine == "openai":
        return {
            "decision": None,
            "utility": settings.openai_model,
            "fast": settings.openai_model,
            "medium": settings.openai_medium_model or settings.openai_strong_model,
            "strong": settings.openai_strong_model,
        }
    return {
        "decision": settings.gemini_decision_model,
        "utility": settings.gemini_utility_model,
        "fast": settings.gemini_model,
        "medium": settings.gemini_medium_model,
        "strong": settings.gemini_strong_model,
    }


def _is_openrouter_slug(model_name: str) -> bool:
    """OpenRouter model IDs always look like ``vendor/model`` (never ``models/...``)."""
    stripped = model_name.strip()
    return "/" in stripped and not stripped.startswith("models/")


def create_engine(settings: Settings) -> Engine:
    """Build the configured engine (including optional hybrid routing) from ``settings``."""
    if settings.engine == "gemini":
        from app.engines.gemini import GeminiEngine

        gemini_engine = GeminiEngine.from_settings(settings)
        tier_models: dict[Tier, str] = {
            "fast": gemini_engine.fast_model,
            "utility": gemini_engine.utility_model,
            "medium": gemini_engine.medium_model,
            "strong": gemini_engine.strong_model,
        }
        openrouter_tiers = {
            tier: model_id
            for tier, model_id in tier_models.items()
            if _is_openrouter_slug(model_id)
        }
        if not openrouter_tiers:
            return gemini_engine

        from app.engines.openrouter import OpenRouterEngine, api_key_from

        openrouter_engine = OpenRouterEngine(
            api_key_from(settings),
            fast_model=openrouter_tiers.get("fast", settings.openrouter_model),
            utility_model=openrouter_tiers.get(
                "utility",
                openrouter_tiers.get("fast", settings.openrouter_model),
            ),
            medium_model=openrouter_tiers.get(
                "medium", settings.openrouter_medium_model
            ),
            strong_model=openrouter_tiers.get(
                "strong", settings.openrouter_strong_model
            ),
            reasoning_enabled=settings.openrouter_reasoning_enabled,
        )
        tier_engines: dict[Tier, Engine] = {
            tier: (openrouter_engine if tier in openrouter_tiers else gemini_engine)
            for tier in ("utility", "fast", "medium", "strong")
        }
        return CompositeRoutingEngine(
            tier_engines=tier_engines,
            decision_engine=gemini_engine,
            owned_engines=(gemini_engine, openrouter_engine),
        )

    if settings.engine == "openrouter":
        from app.engines.openrouter import OpenRouterEngine

        openrouter_engine = OpenRouterEngine.from_settings(settings)
        if settings.gemini_api_key is None:
            return openrouter_engine

        from app.engines.gemini import GeminiEngine

        gemini_decision_engine = GeminiEngine.from_settings(settings)
        return CompositeRoutingEngine(
            tier_engines={
                "utility": openrouter_engine,
                "fast": openrouter_engine,
                "medium": openrouter_engine,
                "strong": openrouter_engine,
            },
            decision_engine=gemini_decision_engine,
            owned_engines=(openrouter_engine, gemini_decision_engine),
        )

    if settings.engine == "openai":
        from app.engines.openai_responses import OpenAIResponsesEngine

        return OpenAIResponsesEngine.from_settings(settings)

    raise EngineError(f"Unknown engine: {settings.engine!r}")


__all__ = [
    "CompositeRoutingEngine",
    "Engine",
    "EngineError",
    "EngineEvent",
    "EngineRequest",
    "ReplyDone",
    "ReplyResult",
    "StructuredJsonCapable",
    "TextDelta",
    "Tier",
    "Turn",
    "collect_stream",
    "create_engine",
    "describe_configured_models",
]
