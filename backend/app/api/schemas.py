"""Pydantic v2 request schemas for the GameAssistance HTTP control surface.

This module intentionally does **not** import FastAPI so request schemas can be
validated and reused by non-HTTP callers (such as CLI or an outer coordinator).
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.config import (
    AppLanguage,
    ColorPaletteOption,
    EngineName,
    PacingOption,
    VideoModeOption,
    VoiceInGameModeOption,
    VoiceSttProviderOption,
    VoiceTriggerModeOption,
)
from app.session import VideoEscalationMode
from app.settings_store import USER_EDITABLE_FIELDS


class SessionStartRequest(BaseModel):
    """Validated JSON request body for ``POST /api/session/start``.

    Privacy rule: callers supply an explicit ``window_name`` substring or
    ``window_hwnd`` handle; the backend never enumerates arbitrary open windows.
    """

    model_config = ConfigDict(extra="forbid")

    window_name: str | None = None
    window_hwnd: int | None = Field(default=None, gt=0)
    game_name: str | None = None
    pacing: Literal["auto", "fast", "balanced", "strategy"] = "auto"
    interval_seconds: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    cooldown_seconds: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    video_mode: VideoEscalationMode = VideoEscalationMode.DUAL_FRAME
    enable_motion_gate: bool = True
    engine: EngineName | None = None
    fast_model: str | None = None
    utility_model: str | None = None
    medium_model: str | None = None
    strong_model: str | None = None
    enable_tts: bool = True
    tts_voice: str | None = None
    tts_speed: float | None = Field(default=None, ge=0.25, le=4.0, allow_inf_nan=False)
    enable_session_log: bool = True
    enable_proactive_commentary: bool | None = None
    dry_run: bool = False

    @field_validator(
        "window_hwnd",
        "interval_seconds",
        "cooldown_seconds",
        "tts_speed",
        mode="before",
    )
    @classmethod
    def _reject_boolean_numbers(cls, value: Any) -> Any:
        if isinstance(value, bool):
            raise ValueError("Boolean values are not valid numeric parameters.")
        return value

    @model_validator(mode="after")
    def _validate_target_and_strings(self) -> SessionStartRequest:
        if self.window_name is not None:
            stripped_window = self.window_name.strip()
            if not stripped_window:
                raise ValueError("window_name must not be empty.")
            self.window_name = stripped_window

        has_window_name = self.window_name is not None
        has_window_hwnd = self.window_hwnd is not None
        if has_window_name == has_window_hwnd:
            raise ValueError("Specify exactly one of window_name or window_hwnd.")

        for field_name in (
            "game_name",
            "fast_model",
            "utility_model",
            "medium_model",
            "strong_model",
            "tts_voice",
        ):
            raw_value = getattr(self, field_name)
            if raw_value is not None:
                stripped = raw_value.strip()
                setattr(self, field_name, stripped if stripped else None)

        return self


class MuteRequest(BaseModel):
    """Validated JSON request body for ``POST /api/session/mute``."""

    model_config = ConfigDict(extra="forbid")

    muted: bool | None = None
    from_hotkey: bool = False


class HotkeyActionRequest(BaseModel):
    """Optional JSON body indicating whether a control action came from a global hotkey."""

    model_config = ConfigDict(extra="forbid")

    from_hotkey: bool = False


class SessionAskRequest(BaseModel):
    """Validated JSON request body for ``POST /api/session/ask``."""

    model_config = ConfigDict(extra="forbid")

    text: str
    tier: Literal["fast", "medium", "strong"] = "medium"

    @field_validator("text")
    @classmethod
    def _validate_question_text(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("text must not be empty.")
        if len(stripped) > 500:
            raise ValueError("text must be at most 500 characters.")
        return stripped


ChatMode = Literal["fast", "medium", "strong", "agent"]


class ChatRequest(BaseModel):
    """Validated JSON request body for ``POST /api/chat`` (always-on IDLE & in-game chat)."""

    model_config = ConfigDict(extra="forbid")

    text: str
    mode: ChatMode = "agent"
    game_name: str | None = None
    speak_tts: bool = True

    @field_validator("text")
    @classmethod
    def _validate_chat_text(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("text must not be empty.")
        if len(stripped) > 1000:
            raise ValueError("text must be at most 1000 characters.")
        return stripped

    @field_validator("game_name")
    @classmethod
    def _normalize_game_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped if stripped else None


ApiKeyProvider = Literal["gemini", "openrouter", "openai"]

DEFAULT_TTS_PREVIEW_TEXT = "哈喽，这是我现在说话的音色和音量，听起来还舒服吗？"
DEFAULT_TTS_PREVIEW_TEXT_BY_LANGUAGE: dict[AppLanguage, str] = {
    "en": "Hey there! This is how my voice and volume sound right now. Feeling good?",
    "zh-CN": DEFAULT_TTS_PREVIEW_TEXT,
}


class SettingsUpdateRequest(BaseModel):
    """Validated partial update body for ``PATCH /api/settings``."""

    model_config = ConfigDict(extra="forbid")

    gemini_api_key: str | None = None
    openrouter_api_key: str | None = None
    openai_api_key: str | None = None

    tts_volume: float | None = Field(
        default=None, ge=0.0, le=1.5, allow_inf_nan=False
    )
    tts_output_device: str | None = None
    tts_enabled_default: bool | None = None
    tts_model: str | None = None
    tts_voice: str | None = None
    tts_speed: float | None = Field(
        default=None, ge=0.25, le=4.0, allow_inf_nan=False
    )
    tts_instructions: str | None = None
    assistant_persona_prompt: str | None = Field(default=None, max_length=400)

    engine: EngineName | None = None
    openai_base_url: str | None = None
    strong_model_spec: str | None = None
    medium_model_spec: str | None = None
    fast_model_spec: str | None = None
    decision_model_spec: str | None = None
    utility_model_spec: str | None = None
    gemini_model: str | None = None
    gemini_utility_model: str | None = None
    gemini_medium_model: str | None = None
    gemini_strong_model: str | None = None
    gemini_decision_model: str | None = None
    openrouter_model: str | None = None
    openrouter_utility_model: str | None = None
    openrouter_medium_model: str | None = None
    openrouter_strong_model: str | None = None
    openrouter_reasoning_enabled: bool | None = None
    openai_model: str | None = None
    openai_medium_model: str | None = None
    openai_strong_model: str | None = None
    agent_model: str | None = None
    agent_auto_routing: bool | None = None

    app_language: AppLanguage | None = None
    color_palette: ColorPaletteOption | None = None
    default_pacing: PacingOption | None = None
    default_video_mode: VideoModeOption | None = None
    enable_session_log_default: bool | None = None
    proactive_commentary_enabled: bool | None = None
    show_telemetry: bool | None = None
    overlay_enabled: bool | None = None
    overlay_opacity: float | None = Field(
        default=None, ge=0.35, le=1.0, allow_inf_nan=False
    )
    overlay_auto_fade_seconds: int | None = Field(default=None, ge=5, le=60)

    shortcut_ptt: str | None = None
    shortcut_cancel: str | None = None
    shortcut_mute: str | None = None
    shortcut_pause: str | None = None
    shortcut_overlay_toggle: str | None = None
    voice_trigger_mode: VoiceTriggerModeOption | None = None
    voice_in_game_mode: VoiceInGameModeOption | None = None
    voice_input_device: str | None = None
    voice_stt_provider: VoiceSttProviderOption | None = None
    voice_stt_model: str | None = None
    voice_cue_enabled: bool | None = None

    reset_fields: list[str] = Field(default_factory=list)

    @field_validator(
        "tts_volume",
        "tts_speed",
        "overlay_opacity",
        "overlay_auto_fade_seconds",
        mode="before",
    )
    @classmethod
    def _reject_boolean_numbers(cls, value: Any) -> Any:
        if isinstance(value, bool):
            raise ValueError("Boolean values are not valid numeric parameters.")
        return value

    @field_validator("reset_fields")
    @classmethod
    def _validate_reset_fields(cls, value: list[str]) -> list[str]:
        invalid = [field_name for field_name in value if field_name not in USER_EDITABLE_FIELDS]
        if invalid:
            raise ValueError(
                f"Unsupported reset_fields entry: {', '.join(sorted(invalid))}."
            )
        return value

    def to_patch_dict(self) -> dict[str, Any]:
        """Return only the fields explicitly supplied by the caller (excluding ``reset_fields``)."""
        return {
            field_name: getattr(self, field_name)
            for field_name in self.model_fields_set
            if field_name != "reset_fields"
        }


class TTSPreviewRequest(BaseModel):
    """Validated JSON request body for ``POST /api/tts/preview``."""

    model_config = ConfigDict(extra="forbid")

    text: str | None = None
    model: str | None = None
    voice: str | None = None
    speed: float | None = Field(default=None, ge=0.25, le=4.0, allow_inf_nan=False)
    volume: float | None = Field(default=None, ge=0.0, le=1.5, allow_inf_nan=False)
    output_device: str | None = None
    instructions: str | None = None

    @field_validator("speed", "volume", mode="before")
    @classmethod
    def _reject_boolean_numbers(cls, value: Any) -> Any:
        if isinstance(value, bool):
            raise ValueError("Boolean values are not valid numeric parameters.")
        return value

    @field_validator("text")
    @classmethod
    def _validate_preview_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            raise ValueError("text must not be empty.")
        if len(stripped) > 200:
            raise ValueError("text must be at most 200 characters.")
        return stripped

    @field_validator("model", "voice", "output_device", "instructions")
    @classmethod
    def _normalize_optional_strings(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped if stripped else None


class TestApiKeyRequest(BaseModel):
    """Validated JSON request body for ``POST /api/settings/test-key``."""

    model_config = ConfigDict(extra="forbid")

    provider: ApiKeyProvider
    api_key: str | None = None
    base_url: str | None = None

    @field_validator("api_key", "base_url")
    @classmethod
    def _normalize_optional_probe_strings(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped if stripped else None


class ProviderModelsRequest(BaseModel):
    """Validated JSON request body for ``POST /api/settings/provider-models``."""

    model_config = ConfigDict(extra="forbid")

    provider: ApiKeyProvider
    api_key: str | None = None
    base_url: str | None = None
    refresh: bool = False

    @field_validator("api_key", "base_url")
    @classmethod
    def _normalize_optional_catalog_strings(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped if stripped else None


class VoicePttStartRequest(BaseModel):
    """Validated JSON request body for ``POST /api/voice/ptt/start`` and ``/toggle``."""

    model_config = ConfigDict(extra="forbid")

    mode: ChatMode | None = None
    source: Literal["hotkey", "ui"] = "ui"


class VoiceTestRequest(BaseModel):
    """Validated JSON request body for ``POST /api/voice/test``."""

    model_config = ConfigDict(extra="forbid")

    duration_seconds: float = Field(
        default=3.0, ge=1.0, le=8.0, allow_inf_nan=False
    )
    input_device: str | None = None
    stt_provider: VoiceSttProviderOption | None = None
    stt_model: str | None = None

    @field_validator("duration_seconds", mode="before")
    @classmethod
    def _reject_boolean_duration(cls, value: Any) -> Any:
        if isinstance(value, bool):
            raise ValueError("Boolean values are not valid numeric parameters.")
        return value

    @field_validator("input_device", "stt_model")
    @classmethod
    def _normalize_optional_voice_strings(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped if stripped else None


class GameWikiUpdateRequest(BaseModel):
    """Validated JSON request body for ``PATCH /api/wiki``."""

    model_config = ConfigDict(extra="forbid")

    game_name: str
    wiki_markdown: str = Field(max_length=12000)
    state_template_markdown: str | None = Field(default=None, max_length=2000)
    pacing: PacingOption | None = None

    @field_validator("game_name")
    @classmethod
    def _validate_wiki_game_name(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("game_name must not be empty.")
        return stripped


class GameWikiBuildRequest(BaseModel):
    """Validated JSON request body for ``POST /api/wiki/build``."""

    model_config = ConfigDict(extra="forbid")

    game_name: str
    focus_topic: str = Field(default="", max_length=300)

    @field_validator("game_name")
    @classmethod
    def _validate_build_game_name(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("game_name must not be empty.")
        return stripped


__all__ = [
    "ApiKeyProvider",
    "ChatMode",
    "ChatRequest",
    "DEFAULT_TTS_PREVIEW_TEXT",
    "DEFAULT_TTS_PREVIEW_TEXT_BY_LANGUAGE",
    "GameWikiBuildRequest",
    "GameWikiUpdateRequest",
    "HotkeyActionRequest",
    "MuteRequest",
    "ProviderModelsRequest",
    "SessionAskRequest",
    "SessionStartRequest",
    "SettingsUpdateRequest",
    "TTSPreviewRequest",
    "TestApiKeyRequest",
    "VoicePttStartRequest",
    "VoiceTestRequest",
]
