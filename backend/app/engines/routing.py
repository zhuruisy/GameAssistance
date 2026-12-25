"""Provider-explicit role routing helpers shared by engines, agent, and settings.

This module uses only stdlib plus ``app.config`` so it stays fast to import
and never pulls in provider SDKs or FastAPI.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.config import EngineName, Settings

DISABLED_DECISION_SPEC = "disabled"
PROVIDER_ORDER: tuple[EngineName, ...] = ("gemini", "openrouter", "openai")
_EXPLICIT_PREFIX_MAP: dict[str, EngineName] = {
    "gemini": "gemini",
    "google_genai": "gemini",
    "openrouter": "openrouter",
    "openai": "openai",
}


def has_configured_api_key(settings: Settings, provider: EngineName) -> bool:
    """Return ``True`` when ``settings`` holds a non-empty key for ``provider``."""
    secret_field = f"{provider}_api_key"
    secret_holder = getattr(settings, secret_field, None)
    if secret_holder is None:
        return False
    secret_value = secret_holder.get_secret_value()
    return isinstance(secret_value, str) and bool(secret_value.strip())


def list_configured_providers(settings: Settings) -> tuple[EngineName, ...]:
    """Return providers that currently have a non-empty API key configured."""
    return tuple(
        provider for provider in PROVIDER_ORDER if has_configured_api_key(settings, provider)
    )


def format_model_spec(provider: EngineName, model: str) -> str:
    """Format an explicit ``<provider>:<model_id>`` routing spec."""
    return f"{provider}:{model.strip()}"


def is_native_decision_model(provider: EngineName, model: str) -> bool:
    """Return ``True`` only for dedicated low-cost Decisions API models.

    Supports both Google Gemini's native Decisions API (``gemini-decision-*``)
    and OpenRouter's dedicated ``POST /api/v1/decisions`` endpoint (e.g.
    ``google/gemini-decision-2``, ``typesafe/jev-1.16``, ``liquid/d1.3``).
    """
    cleaned = model.strip().lower()
    if not cleaned:
        return False
    if provider == "gemini":
        return "decision" in cleaned
    if provider == "openrouter":
        return "/" in cleaned
    return False


def is_disabled_decision_spec(raw_spec: str | None) -> bool:
    """Return ``True`` when a decision role spec explicitly disables decision routing."""
    if raw_spec is None:
        return False
    return raw_spec.strip().lower() in (DISABLED_DECISION_SPEC, "none")


def parse_model_spec(
    raw_spec: str,
    *,
    fallback_provider: EngineName,
) -> tuple[EngineName, str]:
    """Parse an explicit or legacy model identifier into ``(provider, model_id)``."""
    stripped = raw_spec.strip()
    if not stripped:
        raise ValueError("Model spec must not be empty.")

    if ":" in stripped:
        prefix, remainder = stripped.split(":", 1)
        normalized_prefix = prefix.strip().lower()
        if normalized_prefix in _EXPLICIT_PREFIX_MAP:
            cleaned_model = remainder.strip()
            if not cleaned_model:
                raise ValueError(
                    f"Model spec {raw_spec!r} is missing a model identifier after ':'."
                )
            return _EXPLICIT_PREFIX_MAP[normalized_prefix], cleaned_model

    if (
        fallback_provider == "gemini"
        and "/" in stripped
        and not stripped.startswith("models/")
    ):
        return "openrouter", stripped

    lowered = stripped.lower()
    if lowered.startswith(("gemini-", "gemma-")):
        return "gemini", stripped
    if lowered.startswith(("gpt-", "o1", "o3", "o4")):
        return "openai", stripped

    return fallback_provider, stripped


@dataclass(frozen=True)
class ResolvedModelSlot:
    """Concrete provider/model assignment for one assistant role."""

    provider: EngineName | None
    model: str | None
    spec: str
    disabled: bool = False

    def to_dict(self) -> dict[str, Any]:
        """Serialize this slot into a JSON-safe dictionary for API responses."""
        return {
            "provider": self.provider,
            "model": self.model,
            "spec": self.spec,
            "disabled": self.disabled,
        }


@dataclass(frozen=True)
class ResolvedModelRoutes:
    """Effective resolved slots for every inner and outer model role."""

    base_provider: EngineName
    fast: ResolvedModelSlot
    medium: ResolvedModelSlot
    strong: ResolvedModelSlot
    utility: ResolvedModelSlot
    decision: ResolvedModelSlot
    agent: ResolvedModelSlot

    def to_dict(self) -> dict[str, dict[str, Any]]:
        """Serialize every role slot into a JSON-safe dictionary."""
        return {
            "strong": self.strong.to_dict(),
            "medium": self.medium.to_dict(),
            "fast": self.fast.to_dict(),
            "decision": self.decision.to_dict(),
            "utility": self.utility.to_dict(),
            "agent": self.agent.to_dict(),
        }


def _make_slot(provider: EngineName, model: str) -> ResolvedModelSlot:
    cleaned_model = model.strip()
    return ResolvedModelSlot(
        provider=provider,
        model=cleaned_model,
        spec=format_model_spec(provider, cleaned_model),
        disabled=False,
    )


def _legacy_model_for(
    settings: Settings,
    provider: EngineName,
    role: str,
) -> str:
    if provider == "openrouter":
        if role == "fast":
            return settings.openrouter_model
        if role == "medium":
            return settings.openrouter_medium_model
        if role == "strong":
            return settings.openrouter_strong_model
        return settings.openrouter_utility_model or settings.openrouter_model
    if provider == "openai":
        if role == "fast":
            return settings.openai_model
        if role == "medium":
            return settings.openai_medium_model or settings.openai_strong_model
        if role == "strong":
            return settings.openai_strong_model
        return settings.openai_model
    if role == "fast":
        return settings.gemini_model
    if role == "medium":
        return settings.gemini_medium_model
    if role == "strong":
        return settings.gemini_strong_model
    return settings.gemini_utility_model


def resolve_effective_model_routes(settings: Settings) -> ResolvedModelRoutes:
    """Resolve concrete provider+model slots using key-aware defaults and explicit specs.

    Key-aware fallback guarantees that a user who configures only an OpenRouter
    or OpenAI-compatible API key never hits a missing ``GEMINI_API_KEY`` error
    merely because ``settings.engine`` defaults to ``"gemini"``.
    """
    configured_providers = list_configured_providers(settings)
    if (
        not configured_providers
        or has_configured_api_key(settings, settings.engine)
    ):
        base_provider: EngineName = settings.engine
    else:
        base_provider = configured_providers[0]

    def _resolve_generation_slot(
        explicit_spec: str | None,
        role: str,
    ) -> ResolvedModelSlot:
        if explicit_spec and explicit_spec.strip():
            provider, model = parse_model_spec(
                explicit_spec,
                fallback_provider=base_provider,
            )
            return _make_slot(provider, model)
        legacy_model = _legacy_model_for(settings, base_provider, role)
        provider, model = parse_model_spec(
            legacy_model,
            fallback_provider=base_provider,
        )
        return _make_slot(provider, model)

    fast_slot = _resolve_generation_slot(settings.fast_model_spec, "fast")
    medium_slot = _resolve_generation_slot(settings.medium_model_spec, "medium")
    strong_slot = _resolve_generation_slot(settings.strong_model_spec, "strong")

    if settings.utility_model_spec and settings.utility_model_spec.strip():
        utility_provider, utility_model = parse_model_spec(
            settings.utility_model_spec,
            fallback_provider=base_provider,
        )
        utility_slot = _make_slot(utility_provider, utility_model)
    elif settings.medium_model_spec and settings.medium_model_spec.strip():
        utility_slot = medium_slot
    else:
        utility_slot = _resolve_generation_slot(None, "utility")

    if settings.agent_model and settings.agent_model.strip():
        agent_provider, agent_model = parse_model_spec(
            settings.agent_model,
            fallback_provider=base_provider,
        )
        agent_slot = _make_slot(agent_provider, agent_model)
    else:
        agent_slot = medium_slot

    raw_decision_spec = (
        settings.decision_model_spec.strip()
        if settings.decision_model_spec and settings.decision_model_spec.strip()
        else None
    )
    if raw_decision_spec is not None:
        if is_disabled_decision_spec(raw_decision_spec):
            decision_slot = ResolvedModelSlot(
                provider=None,
                model=None,
                spec=DISABLED_DECISION_SPEC,
                disabled=True,
            )
        else:
            decision_provider, decision_model = parse_model_spec(
                raw_decision_spec,
                fallback_provider=base_provider,
            )
            if is_native_decision_model(decision_provider, decision_model):
                decision_slot = _make_slot(decision_provider, decision_model)
            else:
                # Non-specialist VLMs are never run on the 5s decision heartbeat;
                # safely fall back to Plan B instead of burning extra vision calls.
                decision_slot = ResolvedModelSlot(
                    provider=None,
                    model=None,
                    spec=DISABLED_DECISION_SPEC,
                    disabled=True,
                )
    elif has_configured_api_key(settings, "gemini"):
        decision_slot = _make_slot("gemini", settings.gemini_decision_model)
    elif not configured_providers and settings.engine == "gemini":
        decision_slot = _make_slot("gemini", settings.gemini_decision_model)
    else:
        decision_slot = ResolvedModelSlot(
            provider=None,
            model=None,
            spec=DISABLED_DECISION_SPEC,
            disabled=True,
        )

    return ResolvedModelRoutes(
        base_provider=base_provider,
        fast=fast_slot,
        medium=medium_slot,
        strong=strong_slot,
        utility=utility_slot,
        decision=decision_slot,
        agent=agent_slot,
    )


__all__ = [
    "DISABLED_DECISION_SPEC",
    "PROVIDER_ORDER",
    "ResolvedModelRoutes",
    "ResolvedModelSlot",
    "format_model_spec",
    "has_configured_api_key",
    "is_disabled_decision_spec",
    "is_native_decision_model",
    "list_configured_providers",
    "parse_model_spec",
    "resolve_effective_model_routes",
]
