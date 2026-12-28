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

export type VoiceStatusState = "idle" | "recording" | "transcribing" | "error";
export type VoiceTriggerMode = "hold" | "toggle";
export type VoiceSttProvider = "auto" | "gemini" | "openrouter" | "openai";
export type VoiceInputSource = "text" | "voice";

export interface VoiceStatusPayload {
  state: VoiceStatusState;
  trigger_mode: VoiceTriggerMode;
  input_device: string | null;
  started_at_epoch: number | null;
  duration_seconds: number | null;
  rms_level: number | null;
  last_transcript: string | null;
  last_stt_latency_seconds: number | null;
  last_stt_model: string | null;
  error_message: string | null;
}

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
  volume?: number | null;
  output_device?: string | null;
  stats: TTSStatsPayload | null;
}

export type ApiKeyProvider = "gemini" | "openrouter" | "openai";
export type SecretFieldName =
  | "gemini_api_key"
  | "openrouter_api_key"
  | "openai_api_key";
export type KeySource = "user_settings" | "env" | "none";
export type StorageProtection = "dpapi" | "plain" | null;

export interface ApiKeyStatusPayload {
  configured: boolean;
  source: KeySource;
  masked_preview: string | null;
  storage_protection: StorageProtection;
  has_env_fallback: boolean;
}

export interface ResolvedModelSlotPayload {
  provider: EngineName | null;
  model: string | null;
  spec: string;
  disabled: boolean;
}

export interface OpenAIBaseUrlPresetPayload {
  url: string;
  label: string;
}

export interface DiscoveredModelPayload {
  provider: EngineName;
  id: string;
  spec: string;
  label: string;
  vendor_group: string;
  supports_vision: boolean;
  is_decision_specialist: boolean;
}

export interface ProviderCatalogPayload {
  provider: EngineName;
  ok: boolean;
  latency_seconds: number;
  detail: string;
  base_url: string | null;
  models_count: number;
  cached: boolean;
  models: DiscoveredModelPayload[];
}

export interface RecommendedRoleModelsPayload {
  strong: string | null;
  medium: string | null;
  fast: string | null;
  decision: string | null;
}

export interface ProviderCatalogsOverviewPayload {
  providers: Record<ApiKeyProvider, ProviderCatalogPayload>;
  recommended: RecommendedRoleModelsPayload;
}

export interface ProviderModelsRequestPayload {
  provider: ApiKeyProvider;
  api_key?: string | null;
  base_url?: string | null;
  refresh?: boolean;
}

export interface SingleProviderCatalogResponsePayload {
  catalog: ProviderCatalogPayload;
  recommended: RecommendedRoleModelsPayload;
}

export interface AppSettingsValuesPayload {
  tts_volume: number;
  tts_output_device: string | null;
  tts_enabled_default: boolean;
  tts_model: string;
  tts_voice: string;
  tts_speed: number;
  tts_instructions: string | null;
  assistant_persona_prompt?: string | null;
  engine: EngineName;
  openai_base_url?: string | null;
  strong_model_spec?: string | null;
  medium_model_spec?: string | null;
  fast_model_spec?: string | null;
  decision_model_spec?: string | null;
  utility_model_spec?: string | null;
  gemini_model: string;
  gemini_utility_model: string;
  gemini_medium_model: string;
  gemini_strong_model: string;
  gemini_decision_model: string;
  openrouter_model: string;
  openrouter_utility_model: string | null;
  openrouter_medium_model: string;
  openrouter_strong_model: string;
  openrouter_reasoning_enabled: boolean;
  openai_model: string;
  openai_medium_model: string | null;
  openai_strong_model: string;
  agent_model: string | null;
  agent_auto_routing?: boolean;
  app_language?: AppLanguage;
  color_palette?: ColorPaletteId;
  default_pacing: PacingRequestOption;
  default_video_mode: VideoEscalationMode;
  enable_session_log_default: boolean;
  proactive_commentary_enabled?: boolean;
  show_telemetry?: boolean;
  shortcut_ptt?: string | null;
  shortcut_cancel?: string | null;
  shortcut_mute?: string | null;
  shortcut_pause?: string | null;
  shortcut_overlay_toggle?: string | null;
  overlay_enabled?: boolean;
  overlay_opacity?: number;
  overlay_auto_fade_seconds?: number;
  voice_trigger_mode?: VoiceTriggerMode;
  voice_in_game_mode?: AskMode;
  voice_input_device?: string | null;
  voice_stt_provider?: VoiceSttProvider;
  voice_stt_model?: string | null;
  voice_cue_enabled?: boolean;
}

