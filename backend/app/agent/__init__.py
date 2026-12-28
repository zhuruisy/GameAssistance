"""Outer Interactive Agent package powered by LangChain v1 ``create_agent``.

Uses PEP 562 lazy submodule loading so importing ``app.agent`` loads only pure
stdlib data contracts from ``base.py`` (zero eager ``langchain``, ``langgraph``,
``google.genai``, or ``fastapi`` imports).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from app.agent.base import (
    AgentBackend,
    AgentPhaseEvent,
    AgentRunRequest,
    AgentRuntimePort,
    AgentStreamEvent,
    ReplyPhaseKind,
    ToolActivityEvent,
    ToolActivityStatus,
    redact_configured_secrets,
)
from app.config import Settings

_LANGCHAIN_EXPORTS = frozenset(
    {
        "LangChainAgentBackend",
        "OPENROUTER_API_BASE_URL",
        "build_langchain_chat_model",
        "build_langchain_messages",
        "resolve_agent_model",
        "summarize_tool_arguments",
        "summarize_tool_result",
    }
)
_WIKI_EXPORTS = frozenset(
    {
        "GAME_WIKI_JSON_SCHEMA",
        "GAME_WIKI_SYSTEM_PROMPT",
        "GAME_WIKI_SYSTEM_PROMPT_EN",
        "GROUNDED_SEARCH_SYSTEM_PROMPT",
        "GROUNDED_SEARCH_SYSTEM_PROMPT_EN",
        "GroundedSearchResult",
        "GroundedWebSearcher",
        "build_game_wiki_files",
        "extract_json_object",
    }
)
_TOOLS_EXPORTS = frozenset(
    {
        "BuildOrUpdateGameWikiInput",
        "ControlWatchSessionInput",
        "EmptyToolInput",
        "GetWatchStatusAndStateInput",
        "InspectLiveGameMediaInput",
        "OUTER_AGENT_SYSTEM_PROMPT",
        "OUTER_AGENT_SYSTEM_PROMPT_EN",
        "ReadGameKnowledgeInput",
        "WebSearchGameInfoInput",
        "build_agent_tools",
        "get_outer_agent_system_prompt",
        "summarize_latest_session_log",
    }
)
_ROUTER_EXPORTS = frozenset(
    {
        "AGENT_ENTRANCE_DECISION_QUESTIONS",
        "AgentComplexity",
        "AgentRouteDecision",
        "DEFAULT_AGENT_ROUTER_TIMEOUT_SECONDS",
        "classify_agent_query_heuristic",
        "route_outer_agent_request",
    }
)


def create_agent_backend(
    settings: Settings,
    *,
    tools: Sequence[Any] = (),
    chat_model: Any | None = None,
    model_override: str | None = None,
) -> AgentBackend:
    """Create the configured stateless LangChain v1 outer agent backend."""
    from app.agent.langchain_backend import LangChainAgentBackend

    return LangChainAgentBackend(
        settings,
        default_tools=tools,
        chat_model=chat_model,
        model_override=model_override,
    )


def __getattr__(attribute_name: str) -> Any:
    if attribute_name in _LANGCHAIN_EXPORTS:
        from app.agent import langchain_backend

        return getattr(langchain_backend, attribute_name)
    if attribute_name in _WIKI_EXPORTS:
        from app.agent import wiki

        return getattr(wiki, attribute_name)
    if attribute_name in _TOOLS_EXPORTS:
        from app.agent import tools

        return getattr(tools, attribute_name)
    if attribute_name in _ROUTER_EXPORTS:
        from app.agent import router

        return getattr(router, attribute_name)
    raise AttributeError(f"module {__name__!r} has no attribute {attribute_name!r}")


__all__ = [
    "AGENT_ENTRANCE_DECISION_QUESTIONS",
    "AgentBackend",
    "AgentComplexity",
    "AgentPhaseEvent",
    "AgentRouteDecision",
    "AgentRunRequest",
    "AgentRuntimePort",
    "AgentStreamEvent",
    "ReplyPhaseKind",
    "BuildOrUpdateGameWikiInput",
    "ControlWatchSessionInput",
    "DEFAULT_AGENT_ROUTER_TIMEOUT_SECONDS",
    "EmptyToolInput",
    "GAME_WIKI_JSON_SCHEMA",
    "GAME_WIKI_SYSTEM_PROMPT",
    "GROUNDED_SEARCH_SYSTEM_PROMPT",
    "GetWatchStatusAndStateInput",
    "GroundedSearchResult",
    "GroundedWebSearcher",
    "InspectLiveGameMediaInput",
    "LangChainAgentBackend",
    "OPENROUTER_API_BASE_URL",
    "OUTER_AGENT_SYSTEM_PROMPT",
    "ReadGameKnowledgeInput",
    "ToolActivityEvent",
    "ToolActivityStatus",
    "WebSearchGameInfoInput",
    "build_agent_tools",
    "build_game_wiki_files",
    "build_langchain_chat_model",
    "build_langchain_messages",
    "classify_agent_query_heuristic",
    "create_agent_backend",
    "extract_json_object",
    "redact_configured_secrets",
    "resolve_agent_model",
    "route_outer_agent_request",
    "summarize_latest_session_log",
    "summarize_tool_arguments",
    "summarize_tool_result",
]
