"""Unit tests for portable data-directory redirection and zero-.env startup."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.api.controller import SessionController
from app.config import (
    DATA_DIR_ENV_VAR,
    REPO_ROOT,
    Settings,
    resolve_data_directory,
    resolve_default_captures_directory,
    resolve_default_games_directory,
)
from app.settings_store import (
    USER_SETTINGS_ENV_VAR,
    UserSettingsStore,
    resolve_user_settings_path,
)


class TestPortableDataDirectories(unittest.TestCase):
    def test_defaults_fall_back_to_repo_paths_when_data_dir_unset(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(resolve_data_directory())
            self.assertEqual(resolve_default_games_directory(), REPO_ROOT / "games")
            self.assertEqual(
                resolve_default_captures_directory(),
                REPO_ROOT / "backend" / "captures",
            )

        with patch.dict(os.environ, {DATA_DIR_ENV_VAR: "   "}, clear=True):
            self.assertIsNone(resolve_data_directory())
            self.assertEqual(resolve_default_games_directory(), REPO_ROOT / "games")
            self.assertEqual(
                resolve_default_captures_directory(),
                REPO_ROOT / "backend" / "captures",
            )

    def test_data_dir_env_var_redirects_games_captures_and_settings(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            data_root = Path(temporary_directory) / "GameAssistanceData"
            with patch.dict(
                os.environ,
                {DATA_DIR_ENV_VAR: str(data_root)},
                clear=True,
            ):
                self.assertEqual(resolve_data_directory(), data_root)
                self.assertEqual(resolve_default_games_directory(), data_root / "games")
                self.assertEqual(
                    resolve_default_captures_directory(),
                    data_root / "captures",
                )
                self.assertEqual(
                    resolve_user_settings_path(),
                    data_root / "settings.json",
                )

                # Explicit GAME_ASSISTANCE_SETTINGS_PATH still overrides DATA_DIR.
                explicit_settings = data_root / "custom.json"
                with patch.dict(
                    os.environ,
                    {USER_SETTINGS_ENV_VAR: str(explicit_settings)},
                    clear=False,
                ):
                    self.assertEqual(resolve_user_settings_path(), explicit_settings)

    def test_session_controller_resolves_portable_data_dir_and_honors_explicit_overrides(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            data_root = Path(temporary_directory) / "PortableAppData"
            explicit_games = Path(temporary_directory) / "ExplicitGames"
            explicit_sessions = Path(temporary_directory) / "ExplicitSessions"

            with patch.dict(
                os.environ,
                {DATA_DIR_ENV_VAR: str(data_root)},
                clear=True,
            ):
                store = UserSettingsStore(settings_path=data_root / "settings.json")
                controller = SessionController(settings_store=store)
                self.assertEqual(
                    controller._resolved_games_directory(),
                    data_root / "games",
                )
                self.assertEqual(
                    controller._resolved_sessions_log_directory(),
                    data_root / "captures" / "sessions",
                )

                overridden_controller = SessionController(
                    settings_store=store,
                    games_directory=explicit_games,
                    sessions_log_directory=explicit_sessions,
                )
                self.assertEqual(
                    overridden_controller._resolved_games_directory(),
                    explicit_games,
                )
                self.assertEqual(
                    overridden_controller._resolved_sessions_log_directory(),
                    explicit_sessions,
                )

    def test_settings_loads_cleanly_without_env_file(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            missing_env_file = Path(temporary_directory) / "nonexistent.env"
            with patch.dict(os.environ, {}, clear=True):
                settings = Settings(_env_file=missing_env_file)
            self.assertEqual(settings.engine, "gemini")
            self.assertEqual(settings.app_language, "en")
            self.assertIsNone(settings.gemini_api_key)
            self.assertIsNone(settings.openrouter_api_key)
            self.assertIsNone(settings.openai_api_key)

    def test_module_constants_follow_data_dir_in_fresh_process(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            data_root = Path(temporary_directory) / "SubprocessDataRoot"
            child_env = os.environ.copy()
            child_env[DATA_DIR_ENV_VAR] = str(data_root)
            result = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    (
                        "from pathlib import Path; "
                        "from app.state import GAMES_DIR; "
                        "from app.capture import CAPTURES_DIR; "
                        "from app.session.recorder import SESSIONS_LOG_DIR; "
                        f"root = Path({str(data_root)!r}); "
                        "assert GAMES_DIR == root / 'games', GAMES_DIR; "
                        "assert CAPTURES_DIR == root / 'captures', CAPTURES_DIR; "
                        "assert SESSIONS_LOG_DIR == root / 'captures' / 'sessions', SESSIONS_LOG_DIR"
                    ),
                ],
                cwd=Path(__file__).resolve().parents[1],
                env=child_env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, msg=result.stderr)


if __name__ == "__main__":
    unittest.main()
