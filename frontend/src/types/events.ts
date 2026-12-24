/**
 * 1:1 TypeScript wire contracts mirroring backend/app/events.py,
 * backend/app/api/schemas.py, backend/app/api/controller.py, and backend/app/state.py.
 */

export type SessionStatus =
  | "idle"
  | "running"
  | "paused"
  | "stopping"
  | "stopped";

export type PacingMode = "fast" | "balanced" | "strategy";
export type PacingRequestOption = "auto" | PacingMode;

export type ModelRoute =
  | "none_silent"
  | "fast_companion"
  | "tactical_advice"
  | "strong_advice";

export type ReplyOrigin = "proactive" | "user_ask" | "agent_chat";
export type AskTier = "fast" | "medium" | "strong";
export type AskMode = AskTier | "agent";
export type EngineTier = "utility" | AskMode;
export type EngineName = "gemini" | "openrouter" | "openai";
export type VideoEscalationMode = "off" | "dual_frame" | "mp4";
export type StateSource = "vision" | "decision" | "ocr" | "bootstrap" | "log";
export type ConnectionState = "connecting" | "connected" | "reconnecting";

export type SSEEventType =
  | "snapshot"
  | "session_status"
  | "tick_skipped"
  | "decision"
  | "user_message"
  | "tool_activity"
  | "reply_started"
  | "reply_delta"
  | "reply_completed"
  | "reply_cancelled"
  | "state_updated"
  | "tts_status"
  | "session_error";

export const ALL_SSE_EVENT_TYPES: readonly SSEEventType[] = [
  "snapshot",
  "session_status",
  "tick_skipped",
  "decision",
  "user_message",
  "tool_activity",
  "reply_started",
  "reply_delta",
  "reply_completed",
  "reply_cancelled",
  "state_updated",
  "tts_status",
  "session_error",
] as const;

export type ToolActivityStatus = "started" | "completed" | "failed";

export interface ToolActivityItem {
  call_id: string;
  tool_name: string;
  status: ToolActivityStatus;
  arguments_summary: string;
  result_summary: string | null;
  latency_seconds: number | null;
}

export interface ToolActivityEventPayload extends ToolActivityItem {
  reply_id: number;
  question_id: number | null;
}

export interface OutboundSSEEnvelope<TPayload = unknown> {
  event_id: number;
  event_type: SSEEventType;
  timestamp_epoch: number;
  timestamp_iso: string | null;
  payload: TPayload;
}

export interface TurnPayload {
  role: "user" | "assistant";
  text: string;
}

export interface StructuredFieldPayload {
  value: unknown;
  label: string;
  source: StateSource | string;
  priority: number;
  frame_sequence: number;
  confidence: number | null;
  updated_at_epoch: number;
  updated_at_iso: string | null;
  age_seconds: number;
  has_previous_value: boolean;
  previous_value: unknown;
}

export interface MatchStateNotesPayload {
  markdown: string;
  frame_sequence: number | null;
  updated_at_epoch: number | null;
  updated_at_iso: string | null;
  age_seconds: number | null;
}

export interface MatchStatePayload {
  game_slug: string;
  max_notes_chars: number;
  structured_fields: Record<string, StructuredFieldPayload>;
  notes: MatchStateNotesPayload;
}

export interface DecisionOutcomePayload {
  gameplay_active: boolean;
  gameplay_active_confidence: number;
  notable_event: boolean;
  notable_event_confidence: number;
  needs_state_update: boolean;
  needs_state_update_confidence: number;
  requested_route: ModelRoute;
  requested_route_confidence: number;
  route_probabilities: Partial<Record<ModelRoute, number>>;
  cumulative_confidence: {
    strong_advice: number;
    tactical_advice: number;
    fast_companion: number;
  };
  needs_video: boolean;
  needs_video_confidence: number;
  latency_seconds: number;
  input_tokens: number;
  image_tokens: number;
  used_decision_api: boolean;
}

