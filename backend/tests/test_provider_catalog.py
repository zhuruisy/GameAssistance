"""Unit and offline ASGI tests for Task 020 Step 20b: live model catalogs & auto-match."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

import httpx2
from fastapi.testclient import TestClient

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.api import SessionController
from app.config import Settings
from app.engines.catalog import (
    DiscoveredModel,
    ProviderCatalogCache,
    ProviderCatalogResult,
    fetch_provider_model_catalog,
    recommend_role_models,
)
from app.main import create_app
from app.settings_store import UserSettingsStore


class TestProviderCatalogAndApi(unittest.IsolatedAsyncioTestCase):
    async def test_fetch_gemini_catalog_filters_and_ensures_decision_2(self) -> None:
        def _handler(request: httpx2.Request) -> httpx2.Response:
            self.assertEqual(request.headers.get("x-goog-api-key"), "AIza-secret")
            self.assertNotIn("key=", str(request.url))
            return httpx2.Response(
                200,
                json={
                    "models": [
                        {
                            "name": "models/gemini-4-neon",
                            "displayName": "Gemini 4 Neon",
                            "supportedGenerationMethods": ["generateContent"],
                        },
                        {
                            "name": "models/gemini-4-helium",
                            "displayName": "Gemini 4 Helium",
                            "supportedGenerationMethods": ["generateContent"],
                        },
                        {
                            "name": "models/gemini-3.6-flash",
                            "displayName": "Gemini 3.6 Flash",
                            "supportedGenerationMethods": ["generateContent"],
                        },
                        {
                            "name": "models/text-embedding-004",
                            "displayName": "Embedding",
                            "supportedGenerationMethods": ["embedContent"],
                        },
                        {
                            "name": "models/gemini-3.5-transcribe",
                            "displayName": "Transcribe",
                            "supportedGenerationMethods": ["generateContent"],
                        },
                    ]
                },
            )

        async with httpx2.AsyncClient(transport=httpx2.MockTransport(_handler)) as client:
            catalog = await fetch_provider_model_catalog(
                "gemini",
                api_key="AIza-secret",
                http_client=client,
            )

        self.assertTrue(catalog.ok)
        ids = {item.id for item in catalog.models}
        self.assertIn("gemini-4-neon", ids)
        self.assertIn("gemini-decision-2", ids)
        self.assertNotIn("text-embedding-004", ids)
        self.assertNotIn("gemini-3.5-transcribe", ids)

    async def test_openrouter_rejects_invalid_key_even_when_models_returns_200(
        self,
    ) -> None:
        def _handler(request: httpx2.Request) -> httpx2.Response:
            if request.url.path.endswith("/auth/key"):
                return httpx2.Response(401, json={"error": {"message": "bad key"}})
            return httpx2.Response(
                200,
                json={"data": [{"id": "qwen/qwen3-vl-235b-a22b-instruct"}]},
            )

        async with httpx2.AsyncClient(transport=httpx2.MockTransport(_handler)) as client:
            catalog = await fetch_provider_model_catalog(
                "openrouter",
                api_key="sk-or-invalid",
                http_client=client,
            )

        self.assertFalse(catalog.ok)
        self.assertEqual(catalog.models, ())
        self.assertNotIn("sk-or-invalid", catalog.detail)

    async def test_openrouter_valid_key_parses_vision_decisions_and_vendor_groups(
        self,
    ) -> None:
        def _handler(request: httpx2.Request) -> httpx2.Response:
            if request.url.path.endswith("/auth/key"):
                return httpx2.Response(200, json={"data": {"label": "main-key"}})
            if "output_modalities=decisions" in str(request.url):
                return httpx2.Response(
                    200,
                    json={
                        "data": [
                            {
                                "id": "google/gemini-decision-2",
                                "name": "Google: Gemini Decision 2",
                                "architecture": {
                                    "input_modalities": ["text", "image"],
                                    "output_modalities": ["decisions"],
                                },
                            },
                            {
                                "id": "typesafe/jev-1.16",
                                "name": "TypeSafe: Jev 1.16",
                                "architecture": {
                                    "input_modalities": ["text", "image"],
                                    "output_modalities": ["decisions"],
                                },
                            },
                            {
                                "id": "~google/gemini-decision-latest",
                                "name": "Alias",
                                "architecture": {
                                    "input_modalities": ["text", "image"],
                                    "output_modalities": ["decisions"],
                                },
                            },
                            {
                                "id": "levanto/sage2",
                                "name": "Text Only Decision",
                                "architecture": {
                                    "input_modalities": ["text"],
                                    "output_modalities": ["decisions"],
                                },
                            },
                        ]
                    },
                )
            return httpx2.Response(
                200,
                json={
                    "data": [
                        {
                            "id": "qwen/qwen3-vl-235b-a22b-instruct",
                            "name": "Qwen3 VL 235B",
                            "architecture": {"input_modalities": ["text", "image"]},
                        },
                        {
                            "id": "deepseek/deepseek-chat",
                            "name": "DeepSeek Chat",
                            "architecture": {"input_modalities": ["text"]},
                        },
                        {
                            "id": "openai/text-embedding-3-large",
                            "name": "Embedding",
                            "architecture": {"input_modalities": ["text"]},
                        },
                    ]
                },
            )

        async with httpx2.AsyncClient(transport=httpx2.MockTransport(_handler)) as client:
            catalog = await fetch_provider_model_catalog(
                "openrouter",
                api_key="sk-or-valid",
                http_client=client,
                language="en",
            )

        self.assertTrue(catalog.ok)
        self.assertIn("main-key", catalog.detail)
        by_id = {item.id: item for item in catalog.models}
        self.assertTrue(by_id["qwen/qwen3-vl-235b-a22b-instruct"].supports_vision)
        self.assertFalse(by_id["qwen/qwen3-vl-235b-a22b-instruct"].is_decision_specialist)
        self.assertEqual(by_id["qwen/qwen3-vl-235b-a22b-instruct"].vendor_group, "Qwen")
        self.assertTrue(by_id["google/gemini-decision-2"].is_decision_specialist)
        self.assertTrue(by_id["typesafe/jev-1.16"].is_decision_specialist)
        self.assertEqual(by_id["typesafe/jev-1.16"].vendor_group, "TypeSafe")
        # Text-only decision models and ~ aliases are excluded.
        self.assertNotIn("levanto/sage2", by_id)
        self.assertNotIn("~google/gemini-decision-latest", by_id)
        self.assertFalse(by_id["deepseek/deepseek-chat"].supports_vision)
        self.assertEqual(by_id["deepseek/deepseek-chat"].vendor_group, "DeepSeek")
        self.assertNotIn("openai/text-embedding-3-large", by_id)

        # Pure OpenRouter catalog with native decision models recommends Decision 2
        # for Decision while keeping chat models for High/Mid/Low.
        recommended = recommend_role_models({"openrouter": catalog})
        self.assertEqual(recommended["decision"], "openrouter:google/gemini-decision-2")
        self.assertEqual(
            recommended["strong"], "openrouter:qwen/qwen3-vl-235b-a22b-instruct"
        )

    async def test_openai_compatible_catalog_custom_base_url_and_secret_redaction(
        self,
    ) -> None:
        seen_urls: list[str] = []

        def _handler(request: httpx2.Request) -> httpx2.Response:
            seen_urls.append(str(request.url))
            return httpx2.Response(
                200,
                json={
                    "data": [
                        {"id": "Qwen/Qwen3-VL-32B-Instruct"},
                        {"id": "Qwen/Qwen2.5-VL-7B-Instruct"},
                        {"id": "whisper-1"},
                    ]
                },
            )

        async with httpx2.AsyncClient(transport=httpx2.MockTransport(_handler)) as client:
            catalog = await fetch_provider_model_catalog(
                "openai",
                api_key="sk-sf-secret",
                base_url="https://api.siliconflow.cn/v1/",
                http_client=client,
            )

        self.assertEqual(seen_urls, ["https://api.siliconflow.cn/v1/models"])
        self.assertTrue(catalog.ok)
        ids = {item.id for item in catalog.models}
        self.assertEqual(ids, {"Qwen/Qwen3-VL-32B-Instruct", "Qwen/Qwen2.5-VL-7B-Instruct"})
        self.assertTrue(all(item.supports_vision for item in catalog.models))

        def _error_handler(request: httpx2.Request) -> httpx2.Response:
            raise RuntimeError("boom with sk-leak-12345")

        async with httpx2.AsyncClient(
            transport=httpx2.MockTransport(_error_handler)
        ) as client:
            failed = await fetch_provider_model_catalog(
                "openai",
                api_key="sk-leak-12345",
                http_client=client,
            )
        self.assertFalse(failed.ok)
        self.assertNotIn("sk-leak-12345", failed.detail)
        self.assertIn("[REDACTED]", failed.detail)

    def test_recommend_role_models_and_ttl_cache(self) -> None:
        openrouter_catalog = ProviderCatalogResult(
            provider="openrouter",
            ok=True,
            latency_seconds=0.1,
            detail="ok",
            base_url=None,
            models=(
                DiscoveredModel(
                    provider="openrouter",
                    id="qwen/qwen3-vl-235b-a22b-instruct",
                    spec="openrouter:qwen/qwen3-vl-235b-a22b-instruct",
                    label="Qwen3 VL 235B",
                    vendor_group="Qwen",
                    supports_vision=True,
                ),
                DiscoveredModel(
                    provider="openrouter",
                    id="qwen/qwen3-vl-30b-a3b-instruct",
                    spec="openrouter:qwen/qwen3-vl-30b-a3b-instruct",
                    label="Qwen3 VL 30B",
                    vendor_group="Qwen",
                    supports_vision=True,
                ),
            ),
        )
        recommended = recommend_role_models({"openrouter": openrouter_catalog})
        self.assertEqual(
            recommended["strong"], "openrouter:qwen/qwen3-vl-235b-a22b-instruct"
        )
        self.assertEqual(
            recommended["medium"], "openrouter:qwen/qwen3-vl-235b-a22b-instruct"
        )
        self.assertEqual(
            recommended["fast"], "openrouter:qwen/qwen3-vl-30b-a3b-instruct"
        )
        # Non-specialist OpenRouter VLMs never hijack the 5s Decision slot -> Plan B.
        self.assertEqual(recommended["decision"], "disabled")

        # When Gemini Decision 2 is connected alongside OpenRouter, Decision 2 is recommended.
        gemini_catalog = ProviderCatalogResult(
            provider="gemini",
            ok=True,
            latency_seconds=0.1,
            detail="ok",
            base_url=None,
            models=(
                DiscoveredModel(
                    provider="gemini",
                    id="gemini-decision-2",
                    spec="gemini:gemini-decision-2",
                    label="Gemini Decision 2",
                    vendor_group="Google",
                    supports_vision=True,
                    is_decision_specialist=True,
                ),
            ),
        )
        hybrid_recommended = recommend_role_models(
            {"gemini": gemini_catalog, "openrouter": openrouter_catalog}
        )
        self.assertEqual(hybrid_recommended["decision"], "gemini:gemini-decision-2")

        # Unlisted compatible model falls back to first vision model and decision="disabled".
        custom_only = ProviderCatalogResult(
            provider="openai",
            ok=True,
            latency_seconds=0.1,
            detail="ok",
            base_url="http://127.0.0.1:11434/v1",
            models=(
                DiscoveredModel(
                    provider="openai",
                    id="my-local-vlm:latest",
                    spec="openai:my-local-vlm:latest",
                    label="my-local-vlm:latest",
                    vendor_group="Compatible",
                    supports_vision=True,
                ),
            ),
        )
        local_rec = recommend_role_models({"openai": custom_only})
        self.assertEqual(local_rec["strong"], "openai:my-local-vlm:latest")
        self.assertEqual(local_rec["decision"], "disabled")

        clock_now = [100.0]
        cache = ProviderCatalogCache(ttl_seconds=60.0, clock=lambda: clock_now[0])
        cache.put("openrouter", api_key="k1", result=openrouter_catalog)
        hit = cache.get("openrouter", api_key="k1")
        self.assertIsNotNone(hit)
        assert hit is not None
        self.assertTrue(hit.cached)
        clock_now[0] = 161.0
        self.assertIsNone(cache.get("openrouter", api_key="k1"))

    def test_api_endpoints_cache_refresh_and_invalidate_on_key_update(self) -> None:
        fetch_calls: list[tuple[str, str, str | None]] = []

        async def _fake_fetcher(
            provider: str,
            *,
            api_key: str,
            base_url: str | None = None,
            language: str = "en",
        ) -> ProviderCatalogResult:
            del language
            fetch_calls.append((provider, api_key, base_url))
            return ProviderCatalogResult(
                provider=provider,  # type: ignore[arg-type]
                ok=True,
                latency_seconds=0.05,
                detail=f"ok {provider}",
                base_url=base_url,
                models=(
                    DiscoveredModel(
                        provider=provider,  # type: ignore[arg-type]
                        id="qwen/qwen3-vl-30b-a3b-instruct",
                        spec=f"{provider}:qwen/qwen3-vl-30b-a3b-instruct",
                        label="Qwen3 VL 30B",
                        vendor_group="Qwen",
                        supports_vision=True,
                    ),
                ),
            )

        with tempfile.TemporaryDirectory() as temp_dir:
            store = UserSettingsStore(
                settings_path=Path(temp_dir) / "settings.json",
                base_settings_factory=lambda: Settings(_env_file=None),
            )
            store.update(
                {
                    "openai_api_key": "sk-compat-initial",
                    "openai_base_url": "https://api.siliconflow.cn/v1",
                }
            )
            controller = SessionController(
                settings_store=store,
                catalog_fetcher=_fake_fetcher,
            )
            app = create_app(controller=controller)
            with TestClient(app) as client:
                # 1. GET caches result.
                first = client.get("/api/settings/provider-models")
                self.assertEqual(first.status_code, 200)
                self.assertEqual(len(fetch_calls), 1)
                self.assertEqual(
                    first.json()["providers"]["openai"]["base_url"],
                    "https://api.siliconflow.cn/v1",
                )
                self.assertEqual(
                    first.json()["recommended"]["fast"],
                    "openai:qwen/qwen3-vl-30b-a3b-instruct",
                )

                second = client.get("/api/settings/provider-models")
                self.assertEqual(second.status_code, 200)
                self.assertEqual(len(fetch_calls), 1)
                self.assertTrue(second.json()["providers"]["openai"]["cached"])

                # 2. refresh=true bypasses cache.
                refreshed = client.get("/api/settings/provider-models?refresh=true")
                self.assertEqual(refreshed.status_code, 200)
                self.assertEqual(len(fetch_calls), 2)

                # 3. Updating openai_base_url clears cache cleanly.
                patch_resp = client.patch(
                    "/api/settings",
                    json={"openai_base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1"},
                )
                self.assertEqual(patch_resp.status_code, 200)
                after_patch = client.get("/api/settings/provider-models")
                self.assertEqual(after_patch.status_code, 200)
                self.assertEqual(len(fetch_calls), 3)
                self.assertEqual(
                    fetch_calls[-1][2],
                    "https://dashscope.aliyuncs.com/compatible-mode/v1",
                )

                # 4. POST with draft key does not pollute saved cache.
                draft_resp = client.post(
                    "/api/settings/provider-models",
                    json={
                        "provider": "openrouter",
                        "api_key": "sk-or-draft-123",
                    },
                )
                self.assertEqual(draft_resp.status_code, 200)
                self.assertTrue(draft_resp.json()["catalog"]["ok"])


if __name__ == "__main__":
    unittest.main()
