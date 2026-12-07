"""Model engines package.

``create_engine`` lazily imports only the configured provider module so unused
SDKs (or future agent frameworks) do not slow down startup or require
installation.
"""

from app.config import Settings
from app.engines.base import (
    Engine,
    EngineError,
    EngineEvent,
    EngineRequest,
    ReplyDone,
    ReplyResult,
    TextDelta,
    Tier,
    Turn,
    collect_stream,
)


def create_engine(settings: Settings) -> Engine:
    """Build the configured engine from ``settings``."""
    if settings.engine == "gemini":
        from app.engines.gemini import GeminiEngine

        return GeminiEngine.from_settings(settings)
    if settings.engine == "openai":
        from app.engines.openai_responses import OpenAIResponsesEngine

        return OpenAIResponsesEngine.from_settings(settings)
    raise EngineError(f"Unknown engine: {settings.engine!r}")


__all__ = [
    "Engine",
    "EngineError",
    "EngineEvent",
    "EngineRequest",
    "ReplyDone",
    "ReplyResult",
    "TextDelta",
    "Tier",
    "Turn",
    "collect_stream",
    "create_engine",
]
