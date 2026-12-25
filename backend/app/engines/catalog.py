"""Live provider model catalog discovery, TTL caching, and role auto-matching.

This module intentionally does **not** import FastAPI so it can be reused by
HTTP routes, CLI diagnostics, and offline tests. All API keys are transmitted
exclusively via HTTP headers (never query strings) and redacted from every
returned message.
"""

from __future__ import annotations

import asyncio
import hashlib
import threading
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from app.config import (
    AppLanguage,
    DEFAULT_OPENAI_BASE_URL,
    EngineName,
    normalize_openai_base_url,
)
from app.engines.routing import DISABLED_DECISION_SPEC, format_model_spec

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


def _infer_vendor_group(model_id: str, *, default_group: str) -> str:
    lowered = model_id.strip().lower()
    if "/" in lowered:
        raw_vendor = lowered.split("/", 1)[0]
        if raw_vendor in _VENDOR_LABEL_MAP:
            return _VENDOR_LABEL_MAP[raw_vendor]
        return raw_vendor.replace("-", " ").title()

    if lowered.startswith(("gemini", "gemma")):
        return "Google"
    if lowered.startswith(("gpt-", "o1", "o3", "o4", "chatgpt")):
        return "OpenAI"
    if lowered.startswith("qwen"):
        return "Qwen"
    if lowered.startswith("deepseek"):
        return "DeepSeek"
    if lowered.startswith(("llama", "meta")):
        return "Meta"
    if lowered.startswith("claude"):
        return "Anthropic"
    if lowered.startswith(("pixtral", "mistral")):
        return "Mistral"
    if lowered.startswith(("glm", "chatglm")):
        return "Zhipu"
    if lowered.startswith("grok"):
        return "xAI"
    return default_group


def _looks_vision_capable(model_id: str) -> bool:
    lowered = model_id.strip().lower()
    return any(token in lowered for token in _VISION_ID_HINTS)


def _is_non_chat_gemini_model(model_id: str) -> bool:
    lowered = model_id.strip().lower()
    if "decision" in lowered:
        return False
    return any(token in lowered for token in _GEMINI_NON_CHAT_TOKENS)


def _is_non_chat_openai_model(model_id: str) -> bool:
    lowered = model_id.strip().lower()
    return any(token in lowered for token in _OPENAI_NON_CHAT_TOKENS)


def _parse_gemini_catalog(payload: Mapping[str, Any]) -> tuple[DiscoveredModel, ...]:
    raw_models = payload.get("models")
    discovered: list[DiscoveredModel] = []
    seen_ids: set[str] = set()

    if isinstance(raw_models, list):
        for entry in raw_models:
            if not isinstance(entry, dict):
                continue
            raw_name = str(entry.get("name") or "").strip()
            if not raw_name:
                continue
            model_id = (
                raw_name[len("models/") :]
                if raw_name.startswith("models/")
                else raw_name
            ).strip()
            if not model_id or model_id in seen_ids:
                continue
            if _is_non_chat_gemini_model(model_id):
                continue

            is_decision = "decision" in model_id.lower()
            supported_methods = entry.get("supportedGenerationMethods")
            if (
                not is_decision
                and isinstance(supported_methods, list)
                and supported_methods
                and "generateContent" not in supported_methods
                and "streamGenerateContent" not in supported_methods
            ):
                continue

            display_name = str(entry.get("displayName") or "").strip() or model_id
            seen_ids.add(model_id)
            discovered.append(
                DiscoveredModel(
                    provider="gemini",
                    id=model_id,
                    spec=format_model_spec("gemini", model_id),
                    label=display_name,
                    vendor_group="Google",
                    supports_vision=True,
                    is_decision_specialist=is_decision,
                )
            )

    if "gemini-decision-2" not in seen_ids:
        discovered.append(
            DiscoveredModel(
                provider="gemini",
                id="gemini-decision-2",
                spec=format_model_spec("gemini", "gemini-decision-2"),
                label="Gemini Decision 2",
                vendor_group="Google",
                supports_vision=True,
                is_decision_specialist=True,
            )
        )

    discovered.sort(
        key=lambda item: (
            0 if item.is_decision_specialist else 1,
            item.vendor_group.lower(),
            item.id.lower(),
        )
    )
    return tuple(discovered)


