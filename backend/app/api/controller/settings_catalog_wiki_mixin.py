"""Settings persistence, provider model catalogs, API-key probes, and wiki mixin."""

from __future__ import annotations

import asyncio
import contextlib
import inspect
from collections.abc import Awaitable
from pathlib import Path
from typing import Any

from app.api.controller.helpers import (
    _PROVIDER_DISPLAY_NAMES,
    _PROVIDER_SECRET_FIELD,
    SessionConflictError,
    _probe_provider_api_key,
)
from app.api.schemas import (
    ApiKeyProvider,
    GameWikiBuildRequest,
    GameWikiUpdateRequest,
    ProviderModelsRequest,
    SettingsUpdateRequest,
    TestApiKeyRequest,
)
from app.config import (
    DEFAULT_OPENAI_BASE_URL,
    AppLanguage,
    EngineName,
    normalize_openai_base_url,
)
from app.engines import Engine, EngineError, describe_configured_models
from app.engines.catalog import (
    ProviderCatalogResult,
    fetch_provider_model_catalog,
    recommend_role_models,
)
from app.settings_store import (
    MODEL_FIELD_NAMES,
    SECRET_FIELD_NAMES,
    UserSettingsStore,
)
from app.state import (
    DEFAULT_GAME_SLUG,
    atomic_write_text,
    infer_default_pacing,
    load_game_profile,
    slugify_game_name,
)
from app.tts import create_tts_config


