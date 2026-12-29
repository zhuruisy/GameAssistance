"""Unified registry combining core and overlay LangChain tools."""

from __future__ import annotations

from collections.abc import Callable

from langchain_core.tools import BaseTool

from app.agent.base import AgentRuntimePort
from app.agent.tools.core_tools import build_core_agent_tools
from app.agent.tools.overlay_tools import build_overlay_agent_tools
from app.agent.wiki import GroundedWebSearcher
from app.config import AppLanguage, Settings
from app.engines import Engine, create_engine
from app.ocr.types import OcrCallable


def build_agent_tools(
    runtime: AgentRuntimePort,
    *,
    settings: Settings,
    searcher: GroundedWebSearcher | None = None,
    engine_factory: Callable[[Settings], Engine] = create_engine,
    ocr_callable: OcrCallable | None = None,
    reply_language: AppLanguage | None = None,
) -> tuple[BaseTool, ...]:
    """Construct the 10 LangChain ``@tool`` instances bound to ``runtime``."""
    active_language: AppLanguage = (
        reply_language if reply_language is not None else settings.app_language
    )
    active_searcher = (
        searcher if searcher is not None else GroundedWebSearcher(settings)
    )
    return (
        *build_core_agent_tools(
            runtime,
            settings=settings,
            searcher=active_searcher,
            engine_factory=engine_factory,
            ocr_callable=ocr_callable,
            reply_language=active_language,
        ),
        *build_overlay_agent_tools(
            runtime,
            settings=settings,
            reply_language=active_language,
        ),
    )
