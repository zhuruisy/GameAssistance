"""Pydantic v2 request schemas for the GameAssistance HTTP control surface.

This module intentionally does **not** import FastAPI so request schemas can be
validated and reused by non-HTTP callers (such as CLI or an outer coordinator).
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.config import EngineName
from app.session import VideoEscalationMode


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


__all__ = [
    "ChatMode",
    "ChatRequest",
    "MuteRequest",
    "SessionAskRequest",
    "SessionStartRequest",
]
