/**
 * Core shared wire-contract primitives and session snapshot structures.
 * 1:1 TypeScript mirror of backend/app/events.py, backend/app/api/schemas.py,
 * and backend/app/state.py.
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
export type AppLanguage = "en" | "zh-CN";
export type ColorPaletteId =
  | "cyber_indigo"
  | "aurora_cyan"
  | "emerald_jade"
  | "amethyst_violet"
  | "rose_neon"
  | "amber_classic";
export type VideoEscalationMode = "off" | "dual_frame" | "mp4";
export type StateSource = "vision" | "decision" | "ocr" | "bootstrap" | "log";
export type ConnectionState = "connecting" | "connected" | "reconnecting";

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