export interface SttModelPresetPayload {
  id: string;
  label: string;
}

export interface TTSModelPresetPayload {
  id: string;
  label: string;
  default_voice: string;
}

export interface TTSVoicePresetPayload {
  id: string;
  label: string;
  model: string;
}

export interface PersonaPresetPayload {
  id: string;
  label: string;
  prompt: string;
}

export interface LanguagePresetPayload {
  id: AppLanguage;
  label: string;
}

export interface SettingsPresetsPayload {
  languages?: LanguagePresetPayload[];
  openai_base_urls?: OpenAIBaseUrlPresetPayload[];
  tts_models: TTSModelPresetPayload[];
  tts_voices: TTSVoicePresetPayload[];
  persona_presets?: PersonaPresetPayload[];
  llm_models: Record<EngineName, Record<string, string[]>>;
  stt_models?: Record<EngineName, SttModelPresetPayload[]>;
  default_shortcuts?: {
    shortcut_ptt: string;
    shortcut_cancel: string;
    shortcut_mute: string;
    shortcut_pause: string;
    shortcut_overlay_toggle?: string;
  };
}

export interface AppSettingsViewPayload {
  settings_path: string;
  dpapi_supported: boolean;
  has_any_llm_key: boolean;
  api_keys: Record<SecretFieldName, ApiKeyStatusPayload>;
  values: AppSettingsValuesPayload;
  resolved_models?: Record<
    "strong" | "medium" | "fast" | "decision" | "utility" | "agent",
    ResolvedModelSlotPayload
  >;
  overridden_fields: string[];
  presets: SettingsPresetsPayload;
  active_session_running?: boolean;
}

export interface SettingsUpdateRequestPayload {
  gemini_api_key?: string | null;
  openrouter_api_key?: string | null;
  openai_api_key?: string | null;
  tts_volume?: number | null;
  tts_output_device?: string | null;
  tts_enabled_default?: boolean | null;
  tts_model?: string | null;
  tts_voice?: string | null;
  tts_speed?: number | null;
  tts_instructions?: string | null;
  assistant_persona_prompt?: string | null;
  engine?: EngineName | null;
  openai_base_url?: string | null;
  strong_model_spec?: string | null;
  medium_model_spec?: string | null;
  fast_model_spec?: string | null;
  decision_model_spec?: string | null;
  utility_model_spec?: string | null;
  gemini_model?: string | null;
  gemini_utility_model?: string | null;
  gemini_medium_model?: string | null;
  gemini_strong_model?: string | null;
  gemini_decision_model?: string | null;
  openrouter_model?: string | null;
  openrouter_utility_model?: string | null;
  openrouter_medium_model?: string | null;
  openrouter_strong_model?: string | null;
  openrouter_reasoning_enabled?: boolean | null;
  openai_model?: string | null;
  openai_medium_model?: string | null;
  openai_strong_model?: string | null;
  agent_model?: string | null;
  agent_auto_routing?: boolean | null;
  app_language?: AppLanguage | null;
  color_palette?: ColorPaletteId | null;
  default_pacing?: PacingRequestOption | null;
  default_video_mode?: VideoEscalationMode | null;
  enable_session_log_default?: boolean | null;
  proactive_commentary_enabled?: boolean | null;
  show_telemetry?: boolean | null;
  overlay_enabled?: boolean | null;
  overlay_opacity?: number | null;
  overlay_auto_fade_seconds?: number | null;
  shortcut_ptt?: string | null;
  shortcut_cancel?: string | null;
  shortcut_mute?: string | null;
  shortcut_pause?: string | null;
  shortcut_overlay_toggle?: string | null;
  voice_trigger_mode?: VoiceTriggerMode | null;
  voice_in_game_mode?: AskMode | null;
  voice_input_device?: string | null;
  voice_stt_provider?: VoiceSttProvider | null;
  voice_stt_model?: string | null;
  voice_cue_enabled?: boolean | null;
  reset_fields?: string[];
}

export interface SettingsHotReloadSummaryPayload {
  volume_applied_live: boolean;
  tts_config_applied: boolean;
  language_applied_live?: boolean;
  persona_applied_live?: boolean;
  proactive_commentary_applied_live?: boolean;
  models_applied_live?: boolean;
  requires_session_restart_for_models: boolean;
}

export interface SettingsUpdateResponsePayload {
  settings: AppSettingsViewPayload;
  hot_reload: SettingsHotReloadSummaryPayload;
}

export interface AudioOutputDevicePayload {
  name: string;
  host_api: string;
  is_default: boolean;
  is_wasapi: boolean;
}

