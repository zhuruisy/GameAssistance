"""Catalog metadata constants, result dataclasses, secret redaction, and TTL cache."""

from __future__ import annotations

import hashlib
import threading
import time
from dataclasses import dataclass
from typing import Any

from app.config import EngineName

DEFAULT_CATALOG_TIMEOUT_SECONDS = 8.0
DEFAULT_CATALOG_CACHE_TTL_SECONDS = 300.0
GEMINI_MODELS_URL = "https://generativelanguage.googleapis.com/v1beta/models?pageSize=200"
OPENROUTER_AUTH_KEY_URL = "https://openrouter.ai/api/v1/auth/key"
OPENROUTER_MODELS_URL = "https://openrouter.ai/api/v1/models"
OPENROUTER_DECISION_MODELS_URL = (
    "https://openrouter.ai/api/v1/models?output_modalities=decisions"
)

_PROVIDER_DISPLAY_NAMES: dict[EngineName, str] = {
    "gemini": "Google Gemini",
    "openrouter": "OpenRouter",
    "openai": "OpenAI-Compatible",
}

_VENDOR_LABEL_MAP: dict[str, str] = {
    "google": "Google",
    "openai": "OpenAI",
    "qwen": "Qwen",
    "deepseek": "DeepSeek",
    "meta-llama": "Meta",
    "meta": "Meta",
    "anthropic": "Anthropic",
    "mistralai": "Mistral",
    "mistral": "Mistral",
    "x-ai": "xAI",
    "xai": "xAI",
    "moonshotai": "Moonshot",
    "z-ai": "Zhipu",
    "bytedance": "ByteDance",
    "bytedance-seed": "ByteDance",
    "minimax": "MiniMax",
    "microsoft": "Microsoft",
    "cohere": "Cohere",
    "nvidia": "NVIDIA",
    "amazon": "Amazon",
    "typesafe": "TypeSafe",
    "liquid": "Liquid",
    "cloudflare": "Cloudflare",
    "perplexity": "Perplexity",
    "subquadratic": "Subquadratic",
    "baseten": "Baseten",
    "heygen": "HeyGen",
    "morph": "Morph",
}

_OPENAI_NON_CHAT_TOKENS = (
    "embedding",
    "whisper",
    "-tts",
    "tts-",
    "dall-e",
    "moderation",
    "rerank",
    "transcribe",
    "gpt-image",
    "realtime",
    "audio-preview",
    "babbage",
    "davinci",
)

_GEMINI_NON_CHAT_TOKENS = (
    "embedding",
    "aqa",
    "imagen",
    "veo",
    "-tts",
    "transcribe",
    "genie",
)

_VISION_ID_HINTS = (
    "vl",
    "vision",
    "gemini-",
    "gemma-3",
    "gemma-4",
    "gpt-4o",
    "gpt-4.1",
    "gpt-5",
    "gpt-6",
    "claude-",
    "pixtral",
    "llava",
    "internvl",
    "glm-4v",
    "glm-4.5v",
    "qwen2.5-vl",
    "qwen3-vl",
    "minicpm-v",
    "llama-4",
    "llama-3.2-11b-vision",
    "llama-3.2-90b-vision",
)

ROLE_DEFAULT_CANDIDATES: dict[str, tuple[str, ...]] = {
    "strong": (
        "gemini:gemini-4-neon",
        "gemini:gemini-4-helium",
        "gemini:gemini-2.5-pro",
        "openrouter:qwen/qwen3-vl-235b-a22b-instruct",
        "openrouter:google/gemini-2.5-pro",
        "openrouter:google/gemini-2.5-flash",
        "openai:gpt-6.2-astra",
        "openai:gpt-6.2-sol",
        "openai:gpt-4.1",
        "openai:gpt-4o",
        "openai:Qwen/Qwen3-VL-235B-A22B-Instruct",
        "openai:Qwen/Qwen3-VL-32B-Instruct",
    ),
    "medium": (
        "gemini:gemini-4-helium",
        "gemini:gemini-2.5-flash",
        "openrouter:qwen/qwen3-vl-235b-a22b-instruct",
        "openrouter:google/gemini-2.5-flash",
        "openrouter:qwen/qwen3-vl-30b-a3b-instruct",
        "openai:gpt-6.2-sol",
        "openai:gpt-4.1-mini",
        "openai:gpt-4o-mini",
        "openai:Qwen/Qwen3-VL-32B-Instruct",
    ),
    "fast": (
        "gemini:gemini-3.6-flash",
        "gemini:gemini-3.5-flash",
        "gemini:gemini-2.5-flash-lite",
        "gemini:gemini-2.5-flash",
        "openrouter:qwen/qwen3-vl-30b-a3b-instruct",
        "openrouter:google/gemini-3.5-flash-lite",
        "openrouter:google/gemini-2.5-flash-lite",
        "openrouter:deepseek/deepseek-v4.1-flash",
        "openai:gpt-6-luna",
        "openai:gpt-4.1-nano",
        "openai:gpt-4.1-mini",
        "openai:gpt-4o-mini",
        "openai:Qwen/Qwen2.5-VL-7B-Instruct",
    ),
    "decision": (
        "gemini:gemini-decision-2",
        "gemini:gemini-decision-1",
        "openrouter:google/gemini-decision-2",
        "openrouter:google/gemini-decision-1",
        "openrouter:typesafe/jev-1.16",
        "openrouter:microsoft/microsoft-decision-1.1",
        "openrouter:liquid/d1.3",
    ),
}