def _parse_openrouter_catalog(
    payload: Mapping[str, Any],
    *,
    decisions_payload: Mapping[str, Any] | None = None,
) -> tuple[DiscoveredModel, ...]:
    raw_models = payload.get("data")
    discovered: list[DiscoveredModel] = []
    seen_ids: set[str] = set()

    if isinstance(decisions_payload, Mapping):
        raw_decisions = decisions_payload.get("data")
        if isinstance(raw_decisions, list):
            for entry in raw_decisions:
                if not isinstance(entry, dict):
                    continue
                model_id = str(entry.get("id") or "").strip()
                if not model_id or model_id.startswith("~") or model_id in seen_ids:
                    continue
                architecture = entry.get("architecture")
                input_modalities = (
                    architecture.get("input_modalities")
                    if isinstance(architecture, dict)
                    else None
                )
                # GameAssistance decision routing requires image screenshot input;
                # skip text-only decision models that cannot inspect frames.
                if isinstance(input_modalities, list) and input_modalities:
                    supports_image = any(
                        str(modality).strip().lower() in ("image", "video")
                        for modality in input_modalities
                    )
                    if not supports_image:
                        continue
                display_name = str(entry.get("name") or "").strip() or model_id
                seen_ids.add(model_id)
                discovered.append(
                    DiscoveredModel(
                        provider="openrouter",
                        id=model_id,
                        spec=format_model_spec("openrouter", model_id),
                        label=display_name,
                        vendor_group=_infer_vendor_group(model_id, default_group="Other"),
                        supports_vision=True,
                        is_decision_specialist=True,
                    )
                )

    if isinstance(raw_models, list):
        for entry in raw_models:
            if not isinstance(entry, dict):
                continue
            model_id = str(entry.get("id") or "").strip()
            if not model_id or model_id in seen_ids:
                continue
            if _is_non_chat_openai_model(model_id):
                continue

            architecture = entry.get("architecture")
            input_modalities = (
                architecture.get("input_modalities")
                if isinstance(architecture, dict)
                else None
            )
            if isinstance(input_modalities, list) and input_modalities:
                supports_vision = any(
                    str(modality).strip().lower() in ("image", "video")
                    for modality in input_modalities
                )
            else:
                supports_vision = _looks_vision_capable(model_id)

            display_name = str(entry.get("name") or "").strip() or model_id
            seen_ids.add(model_id)
            discovered.append(
                DiscoveredModel(
                    provider="openrouter",
                    id=model_id,
                    spec=format_model_spec("openrouter", model_id),
                    label=display_name,
                    vendor_group=_infer_vendor_group(model_id, default_group="Other"),
                    supports_vision=supports_vision,
                    is_decision_specialist=False,
                )
            )

    discovered.sort(
        key=lambda item: (
            0 if item.is_decision_specialist else 1,
            0 if item.supports_vision else 1,
            item.vendor_group.lower(),
            item.id.lower(),
        )
    )
    return tuple(discovered)


def _parse_openai_compatible_catalog(
    payload: Mapping[str, Any],
) -> tuple[DiscoveredModel, ...]:
    raw_models = payload.get("data")
    if not isinstance(raw_models, list):
        return ()

    discovered: list[DiscoveredModel] = []
    seen_ids: set[str] = set()
    for entry in raw_models:
        if not isinstance(entry, dict):
            continue
        model_id = str(entry.get("id") or "").strip()
        if not model_id or model_id in seen_ids:
            continue
        if _is_non_chat_openai_model(model_id):
            continue

        seen_ids.add(model_id)
        discovered.append(
            DiscoveredModel(
                provider="openai",
                id=model_id,
                spec=format_model_spec("openai", model_id),
                label=model_id,
                vendor_group=_infer_vendor_group(model_id, default_group="Compatible"),
                supports_vision=_looks_vision_capable(model_id),
                is_decision_specialist=False,
            )
        )

    discovered.sort(
        key=lambda item: (
            0 if item.supports_vision else 1,
            item.vendor_group.lower(),
            item.id.lower(),
        )
    )
    return tuple(discovered)


def _localized_error(
    provider: EngineName,
    *,
    language: AppLanguage,
    kind: str,
    status_code: int | None = None,
    detail: str = "",
) -> str:
    display_name = _PROVIDER_DISPLAY_NAMES[provider]
    if kind == "timeout":
        return (
            f"{display_name} 连接超时，请检查网络或代理设置。"
            if language == "zh-CN"
            else f"{display_name} timed out. Check your network or proxy settings."
        )
    if kind == "unauthorized":
        return (
            f"{display_name} 拒绝了该 API Key（HTTP {status_code}），请检查是否复制完整或已失效。"
            if language == "zh-CN"
            else f"{display_name} rejected the API key (HTTP {status_code})."
        )
    if kind == "http":
        suffix = f"：{detail}" if detail and language == "zh-CN" else (f": {detail}" if detail else "")
        return (
            f"{display_name} 返回异常状态 HTTP {status_code}{suffix}"
            if language == "zh-CN"
            else f"{display_name} returned HTTP {status_code}{suffix}"
        )
    return (
        f"{display_name} 连接失败：{detail}"
        if language == "zh-CN"
        else f"{display_name} connection failed: {detail}"
    )