export interface SessionSnapshotPayload {
  status: SessionStatus;
  game_slug: string;
  pacing_mode: PacingMode;
  started_at_epoch: number | null;
  started_at_iso: string | null;
  ticks_completed: number;
  ticks_skipped: number;
  motion_ticks_skipped: number;
  decisions_made: number;
  replies_completed: number;
  replies_cancelled: number;
  routes_downgraded: number;
  video_escalations: number;
  state_updates_completed: number;
  errors_count: number;
  last_frame_sequence: number | null;
  last_reply_age_seconds: number | null;
  last_decision: DecisionOutcomePayload | null;
  recent_turns: TurnPayload[];
  match_state: MatchStatePayload;
  context_markdown: string;
  bootstrap_completed?: boolean;
}

export interface TTSStatsPayload {
  sentences_enqueued: number;
  sentences_synthesized: number;
  sentences_cancelled: number;
  interrupts_count: number;
  errors_count: number;
  bytes_played: number;
  last_ttfa_seconds: number | null;
  is_speaking: boolean;
  is_muted: boolean;
}

export interface TTSStatusPayload {
  enabled: boolean;
  status_reason: string;
  muted: boolean;
  model: string | null;
  voice: string | null;
  speed: number | null;
  stats: TTSStatsPayload | null;
}

export interface UserChatHistoryItem {
  item_id: string;
  kind: "user";
  question_id: number;
  text: string;
  tier: AskMode;
  frame_sequence: number | null;
  timestamp_epoch: number;
  timestamp_iso: string | null;
}

export interface AssistantChatHistoryItem {
  item_id: string;
  kind: "assistant";
  reply_id: number;
  origin: ReplyOrigin;
  question_id: number | null;
  route: ModelRoute;
  tier: EngineTier;
  frame_sequence: number;
  text: string;
  status: "streaming" | "completed" | "cancelled";
  model: string | null;
  used_video_escalation: boolean;
  scene_to_first_text_seconds: number | null;
  llm_total_seconds: number | null;
  tool_activities?: ToolActivityItem[];
  timestamp_epoch: number;
  timestamp_iso: string | null;
}

export type ChatHistoryItem = UserChatHistoryItem | AssistantChatHistoryItem;

export interface ControllerSnapshotPayload {
  active: boolean;
  status: SessionStatus;
  session_id: number | null;
  target_label: string | null;
  game_slug: string | null;
  pacing_mode: PacingMode | null;
  engine: EngineName | string | null;
  agent_backend?: string | null;
  models: Record<string, string | null>;
  dry_run: boolean;
  session_log_path: string | null;
  subscribers_count: number;
  last_event_id: number;
  tts: TTSStatusPayload;
  session: SessionSnapshotPayload | null;
  chat_history: ChatHistoryItem[];
}

export type SnapshotEventPayload = ControllerSnapshotPayload;

export interface SessionStatusEventPayload {
  status: SessionStatus;
  reason: string;
}

export interface TickSkippedEventPayload {
  reason: string;
  frame_sequence: number | null;
}

export interface DecisionEventPayload {
  frame_sequence: number;
  effective_route: ModelRoute;
  route_reason: string;
  frame_age_at_decision_seconds: number | null;
  context_notes_markdown: string;
  outcome: DecisionOutcomePayload;
}

export interface UserMessageEventPayload {
  question_id: number;
  text: string;
  tier: AskMode;
  frame_sequence: number | null;
}

export interface ReplyStartedEventPayload {
  reply_id: number;
  origin: ReplyOrigin;
  question_id: number | null;
  route: ModelRoute;
  tier: EngineTier;
  frame_sequence: number;
  scene_age_at_start_seconds: number | null;
  media_count: number;
  used_video_escalation: boolean;
}

export interface ReplyDeltaEventPayload {
  reply_id: number;
  text: string;
}

export interface ReplyTokensPayload {
  input_tokens: number;
  output_tokens: number;
  reasoning_tokens: number;
  cached_tokens: number;
  cache_write_tokens: number;
  image_tokens: number;
}

