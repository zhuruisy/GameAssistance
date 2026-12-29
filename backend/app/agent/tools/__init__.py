"""Ten idiomatic LangChain v1 tools and post-match helpers for the Outer Agent.

All 10 tools are defined with LangChain's ``@tool`` decorator and explicit
Pydantic v2 ``args_schema`` models, bound cleanly to an ``AgentRuntimePort``.
This keeps tool schemas human-readable, self-documenting, and directly usable
by ``create_agent`` across Gemini, OpenRouter, and OpenAI models.
"""

from __future__ import annotations

from app.agent.tools.log_summary import summarize_latest_session_log
from app.agent.tools.prompts import (
    OUTER_AGENT_SYSTEM_PROMPT,
    OUTER_AGENT_SYSTEM_PROMPT_EN,
    get_outer_agent_system_prompt,
)
from app.agent.tools.registry import build_agent_tools
from app.agent.tools.schemas import (
    BuildOrUpdateGameWikiInput,
    ControlWatchSessionInput,
    EmptyToolInput,
    GetWatchStatusAndStateInput,
    GuidedOverlayStepInput,
    InspectLiveGameMediaInput,
    PresentGuidedOverlayPlaybookInput,
    PresentOverlayAffixRowInput,
    PresentOverlayAnnotationInput,
    PresentOverlayBulletInput,
    PresentOverlayComboStepInput,
    PresentOverlayItemInput,
    PresentOverlayPathInput,
    PresentOverlayRecipeComponentInput,
    PresentOverlayTextOverlayInput,
    PresentOverlayThreatTargetInput,
    PresentOverlayTimerInput,
    PresentOverlayTranslatedLineInput,
    PresentOverlayZoneInput,
    PresentSmartOverlayInput,
    ReadGameKnowledgeInput,
    WebSearchGameInfoInput,
)

__all__ = [
    "BuildOrUpdateGameWikiInput",
    "ControlWatchSessionInput",
    "EmptyToolInput",
    "GetWatchStatusAndStateInput",
    "GuidedOverlayStepInput",
    "InspectLiveGameMediaInput",
    "OUTER_AGENT_SYSTEM_PROMPT",
    "OUTER_AGENT_SYSTEM_PROMPT_EN",
    "PresentGuidedOverlayPlaybookInput",
    "PresentOverlayAffixRowInput",
    "PresentOverlayAnnotationInput",
    "PresentOverlayBulletInput",
    "PresentOverlayComboStepInput",
    "PresentOverlayItemInput",
    "PresentOverlayPathInput",
    "PresentOverlayRecipeComponentInput",
    "PresentOverlayTextOverlayInput",
    "PresentOverlayThreatTargetInput",
    "PresentOverlayTimerInput",
    "PresentOverlayTranslatedLineInput",
    "PresentOverlayZoneInput",
    "PresentSmartOverlayInput",
    "ReadGameKnowledgeInput",
    "WebSearchGameInfoInput",
    "build_agent_tools",
    "get_outer_agent_system_prompt",
    "summarize_latest_session_log",
]
