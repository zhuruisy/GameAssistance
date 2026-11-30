"""Settings and secrets, read from the .env file at the repository root."""

from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# The repository root: backend/app/config.py -> backend/app -> backend -> root.
REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Every setting the backend reads from the environment or from .env.

    A field named ``openai_api_key`` is filled from the variable
    ``OPENAI_API_KEY``. The upper and lower case spellings both match.
    """

    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
    )

    openai_api_key: SecretStr
    openai_model: str = "gpt-6-luna"


def load_settings() -> Settings:
    """Read the settings now. Raises an error naming any missing setting."""
    return Settings()
