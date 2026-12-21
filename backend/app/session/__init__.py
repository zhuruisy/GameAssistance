"""Watch Loop session package: public contracts, prompts, and ``WatchSession``.

Package layout:

- ``types.py``: immutable config, snapshot, enums, 9 event types, and
  ``DecisionCapable`` protocol.
- ``prompts.py``: cross-game decision questions, safe response parser, and
  prompt request builders.
- ``runner.py``: ``WatchSession`` lifecycle, multi-subscriber event fan-out,
  control surface, and single-track serial heartbeat loop.
"""

from app.session.prompts import (
    ADVICE_SYSTEM_PROMPT,
    COMPANION_SYSTEM_PROMPT,
    STATE_UPDATER_SYSTEM_PROMPT,
    UNIVERSAL_DECISION_QUESTIONS,
    build_decision_input_text,
    build_fallback_decision_outcome,
    build_reply_request,
    build_state_update_request,
    parse_decision_outcome,
)
from app.session.runner import WatchSession
from app.session.types import (
    DecisionCapable,
    DecisionEvent,
    DecisionOutcome,
    ModelRoute,
    ReplyCancelledEvent,
    ReplyCompletedEvent,
    ReplyStartedEvent,
    ReplyTextDeltaEvent,
    SessionConfig,
    SessionErrorEvent,
    SessionEvent,
    SessionSnapshot,
    SessionStatus,
    SessionStatusEvent,
    StateUpdatedEvent,
    TickSkippedEvent,
)

__all__ = [
    "ADVICE_SYSTEM_PROMPT",
    "COMPANION_SYSTEM_PROMPT",
    "DecisionCapable",
    "DecisionEvent",
    "DecisionOutcome",
    "ModelRoute",
    "ReplyCancelledEvent",
    "ReplyCompletedEvent",
    "ReplyStartedEvent",
    "ReplyTextDeltaEvent",
    "STATE_UPDATER_SYSTEM_PROMPT",
    "SessionConfig",
    "SessionErrorEvent",
    "SessionEvent",
    "SessionSnapshot",
    "SessionStatus",
    "SessionStatusEvent",
    "StateUpdatedEvent",
    "TickSkippedEvent",
    "UNIVERSAL_DECISION_QUESTIONS",
    "WatchSession",
    "build_decision_input_text",
    "build_fallback_decision_outcome",
    "build_reply_request",
    "build_state_update_request",
    "parse_decision_outcome",
]