export interface AudioInputDevicePayload {
  name: string;
  host_api: string;
  is_default: boolean;
  is_wasapi: boolean;
  default_sample_rate_hz?: number;
  max_input_channels?: number;
}

export interface AudioDevicesResponsePayload {
  selected_device: string | null;
  selected_output_device?: string | null;
  selected_input_device?: string | null;
  devices: AudioOutputDevicePayload[];
  output_devices?: AudioOutputDevicePayload[];
  input_devices?: AudioInputDevicePayload[];
}

export interface VoicePttStartRequestPayload {
  mode?: AskMode | null;
  source?: "hotkey" | "ui";
}

export interface VoicePttStartResponsePayload {
  ok: boolean;
  already_recording: boolean;
  voice: VoiceStatusPayload;
}

export interface VoicePttStopResponsePayload {
  ok: boolean;
  accepted: boolean;
  reason: string;
  duration_seconds?: number | null;
  rms_level?: number | null;
  voice: VoiceStatusPayload;
}

export interface VoicePttToggleResponsePayload {
  action: "started" | "stopped";
  ok: boolean;
  accepted?: boolean;
  reason?: string;
  voice: VoiceStatusPayload;
}

export interface VoicePttCancelResponsePayload {
  ok: boolean;
  cancelled: boolean;
  voice: VoiceStatusPayload;
}

export interface VoiceTestRequestPayload {
  duration_seconds?: number;
  input_device?: string | null;
  stt_provider?: VoiceSttProvider | null;
  stt_model?: string | null;
}

export interface VoiceTestResponsePayload {
  ok: boolean;
  device_name: string | null;
  duration_seconds: number;
  rms_level: number;
  peak_level: number;
  silence_detected: boolean;
  transcript: string;
  stt_provider: string | null;
  stt_model: string | null;
  stt_latency_seconds: number | null;
  error: string | null;
}

export interface TTSPreviewRequestPayload {
  text?: string;
  model?: string | null;
  voice?: string | null;
  speed?: number | null;
  volume?: number | null;
  output_device?: string | null;
  instructions?: string | null;
}

export interface TTSPreviewResponsePayload {
  ok: boolean;
  model: string;
  voice: string;
  speed: number;
  volume: number;
  output_device: string | null;
  ttfa_seconds: number;
}

export interface TestApiKeyRequestPayload {
  provider: ApiKeyProvider;
  api_key?: string | null;
  base_url?: string | null;
}

