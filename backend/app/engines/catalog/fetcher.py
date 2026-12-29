"""Async HTTP fetcher verifying credentials and loading live provider catalogs."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Mapping
from typing import Any

from app.config import (
    DEFAULT_OPENAI_BASE_URL,
    AppLanguage,
    EngineName,
    normalize_openai_base_url,
)
from app.engines.catalog.models import (
    DEFAULT_CATALOG_TIMEOUT_SECONDS,
    GEMINI_MODELS_URL,
    OPENROUTER_AUTH_KEY_URL,
    OPENROUTER_DECISION_MODELS_URL,
    OPENROUTER_MODELS_URL,
    _PROVIDER_DISPLAY_NAMES,
    ProviderCatalogResult,
    _redact_secret,
)
from app.engines.catalog.parsers import (
    _parse_gemini_catalog,
    _parse_openai_compatible_catalog,
    _parse_openrouter_catalog,
)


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
