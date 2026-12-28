"""Model engines package.

``create_engine`` lazily imports only the configured provider modules so unused
SDKs do not slow down startup or require installation. Supports full 3-provider
mixing across Google Gemini, OpenRouter, and OpenAI / OpenAI-Compatible
endpoints (including custom ``openai_base_url``), native Gemini Decisions API
routing, and zero-overhead Plan B fallback when no native decision model is
enabled.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping, Sequence
from typing import Any

from app.config import (
    EngineName,
    GeminiResolution,
    Settings,
    is_official_openai_base_url,
    normalize_openai_base_url,
)
from app.engines.base import (
    Engine,
    EngineError,
    EngineEvent,
    EngineRequest,
    ReplyDone,
    ReplyResult,
    StructuredJsonCapable,
    TextDelta,
    ThinkingDelta,
    Tier,
    Turn,
    collect_stream,
)
from app.engines.routing import (
    DISABLED_DECISION_SPEC,
    PROVIDER_ORDER,
    ResolvedModelRoutes,
    ResolvedModelSlot,
    format_model_spec,
    has_configured_api_key,
    is_disabled_decision_spec,
    is_native_decision_model,
    list_configured_providers,
    parse_model_spec,
    resolve_effective_model_routes,
)


class CompositeTierEngine:
    """Dispatches ``stream()`` and ``generate_json()`` per tier across engines.

    Intentionally does **not** define ``decide()`` so
    ``isinstance(engine, DecisionCapable)`` evaluates to ``False`` when the
    user disables decision routing (Plan B fallback).
    """

    def __init__(
        self,
        *,
        tier_engines: Mapping[Tier, Engine],
        owned_engines: Sequence[Engine],
    ) -> None:
        self._tier_engines = dict(tier_engines)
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

    async def aclose(self) -> None:
        errors: list[BaseException] = []
        for engine in self._owned_engines:
            try:
                await engine.aclose()
            except BaseException as error:  # noqa: BLE001
                errors.append(error)
        if errors:
            raise errors[0]


class CompositeRoutingEngine(CompositeTierEngine):
    """Per-tier engine composite that also implements ``DecisionCapable``."""

    def __init__(
        self,
        *,
        tier_engines: Mapping[Tier, Engine],
        decision_engine: Any,
        owned_engines: Sequence[Engine],
    ) -> None:
        super().__init__(
            tier_engines=tier_engines,
            owned_engines=owned_engines,
        )
        self._decision_engine = decision_engine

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


def describe_configured_models(settings: Settings) -> dict[str, str | None]:
    """Return a clean summary of active model IDs per role for banners and logs."""
    routes = resolve_effective_model_routes(settings)
    return {
        "decision": None if routes.decision.disabled else routes.decision.model,
        "utility": routes.utility.model,
        "fast": routes.fast.model,
        "medium": routes.medium.model,
        "strong": routes.strong.model,
    }


def _build_provider_engine(
    provider: EngineName,
    settings: Settings,
    *,
    fast_model: str,
    utility_model: str,
    medium_model: str,
    strong_model: str,
    decision_model: str | None = None,
) -> Engine:
    if provider == "gemini":
        from app.engines.gemini import GeminiEngine, api_key_from

        return GeminiEngine(
            api_key_from(settings),
            fast_model=fast_model,
            utility_model=utility_model,
            medium_model=medium_model,
            strong_model=strong_model,
            decision_model=decision_model or settings.gemini_decision_model,
            fast_resolution=settings.gemini_media_resolution,
            medium_resolution=settings.gemini_medium_media_resolution,
            strong_resolution=settings.gemini_strong_media_resolution,
            fast_thinking=settings.gemini_fast_thinking,
            utility_thinking=settings.gemini_utility_thinking,
            medium_thinking=settings.gemini_medium_thinking,
            strong_thinking=settings.gemini_strong_thinking,
        )

    if provider == "openrouter":
        from app.engines.openrouter import OpenRouterEngine, api_key_from

        return OpenRouterEngine(
            api_key_from(settings),
            fast_model=fast_model,
            utility_model=utility_model,
            medium_model=medium_model,
            strong_model=strong_model,
            reasoning_enabled=settings.openrouter_reasoning_enabled,
        )

    if provider == "openai":
        normalized_base_url = normalize_openai_base_url(settings.openai_base_url)
        if not is_official_openai_base_url(normalized_base_url):
            from app.engines.openrouter import (
                OpenRouterEngine,
                openai_compatible_api_key_from,
            )

            assert normalized_base_url is not None
            return OpenRouterEngine(
                openai_compatible_api_key_from(settings),
                fast_model=fast_model,
                utility_model=utility_model,
                medium_model=medium_model,
                strong_model=strong_model,
                reasoning_enabled=False,
                include_reasoning_parameter=False,
                provider_label="OpenAI-Compatible",
                api_key_env_hint="OPENAI_API_KEY",
                endpoint_url=f"{normalized_base_url}/chat/completions",
            )

        from app.engines.openai_responses import OpenAIResponsesEngine, api_key_from

        return OpenAIResponsesEngine(
            api_key_from(settings),
            fast_model=fast_model,
            medium_model=medium_model,
            strong_model=strong_model,
        )

    raise EngineError(f"Unknown engine: {provider!r}")


def _has_native_decision(slot: ResolvedModelSlot) -> bool:
    return (
        not slot.disabled
        and slot.provider is not None
        and slot.model is not None
        and is_native_decision_model(slot.provider, slot.model)
    )


def _build_native_decision_client(
    slot: ResolvedModelSlot,
    settings: Settings,
    *,
    existing_engines: Mapping[EngineName, Engine] = (),
) -> tuple[Any, Engine | None]:
    """Return ``(decision_client, newly_owned_resource_or_None)`` for ``slot``."""
    assert slot.provider is not None and slot.model is not None
    if slot.provider == "gemini":
        existing_gemini = existing_engines.get("gemini")
        if existing_gemini is not None:
            return existing_gemini, None
        gemini_decision_engine = _build_provider_engine(
            "gemini",
            settings,
            fast_model=settings.gemini_model,
            utility_model=settings.gemini_utility_model,
            medium_model=settings.gemini_medium_model,
            strong_model=settings.gemini_strong_model,
            decision_model=slot.model,
        )
        return gemini_decision_engine, gemini_decision_engine

    if slot.provider == "openrouter":
        from app.engines.openrouter import OpenRouterDecisionClient, api_key_from

        decision_client = OpenRouterDecisionClient(
            api_key_from(settings),
            decision_model=slot.model,
        )
        return decision_client, decision_client

    raise EngineError(
        f"Provider {slot.provider!r} does not support a native Decisions API."
    )


def create_engine(settings: Settings) -> Engine:
    """Build the configured engine (single-provider, hybrid, or Plan B fallback)."""
    routes = resolve_effective_model_routes(settings)
    tier_slots: dict[Tier, ResolvedModelSlot] = {
        "fast": routes.fast,
        "utility": routes.utility,
        "medium": routes.medium,
        "strong": routes.strong,
    }

    tier_providers = {
        slot.provider for slot in tier_slots.values() if slot.provider is not None
    }
    use_native_decision = _has_native_decision(routes.decision)

    # Pure single-provider fast paths preserving exact engine instances.
    if len(tier_providers) == 1:
        only_provider = next(iter(tier_providers))
        single_engine = _build_provider_engine(
            only_provider,
            settings,
            fast_model=routes.fast.model or "",
            utility_model=routes.utility.model or "",
            medium_model=routes.medium.model or "",
            strong_model=routes.strong.model or "",
            decision_model=(
                routes.decision.model
                if use_native_decision
                and routes.decision.provider == "gemini"
                and routes.decision.model is not None
                else settings.gemini_decision_model
            ),
        )
        if only_provider == "gemini":
            if not use_native_decision:
                # Wrap in CompositeTierEngine so DecisionCapable is False.
                return CompositeTierEngine(
                    tier_engines={
                        "fast": single_engine,
                        "utility": single_engine,
                        "medium": single_engine,
                        "strong": single_engine,
                    },
                    owned_engines=(single_engine,),
                )
            if routes.decision.provider == "gemini":
                return single_engine
        elif not use_native_decision:
            return single_engine

        # Attach native Gemini or OpenRouter Decisions client onto single_engine.
        decision_client, extra_owned = _build_native_decision_client(
            routes.decision,
            settings,
            existing_engines={only_provider: single_engine},
        )
        owned_resources: list[Any] = [single_engine]
        if extra_owned is not None:
            owned_resources.append(extra_owned)
        return CompositeRoutingEngine(
            tier_engines={
                "fast": single_engine,
                "utility": single_engine,
                "medium": single_engine,
                "strong": single_engine,
            },
            decision_engine=decision_client,
            owned_engines=owned_resources,
        )

    # Multi-provider composite routing across any mix of Gemini/OpenRouter/OpenAI.
    provider_models: dict[EngineName, dict[Tier, str]] = {}
    for tier_name, slot in tier_slots.items():
        if slot.provider is None or slot.model is None:
            raise EngineError(f"Missing model assignment for tier {tier_name!r}.")
        provider_models.setdefault(slot.provider, {})[tier_name] = slot.model

    engines_by_provider: dict[EngineName, Engine] = {}
    owned_engines: list[Any] = []
    for provider_name, assigned_tiers in provider_models.items():
        fallback_models = {
            "fast": settings.gemini_model
            if provider_name == "gemini"
            else settings.openrouter_model
            if provider_name == "openrouter"
            else settings.openai_model,
            "utility": settings.gemini_utility_model
            if provider_name == "gemini"
            else settings.openrouter_utility_model or settings.openrouter_model
            if provider_name == "openrouter"
            else settings.openai_model,
            "medium": settings.gemini_medium_model
            if provider_name == "gemini"
            else settings.openrouter_medium_model
            if provider_name == "openrouter"
            else settings.openai_medium_model or settings.openai_strong_model,
            "strong": settings.gemini_strong_model
            if provider_name == "gemini"
            else settings.openrouter_strong_model
            if provider_name == "openrouter"
            else settings.openai_strong_model,
        }
        provider_engine = _build_provider_engine(
            provider_name,
            settings,
            fast_model=assigned_tiers.get("fast", fallback_models["fast"]),
            utility_model=assigned_tiers.get(
                "utility",
                assigned_tiers.get("fast", fallback_models["utility"]),
            ),
            medium_model=assigned_tiers.get("medium", fallback_models["medium"]),
            strong_model=assigned_tiers.get("strong", fallback_models["strong"]),
            decision_model=(
                routes.decision.model
                if use_native_decision
                and routes.decision.provider == "gemini"
                and routes.decision.model is not None
                else settings.gemini_decision_model
            ),
        )
        engines_by_provider[provider_name] = provider_engine
        owned_engines.append(provider_engine)

    tier_engines: dict[Tier, Engine] = {
        tier_name: engines_by_provider[slot.provider]
        for tier_name, slot in tier_slots.items()
        if slot.provider is not None
    }

    if not use_native_decision or routes.decision.model is None:
        return CompositeTierEngine(
            tier_engines=tier_engines,
            owned_engines=owned_engines,
        )

    decision_client, extra_owned = _build_native_decision_client(
        routes.decision,
        settings,
        existing_engines=engines_by_provider,
    )
    if extra_owned is not None:
        owned_engines.append(extra_owned)

    return CompositeRoutingEngine(
        tier_engines=tier_engines,
        decision_engine=decision_client,
        owned_engines=owned_engines,
    )


__all__ = [
    "CompositeRoutingEngine",
    "CompositeTierEngine",
    "DISABLED_DECISION_SPEC",
    "Engine",
    "EngineError",
    "EngineEvent",
    "EngineRequest",
    "PROVIDER_ORDER",
    "ReplyDone",
    "ReplyResult",
    "ResolvedModelRoutes",
    "ResolvedModelSlot",
    "StructuredJsonCapable",
    "TextDelta",
    "ThinkingDelta",
    "Tier",
    "Turn",
    "collect_stream",
    "create_engine",
    "describe_configured_models",
    "format_model_spec",
    "has_configured_api_key",
    "is_disabled_decision_spec",
    "is_native_decision_model",
    "list_configured_providers",
    "parse_model_spec",
    "resolve_effective_model_routes",
]
