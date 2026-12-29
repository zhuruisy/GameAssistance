"""Live provider model catalog discovery, TTL caching, and role auto-matching.

This module intentionally does **not** import FastAPI so it can be reused by
HTTP routes, CLI diagnostics, and offline tests. All API keys are transmitted
exclusively via HTTP headers (never query strings) and redacted from every
returned message.
"""

from __future__ import annotations

from app.engines.catalog.fetcher import fetch_provider_model_catalog
from app.engines.catalog.models import (
    DEFAULT_CATALOG_CACHE_TTL_SECONDS,
    DEFAULT_CATALOG_TIMEOUT_SECONDS,
    ROLE_DEFAULT_CANDIDATES,
    DiscoveredModel,
    ProviderCatalogCache,
    ProviderCatalogResult,
)
from app.engines.catalog.recommender import recommend_role_models

__all__ = [
    "DEFAULT_CATALOG_CACHE_TTL_SECONDS",
    "DEFAULT_CATALOG_TIMEOUT_SECONDS",
    "DiscoveredModel",
    "ProviderCatalogCache",
    "ProviderCatalogResult",
    "ROLE_DEFAULT_CANDIDATES",
    "fetch_provider_model_catalog",
    "recommend_role_models",
]
