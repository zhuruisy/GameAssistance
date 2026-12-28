"""Settings and secrets, read from the .env file at the repository root."""

import os
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# The repository root: backend/app/config.py -> backend/app -> backend -> root.
REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR_ENV_VAR = "GAME_ASSISTANCE_DATA_DIR"


def _resolve_default_env_files(repo_root: Path) -> tuple[Path, ...]:
    """Include the parent main-worktree .env as fallback when running inside .worktrees/<name>."""
    if repo_root.parent.name == ".worktrees":
        return (repo_root.parents[1] / ".env", repo_root / ".env")
    return (repo_root / ".env",)
DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"
_OFFICIAL_OPENAI_BASE_URLS = frozenset(
    {
        "https://api.openai.com/v1",
        "https://api.openai.com",
    }
)


def normalize_openai_base_url(raw_url: str | None) -> str | None:
    """Normalize an optional OpenAI-compatible base URL, rejecting invalid schemes."""
    if raw_url is None:
        return None
    stripped = raw_url.strip().rstrip("/")
    if not stripped:
        return None
    parsed = urlparse(stripped)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(
            "openai_base_url must be a valid http:// or https:// URL "
            f"(got {raw_url!r})."
        )
    return stripped


def is_official_openai_base_url(raw_url: str | None) -> bool:
    """Return ``True`` when ``raw_url`` targets OpenAI's official API host."""
    normalized = normalize_openai_base_url(raw_url)
    return normalized is None or normalized in _OFFICIAL_OPENAI_BASE_URLS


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
ColorPaletteOption = Literal[
    "cyber_indigo",
    "aurora_cyan",
    "emerald_jade",
    "amethyst_violet",
    "rose_neon",
    "amber_classic",
]
DEFAULT_COLOR_PALETTE: ColorPaletteOption = "cyber_indigo"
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
        env_file=_resolve_default_env_files(REPO_ROOT),
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
    )

    engine: EngineName = "gemini"

    openai_api_key: SecretStr | None = None
    openai_base_url: str | None = None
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
    strong_model_spec: str | None = None
    medium_model_spec: str | None = None
    fast_model_spec: str | None = None
    decision_model_spec: str | None = None
    utility_model_spec: str | None = None
    agent_model: str | None = None
    agent_auto_routing: bool = True
    tts_model: str = "bytedance-seed/seed-tts-3-0"
    tts_voice: str = "multi_female_kailangjiejie_v3_uranus_bigtts"
    tts_format: TTSAudioFormat = "pcm"
    tts_speed: float = Field(default=1.12, ge=0.25, le=4.0, allow_inf_nan=False)
    tts_volume: float = Field(default=1.0, ge=0.0, le=1.5, allow_inf_nan=False)
    tts_output_device: str | None = None
    tts_enabled_default: bool = True
    tts_instructions: str | None = None
    assistant_persona_prompt: str | None = Field(default=None, max_length=400)

    app_language: AppLanguage = DEFAULT_APP_LANGUAGE
    color_palette: ColorPaletteOption = DEFAULT_COLOR_PALETTE
    default_pacing: PacingOption = "auto"
    default_video_mode: VideoModeOption = "dual_frame"
    enable_session_log_default: bool = True
    proactive_commentary_enabled: bool = False
    show_telemetry: bool = False

    shortcut_ptt: str | None = "F8"
    shortcut_cancel: str | None = "Alt+Shift+X"
    shortcut_mute: str | None = "Alt+Shift+M"
    shortcut_pause: str | None = "Alt+Shift+P"
    shortcut_overlay_toggle: str | None = "Alt+Shift+O"
    overlay_enabled: bool = True
    overlay_opacity: float = Field(default=0.92, ge=0.35, le=1.0, allow_inf_nan=False)
    overlay_auto_fade_seconds: int = Field(default=15, ge=5, le=60)
    voice_trigger_mode: VoiceTriggerModeOption = "hold"
    voice_in_game_mode: VoiceInGameModeOption = "agent"
    voice_input_device: str | None = None
    voice_stt_provider: VoiceSttProviderOption = "auto"
    voice_stt_model: str | None = None
    voice_cue_enabled: bool = True

    @field_validator("openai_base_url", mode="before")
    @classmethod
    def _validate_openai_base_url(cls, value: object) -> object:
        if value is None:
            return None
        if isinstance(value, str):
            return normalize_openai_base_url(value)
        raise ValueError("openai_base_url must be a string or null.")

    @field_validator(
        "tts_output_device",
        "assistant_persona_prompt",
        "strong_model_spec",
        "medium_model_spec",
        "fast_model_spec",
        "decision_model_spec",
        "utility_model_spec",
        "shortcut_ptt",
        "shortcut_cancel",
        "shortcut_mute",
        "shortcut_pause",
        "shortcut_overlay_toggle",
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