@dataclass(frozen=True)
class DiscoveredModel:
    """Normalized model entry returned by a live provider catalog endpoint."""

    provider: EngineName
    id: str
    spec: str
    label: str
    vendor_group: str
    supports_vision: bool
    is_decision_specialist: bool = False

    def to_dict(self) -> dict[str, Any]:
        """Serialize this discovered model into a JSON-safe dictionary."""
        return {
            "provider": self.provider,
            "id": self.id,
            "spec": self.spec,
            "label": self.label,
            "vendor_group": self.vendor_group,
            "supports_vision": self.supports_vision,
            "is_decision_specialist": self.is_decision_specialist,
        }


@dataclass(frozen=True)
class ProviderCatalogResult:
    """Outcome of querying one provider's model list API."""

    provider: EngineName
    ok: bool
    latency_seconds: float
    detail: str
    base_url: str | None
    models: tuple[DiscoveredModel, ...]
    cached: bool = False

    def to_dict(self) -> dict[str, Any]:
        """Serialize this catalog result into a JSON-safe dictionary."""
        return {
            "provider": self.provider,
            "ok": self.ok,
            "latency_seconds": round(max(0.0, float(self.latency_seconds)), 3),
            "detail": self.detail,
            "base_url": self.base_url,
            "models_count": len(self.models),
            "cached": self.cached,
            "models": [model.to_dict() for model in self.models],
        }


def _redact_secret(text: str, api_key: str) -> str:
    if api_key and api_key in text:
        return text.replace(api_key, "[REDACTED]")
    return text


class ProviderCatalogCache:
    """Thread-safe in-memory TTL cache keyed by ``(provider, base_url, key_hash)``."""

    def __init__(
        self,
        *,
        ttl_seconds: float = DEFAULT_CATALOG_CACHE_TTL_SECONDS,
        clock: Any = time.monotonic,
    ) -> None:
        self._ttl_seconds = max(0.0, float(ttl_seconds))
        self._clock = clock
        self._lock = threading.Lock()
        self._entries: dict[tuple[EngineName, str, str], tuple[float, ProviderCatalogResult]] = {}

    @staticmethod
    def _build_key(
        provider: EngineName,
        api_key: str,
        base_url: str | None,
    ) -> tuple[EngineName, str, str]:
        normalized_url = (base_url or "").strip().rstrip("/").lower()
        key_digest = hashlib.sha256(api_key.strip().encode("utf-8")).hexdigest()[:16]
        return provider, normalized_url, key_digest

    def get(
        self,
        provider: EngineName,
        *,
        api_key: str,
        base_url: str | None = None,
    ) -> ProviderCatalogResult | None:
        cache_key = self._build_key(provider, api_key, base_url)
        with self._lock:
            entry = self._entries.get(cache_key)
            if entry is None:
                return None
            stored_at, result = entry
            if (self._clock() - stored_at) > self._ttl_seconds:
                self._entries.pop(cache_key, None)
                return None
            return ProviderCatalogResult(
                provider=result.provider,
                ok=result.ok,
                latency_seconds=result.latency_seconds,
                detail=result.detail,
                base_url=result.base_url,
                models=result.models,
                cached=True,
            )

    def put(
        self,
        provider: EngineName,
        *,
        api_key: str,
        base_url: str | None = None,
        result: ProviderCatalogResult,
    ) -> None:
        if not result.ok:
            return
        cache_key = self._build_key(provider, api_key, base_url)
        with self._lock:
            self._entries[cache_key] = (self._clock(), result)

    def clear_provider(self, provider: EngineName | None = None) -> None:
        with self._lock:
            if provider is None:
                self._entries.clear()
                return
            for key in tuple(self._entries):
                if key[0] == provider:
                    self._entries.pop(key, None)
