"""Role auto-matching recommendations across connected provider catalogs."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from app.config import EngineName
from app.engines.catalog.models import (
    ROLE_DEFAULT_CANDIDATES,
    DiscoveredModel,
    ProviderCatalogResult,
)
from app.engines.routing import DISABLED_DECISION_SPEC


def _match_candidate(
    candidate_spec: str,
    available_models: Sequence[DiscoveredModel],
) -> DiscoveredModel | None:
    candidate_lower = candidate_spec.strip().lower()
    if ":" in candidate_lower:
        _, candidate_id = candidate_lower.split(":", 1)
    else:
        candidate_id = candidate_lower

    # 1. Exact <provider>:<id> match.
    for model in available_models:
        if model.spec.lower() == candidate_lower:
            return model

    # 2. Exact <id> match across any connected provider.
    for model in available_models:
        if model.id.lower() == candidate_id:
            return model

    # 3. Vendor-stripped suffix match for self-hosted/compatible gateways.
    candidate_suffix = (
        candidate_id.split("/", 1)[1] if "/" in candidate_id else candidate_id
    )
    for model in available_models:
        model_suffix = (
            model.id.lower().split("/", 1)[1]
            if "/" in model.id
            else model.id.lower()
        )
        if model_suffix == candidate_suffix:
            return model

    return None


def recommend_role_models(
    catalogs: Mapping[EngineName, ProviderCatalogResult],
) -> dict[str, str | None]:
    """Recommend best ``<provider>:<id>`` specs for ``strong``, ``medium``, ``fast``, and ``decision``."""
    available_models: list[DiscoveredModel] = []
    for provider in ("gemini", "openrouter", "openai"):
        catalog = catalogs.get(provider)
        if catalog is not None and catalog.ok:
            available_models.extend(catalog.models)

    if not available_models:
        return {
            "strong": None,
            "medium": None,
            "fast": None,
            "decision": None,
        }

    chat_models = [model for model in available_models if not model.is_decision_specialist]
    vision_chat_models = [model for model in chat_models if model.supports_vision]
    decision_specialists = [
        model for model in available_models if model.is_decision_specialist
    ]
    first_vision_spec = (
        vision_chat_models[0].spec
        if vision_chat_models
        else (chat_models[0].spec if chat_models else None)
    )

    recommendations: dict[str, str | None] = {}
    for role in ("strong", "medium", "fast", "decision"):
        candidate_pool = decision_specialists if role == "decision" else chat_models
        matched_spec: str | None = None
        for candidate in ROLE_DEFAULT_CANDIDATES[role]:
            matched_model = _match_candidate(candidate, candidate_pool)
            if matched_model is not None:
                matched_spec = matched_model.spec
                break

        if matched_spec is None:
            if role == "decision":
                matched_spec = (
                    decision_specialists[0].spec
                    if decision_specialists
                    else DISABLED_DECISION_SPEC
                )
            else:
                matched_spec = first_vision_spec
        recommendations[role] = matched_spec

    return recommendations