async def fetch_provider_model_catalog(
    provider: EngineName,
    *,
    api_key: str,
    base_url: str | None = None,
    http_client: Any | None = None,
    timeout_seconds: float = DEFAULT_CATALOG_TIMEOUT_SECONDS,
    language: AppLanguage = "en",
) -> ProviderCatalogResult:
    """Verify credentials and fetch normalized model catalog for ``provider``."""
    import httpx2

    cleaned_key = api_key.strip()
    if not cleaned_key:
        detail = (
            f"尚未配置 {_PROVIDER_DISPLAY_NAMES[provider]} 的 API Key。"
            if language == "zh-CN"
            else f"{_PROVIDER_DISPLAY_NAMES[provider]} API key is not configured."
        )
        return ProviderCatalogResult(
            provider=provider,
            ok=False,
            latency_seconds=0.0,
            detail=detail,
            base_url=normalize_openai_base_url(base_url) if provider == "openai" else None,
            models=(),
        )

    normalized_base_url: str | None = None
    if provider == "openai":
        normalized_base_url = (
            normalize_openai_base_url(base_url) or DEFAULT_OPENAI_BASE_URL
        )

    started_at = time.perf_counter()
    owns_client = http_client is None
    client = (
        http_client
        if http_client is not None
        else httpx2.AsyncClient(timeout=httpx2.Timeout(timeout_seconds))
    )
    try:
        if provider == "gemini":
            response = await client.get(
                GEMINI_MODELS_URL,
                headers={"x-goog-api-key": cleaned_key},
            )
            elapsed = max(0.0, time.perf_counter() - started_at)
            if response.status_code in (401, 403):
                return ProviderCatalogResult(
                    provider=provider,
                    ok=False,
                    latency_seconds=elapsed,
                    detail=_localized_error(
                        provider,
                        language=language,
                        kind="unauthorized",
                        status_code=response.status_code,
                    ),
                    base_url=None,
                    models=(),
                )
            if response.status_code != 200:
                snippet = _redact_secret(response.text.strip(), cleaned_key)[:160]
                return ProviderCatalogResult(
                    provider=provider,
                    ok=False,
                    latency_seconds=elapsed,
                    detail=_localized_error(
                        provider,
                        language=language,
                        kind="http",
                        status_code=response.status_code,
                        detail=snippet,
                    ),
                    base_url=None,
                    models=(),
                )
            body = response.json()
            models = _parse_gemini_catalog(body if isinstance(body, dict) else {})
            detail = (
                f"Google Gemini 连接成功，已加载 {len(models)} 个模型。"
                if language == "zh-CN"
                else f"Connected to Google Gemini ({len(models)} models loaded)."
            )
            return ProviderCatalogResult(
                provider=provider,
                ok=True,
                latency_seconds=elapsed,
                detail=detail,
                base_url=None,
                models=models,
            )

        if provider == "openrouter":
            headers = {"Authorization": f"Bearer {cleaned_key}"}
            # OpenRouter /models is public and returns 200 even for bogus keys, so
            # verify /auth/key concurrently and refuse to publish models on auth failure.
            # Also query output_modalities=decisions because OpenRouter omits decision
            # models from the default text-model listing.
            auth_response, models_response, decision_models_response = (
                await asyncio.gather(
                    client.get(OPENROUTER_AUTH_KEY_URL, headers=headers),
                    client.get(OPENROUTER_MODELS_URL, headers=headers),
                    client.get(OPENROUTER_DECISION_MODELS_URL, headers=headers),
                )
            )
            elapsed = max(0.0, time.perf_counter() - started_at)
            if auth_response.status_code in (401, 403):
                return ProviderCatalogResult(
                    provider=provider,
                    ok=False,
                    latency_seconds=elapsed,
                    detail=_localized_error(
                        provider,
                        language=language,
                        kind="unauthorized",
                        status_code=auth_response.status_code,
                    ),
                    base_url=None,
                    models=(),
                )
            if auth_response.status_code != 200 and auth_response.status_code != 429:
                snippet = _redact_secret(auth_response.text.strip(), cleaned_key)[:160]
                return ProviderCatalogResult(
                    provider=provider,
                    ok=False,
                    latency_seconds=elapsed,
                    detail=_localized_error(
                        provider,
                        language=language,
                        kind="http",
                        status_code=auth_response.status_code,
                        detail=snippet,
                    ),
                    base_url=None,
                    models=(),
                )
            if models_response.status_code != 200:
                snippet = _redact_secret(models_response.text.strip(), cleaned_key)[:160]
                return ProviderCatalogResult(
                    provider=provider,
                    ok=False,
                    latency_seconds=elapsed,
                    detail=_localized_error(
                        provider,
                        language=language,
                        kind="http",
                        status_code=models_response.status_code,
                        detail=snippet,
                    ),
                    base_url=None,
                    models=(),
                )

            models_body = models_response.json()
            decisions_body: Mapping[str, Any] | None = None
            if decision_models_response.status_code == 200:
                try:
                    parsed_decisions = decision_models_response.json()
                    if isinstance(parsed_decisions, dict):
                        decisions_body = parsed_decisions
                except Exception:
                    decisions_body = None
            models = _parse_openrouter_catalog(
                models_body if isinstance(models_body, dict) else {},
                decisions_payload=decisions_body,
            )
            label_suffix = ""
            if auth_response.status_code == 200:
                try:
                    auth_body = auth_response.json()
                    key_data = (
                        auth_body.get("data") if isinstance(auth_body, dict) else None
                    )
                    if isinstance(key_data, dict):
                        key_label = str(key_data.get("label") or "").strip()
                        if key_label:
                            label_suffix = f" ({key_label})"
                except Exception:
                    pass
            detail = (
                f"OpenRouter 连接成功{label_suffix}，已加载 {len(models)} 个模型。"
                if language == "zh-CN"
                else f"Connected to OpenRouter{label_suffix} ({len(models)} models loaded)."
            )
            return ProviderCatalogResult(
                provider=provider,
                ok=True,
                latency_seconds=elapsed,
                detail=detail,
                base_url=None,
                models=models,
            )

        if provider == "openai":
            assert normalized_base_url is not None
            response = await client.get(
                f"{normalized_base_url}/models",
                headers={"Authorization": f"Bearer {cleaned_key}"},
            )
            elapsed = max(0.0, time.perf_counter() - started_at)
            if response.status_code in (401, 403):
                return ProviderCatalogResult(
                    provider=provider,
                    ok=False,
                    latency_seconds=elapsed,
                    detail=_localized_error(
                        provider,
                        language=language,
                        kind="unauthorized",
                        status_code=response.status_code,
                    ),
                    base_url=normalized_base_url,
                    models=(),
                )
            if response.status_code != 200:
                snippet = _redact_secret(response.text.strip(), cleaned_key)[:160]
                return ProviderCatalogResult(
                    provider=provider,
                    ok=False,
                    latency_seconds=elapsed,
                    detail=_localized_error(
                        provider,
                        language=language,
                        kind="http",
                        status_code=response.status_code,
                        detail=snippet,
                    ),
                    base_url=normalized_base_url,
                    models=(),
                )
            body = response.json()
            models = _parse_openai_compatible_catalog(
                body if isinstance(body, dict) else {}
            )
            detail = (
                f"OpenAI 兼容接口连接成功，已加载 {len(models)} 个模型。"
                if language == "zh-CN"
                else f"Connected to OpenAI-Compatible endpoint ({len(models)} models loaded)."
            )
            return ProviderCatalogResult(
                provider=provider,
                ok=True,
                latency_seconds=elapsed,
                detail=detail,
                base_url=normalized_base_url,
                models=models,
            )

        raise ValueError(f"Unsupported provider: {provider!r}.")
    except httpx2.TimeoutException:
        elapsed = max(0.0, time.perf_counter() - started_at)
        return ProviderCatalogResult(
            provider=provider,
            ok=False,
            latency_seconds=elapsed,
            detail=_localized_error(provider, language=language, kind="timeout"),
            base_url=normalized_base_url,
            models=(),
        )
    except Exception as error:
        elapsed = max(0.0, time.perf_counter() - started_at)
        safe_detail = _redact_secret(str(error) or type(error).__name__, cleaned_key)
        return ProviderCatalogResult(
            provider=provider,
            ok=False,
            latency_seconds=elapsed,
            detail=_localized_error(
                provider,
                language=language,
                kind="error",
                detail=safe_detail,
            ),
            base_url=normalized_base_url,
            models=(),
        )
    finally:
        if owns_client:
            await client.aclose()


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
