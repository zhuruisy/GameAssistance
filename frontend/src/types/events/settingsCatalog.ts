/**
 * Settings persistence, API key status, and dynamic provider model catalog contracts.
 */

import type {
  AppLanguage,
  AskMode,
  ColorPaletteId,
  EngineName,
  PacingRequestOption,
  VideoEscalationMode,
} from "./common";
import type { VoiceSttProvider, VoiceTriggerMode } from "./voiceTts";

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
