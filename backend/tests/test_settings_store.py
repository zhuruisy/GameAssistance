"""Unit tests for ``backend/app/settings_store.py`` (DPAPI, precedence, and public views)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pydantic import SecretStr

from app.config import Settings, load_settings
from app.settings_store import (
    DPAPI_PREFIX,
    USER_SETTINGS_ENV_VAR,
    UserSettingsStore,
    mask_secret_preview,
    protect_secret_value,
    resolve_user_settings_path,
    unprotect_secret_value,
)


class TestSettingsStoreIsolationAndHelpers(unittest.TestCase):
    def test_importing_settings_store_never_imports_fastapi(self) -> None:
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "import sys; import app.settings_store; "
                    "assert 'fastapi' not in sys.modules; "
                    "assert 'starlette' not in sys.modules"
                ),
            ],
            cwd=Path(__file__).resolve().parents[1],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)

    def test_mask_secret_preview(self) -> None:
        self.assertIsNone(mask_secret_preview(None))
        self.assertIsNone(mask_secret_preview("   "))
        self.assertEqual(mask_secret_preview("short12345"), "****")
        self.assertEqual(
            mask_secret_preview("AIzaSyFakeKeyExample9xQp"),
            "AIza...9xQp",
        )

    def test_resolve_user_settings_path_respects_env_override(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            custom_file = Path(temporary_directory) / "custom-settings.json"
            with patch.dict(
                os.environ,
                {USER_SETTINGS_ENV_VAR: str(custom_file)},
                clear=False,
            ):
                self.assertEqual(resolve_user_settings_path(), custom_file)

    @unittest.skipUnless(sys.platform == "win32", "Windows DPAPI test")
    def test_windows_dpapi_round_trip_and_corrupt_blob_resilience(self) -> None:
        secret_text = "sk-or-v1-super-secret-dpapi-roundtrip-987654"
        encoded, protection = protect_secret_value(secret_text)
        self.assertEqual(protection, "dpapi")
        self.assertTrue(encoded.startswith(DPAPI_PREFIX))
        self.assertNotIn(secret_text, encoded)

        plaintext, decoded_protection = unprotect_secret_value(encoded)
        self.assertEqual(plaintext, secret_text)
        self.assertEqual(decoded_protection, "dpapi")

        # Corrupt base64 or tampered DPAPI blob degrades to (None, None) cleanly.
        self.assertEqual(unprotect_secret_value("dpapi:not-valid-base64!!!"), (None, None))
        self.assertEqual(unprotect_secret_value("dpapi:AAAA"), (None, None))
        # Plain text values still decode for backward/manual compatibility.
        self.assertEqual(
            unprotect_secret_value("plain-manual-secret"),
            ("plain-manual-secret", "plain"),
        )


class TestUserSettingsStorePrecedenceAndPersistence(unittest.TestCase):
    def test_precedence_tri_state_keys_and_zero_plaintext_leakage(self) -> None:
        env_gemini = "AIzaSyEnvFallbackGeminiKey1111"
        user_gemini = "AIzaSyUserOverrideGeminiKey9999"
        user_openrouter = "sk-or-v1-user-secret-openrouter-7777"

        def _base_factory() -> Settings:
            return Settings(
                _env_file=None,
                gemini_api_key=SecretStr(env_gemini),
                tts_speed=1.12,
                tts_volume=1.0,
            )

        with tempfile.TemporaryDirectory() as temporary_directory:
            settings_file = Path(temporary_directory) / "GameAssistance" / "settings.json"
            store = UserSettingsStore(
                settings_path=settings_file,
                base_settings_factory=_base_factory,
            )

            # Before any user write: .env / base fallback is active and masked.
            initial_view = store.build_public_view()
            self.assertTrue(initial_view["has_any_llm_key"])
            self.assertEqual(initial_view["api_keys"]["gemini_api_key"]["source"], "env")
            self.assertEqual(
                initial_view["api_keys"]["gemini_api_key"]["masked_preview"],
                "AIza...1111",
            )
            self.assertEqual(
                initial_view["api_keys"]["openrouter_api_key"]["source"], "none"
            )
            self.assertNotIn(env_gemini, json.dumps(initial_view))

            # Update keys + live voice + model preferences.
            effective = store.update(
                {
                    "gemini_api_key": user_gemini,
                    "openrouter_api_key": user_openrouter,
                    "tts_volume": 0.75,
                    "tts_speed": 1.25,
                    "tts_output_device": "Gaming Headset (WASAPI)",
                    "gemini_model": "qwen/qwen3-vl-235b-a22b-instruct",
                    "default_pacing": "fast",
                }
            )
            self.assertEqual(effective.gemini_api_key.get_secret_value(), user_gemini)
            self.assertEqual(
                effective.openrouter_api_key.get_secret_value(), user_openrouter
            )
            self.assertAlmostEqual(effective.tts_volume, 0.75)
            self.assertAlmostEqual(effective.tts_speed, 1.25)
            self.assertEqual(effective.tts_output_device, "Gaming Headset (WASAPI)")
            self.assertEqual(
                effective.gemini_model, "qwen/qwen3-vl-235b-a22b-instruct"
            )
            self.assertEqual(effective.default_pacing, "fast")

            # Disk file must never contain plaintext keys on Windows DPAPI.
            raw_disk_text = settings_file.read_text(encoding="utf-8")
            if sys.platform == "win32":
                self.assertNotIn(user_gemini, raw_disk_text)
                self.assertNotIn(user_openrouter, raw_disk_text)
                self.assertIn(DPAPI_PREFIX, raw_disk_text)

            # Public view must never leak plaintext secrets.
            updated_view = store.build_public_view()
            serialized_view = json.dumps(updated_view, ensure_ascii=False)
            self.assertNotIn(user_gemini, serialized_view)
            self.assertNotIn(user_openrouter, serialized_view)
            self.assertNotIn(env_gemini, serialized_view)
            self.assertEqual(
                updated_view["api_keys"]["gemini_api_key"]["source"], "user_settings"
            )
            self.assertEqual(
                updated_view["api_keys"]["gemini_api_key"]["masked_preview"],
                "AIza...9999",
            )
            if sys.platform == "win32":
                self.assertEqual(
                    updated_view["api_keys"]["gemini_api_key"]["storage_protection"],
                    "dpapi",
                )
            self.assertIn("tts_volume", updated_view["overridden_fields"])
            self.assertIn("presets", updated_view)

            # Omitting keys (or passing None) preserves existing saved keys.
            preserved = store.update({"gemini_api_key": None, "tts_volume": 1.2})
            self.assertEqual(preserved.gemini_api_key.get_secret_value(), user_gemini)
            self.assertAlmostEqual(preserved.tts_volume, 1.2)

            # Clearing gemini_api_key via "" reverts smoothly back to .env fallback.
            reverted = store.update({"gemini_api_key": ""})
            self.assertEqual(reverted.gemini_api_key.get_secret_value(), env_gemini)
            reverted_view = store.build_public_view()
            self.assertEqual(
                reverted_view["api_keys"]["gemini_api_key"]["source"], "env"
            )

            # Resetting individual fields via reset_fields restores defaults.
            reset_effective = store.update(
                {},
                reset_fields=["tts_volume", "tts_output_device", "gemini_model"],
            )
            self.assertAlmostEqual(reset_effective.tts_volume, 1.0)
            self.assertIsNone(reset_effective.tts_output_device)
            self.assertEqual(reset_effective.gemini_model, "gemini-3.6-flash")

    def test_invalid_updates_raise_without_corrupting_existing_file(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            settings_file = Path(temporary_directory) / "settings.json"
            store = UserSettingsStore(
                settings_path=settings_file,
                base_settings_factory=lambda: Settings(_env_file=None),
            )
            store.update({"tts_volume": 0.85})
            snapshot_before = settings_file.read_text(encoding="utf-8")

            with self.assertRaises(ValueError):
                store.update({"tts_volume": 2.5})
            with self.assertRaises(ValueError):
                store.update({"unknown_field_xyz": "abc"})
            with self.assertRaises(ValueError):
                store.update({}, reset_fields=["not_a_real_field"])

            self.assertEqual(
                settings_file.read_text(encoding="utf-8"),
                snapshot_before,
            )

    def test_corrupt_json_and_load_settings_integration(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            settings_file = Path(temporary_directory) / "settings.json"
            settings_file.write_text("{corrupt json", encoding="utf-8")

            store = UserSettingsStore(
                settings_path=settings_file,
                base_settings_factory=lambda: Settings(_env_file=None),
            )
            recovered = store.load_effective_settings()
            self.assertAlmostEqual(recovered.tts_volume, 1.0)

            # Save a valid override and verify load_settings(user_settings_path=...) reads it.
            store.update({"tts_volume": 0.6, "default_pacing": "strategy"})
            loaded = load_settings(user_settings_path=settings_file)
            self.assertAlmostEqual(loaded.tts_volume, 0.6)
            self.assertEqual(loaded.default_pacing, "strategy")

            # include_user_settings=False ignores the user file cleanly.
            with patch.dict(os.environ, {}, clear=False):
                env_only = load_settings(
                    include_user_settings=False,
                    user_settings_path=settings_file,
                )
                self.assertAlmostEqual(env_only.tts_volume, 1.0)

    def test_shortcut_and_voice_settings_persistence_clear_and_reset(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            settings_file = Path(temporary_directory) / "settings.json"
            store = UserSettingsStore(
                settings_path=settings_file,
                base_settings_factory=lambda: Settings(_env_file=None),
            )

            defaults = store.load_effective_settings()
            self.assertEqual(defaults.shortcut_ptt, "F8")
            self.assertEqual(defaults.shortcut_cancel, "Alt+Shift+X")
            self.assertEqual(defaults.shortcut_mute, "Alt+Shift+M")
            self.assertEqual(defaults.shortcut_pause, "Alt+Shift+P")
            self.assertEqual(defaults.shortcut_overlay_toggle, "Alt+Shift+O")
            self.assertTrue(defaults.overlay_enabled)
            self.assertAlmostEqual(defaults.overlay_opacity, 0.92)
            self.assertEqual(defaults.overlay_auto_fade_seconds, 15)
            self.assertEqual(defaults.voice_trigger_mode, "hold")
            self.assertEqual(defaults.voice_in_game_mode, "agent")
            self.assertFalse(defaults.proactive_commentary_enabled)
            self.assertFalse(defaults.show_telemetry)
            self.assertEqual(defaults.voice_stt_provider, "auto")
            self.assertTrue(defaults.voice_cue_enabled)
            self.assertEqual(defaults.color_palette, "cyber_indigo")

            # Update color_palette and verify persistence + reset.
            palette_updated = store.update({"color_palette": "aurora_cyan"})
            self.assertEqual(palette_updated.color_palette, "aurora_cyan")
            self.assertEqual(
                store.load_effective_settings().color_palette, "aurora_cyan"
            )
            palette_restored = store.update({}, reset_fields=["color_palette"])
            self.assertEqual(palette_restored.color_palette, "cyber_indigo")

            # Update shortcut & voice fields, and explicitly disable shortcut_pause via None/"".
            updated = store.update(
                {
                    "shortcut_ptt": "F6",
                    "shortcut_pause": "",
                    "voice_trigger_mode": "toggle",
                    "voice_in_game_mode": "agent",
                    "voice_input_device": "USB Gaming Mic",
                    "voice_stt_provider": "gemini",
                    "voice_stt_model": "gemini-3.5-transcribe",
                    "voice_cue_enabled": False,
                }
            )
            self.assertEqual(updated.shortcut_ptt, "F6")
            self.assertIsNone(updated.shortcut_pause)
            self.assertEqual(updated.voice_trigger_mode, "toggle")
            self.assertEqual(updated.voice_in_game_mode, "agent")
            self.assertEqual(updated.voice_input_device, "USB Gaming Mic")
            self.assertFalse(updated.voice_cue_enabled)

            # Re-reading from disk keeps shortcut_pause explicitly disabled (None).
            reloaded = store.load_effective_settings()
            self.assertEqual(reloaded.shortcut_ptt, "F6")
            self.assertIsNone(reloaded.shortcut_pause)

            # Resetting via reset_fields restores built-in defaults cleanly.
            restored = store.update(
                {},
                reset_fields=["shortcut_ptt", "shortcut_pause", "voice_trigger_mode"],
            )
            self.assertEqual(restored.shortcut_ptt, "F8")
            self.assertEqual(restored.shortcut_pause, "Alt+Shift+P")
            self.assertEqual(restored.voice_trigger_mode, "hold")


if __name__ == "__main__":
    unittest.main()
