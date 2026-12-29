/**
 * Server-Sent Events (SSE) envelope definitions, event payloads, and chat history items.
 */

import type {
  AskMode,
  DecisionOutcomePayload,
  EngineName,
  EngineTier,
  MatchStatePayload,
  ModelRoute,
  PacingMode,
  ReplyOrigin,
  SessionSnapshotPayload,
  SessionStatus,
} from "./common";
import type {
  OverlayDismissEventPayload,
  OverlaySceneEventPayload,
} from "./overlay";
import type { AppSettingsViewPayload } from "./settingsCatalog";
import type {
  TTSStatusPayload,
  VoiceInputSource,
  VoiceStatusPayload,
} from "./voiceTts";

export type SSEEventType =
  | "snapshot"
  | "session_status"
  | "tick_skipped"
  | "decision"
  | "user_message"
  | "tool_activity"
  | "reply_started"
  | "reply_phase"
  | "reply_delta"
  | "reply_completed"
  | "reply_cancelled"
  | "state_updated"
  | "tts_status"
  | "voice_status"
  | "settings_updated"
  | "overlay_scene"
  | "overlay_dismiss"
  | "session_error";

export const ALL_SSE_EVENT_TYPES: readonly SSEEventType[] = [
  "snapshot",
  "session_status",
  "tick_skipped",
  "decision",
  "user_message",
  "tool_activity",
  "reply_started",
  "reply_phase",
  "reply_delta",
  "reply_completed",
  "reply_cancelled",
  "state_updated",
  "tts_status",
  "voice_status",
  "settings_updated",
  "overlay_scene",
  "overlay_dismiss",
  "session_error",
] as const;

export type ReplyPhaseKind =
  | "capturing_frame"
  | "escalating_video"
  | "routing"
  | "thinking"
  | "reasoning"
  | "synthesizing"
  | "streaming_text";

export interface ReplyPhaseEventPayload {
  reply_id: number;
  question_id: number | null;
  phase: ReplyPhaseKind;
  detail: string;
}

export type ToolSubStepKind =
  | "searching_web"
  | "verifying_sources"
  | "drafting_wiki"
  | "saving_wiki"
  | "reading_wiki"
  | "reading_state"
  | "capturing_frame"
  | "analyzing_frame"
  | "exporting_clip"
  | "analyzing_clip"
  | "locking_roster"
  | "detecting_ocr_boxes"
  | "claiming_hud_regions"
  | "locating_targets"
  | "zoom_refining"
  | "hydrating_overlay"
  | "controlling_session";

export type ToolActivityStatus = "started" | "progress" | "completed" | "failed";

export interface ToolActivityItem {
  call_id: string;
  tool_name: string;
  status: ToolActivityStatus;
  sub_step?: string | null;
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

export interface UserChatHistoryItem {
  item_id: string;
  kind: "user";
  question_id: number;
  text: string;
  tier: AskMode;
  frame_sequence: number | null;
  input_source?: VoiceInputSource;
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
  overlay_scene?: OverlaySceneEventPayload | null;
  timestamp_epoch: number;
  timestamp_iso: string | null;
}

export type ChatHistoryItem = UserChatHistoryItem | AssistantChatHistoryItem;

export interface ControllerSnapshotPayload {
  active: boolean;
  status: SessionStatus;
  session_id: number | null;
  target_label: string | null;
  target_hwnd?: number | null;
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
  voice?: VoiceStatusPayload;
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
  input_source?: VoiceInputSource;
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
  | (OutboundSSEEnvelope<ReplyPhaseEventPayload> & {
      event_type: "reply_phase";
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
  | (OutboundSSEEnvelope<VoiceStatusPayload> & { event_type: "voice_status" })
  | (OutboundSSEEnvelope<AppSettingsViewPayload> & {
      event_type: "settings_updated";
    })
  | (OutboundSSEEnvelope<OverlaySceneEventPayload> & {
      event_type: "overlay_scene";
    })
  | (OutboundSSEEnvelope<OverlayDismissEventPayload> & {
      event_type: "overlay_dismiss";
    })
  | (OutboundSSEEnvelope<SessionErrorEventPayload> & {
      event_type: "session_error";
    });
