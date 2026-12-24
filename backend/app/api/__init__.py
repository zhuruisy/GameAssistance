"""HTTP control surface package: schemas, controller, and thin FastAPI routes.

Package layout:

- ``schemas.py``: Pydantic v2 request schemas (zero FastAPI imports).
- ``controller.py``: server-lifetime ``SessionController``, ``chat_history``,
  secret redaction, and persistent SSE fan-out (zero FastAPI imports).
- ``routes.py``: thin FastAPI ``APIRouter`` and HTTP status mapping (the only
  submodule here that imports FastAPI, loaded lazily via ``__getattr__`` so
  importing ``app.api.controller`` or ``app.api.schemas`` never loads FastAPI).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from app.api.controller import (
    DEFAULT_CHAT_HISTORY_MAX_ITEMS,
    DEFAULT_KEEPALIVE_INTERVAL_SECONDS,
    DEFAULT_SUBSCRIBER_QUEUE_MAXSIZE,
    SessionConflictError,
    SessionController,
)
from app.api.schemas import (
    ApiKeyProvider,
    ChatMode,
    ChatRequest,
    DEFAULT_TTS_PREVIEW_TEXT,
    DEFAULT_TTS_PREVIEW_TEXT_BY_LANGUAGE,
    HotkeyActionRequest,
    MuteRequest,
    SessionAskRequest,
    SessionStartRequest,
    SettingsUpdateRequest,
    TTSPreviewRequest,
    TestApiKeyRequest,
    VoicePttStartRequest,
    VoiceTestRequest,
)

if TYPE_CHECKING:
    from app.api.routes import get_session_controller, router

_LAZY_ROUTE_EXPORTS = frozenset({"get_session_controller", "router"})


def __getattr__(attribute_name: str) -> Any:
    if attribute_name in _LAZY_ROUTE_EXPORTS:
        from app.api import routes

        value = getattr(routes, attribute_name)
        globals()[attribute_name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {attribute_name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals()) | _LAZY_ROUTE_EXPORTS)


__all__ = [
    "ApiKeyProvider",
    "ChatMode",
    "ChatRequest",
    "DEFAULT_CHAT_HISTORY_MAX_ITEMS",
    "DEFAULT_KEEPALIVE_INTERVAL_SECONDS",
    "DEFAULT_SUBSCRIBER_QUEUE_MAXSIZE",
    "DEFAULT_TTS_PREVIEW_TEXT",
    "DEFAULT_TTS_PREVIEW_TEXT_BY_LANGUAGE",
    "HotkeyActionRequest",
    "MuteRequest",
    "SessionAskRequest",
    "SessionConflictError",
    "SessionController",
    "SessionStartRequest",
    "SettingsUpdateRequest",
    "TTSPreviewRequest",
    "TestApiKeyRequest",
    "VoicePttStartRequest",
    "VoiceTestRequest",
    "get_session_controller",
    "router",
]
