/**
 * REST request and response payloads for session control, chat, and game wiki endpoints.
 */

import type {
  AskMode,
  AskTier,
  EngineName,
  PacingMode,
  PacingRequestOption,
  ReplyOrigin,
  SessionStatus,
  VideoEscalationMode,
} from "./common";
import type { ChatHistoryItem, ToolActivityItem } from "./sse";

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
  enable_proactive_commentary?: boolean;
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
  voice_cancelled?: boolean;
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

export interface AgentRouteDecisionPayload {
  complexity: "light_execution" | "deep_planning";
  resolved_provider: EngineName;
  resolved_model: string;
  resolved_model_spec: string;
  needs_fine_grounding: boolean;
  route_reason: string;
  confidence: number;
  decision_latency_seconds: number;
  used_decision_api: boolean;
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
  agent_route?: AgentRouteDecisionPayload | null;
  tool_activities: ToolActivityItem[];
}

export interface GameProfileSummaryPayload {
  game_slug: string;
  game_name: string;
  pacing: PacingMode | null;
  has_custom_wiki: boolean;
  hud_regions_count: number;
  updated_at_iso: string | null;
}

export interface GameWikiViewPayload {
  game_slug: string;
  game_name: string;
  pacing: PacingMode;
  has_custom_wiki: boolean;
  hud_regions_count: number;
  updated_at_iso: string | null;
  wiki_markdown: string;
  state_template_markdown: string;
  available_games: GameProfileSummaryPayload[];
}

export interface GameWikiUpdateRequestPayload {
  game_name: string;
  wiki_markdown: string;
  state_template_markdown?: string | null;
  pacing?: PacingRequestOption | null;
}

export interface GameWikiBuildRequestPayload {
  game_name: string;
  focus_topic?: string;
}

export interface GameWikiBuildResponsePayload extends GameWikiViewPayload {
  build_summary?: {
    game_name: string;
    game_slug: string;
    pacing: PacingMode;
    grounded_search_used: boolean;
    grounded_sources_count: number;
    model: string;
  };
}

export interface ClearChatResponsePayload {
  cleared: boolean;
  chat_history: ChatHistoryItem[];
}