class ControllerSettingsCatalogWikiMixin:
    """Settings hot-reload, provider catalogs, key validation, and game wiki CRUD."""

    def get_settings_payload(self) -> dict[str, Any]:
        """Return the safe, secret-free App Settings Center payload."""
        if self._settings_store is not None:
            public_view = self._settings_store.build_public_view()
        else:
            # Read-only fallback for tests that inject a custom settings_loader only.
            transient_store = UserSettingsStore(
                settings_path=Path(f"__nonexistent_settings_{id(self)}__.json"),
                base_settings_factory=self._settings_loader,
            )
            public_view = transient_store.build_public_view()
        return {
            **public_view,
            "active_session_running": self.is_active,
        }

    async def update_settings(
        self,
        request_body: SettingsUpdateRequest,
    ) -> dict[str, Any]:
        """Persist sparse settings updates, hot-reload live TTS, and broadcast SSE."""
        if self._shutdown_called:
            raise SessionConflictError("Server is shutting down.")
        if self._settings_store is None:
            raise SessionConflictError(
                "User settings persistence is disabled for this controller instance."
            )

        patch = request_body.to_patch_dict()
        reset_fields = list(request_body.reset_fields)

        async with self._lifecycle_lock:
            previous_settings = self._settings_loader()
            new_settings = self._settings_store.update(
                patch,
                reset_fields=reset_fields,
            )

            previous_openrouter_key = (
                previous_settings.openrouter_api_key.get_secret_value()
                if previous_settings.openrouter_api_key is not None
                else ""
            )
            new_openrouter_key = (
                new_settings.openrouter_api_key.get_secret_value()
                if new_settings.openrouter_api_key is not None
                else ""
            )
            openrouter_key_changed = previous_openrouter_key != new_openrouter_key

            volume_changed = new_settings.tts_volume != previous_settings.tts_volume
            language_changed = (
                new_settings.app_language != previous_settings.app_language
            )
            persona_changed = (
                new_settings.assistant_persona_prompt
                != previous_settings.assistant_persona_prompt
            )
            proactive_changed = (
                new_settings.proactive_commentary_enabled
                != previous_settings.proactive_commentary_enabled
            )
            tts_config_changed = any(
                getattr(new_settings, field_name) != getattr(previous_settings, field_name)
                for field_name in (
                    "tts_model",
                    "tts_voice",
                    "tts_speed",
                    "tts_volume",
                    "tts_output_device",
                    "tts_instructions",
                )
            )
            model_settings_changed = any(
                field_name in patch or field_name in reset_fields
                for field_name in (*MODEL_FIELD_NAMES, *SECRET_FIELD_NAMES)
            )

            volume_applied_live = False
            tts_config_applied = False
            language_applied_live = False
            persona_applied_live = False
            proactive_applied_live = False
            models_applied_live = False
            requires_session_restart_for_models = False
            updated_tts_config = create_tts_config(new_settings)

            run = self._active_run
            if run is not None and language_changed:
                set_reply_language = getattr(
                    run.session, "set_reply_language", None
                )
                if callable(set_reply_language):
                    set_reply_language(new_settings.app_language)
                    language_applied_live = True
            if run is not None and persona_changed:
                set_persona = getattr(run.session, "set_persona_prompt", None)
                if callable(set_persona):
                    set_persona(new_settings.assistant_persona_prompt)
                    persona_applied_live = True
            if run is not None and self.is_active and proactive_changed and not run.dry_run:
                set_proactive = getattr(
                    run.session, "set_proactive_reply_enabled", None
                )
                if callable(set_proactive):
                    set_proactive(new_settings.proactive_commentary_enabled)
                    proactive_applied_live = True
                    if not new_settings.proactive_commentary_enabled:
                        cancel_reply = getattr(run.session, "cancel_reply", None)
                        if callable(cancel_reply):
                            await cancel_reply()
            if run is not None and self.is_active and model_settings_changed:
                replace_engine = getattr(run.session, "replace_model_engine", None)
                if callable(replace_engine):
                    try:
                        new_engine = self._engine_factory(new_settings)
                    except (EngineError, ValueError):
                        requires_session_restart_for_models = True
                    else:
                        await replace_engine(new_engine)
                        run.settings = new_settings
                        run.engine_name = new_settings.engine
                        updated_models_summary = dict(
                            describe_configured_models(new_settings)
                        )
                        updated_models_summary["tts"] = run.models_summary.get("tts")
                        run.models_summary = updated_models_summary
                        models_applied_live = True
                        self._broadcast_event(
                            "snapshot",
                            self._build_snapshot_for_run(run),
                        )
                else:
                    requires_session_restart_for_models = True
            if run is not None and run.speech_consumer is not None:
                if tts_config_changed:
                    update_method = getattr(run.speech_consumer, "update_config", None)
                    if callable(update_method):
                        update_method(updated_tts_config)
                        tts_config_applied = True
                        volume_applied_live = volume_changed
                    elif volume_changed:
                        set_vol = getattr(run.speech_consumer, "set_volume", None)
                        if callable(set_vol):
                            set_vol(new_settings.tts_volume)
                            volume_applied_live = True

            if self._idle_speech_consumer is not None:
                if openrouter_key_changed:
                    await self._teardown_idle_tts_consumer()
                    if new_settings.openrouter_api_key is None:
                        self._idle_tts_status_reason = "missing_api_key"
                elif tts_config_changed:
                    update_method = getattr(
                        self._idle_speech_consumer, "update_config", None
                    )
                    if callable(update_method):
                        update_method(updated_tts_config)
                        tts_config_applied = True
                        volume_applied_live = volume_applied_live or volume_changed
                    elif volume_changed:
                        set_vol = getattr(
                            self._idle_speech_consumer, "set_volume", None
                        )
                        if callable(set_vol):
                            set_vol(new_settings.tts_volume)
                            volume_applied_live = True
            elif run is None and openrouter_key_changed:
                if new_settings.openrouter_api_key is not None:
                    if self._idle_tts_status_reason == "missing_api_key":
                        self._idle_tts_status_reason = "idle"
                else:
                    self._idle_tts_status_reason = "missing_api_key"

            # Also update an active voice preview player's volume immediately if playing.
            if volume_changed and self._active_preview_player is not None:
                set_preview_volume = getattr(
                    self._active_preview_player, "set_volume", None
                )
                if callable(set_preview_volume):
                    set_preview_volume(new_settings.tts_volume)
                    volume_applied_live = True

            if tts_config_changed or openrouter_key_changed:
                self._broadcast_event(
                    "tts_status",
                    self._build_run_tts_status(run),
                )

            voice_settings_changed = any(
                getattr(new_settings, field_name) != getattr(previous_settings, field_name)
                for field_name in (
                    "voice_trigger_mode",
                    "voice_input_device",
                    "voice_stt_provider",
                    "voice_stt_model",
                    "openai_base_url",
                )
            )
            if (
                previous_settings.gemini_api_key != new_settings.gemini_api_key
                or "gemini_api_key" in patch
                or "gemini_api_key" in reset_fields
            ):
                self._catalog_cache.clear_provider("gemini")
            if openrouter_key_changed or "openrouter_api_key" in reset_fields:
                self._catalog_cache.clear_provider("openrouter")
            if (
                previous_settings.openai_api_key != new_settings.openai_api_key
                or previous_settings.openai_base_url != new_settings.openai_base_url
                or "openai_api_key" in patch
                or "openai_api_key" in reset_fields
                or "openai_base_url" in reset_fields
            ):
                self._catalog_cache.clear_provider("openai")
            if voice_settings_changed or any(
                field_name in patch or field_name in reset_fields
                for field_name in SECRET_FIELD_NAMES
            ):
                await self._close_cached_stt_provider()
            if voice_settings_changed:
                self._broadcast_voice_status()

            settings_payload = self.get_settings_payload()
            self._broadcast_event("settings_updated", settings_payload)

            return {
                "settings": settings_payload,
                "hot_reload": {
                    "volume_applied_live": volume_applied_live,
                    "tts_config_applied": tts_config_applied,
                    "language_applied_live": language_applied_live or language_changed,
                    "persona_applied_live": persona_applied_live or persona_changed,
                    "proactive_commentary_applied_live": proactive_applied_live,
                    "models_applied_live": models_applied_live,
                    "requires_session_restart_for_models": requires_session_restart_for_models,
                },
            }

    async def _fetch_single_catalog_internal(
        self,
        provider: ApiKeyProvider,
        *,
        api_key: str,
        base_url: str | None,
        use_cache: bool,
        refresh: bool,
        language: AppLanguage,
    ) -> ProviderCatalogResult:
        effective_base_url = (
            normalize_openai_base_url(base_url) or DEFAULT_OPENAI_BASE_URL
            if provider == "openai"
            else None
        )
        if use_cache and not refresh:
            cached_result = self._catalog_cache.get(
                provider,
                api_key=api_key,
                base_url=effective_base_url,
            )
            if cached_result is not None:
                return cached_result

        fetcher = self._catalog_fetcher or fetch_provider_model_catalog
        result = await fetcher(
            provider,
            api_key=api_key,
            base_url=effective_base_url,
            language=language,
        )
        safe_detail = self._redact_all_secrets(
            result.detail.replace(api_key, "[REDACTED]")
        )
        sanitized = ProviderCatalogResult(
            provider=result.provider,
            ok=result.ok,
            latency_seconds=result.latency_seconds,
            detail=safe_detail,
            base_url=result.base_url or effective_base_url,
            models=result.models,
            cached=result.cached,
        )
        if use_cache and sanitized.ok:
            self._catalog_cache.put(
                provider,
                api_key=api_key,
                base_url=effective_base_url,
                result=sanitized,
            )
        return sanitized

    async def list_all_provider_models(
        self,
        *,
        refresh: bool = False,
    ) -> dict[str, Any]:
        """Fetch live normalized model catalogs for all configured providers."""
        effective_settings = self._settings_loader()
        language: AppLanguage = effective_settings.app_language
        openai_base_url = normalize_openai_base_url(
            effective_settings.openai_base_url
        )

        catalogs: dict[EngineName, ProviderCatalogResult] = {}
        fetch_tasks: dict[ApiKeyProvider, Awaitable[ProviderCatalogResult]] = {}

        for provider in ("gemini", "openrouter", "openai"):
            secret_field = _PROVIDER_SECRET_FIELD[provider]
            secret_holder = getattr(effective_settings, secret_field)
            api_key = (
                secret_holder.get_secret_value().strip()
                if secret_holder is not None
                else ""
            )
            if not api_key:
                catalogs[provider] = ProviderCatalogResult(
                    provider=provider,
                    ok=False,
                    latency_seconds=0.0,
                    detail=(
                        f"尚未配置 {_PROVIDER_DISPLAY_NAMES[provider]} 的 API Key。"
                        if language == "zh-CN"
                        else f"{_PROVIDER_DISPLAY_NAMES[provider]} API key is not configured."
                    ),
                    base_url=openai_base_url if provider == "openai" else None,
                    models=(),
                )
                continue
            fetch_tasks[provider] = self._fetch_single_catalog_internal(
                provider,
                api_key=api_key,
                base_url=openai_base_url if provider == "openai" else None,
                use_cache=True,
                refresh=refresh,
                language=language,
            )

        if fetch_tasks:
            providers_order = list(fetch_tasks.keys())
            results = await asyncio.gather(
                *(fetch_tasks[name] for name in providers_order)
            )
            for name, catalog in zip(providers_order, results, strict=True):
                catalogs[name] = catalog

        return {
            "providers": {
                provider: catalogs[provider].to_dict()
                for provider in ("gemini", "openrouter", "openai")
            },
            "recommended": recommend_role_models(catalogs),
        }

    async def fetch_provider_models(
        self,
        request_body: ProviderModelsRequest,
    ) -> dict[str, Any]:
        """Verify credentials and fetch one provider's normalized model catalog."""
        provider = request_body.provider
        effective_settings = self._settings_loader()
        language: AppLanguage = effective_settings.app_language
        using_draft_key = request_body.api_key is not None
        using_draft_base_url = (
            provider == "openai" and request_body.base_url is not None
        )

        api_key = request_body.api_key or ""
        if not api_key:
            secret_field = _PROVIDER_SECRET_FIELD[provider]
            secret_holder = getattr(effective_settings, secret_field)
            api_key = (
                secret_holder.get_secret_value().strip()
                if secret_holder is not None
                else ""
            )

        raw_base_url: str | None = None
        if provider == "openai":
            raw_base_url = (
                request_body.base_url
                if request_body.base_url is not None
                else effective_settings.openai_base_url
            )
        normalized_base_url = (
            normalize_openai_base_url(raw_base_url) if provider == "openai" else None
        )

        if not api_key:
            empty_catalog = ProviderCatalogResult(
                provider=provider,
                ok=False,
                latency_seconds=0.0,
                detail=(
                    f"尚未配置 {_PROVIDER_DISPLAY_NAMES[provider]} 的 API Key。"
                    if language == "zh-CN"
                    else f"{_PROVIDER_DISPLAY_NAMES[provider]} API key is not configured."
                ),
                base_url=normalized_base_url,
                models=(),
            )
            return {
                "catalog": empty_catalog.to_dict(),
                "recommended": recommend_role_models({}),
            }

        catalog = await self._fetch_single_catalog_internal(
            provider,
            api_key=api_key,
            base_url=normalized_base_url,
            use_cache=not (using_draft_key or using_draft_base_url),
            refresh=request_body.refresh,
            language=language,
        )
        return {
            "catalog": catalog.to_dict(),
            "recommended": recommend_role_models({provider: catalog}),
        }

    async def test_api_key(self, request_body: TestApiKeyRequest) -> dict[str, Any]:
        """Validate a draft or saved API key using a lightweight zero-token probe."""
        provider = request_body.provider
        effective_settings = self._settings_loader()
        api_key = request_body.api_key
        if not api_key:
            secret_field = _PROVIDER_SECRET_FIELD[provider]
            secret_holder = getattr(effective_settings, secret_field)
            api_key = (
                secret_holder.get_secret_value().strip()
                if secret_holder is not None
                else ""
            )

        normalized_base_url: str | None = None
        if provider == "openai":
            raw_base_url = (
                request_body.base_url
                if request_body.base_url is not None
                else effective_settings.openai_base_url
            )
            normalized_base_url = normalize_openai_base_url(raw_base_url)

        if not api_key:
            return {
                "provider": provider,
                "ok": False,
                "latency_seconds": 0.0,
                "detail": f"尚未配置 {_PROVIDER_DISPLAY_NAMES[provider]} 的 API Key。",
            }

        if self._api_key_tester is None:
            ok, latency_seconds, detail = await _probe_provider_api_key(
                provider,
                api_key,
                base_url=normalized_base_url,
            )
        else:
            tester_parameters = inspect.signature(self._api_key_tester).parameters
            if "base_url" in tester_parameters:
                ok, latency_seconds, detail = await self._api_key_tester(
                    provider,
                    api_key,
                    base_url=normalized_base_url,
                )
            else:
                ok, latency_seconds, detail = await self._api_key_tester(
                    provider,
                    api_key,
                )
        safe_detail = self._redact_all_secrets(
            detail.replace(api_key, "[REDACTED]")
        )
        return {
            "provider": provider,
            "ok": bool(ok),
            "latency_seconds": round(max(0.0, float(latency_seconds)), 3),
            "detail": safe_detail,
        }

    def get_game_wiki(self, game_name: str | None = None) -> dict[str, Any]:
        """List local game profiles and return the selected game's ``wiki.md`` contents."""
        import json
        from datetime import datetime

        games_directory = self._resolved_games_directory()
        settings = self._load_settings_safely()
        default_language: AppLanguage = (
            settings.app_language if settings is not None else "en"
        )

        available_games: list[dict[str, Any]] = []
        if games_directory.is_dir():
            for entry in sorted(games_directory.iterdir(), key=lambda item: item.name):
                if not entry.is_dir() or entry.name.startswith("."):
                    continue
                profile = load_game_profile(
                    entry.name,
                    games_directory=games_directory,
                    default_language=default_language,
                )
                profile_json_path = entry / "profile.json"
                display_name = entry.name
                if profile_json_path.is_file():
                    with contextlib.suppress(OSError, json.JSONDecodeError, UnicodeDecodeError):
                        parsed_profile = json.loads(
                            profile_json_path.read_text(encoding="utf-8")
                        )
                        if isinstance(parsed_profile, dict) and isinstance(
                            parsed_profile.get("game_name"), str
                        ):
                            raw_name = parsed_profile["game_name"].strip()
                            if raw_name:
                                display_name = raw_name
                wiki_path = entry / "wiki.md"
                updated_at_iso: str | None = None
                if wiki_path.is_file():
                    with contextlib.suppress(OSError):
                        updated_at_iso = (
                            datetime.fromtimestamp(wiki_path.stat().st_mtime)
                            .astimezone()
                            .isoformat(timespec="seconds")
                        )
                available_games.append(
                    {
                        "game_slug": profile.game_slug,
                        "game_name": display_name,
                        "pacing": profile.pacing.value if profile.pacing is not None else None,
                        "has_custom_wiki": profile.has_custom_wiki,
                        "hud_regions_count": len(profile.hud_regions),
                        "updated_at_iso": updated_at_iso,
                    }
                )

        selected_slug: str
        if game_name and game_name.strip():
            selected_slug = slugify_game_name(game_name)
        elif self._active_run is not None and self.is_active:
            selected_slug = self._active_run.session.profile.game_slug
        else:
            first_custom = next(
                (item["game_slug"] for item in available_games if item["has_custom_wiki"]),
                None,
            )
            if first_custom is not None:
                selected_slug = str(first_custom)
            elif any(item["game_slug"] == "dota-2" for item in available_games):
                selected_slug = "dota-2"
            elif available_games:
                selected_slug = str(available_games[0]["game_slug"])
            else:
                selected_slug = DEFAULT_GAME_SLUG

        selected_profile = load_game_profile(
            selected_slug,
            games_directory=games_directory,
            default_language=default_language,
        )
        matching_summary = next(
            (item for item in available_games if item["game_slug"] == selected_profile.game_slug),
            None,
        )
        selected_game_name = (
            str(matching_summary["game_name"])
            if matching_summary is not None
            else (game_name.strip() if game_name and game_name.strip() else selected_profile.game_slug)
        )
        updated_at_iso = (
            matching_summary["updated_at_iso"] if matching_summary is not None else None
        )
        return {
            "game_slug": selected_profile.game_slug,
            "game_name": selected_game_name,
            "pacing": (
                selected_profile.pacing.value
                if selected_profile.pacing is not None
                else infer_default_pacing(selected_profile.game_slug).value
            ),
            "has_custom_wiki": selected_profile.has_custom_wiki,
            "hud_regions_count": len(selected_profile.hud_regions),
            "updated_at_iso": updated_at_iso,
            "wiki_markdown": selected_profile.wiki_markdown or "",
            "state_template_markdown": selected_profile.state_template_markdown,
            "available_games": available_games,
        }

    async def update_game_wiki(
        self,
        request_body: GameWikiUpdateRequest,
    ) -> dict[str, Any]:
        """Atomically persist edited ``wiki.md`` / template / pacing and hot-reload."""
        import json

        games_directory = self._resolved_games_directory()
        game_slug = slugify_game_name(request_body.game_name)
        target_directory = games_directory / game_slug
        wiki_path = target_directory / "wiki.md"
        atomic_write_text(wiki_path, request_body.wiki_markdown.rstrip() + "\n")

        if request_body.state_template_markdown is not None:
            template_path = target_directory / "state_template.md"
            atomic_write_text(
                template_path,
                request_body.state_template_markdown.rstrip() + "\n",
            )

        if request_body.pacing is not None and request_body.pacing != "auto":
            profile_path = target_directory / "profile.json"
            profile_payload: dict[str, Any] = {}
            if profile_path.is_file():
                with contextlib.suppress(OSError, json.JSONDecodeError, UnicodeDecodeError):
                    parsed = json.loads(profile_path.read_text(encoding="utf-8"))
                    if isinstance(parsed, dict):
                        profile_payload = parsed
            profile_payload["schema_version"] = 1
            profile_payload["game_name"] = request_body.game_name.strip()
            profile_payload["pacing"] = request_body.pacing
            atomic_write_text(
                profile_path,
                json.dumps(profile_payload, ensure_ascii=False, indent=2) + "\n",
            )

        self._runtime_port.reload_active_profile(game_slug=game_slug)
        return self.get_game_wiki(game_slug)

    async def build_game_wiki(
        self,
        request_body: GameWikiBuildRequest,
    ) -> dict[str, Any]:
        """Run grounded web search + Wiki generation and hot-reload active session."""
        from app.agent.wiki import GroundedWebSearcher, build_game_wiki_files

        settings = self._settings_loader()
        searcher = (
            self._web_searcher_factory(settings)
            if self._web_searcher_factory is not None
            else GroundedWebSearcher(settings)
        )
        temporary_engine: Engine | None = None
        try:
            active_engine = self._runtime_port.model_engine
            if active_engine is not None:
                model_engine = active_engine
            else:
                temporary_engine = self._engine_factory(settings)
                model_engine = temporary_engine
            build_result = await build_game_wiki_files(
                game_name=request_body.game_name,
                focus_topic=request_body.focus_topic,
                searcher=searcher,
                model_engine=model_engine,
                games_directory=self._resolved_games_directory(),
                language=settings.app_language,
            )
        except EngineError as error:
            raise EngineError(self._redact_all_secrets(str(error), settings)) from None
        finally:
            if temporary_engine is not None:
                with contextlib.suppress(Exception):
                    await temporary_engine.aclose()
            if hasattr(searcher, "aclose"):
                with contextlib.suppress(Exception):
                    await searcher.aclose()

        self._runtime_port.reload_active_profile(game_slug=build_result["game_slug"])
        view_payload = self.get_game_wiki(build_result["game_slug"])
        return {
            **view_payload,
            "build_summary": build_result,
        }
