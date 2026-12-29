"""Framework-neutral contracts and runtime ports for the Outer Interactive Agent.

This module intentionally uses only the Python standard library and the pure
types from ``app.engines.base`` — zero LangChain, zero Google GenAI SDK, and
zero FastAPI imports — so ``SessionController`` and ``events.py`` stay cleanly
decoupled from LangChain internals and ``import app.agent`` remains instant.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Protocol, runtime_checkable

from app.engines.base import Engine, ReplyDone, TextDelta, Turn

if TYPE_CHECKING:
    from app.config import Settings

AppLanguage = Literal["zh-CN", "en"]
ToolActivityStatus = Literal["started", "progress", "completed", "failed"]
ReplyPhaseKind = Literal[
    "capturing_frame",
    "escalating_video",
    "routing",
    "thinking",
    "reasoning",
    "synthesizing",
    "streaming_text",
]


@dataclass(frozen=True)
class ToolActivityEvent:
    """One lifecycle update for an outer-agent tool call shown in the UI."""

    call_id: str
    tool_name: str
    status: ToolActivityStatus
    arguments_summary: str
    result_summary: str | None = None
    latency_seconds: float | None = None
    sub_step: str | None = None


@dataclass(frozen=True)
class AgentPhaseEvent:
    """One deduplicated model/agent phase transition emitted during streaming."""

    phase: ReplyPhaseKind
    detail: str = ""


@dataclass
class AgentRunRequest:
    """Everything the outer agent backend needs for one stateless turn.

    Multi-turn ``history`` is strictly text-only; live screenshot ``images``
    are attached only to the current user message so historical screenshots are
    never replayed or re-billed.
    """

    instructions: str
    user_text: str
    history: tuple[Turn, ...] = ()
    images: tuple[bytes, ...] = ()
    mime_type: str = "image/jpeg"
    tools: tuple[Any, ...] = ()
    max_iterations: int = 6
    reply_language: AppLanguage = "en"
    dynamic_context: str = ""

    def __post_init__(self) -> None:
        if isinstance(self.max_iterations, bool) or self.max_iterations < 1:
            raise ValueError(
                f"max_iterations must be a positive integer (got {self.max_iterations!r})."
            )
        if self.reply_language not in ("zh-CN", "en"):
            raise ValueError(
                f"reply_language must be 'zh-CN' or 'en' (got {self.reply_language!r})."
            )


AgentStreamEvent = TextDelta | ToolActivityEvent | AgentPhaseEvent | ReplyDone


@runtime_checkable
class AgentBackend(Protocol):
    """Stateless streaming outer-agent backend contract."""

    def stream(self, request: AgentRunRequest) -> AsyncIterator[AgentStreamEvent]:
        """Stream tool activity updates and text deltas, ending with ``ReplyDone``."""
        ...

    async def aclose(self) -> None:
        """Release any underlying HTTP clients or resources."""
        ...


@runtime_checkable
class AgentRuntimePort(Protocol):
    """Narrow host-runtime bridge exposed by ``SessionController`` to agent tools."""

    @property
    def games_directory(self) -> Path:
        """Root directory storing per-game ``games/<slug>/`` files."""
        ...

    @property
    def model_engine(self) -> Engine | None:
        """Active shared ``Engine`` when a watch session is running, else ``None``."""
        ...

    def get_status_and_state(self) -> dict[str, Any]:
        """Return current session status, target window, and live ``MatchState``."""
        ...

    def read_latest_session_log_summary(
        self,
        *,
        game_slug: str | None = None,
    ) -> dict[str, Any] | None:
        """Return a concise post-match summary of the newest session JSON log."""
        ...

    async def start_watch(
        self,
        *,
        window_name: str,
        game_name: str | None = None,
        pacing: str = "auto",
    ) -> dict[str, Any]:
        """Start watching an explicit user-provided game window."""
        ...

    async def stop_watch(self) -> dict[str, Any]:
        """Stop the active watch session cleanly."""
        ...

    async def pause_watch(self) -> dict[str, Any]:
        """Pause active watch ticks while keeping capture alive."""
        ...

    async def resume_watch(self) -> dict[str, Any]:
        """Resume paused watch ticks."""
        ...

    async def set_mute(self, *, muted: bool) -> dict[str, Any]:
        """Mute or unmute local TTS voice playback."""
        ...

    def get_live_frame_jpeg(self) -> bytes | None:
        """Return the latest live game frame encoded as JPEG bytes, or ``None``."""
        ...

    def get_live_frame_bgr(self) -> Any | None:
        """Return the latest live game BGR frame array for OCR calibration, or ``None``."""
        ...

    async def get_recent_mp4(self, *, duration_seconds: float = 8.0) -> bytes | None:
        """Export the most recent ``duration_seconds`` of gameplay as MP4 bytes."""
        ...

    async def bootstrap_match(self, *, force: bool = True) -> dict[str, Any]:
        """Run strong-tier Match Bootstrap to lock or refresh durable anchors."""
        ...

    def reload_active_profile(
        self,
        *,
        game_slug: str | None = None,
    ) -> dict[str, Any]:
        """Hot-reload ``games/<slug>/`` wiki, templates, and HUD OCR regions."""
        ...

    async def present_overlay_scene(
        self,
        scene_input: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Hydrate and broadcast a structured visual scene to Overlay HUD & chat."""
        ...

    async def present_overlay_playbook(
        self,
        playbook_input: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Start a multi-step silent guided overlay playbook executed by OverlayDirector."""
        ...

    def report_tool_sub_step(
        self,
        *,
        tool_name: str,
        sub_step: str,
        detail: str = "",
    ) -> None:
        """Emit an intermediate progress update for an active multi-stage tool call."""
        ...


def redact_configured_secrets(
    text: str,
    settings: Settings | Any | None,
) -> str:
    """Scrub any configured API key values from ``text`` before showing or logging."""
    sanitized = text
    if settings is None or not sanitized:
        return sanitized

    for attribute_name in (
        "gemini_api_key",
        "openai_api_key",
        "openrouter_api_key",
    ):
        secret_holder = getattr(settings, attribute_name, None)
        if secret_holder is None:
            continue
        get_secret = getattr(secret_holder, "get_secret_value", None)
        secret_value = get_secret() if callable(get_secret) else str(secret_holder)
        if secret_value:
            sanitized = sanitized.replace(secret_value, "[REDACTED]")
    return sanitized


__all__ = [
    "AgentBackend",
    "AgentPhaseEvent",
    "AgentRunRequest",
    "AgentRuntimePort",
    "AgentStreamEvent",
    "ReplyPhaseKind",
    "ToolActivityEvent",
    "ToolActivityStatus",
    "redact_configured_secrets",
]