export interface ReplyCompletedEventPayload {
  reply_id: number;
  origin: ReplyOrigin;
  question_id: number | null;
  route: ModelRoute;
  tier: EngineTier;
  frame_sequence: number;
  model: string;
  text: string;
  media_count: number;
  used_video_escalation: boolean;
  llm_ttft_seconds: number | null;
  llm_total_seconds: number;
  scene_age_at_start_seconds: number | null;
  scene_to_first_text_seconds: number | null;
  scene_to_done_seconds: number | null;
  context_notes_markdown: string;
  tokens: ReplyTokensPayload;
}

export interface ReplyCancelledEventPayload {
  reply_id: number;
  partial_text: string;
}

export interface StateUpdatedEventPayload {
  frame_sequence: number;
  notes_markdown: string;
  markdown_path: string;
  latency_seconds: number;
  input_tokens: number;
  output_tokens: number;
  match_state?: MatchStatePayload | null;
}

export interface SessionErrorEventPayload {
  stage: string;
  message: string;
  recoverable: boolean;
}

export type TypedSSEEnvelope =
  | (OutboundSSEEnvelope<SnapshotEventPayload> & { event_type: "snapshot" })
  | (OutboundSSEEnvelope<SessionStatusEventPayload> & {
      event_type: "session_status";
    })
  | (OutboundSSEEnvelope<TickSkippedEventPayload> & {
      event_type: "tick_skipped";
    })
  | (OutboundSSEEnvelope<DecisionEventPayload> & { event_type: "decision" })
  | (OutboundSSEEnvelope<UserMessageEventPayload> & {
      event_type: "user_message";
    })
  | (OutboundSSEEnvelope<ToolActivityEventPayload> & {
      event_type: "tool_activity";
    })
  | (OutboundSSEEnvelope<ReplyStartedEventPayload> & {
      event_type: "reply_started";
    })
  | (OutboundSSEEnvelope<ReplyDeltaEventPayload> & {
      event_type: "reply_delta";
    })
  | (OutboundSSEEnvelope<ReplyCompletedEventPayload> & {
      event_type: "reply_completed";
    })
  | (OutboundSSEEnvelope<ReplyCancelledEventPayload> & {
      event_type: "reply_cancelled";
    })
  | (OutboundSSEEnvelope<StateUpdatedEventPayload> & {
      event_type: "state_updated";
    })
  | (OutboundSSEEnvelope<TTSStatusPayload> & { event_type: "tts_status" })
  | (OutboundSSEEnvelope<SessionErrorEventPayload> & {
      event_type: "session_error";
    });

export interface HealthResponsePayload {
  status: string;
  session_active: boolean;
  session_status: SessionStatus;
  subscribers_count: number;
}

export interface SessionStartRequestPayload {
  window_name?: string | null;
  window_hwnd?: number | null;
  game_name?: string | null;
  pacing?: PacingRequestOption;
  interval_seconds?: number | null;
  cooldown_seconds?: number | null;
  video_mode?: VideoEscalationMode;
  enable_motion_gate?: boolean;
  engine?: EngineName | null;
  fast_model?: string | null;
  utility_model?: string | null;
  medium_model?: string | null;
  strong_model?: string | null;
  enable_tts?: boolean;
  tts_voice?: string | null;
  tts_speed?: number | null;
  enable_session_log?: boolean;
  dry_run?: boolean;
}

export interface SessionAskRequestPayload {
  text: string;
  tier?: AskTier;
}

export interface SessionAskResponsePayload {
  question_id: number;
  reply_id: number;
  frame_sequence: number;
  tier: AskTier;
  cancelled: boolean;
  text: string;
  model: string | null;
}

export interface CancelResponsePayload {
  reply_cancelled: boolean;
  tts_interrupted: boolean;
}

export interface MuteRequestPayload {
  muted?: boolean | null;
}

export interface ChatRequestPayload {
  text: string;
  mode?: AskMode;
  game_name?: string | null;
  speak_tts?: boolean;
}

export interface ChatResponsePayload {
  question_id: number;
  reply_id: number;
  mode: AskMode;
  origin: ReplyOrigin;
  frame_sequence: number | null;
  cancelled: boolean;
  text: string;
  model: string | null;
  tool_activities: ToolActivityItem[];
}

export interface ClearChatResponsePayload {
  cleared: boolean;
  chat_history: ChatHistoryItem[];
}
