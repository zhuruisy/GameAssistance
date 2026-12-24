"""Settings and secrets, read from the .env file at the repository root."""

import os
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# The repository root: backend/app/config.py -> backend/app -> backend -> root.
REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR_ENV_VAR = "GAME_ASSISTANCE_DATA_DIR"


def resolve_data_directory() -> Path | None:
    """Return the configured external data root when ``GAME_ASSISTANCE_DATA_DIR`` is set."""
    raw_value = os.environ.get(DATA_DIR_ENV_VAR, "").strip()
    if not raw_value:
        return None
    return Path(raw_value).expanduser()


def resolve_default_games_directory() -> Path:
    """Return the default ``games/`` root (external data dir in portable mode, else repo root)."""
    data_directory = resolve_data_directory()
    if data_directory is not None:
        return data_directory / "games"
    return REPO_ROOT / "games"


def resolve_default_captures_directory() -> Path:
    """Return the default ``captures/`` root (external data dir in portable mode, else ``backend/captures``)."""
    data_directory = resolve_data_directory()
    if data_directory is not None:
        return data_directory / "captures"
    return REPO_ROOT / "backend" / "captures"

EngineName = Literal["gemini", "openai", "openrouter"]
AppLanguage = Literal["zh-CN", "en"]
DEFAULT_APP_LANGUAGE: AppLanguage = "en"
GeminiResolution = Literal["low", "medium", "high", "ultra_high"]
GeminiThinkingLevel = Literal["minimal", "low", "medium", "high", "xhigh"]
TTSAudioFormat = Literal["pcm", "mp3"]
PacingOption = Literal["auto", "fast", "balanced", "strategy"]
VideoModeOption = Literal["off", "dual_frame", "mp4"]
VoiceTriggerModeOption = Literal["hold", "toggle"]
VoiceInGameModeOption = Literal["fast", "medium", "strong", "agent"]
VoiceSttProviderOption = Literal["auto", "gemini", "openrouter", "openai"]


class Settings(BaseSettings):
    """Every setting the backend reads from the environment or from .env.

    A field named ``gemini_api_key`` is filled from the variable
    ``GEMINI_API_KEY``. The upper and lower case spellings both match.

    Each provider's key is optional here, so a missing OpenAI key does not
    stop the Gemini engine from starting, and the other way round. The
    engine that needs a key checks for it when it creates its client.
    """

    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
    )

    engine: EngineName = "gemini"

    openai_api_key: SecretStr | None = None
    openai_model: str = "gpt-6-luna"
    openai_medium_model: str | None = None
    openai_strong_model: str = "gpt-6.2-sol"

    gemini_api_key: SecretStr | None = None
    gemini_model: str = "gemini-3.6-flash"
    gemini_utility_model: str = "gemini-4-helium"
    gemini_medium_model: str = "gemini-4-helium"
    gemini_strong_model: str = "gemini-4-neon"
    gemini_decision_model: str = "gemini-decision-2"
    gemini_media_resolution: GeminiResolution = "high"
    gemini_medium_media_resolution: GeminiResolution = "high"
    gemini_strong_media_resolution: GeminiResolution = "high"
    gemini_fast_thinking: GeminiThinkingLevel | None = None
    gemini_utility_thinking: GeminiThinkingLevel | None = None
    gemini_medium_thinking: GeminiThinkingLevel | None = None
    gemini_strong_thinking: GeminiThinkingLevel | None = None

    openrouter_api_key: SecretStr | None = None
    openrouter_model: str = "qwen/qwen3-vl-30b-a3b-instruct"
    openrouter_utility_model: str | None = None
    openrouter_medium_model: str = "qwen/qwen3-vl-235b-a22b-instruct"
    openrouter_strong_model: str = "qwen/qwen3-vl-235b-a22b-instruct"
    openrouter_reasoning_enabled: bool = False
    agent_model: str | None = None
    tts_model: str = "bytedance-seed/seed-tts-3-0"
    tts_voice: str = "multi_female_kailangjiejie_v3_uranus_bigtts"
    tts_format: TTSAudioFormat = "pcm"
    tts_speed: float = Field(default=1.12, ge=0.25, le=4.0, allow_inf_nan=False)
    tts_volume: float = Field(default=1.0, ge=0.0, le=1.5, allow_inf_nan=False)
    tts_output_device: str | None = None
    tts_enabled_default: bool = True
    tts_instructions: str | None = None

    app_language: AppLanguage = DEFAULT_APP_LANGUAGE
    default_pacing: PacingOption = "auto"
    default_video_mode: VideoModeOption = "dual_frame"
    enable_session_log_default: bool = True

    shortcut_ptt: str | None = "F8"
    shortcut_cancel: str | None = "Alt+Shift+X"
    shortcut_mute: str | None = "Alt+Shift+M"
    shortcut_pause: str | None = "Alt+Shift+P"
    voice_trigger_mode: VoiceTriggerModeOption = "hold"
    voice_in_game_mode: VoiceInGameModeOption = "medium"
    voice_input_device: str | None = None
    voice_stt_provider: VoiceSttProviderOption = "auto"
    voice_stt_model: str | None = None
    voice_cue_enabled: bool = True

    @field_validator(
        "tts_output_device",
        "shortcut_ptt",
        "shortcut_cancel",
        "shortcut_mute",
        "shortcut_pause",
        "voice_input_device",
        "voice_stt_model",
        mode="before",
    )
    @classmethod
    def _normalize_optional_string_field(cls, value: object) -> object:
        if value is None:
            return None
        if isinstance(value, str):
            stripped = value.strip()
            return stripped if stripped else None
        return value


def load_settings(
    *,
    include_user_settings: bool = True,
    user_settings_path: Path | None = None,
) -> Settings:
    """Read effective settings, merging user ``settings.json`` over ``.env`` by default."""
    if not include_user_settings:
        return Settings()
    from app.settings_store import UserSettingsStore

    return UserSettingsStore(settings_path=user_settings_path).load_effective_settings()