export interface TestApiKeyResponsePayload {
  provider: ApiKeyProvider;
  ok: boolean;
  latency_seconds: number;
  detail: string;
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

export type SemanticAssetCategory =
  | "weapon"
  | "armor"
  | "magic"
  | "consumable"
  | "utility"
  | "economy"
  | "reroll"
  | "defense"
  | "quest";

export type ItemRecommendationStatus =
  | "owned"
  | "buy_now"
  | "next"
  | "situational";

export type SpatialAnnotationStyle =
  | "pulse_ring"
  | "pointer_arrow"
  | "avoid_cross";

export type SpatialAnnotationTone = "recommend" | "warning" | "info";
export type AffixDiffAction = "keep" | "reroll" | "upgrade";
export type AssetResolutionSource =
  | "screen_crop"
  | "catalog_cache"
  | "semantic_badge";

/** Normalized [ymin, xmin, ymax, xmax] bounding box within [0, 1000]. */
export type NormalizedBox2DTuple = readonly [number, number, number, number];

export interface SpatialAnnotationPayload {
  annotation_id: string;
  box_2d: NormalizedBox2DTuple;
  label: string;
  style: SpatialAnnotationStyle;
  tone: SpatialAnnotationTone;
  step_number: number | null;
}

export interface RecommendedItemEntryPayload {
  name: string;
  subtitle: string | null;
  icon_src: string | null;
  asset_source: AssetResolutionSource;
  category: SemanticAssetCategory;
  status: ItemRecommendationStatus;
  reason_tag: string | null;
  crop_box_2d: NormalizedBox2DTuple | null;
}

export interface ItemRecommendationCardPayload {
  card_type: "item_recommendation";
  title: string;
  items: RecommendedItemEntryPayload[];
  why_tags: string[];
  source_label: string | null;
}

export interface AffixDiffRowPayload {
  action: AffixDiffAction;
  current_text: string;
  target_text: string | null;
  note: string | null;
}

export interface AffixDiffCardPayload {
  card_type: "affix_diff";
  item_name: string;
  verdict_badge: string | null;
  icon_src: string | null;
  category: SemanticAssetCategory;
  rows: AffixDiffRowPayload[];
  source_label: string | null;
}

export interface TacticalQuickBulletPayload {
  text: string;
  tone: SpatialAnnotationTone;
}

export interface TacticalQuickCardPayload {
  card_type: "tactical_quick";
  headline: string;
  bullets: TacticalQuickBulletPayload[];
  source_label: string | null;
}

export type PathInterpolation = "straight" | "curve";
export type PathLineStyle = "solid" | "dashed" | "animated_flow";
export type TextOverlayPlacement = "cover" | "beside";
export type TranslatedTextTone = "neutral" | "ally" | "enemy" | "highlight";
export type ZoneOverlayShape = "rect" | "ellipse";
export type WinConditionVerdict =
  | "fight"
  | "poke"
  | "farm_avoid"
  | "retreat"
  | "smoke_gank";
export type ThreatPriority = "kill_first" | "interrupt" | "kite_avoid";

/** Normalized [y, x] point tuple within [0, 1000]. */
export type NormalizedPoint2DTuple = readonly [number, number];

export interface SpatialPathAnnotationPayload {
  path_id: string;
  points: NormalizedPoint2DTuple[];
  interpolation: PathInterpolation;
  line_style: PathLineStyle;
  tone: SpatialAnnotationTone;
  label: string | null;
  show_waypoints: boolean;
}

export interface TranslatedTextLinePayload {
  speaker: string | null;
  text: string;
  tone: TranslatedTextTone;
}

export interface SpatialTextOverlayPayload {
  overlay_id: string;
  box_2d: NormalizedBox2DTuple;
  placement: TextOverlayPlacement;
  title: string | null;
  lines: TranslatedTextLinePayload[];
}

export interface SpatialZoneOverlayPayload {
  zone_id: string;
  box_2d: NormalizedBox2DTuple;
  shape: ZoneOverlayShape;
  tone: SpatialAnnotationTone;
  label: string;
}

export interface WinConditionCardPayload {
  card_type: "win_condition";
  verdict: WinConditionVerdict;
  headline: string;
  advantage_score: number;
  ally_edge_tags: string[];
  enemy_risk_tags: string[];
  source_label: string | null;
}

export interface ComboSequenceStepPayload {
  key_label: string;
  action_label: string;
  timing_note: string | null;
  icon_src: string | null;
  category: SemanticAssetCategory;
}

export interface ComboSequenceCardPayload {
  card_type: "combo_sequence";
  title: string;
  steps: ComboSequenceStepPayload[];
  summary_badge: string | null;
  tip: string | null;
  source_label: string | null;
}

export interface ThreatTargetEntryPayload {
  target_name: string;
  priority: ThreatPriority;
  action_hint: string;
  danger_tags: string[];
}

export interface ThreatTargetCardPayload {
  card_type: "threat_target";
  title: string;
  targets: ThreatTargetEntryPayload[];
  source_label: string | null;
}

export interface RecipeComponentEntryPayload {
  name: string;
  cost_label: string | null;
  owned: boolean;
  icon_src: string | null;
  category: SemanticAssetCategory;
}

export interface CraftingRecipeCardPayload {
  card_type: "crafting_recipe";
  target_item_name: string;
  target_icon_src: string | null;
  target_category: SemanticAssetCategory;
  total_cost_label: string | null;
  deficit_label: string | null;
  progress_percent: number | null;
  components: RecipeComponentEntryPayload[];
  source_label: string | null;
}

export interface CountdownTimerEntryPayload {
  timer_id: string;
  label: string;
  duration_seconds: number;
  started_at_epoch: number;
  tone: SpatialAnnotationTone;
}

export interface CountdownTimersCardPayload {
  card_type: "countdown_timers";
  title: string;
  timers: CountdownTimerEntryPayload[];
  source_label: string | null;
}

export type SmartVisualCardPayload =
  | ItemRecommendationCardPayload
  | AffixDiffCardPayload
  | TacticalQuickCardPayload
  | WinConditionCardPayload
  | ComboSequenceCardPayload
  | ThreatTargetCardPayload
  | CraftingRecipeCardPayload
  | CountdownTimersCardPayload;

export interface OverlaySceneEventPayload {
  reply_id: number;
  question_id: number | null;
  game_slug: string | null;
  spoken_summary: string | null;
  card: SmartVisualCardPayload | null;
  annotations: SpatialAnnotationPayload[];
  paths?: SpatialPathAnnotationPayload[];
  text_overlays?: SpatialTextOverlayPayload[];
  zones?: SpatialZoneOverlayPayload[];
  preview_thumbnail_src: string | null;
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

export interface OverlayDismissEventPayload {
  reason: string;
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
