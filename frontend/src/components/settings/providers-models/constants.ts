import type {
  ApiKeyProvider,
  AppSettingsViewPayload,
  RecommendedRoleModelsPayload,
  SecretFieldName,
} from "../../../types/events";

export interface ProviderCardSpec {
  readonly provider: ApiKeyProvider;
  readonly fieldName: SecretFieldName;
  readonly title: string;
  readonly description: string;
  readonly placeholder: string;
  readonly keyPortalHint: string;
}

export const PROVIDER_ORDER: readonly ApiKeyProvider[] = [
  "gemini",
  "openrouter",
  "openai",
];

export const MODEL_RESET_FIELDS = [
  "engine",
  "strong_model_spec",
  "medium_model_spec",
  "fast_model_spec",
  "decision_model_spec",
  "utility_model_spec",
  "gemini_model",
  "gemini_utility_model",
  "gemini_medium_model",
  "gemini_strong_model",
  "gemini_decision_model",
  "openrouter_model",
  "openrouter_utility_model",
  "openrouter_medium_model",
  "openrouter_strong_model",
  "openrouter_reasoning_enabled",
  "openai_model",
  "openai_medium_model",
  "openai_strong_model",
  "agent_model",
  "agent_auto_routing",
];

export const EMPTY_RECOMMENDED: RecommendedRoleModelsPayload = {
  strong: null,
  medium: null,
  fast: null,
  decision: null,
};

export function isProviderConfigured(
  settings: AppSettingsViewPayload,
  provider: ApiKeyProvider | null,
): boolean {
  if (!provider) {
    return false;
  }
  const secretField = `${provider}_api_key` as SecretFieldName;
  return Boolean(settings.api_keys[secretField]?.configured);
}
