"""Watch Loop session package: public contracts, prompts, and ``WatchSession``.

Package layout:

- ``types.py``: immutable config, snapshot, enums, 9 event types, and
  ``DecisionCapable`` protocol.
- ``prompts.py``: cross-game decision questions, safe response parser, and
  prompt request builders.
- ``runner.py``: ``WatchSession`` lifecycle, multi-subscriber event fan-out,
  control surface, and single-track serial heartbeat loop.
"""

from app.session.gating import (
    FrameMotionGate,
    MotionGateResult,
    RouteResolution,
    resolve_effective_route,
    should_update_match_notes,
)
from app.session.prompts import (
    ADVICE_SYSTEM_PROMPT,
    COMPANION_SYSTEM_PROMPT,
    FAST_REPLY_MAX_OUTPUT_TOKENS,
    STATE_UPDATE_MAX_OUTPUT_TOKENS,
    STATE_UPDATER_SYSTEM_PROMPT,
    TACTICAL_ADVICE_SYSTEM_PROMPT,
    UNIVERSAL_DECISION_QUESTIONS,
    USER_ASK_SYSTEM_PROMPT,
    build_decision_input_text,
    build_fallback_decision_outcome,
    build_reply_request,
    build_state_update_request,
    build_user_ask_request,
    parse_decision_outcome,
)
from app.session.recorder import (
    SESSIONS_LOG_DIR,
    SessionRecorder,
    default_session_log_path,
)
from app.session.runner import WatchSession
from app.session.types import (
    PACING_PRESETS,
    DecisionCapable,
    DecisionEvent,
    DecisionOutcome,
    ModelRoute,
    PacingMode,
    PacingPreset,
    ReplyCancelledEvent,
    ReplyCompletedEvent,
    ReplyOrigin,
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
    UserAskOutcome,
    UserQuestionEvent,
    VideoEscalationMode,
)

__all__ = [
    "ADVICE_SYSTEM_PROMPT",
    "COMPANION_SYSTEM_PROMPT",
    "DecisionCapable",
    "DecisionEvent",
    "DecisionOutcome",
    "FAST_REPLY_MAX_OUTPUT_TOKENS",
    "FrameMotionGate",
    "ModelRoute",
    "MotionGateResult",
    "PACING_PRESETS",
    "PacingMode",
    "PacingPreset",
    "ReplyCancelledEvent",
    "ReplyCompletedEvent",
    "ReplyOrigin",
    "ReplyStartedEvent",
    "ReplyTextDeltaEvent",
    "RouteResolution",
    "SESSIONS_LOG_DIR",
    "STATE_UPDATER_SYSTEM_PROMPT",
    "STATE_UPDATE_MAX_OUTPUT_TOKENS",
    "SessionConfig",
    "SessionErrorEvent",
    "SessionEvent",
    "SessionRecorder",
    "SessionSnapshot",
    "SessionStatus",
    "SessionStatusEvent",
    "StateUpdatedEvent",
    "TACTICAL_ADVICE_SYSTEM_PROMPT",
    "TickSkippedEvent",
    "UNIVERSAL_DECISION_QUESTIONS",
    "USER_ASK_SYSTEM_PROMPT",
    "UserAskOutcome",
    "UserQuestionEvent",
    "VideoEscalationMode",
    "WatchSession",
    "build_decision_input_text",
    "build_fallback_decision_outcome",
    "build_reply_request",
    "build_state_update_request",
    "build_user_ask_request",
    "default_session_log_path",
    "parse_decision_outcome",
    "resolve_effective_route",
    "should_update_match_notes",
]
