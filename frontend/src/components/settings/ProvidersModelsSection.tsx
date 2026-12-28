import {
  CheckCircle2,
  ChevronDown,
  Eye,
  EyeOff,
  Info,
  KeyRound,
  Loader2,
  PlugZap,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  Sparkles,
  Trash2,
  XCircle,
} from "lucide-react";
import {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useState,
  type FormEvent,
} from "react";
import { useI18n } from "../../i18n";
import { cn } from "../../lib/cn";
import type {
  ApiKeyProvider,
  AppSettingsViewPayload,
  DiscoveredModelPayload,
  ProviderCatalogPayload,
  ProviderCatalogsOverviewPayload,
  ProviderModelsRequestPayload,
  RecommendedRoleModelsPayload,
  SecretFieldName,
  SettingsUpdateRequestPayload,
  SettingsUpdateResponsePayload,
  SingleProviderCatalogResponsePayload,
  TestApiKeyRequestPayload,
  TestApiKeyResponsePayload,
} from "../../types/events";
import { Badge } from "../ui/badge";
import { Button } from "../ui/button";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "../ui/collapsible";
import { ModelPickerCombobox } from "./ModelPickerCombobox";

interface ProviderCardSpec {
  readonly provider: ApiKeyProvider;
  readonly fieldName: SecretFieldName;
  readonly title: string;
  readonly description: string;
  readonly placeholder: string;
  readonly keyPortalHint: string;
}

const PROVIDER_ORDER: readonly ApiKeyProvider[] = [
  "gemini",
  "openrouter",
  "openai",
];

const MODEL_RESET_FIELDS = [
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

const EMPTY_RECOMMENDED: RecommendedRoleModelsPayload = {
  strong: null,
  medium: null,
  fast: null,
  decision: null,
};

function isProviderConfigured(
  settings: AppSettingsViewPayload,
  provider: ApiKeyProvider | null,
): boolean {
  if (!provider) {
    return false;
  }
  const secretField = `${provider}_api_key` as SecretFieldName;
  return Boolean(settings.api_keys[secretField]?.configured);
}

export interface ProvidersModelsSectionProps {
  settings: AppSettingsViewPayload;
  activeSessionRunning: boolean;
  isSaving: boolean;
  onSaveSettings: (
    patch: SettingsUpdateRequestPayload,
  ) => Promise<SettingsUpdateResponsePayload>;
  onTestApiKey: (
    payload: TestApiKeyRequestPayload,
  ) => Promise<TestApiKeyResponsePayload>;
  onLoadAllProviderModels: (options?: {
    refresh?: boolean;
  }) => Promise<ProviderCatalogsOverviewPayload>;
  onLoadProviderModels: (
    payload: ProviderModelsRequestPayload,
  ) => Promise<SingleProviderCatalogResponsePayload>;
}

export function ProvidersModelsSection({
  settings,
  activeSessionRunning,
  isSaving,
  onSaveSettings,
  onTestApiKey,
  onLoadAllProviderModels,
  onLoadProviderModels,
}: ProvidersModelsSectionProps) {
  const { t } = useI18n();
  const idPrefix = useId();

  const providerLabels = useMemo<Record<ApiKeyProvider, string>>(
    () => ({
      gemini: t("settings.providers.providerGemini"),
      openrouter: t("settings.providers.providerOpenRouter"),
      openai: t("settings.providers.providerOpenAI"),
    }),
    [t],
  );

  const providerCards = useMemo<readonly ProviderCardSpec[]>(
    () => [
      {
        provider: "gemini",
        fieldName: "gemini_api_key",
        title: providerLabels.gemini,
        description: t("settings.apiKeys.geminiDesc"),
        placeholder: t("settings.apiKeys.geminiPlaceholder"),
        keyPortalHint: "aistudio.google.com/apikey",
      },
      {
        provider: "openrouter",
        fieldName: "openrouter_api_key",
        title: providerLabels.openrouter,
        description: t("settings.apiKeys.openrouterDesc"),
        placeholder: t("settings.apiKeys.openrouterPlaceholder"),
        keyPortalHint: "openrouter.ai/keys",
      },
      {
        provider: "openai",
        fieldName: "openai_api_key",
        title: providerLabels.openai,
        description: t("settings.apiKeys.openaiDesc"),
        placeholder: t("settings.apiKeys.openaiPlaceholder"),
        keyPortalHint: "platform.openai.com / v1",
      },
    ],
    [providerLabels, t],
  );

  // Top zone state (API connections only — no model selectors inside key cards)
  const [draftKeys, setDraftKeys] = useState<Record<SecretFieldName, string>>({
    gemini_api_key: "",
    openrouter_api_key: "",
    openai_api_key: "",
  });
  const [draftOpenAIBaseUrl, setDraftOpenAIBaseUrl] = useState<string>(
    settings.values.openai_base_url ?? "",
  );
  const [visibleDraftKeys, setVisibleDraftKeys] = useState<
    Record<SecretFieldName, boolean>
  >({
    gemini_api_key: false,
    openrouter_api_key: false,
    openai_api_key: false,
  });
  const [revealedPreviews, setRevealedPreviews] = useState<
    Record<SecretFieldName, boolean>
  >({
    gemini_api_key: false,
    openrouter_api_key: false,
    openai_api_key: false,
  });
  const [busyProvider, setBusyProvider] = useState<ApiKeyProvider | null>(null);
  const [testingProvider, setTestingProvider] =
    useState<ApiKeyProvider | null>(null);
  const [loadingCatalogProviders, setLoadingCatalogProviders] = useState<
    Partial<Record<ApiKeyProvider, boolean>>
  >({});
  const [catalogs, setCatalogs] = useState<
    Partial<Record<ApiKeyProvider, ProviderCatalogPayload>>
  >({});
  const [recommendedModels, setRecommendedModels] =
    useState<RecommendedRoleModelsPayload>(EMPTY_RECOMMENDED);
  const [testResults, setTestResults] = useState<
    Partial<Record<ApiKeyProvider, TestApiKeyResponsePayload>>
  >({});
  const [feedbackByProvider, setFeedbackByProvider] = useState<
    Partial<Record<ApiKeyProvider, { kind: "success" | "error"; text: string }>>
  >({});

  // Bottom zone state (Role model assignment)
  const [strongSpec, setStrongSpec] = useState<string>(
    settings.values.strong_model_spec ?? settings.resolved_models?.strong.spec ?? "",
  );
  const [mediumSpec, setMediumSpec] = useState<string>(
    settings.values.medium_model_spec ?? settings.resolved_models?.medium.spec ?? "",
  );
  const [fastSpec, setFastSpec] = useState<string>(
    settings.values.fast_model_spec ?? settings.resolved_models?.fast.spec ?? "",
  );
  const [decisionSpec, setDecisionSpec] = useState<string>(
    settings.values.decision_model_spec ??
      (settings.resolved_models?.decision.disabled
        ? "disabled"
        : (settings.resolved_models?.decision.spec ?? "disabled")),
  );
  const [utilitySpec, setUtilitySpec] = useState<string>(
    settings.values.utility_model_spec ?? "",
  );
  const [agentModel, setAgentModel] = useState<string>(
    settings.values.agent_model ?? "",
  );
  const [agentAutoRouting, setAgentAutoRouting] = useState<boolean>(
    settings.values.agent_auto_routing ?? true,
  );
  const [openrouterReasoningEnabled, setOpenrouterReasoningEnabled] =
    useState<boolean>(settings.values.openrouter_reasoning_enabled);
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [roleStatusMessage, setRoleStatusMessage] = useState<{
    kind: "success" | "error";
    text: string;
  } | null>(null);

  useEffect(() => {
    setDraftOpenAIBaseUrl(settings.values.openai_base_url ?? "");
    setStrongSpec(
      settings.values.strong_model_spec ??
        settings.resolved_models?.strong.spec ??
        "",
    );
    setMediumSpec(
      settings.values.medium_model_spec ??
        settings.resolved_models?.medium.spec ??
        "",
    );
    setFastSpec(
      settings.values.fast_model_spec ??
        settings.resolved_models?.fast.spec ??
        "",
    );
    setDecisionSpec(
      settings.values.decision_model_spec ??
        (settings.resolved_models?.decision.disabled
          ? "disabled"
          : (settings.resolved_models?.decision.spec ?? "disabled")),
    );
    setUtilitySpec(settings.values.utility_model_spec ?? "");
    setAgentModel(settings.values.agent_model ?? "");
    setAgentAutoRouting(settings.values.agent_auto_routing ?? true);
    setOpenrouterReasoningEnabled(settings.values.openrouter_reasoning_enabled);
  }, [settings]);

  const refreshAllCatalogs = useCallback(
    async (refresh: boolean): Promise<ProviderCatalogsOverviewPayload | null> => {
      try {
        const overview = await onLoadAllProviderModels({ refresh });
        if (overview && overview.providers) {
          setCatalogs(overview.providers);
          setRecommendedModels(overview.recommended ?? EMPTY_RECOMMENDED);
          return overview;
        }
        return null;
      } catch {
        return null;
      }
    },
    [onLoadAllProviderModels],
  );

  // Load live catalogs once when opening the tab for all already-configured keys.
  useEffect(() => {
    if (!settings.has_any_llm_key) {
      return;
    }
    void refreshAllCatalogs(false);
  }, [refreshAllCatalogs, settings.has_any_llm_key]);

  const allDiscoveredModels = useMemo<DiscoveredModelPayload[]>(() => {
    const merged: DiscoveredModelPayload[] = [];
    for (const provider of PROVIDER_ORDER) {
      const catalog = catalogs[provider];
      if (catalog && catalog.ok && Array.isArray(catalog.models)) {
        merged.push(...catalog.models);
      }
    }
    return merged;
  }, [catalogs]);

  const chatGenerationModels = useMemo<DiscoveredModelPayload[]>(
    () => allDiscoveredModels.filter((model) => !model.is_decision_specialist),
    [allDiscoveredModels],
  );

  const decisionSpecialistModels = useMemo<DiscoveredModelPayload[]>(
    () => allDiscoveredModels.filter((model) => model.is_decision_specialist),
    [allDiscoveredModels],
  );

  const handleRefreshSingleCatalog = async (
    card: ProviderCardSpec,
    options?: { apiKey?: string | null; baseUrl?: string | null },
  ): Promise<SingleProviderCatalogResponsePayload | null> => {
    setLoadingCatalogProviders((previous) => ({
      ...previous,
      [card.provider]: true,
    }));
    try {
      const response = await onLoadProviderModels({
        provider: card.provider,
        api_key: options?.apiKey ?? null,
        base_url:
          card.provider === "openai"
            ? (options?.baseUrl ?? (draftOpenAIBaseUrl.trim() || null))
            : null,
        refresh: true,
      });
      if (response && response.catalog) {
        setCatalogs((previous) => ({
          ...previous,
          [card.provider]: response.catalog,
        }));
      }
      return response ?? null;
    } catch {
      return null;
    } finally {
      setLoadingCatalogProviders((previous) => ({
        ...previous,
        [card.provider]: false,
      }));
    }
  };

  const handleSaveProviderConnection = async (
    event: FormEvent<HTMLFormElement>,
    card: ProviderCardSpec,
  ) => {
    event.preventDefault();
    const trimmedKey = draftKeys[card.fieldName].trim();
    const trimmedBaseUrl =
      card.provider === "openai" ? draftOpenAIBaseUrl.trim() : "";
    const existingBaseUrl = settings.values.openai_base_url ?? "";
    const baseUrlChanged =
      card.provider === "openai" && trimmedBaseUrl !== existingBaseUrl;

    if (!trimmedKey && !baseUrlChanged) {
      setFeedbackByProvider((previous) => ({
        ...previous,
        [card.provider]: {
          kind: "error",
          text: t("settings.apiKeys.errorEmpty"),
        },
      }));
      return;
    }

    setBusyProvider(card.provider);
    setFeedbackByProvider((previous) => ({
      ...previous,
      [card.provider]: undefined,
    }));
    try {
      const patch: SettingsUpdateRequestPayload = {};
      if (trimmedKey) {
        patch[card.fieldName] = trimmedKey;
      }
      if (card.provider === "openai" && baseUrlChanged) {
        patch.openai_base_url = trimmedBaseUrl || null;
      }

      const saveResult = await onSaveSettings(patch);
      const updatedSettings = saveResult?.settings ?? settings;

      if (trimmedKey) {
        setDraftKeys((previous) => ({ ...previous, [card.fieldName]: "" }));
        setVisibleDraftKeys((previous) => ({
          ...previous,
          [card.fieldName]: false,
        }));
      }
      setTestResults((previous) => ({
        ...previous,
        [card.provider]: undefined,
      }));

      let autoMatched = false;
      const shouldFetchCatalog = isProviderConfigured(
        updatedSettings,
        card.provider,
      );
      if (shouldFetchCatalog) {
        const singleCatalog = await handleRefreshSingleCatalog(card, {
          baseUrl: card.provider === "openai" ? (trimmedBaseUrl || null) : null,
        });
        const overview = await refreshAllCatalogs(false);
        const recommendations =
          overview?.recommended ?? singleCatalog?.recommended ?? null;

        if (recommendations && (singleCatalog?.catalog.ok || overview)) {
          const autoPatch: SettingsUpdateRequestPayload = {};
          const resolved = updatedSettings.resolved_models;

          const slotCandidates: Array<{
            field:
              | "strong_model_spec"
              | "medium_model_spec"
              | "fast_model_spec"
              | "decision_model_spec";
            role: "strong" | "medium" | "fast" | "decision";
          }> = [
            { field: "strong_model_spec", role: "strong" },
            { field: "medium_model_spec", role: "medium" },
            { field: "fast_model_spec", role: "fast" },
            { field: "decision_model_spec", role: "decision" },
          ];

          for (const entry of slotCandidates) {
            const explicitValue = updatedSettings.values[entry.field];
            const currentProvider = resolved?.[entry.role]?.provider ?? null;
            const currentIsConfigured = isProviderConfigured(
              updatedSettings,
              currentProvider,
            );
            const isExplicitlyDisabledDecision =
              entry.role === "decision" && explicitValue === "disabled";
            const recommendedSpec = recommendations[entry.role];
            if (
              !currentIsConfigured &&
              !isExplicitlyDisabledDecision &&
              recommendedSpec
            ) {
              autoPatch[entry.field] = recommendedSpec;
            }
          }

          if (Object.keys(autoPatch).length > 0) {
            await onSaveSettings(autoPatch);
            autoMatched = true;
          }
        }
      }

      const savedBaseMessage = trimmedKey
        ? settings.dpapi_supported
          ? t("settings.apiKeys.savedDpapi")
          : t("settings.apiKeys.savedPlain")
        : t("settings.apiKeys.baseUrlSaved");

      setFeedbackByProvider((previous) => ({
        ...previous,
        [card.provider]: {
          kind: "success",
          text: autoMatched
            ? t("settings.providers.autoMatchedAfterSave")
            : savedBaseMessage,
        },
      }));
    } catch (error) {
      setFeedbackByProvider((previous) => ({
        ...previous,
        [card.provider]: {
          kind: "error",
          text:
            error instanceof Error && error.message
              ? error.message
              : t("settings.apiKeys.saveFailed"),
        },
      }));
    } finally {
      setBusyProvider(null);
    }
  };

  const handleClearProviderKey = async (card: ProviderCardSpec) => {
    setBusyProvider(card.provider);
    setFeedbackByProvider((previous) => ({
      ...previous,
      [card.provider]: undefined,
    }));
    try {
      await onSaveSettings({ [card.fieldName]: "" });
      setTestResults((previous) => ({
        ...previous,
        [card.provider]: undefined,
      }));
      setCatalogs((previous) => ({
        ...previous,
        [card.provider]: undefined,
      }));
      setFeedbackByProvider((previous) => ({
        ...previous,
        [card.provider]: {
          kind: "success",
          text: settings.api_keys[card.fieldName].has_env_fallback
            ? t("settings.apiKeys.clearedFallback")
            : t("settings.apiKeys.cleared"),
        },
      }));
    } catch (error) {
      setFeedbackByProvider((previous) => ({
        ...previous,
        [card.provider]: {
          kind: "error",
          text:
            error instanceof Error && error.message
              ? error.message
              : t("settings.apiKeys.clearFailed"),
        },
      }));
    } finally {
      setBusyProvider(null);
    }
  };

  const handleTestProviderKey = async (card: ProviderCardSpec) => {
    setTestingProvider(card.provider);
    setTestResults((previous) => ({ ...previous, [card.provider]: undefined }));
    const draftKey = draftKeys[card.fieldName].trim();
    const draftBaseUrl =
      card.provider === "openai" ? draftOpenAIBaseUrl.trim() : "";
    try {
      const result = await onTestApiKey({
        provider: card.provider,
        api_key: draftKey ? draftKey : null,
        base_url: card.provider === "openai" ? (draftBaseUrl || null) : null,
      });
      setTestResults((previous) => ({ ...previous, [card.provider]: result }));
      if (result.ok) {
        void handleRefreshSingleCatalog(card, {
          apiKey: draftKey ? draftKey : null,
          baseUrl: card.provider === "openai" ? (draftBaseUrl || null) : null,
        });
      }
    } catch (error) {
      setTestResults((previous) => ({
        ...previous,
        [card.provider]: {
          provider: card.provider,
          ok: false,
          latency_seconds: 0,
          detail:
            error instanceof Error && error.message
              ? error.message
              : t("settings.apiKeys.testFailed"),
        },
      }));
    } finally {
      setTestingProvider(null);
    }
  };

  const handleAutoMatchRoles = async () => {
    setRoleStatusMessage(null);
    const overview = await refreshAllCatalogs(false);
    const recommendations = overview?.recommended ?? recommendedModels;
    if (
      !recommendations.strong &&
      !recommendations.medium &&
      !recommendations.fast &&
      !recommendations.decision
    ) {
      setRoleStatusMessage({
        kind: "error",
        text: t("settings.providers.autoMatchNone"),
      });
      return;
    }

    const patch: SettingsUpdateRequestPayload = {
      strong_model_spec: recommendations.strong,
      medium_model_spec: recommendations.medium,
      fast_model_spec: recommendations.fast,
      decision_model_spec: recommendations.decision ?? "disabled",
    };
    if (recommendations.strong) {
      setStrongSpec(recommendations.strong);
    }
    if (recommendations.medium) {
      setMediumSpec(recommendations.medium);
    }
    if (recommendations.fast) {
      setFastSpec(recommendations.fast);
    }
    setDecisionSpec(recommendations.decision ?? "disabled");

    try {
      await onSaveSettings(patch);
      setRoleStatusMessage({
        kind: "success",
        text: t("settings.providers.autoMatchApplied"),
      });
    } catch (error) {
      setRoleStatusMessage({
        kind: "error",
        text:
          error instanceof Error && error.message
            ? error.message
            : t("settings.models.saveFailed"),
      });
    }
  };

  const handleSaveRoleModels = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setRoleStatusMessage(null);

    const patch: SettingsUpdateRequestPayload = {
      strong_model_spec: strongSpec.trim() ? strongSpec.trim() : null,
      medium_model_spec: mediumSpec.trim() ? mediumSpec.trim() : null,
      fast_model_spec: fastSpec.trim() ? fastSpec.trim() : null,
      decision_model_spec: decisionSpec.trim()
        ? decisionSpec.trim()
        : "disabled",
      utility_model_spec: utilitySpec.trim() ? utilitySpec.trim() : null,
      agent_model: agentModel.trim() ? agentModel.trim() : null,
      agent_auto_routing: agentAutoRouting,
      openrouter_reasoning_enabled: openrouterReasoningEnabled,
    };

    try {
      const result = await onSaveSettings(patch);
      setRoleStatusMessage({
        kind: "success",
        text: result.hot_reload.requires_session_restart_for_models
          ? t("settings.models.savedRestartNote")
          : result.hot_reload.models_applied_live
            ? t("settings.models.savedLiveMsg")
            : t("settings.models.savedMsg"),
      });
    } catch (error) {
      setRoleStatusMessage({
        kind: "error",
        text:
          error instanceof Error && error.message
            ? error.message
            : t("settings.models.saveFailed"),
      });
    }
  };

  const handleResetModels = async () => {
    setRoleStatusMessage(null);
    try {
      await onSaveSettings({ reset_fields: MODEL_RESET_FIELDS });
      setRoleStatusMessage({
        kind: "success",
        text: t("settings.models.resetMsg"),
      });
    } catch (error) {
      setRoleStatusMessage({
        kind: "error",
        text:
          error instanceof Error && error.message
            ? error.message
            : t("settings.models.resetFailed"),
      });
    }
  };

  const showOpenRouterReasoningToggle =
    settings.api_keys.openrouter_api_key.configured ||
    strongSpec.startsWith("openrouter:") ||
    mediumSpec.startsWith("openrouter:") ||
    fastSpec.startsWith("openrouter:");

  return (
    <div className="space-y-6">
      {/* Zone 1: API Connections (3 providers, zero model dropdowns inside key cards) */}
      <section
        aria-labelledby={`${idPrefix}-connections-heading`}
        className="space-y-4"
      >
        <div>
          <h2
            id={`${idPrefix}-connections-heading`}
            className="text-base font-semibold text-foreground"
          >
            {t("settings.providers.connectionsHeading")}
          </h2>
          <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
            {t("settings.providers.connectionsDesc")}
            {settings.dpapi_supported ? t("settings.apiKeys.dpapiNote") : ""}
          </p>
        </div>

        <div className="space-y-3">
          {providerCards.map((card) => {
            const status = settings.api_keys[card.fieldName];
            const inputId = `${idPrefix}-${card.fieldName}`;
            const baseUrlId = `${idPrefix}-openai-base-url`;
            const helpId = `${inputId}-help`;
            const isDraftVisible = visibleDraftKeys[card.fieldName];
            const isPreviewRevealed = revealedPreviews[card.fieldName];
            const draftValue = draftKeys[card.fieldName];
            const isOpenAICard = card.provider === "openai";
            const baseUrlChanged =
              isOpenAICard &&
              draftOpenAIBaseUrl.trim() !==
                (settings.values.openai_base_url ?? "");
            const isCardBusy = isSaving || busyProvider === card.provider;
            const isCardTesting = testingProvider === card.provider;
            const isCardLoadingCatalog = Boolean(
              loadingCatalogProviders[card.provider],
            );
            const catalog = catalogs[card.provider];
            const testResult = testResults[card.provider];
            const feedback = feedbackByProvider[card.provider];

            let statusBadge = (
              <Badge variant="warning" className="font-mono">
                {t("settings.apiKeys.badgeMissing")}
              </Badge>
            );
            if (status.source === "user_settings") {
              statusBadge = (
                <Badge variant="success" className="gap-1 font-mono">
                  <ShieldCheck className="h-3 w-3" aria-hidden="true" />
                  {status.storage_protection === "dpapi"
                    ? t("settings.apiKeys.badgeDpapi")
                    : t("settings.apiKeys.badgeSaved")}
                </Badge>
              );
            } else if (status.source === "env") {
              statusBadge = (
                <Badge variant="muted" className="font-mono">
                  {t("settings.apiKeys.badgeEnv")}
                </Badge>
              );
            }

            return (
              <form
                key={card.provider}
                aria-labelledby={`${inputId}-title`}
                onSubmit={(event) =>
                  void handleSaveProviderConnection(event, card)
                }
                className="rounded-lg border border-border bg-card/65 p-4 space-y-3"
              >
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div className="min-w-0 space-y-0.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <KeyRound
                        className="h-4 w-4 text-primary shrink-0"
                        aria-hidden="true"
                      />
                      <h3
                        id={`${inputId}-title`}
                        className="text-sm font-semibold text-foreground"
                      >
                        {card.title}
                      </h3>
                      {statusBadge}
                      {status.masked_preview ? (
                        <span className="inline-flex items-center gap-1 rounded bg-muted px-1.5 py-0.5 font-mono text-[11px] text-muted-foreground">
                          <span>
                            {isPreviewRevealed
                              ? status.masked_preview
                              : t("settings.apiKeys.maskedHidden")}
                          </span>
                          <button
                            type="button"
                            aria-label={
                              isPreviewRevealed
                                ? t("settings.apiKeys.hidePreviewAria", {
                                    provider: card.title,
                                  })
                                : t("settings.apiKeys.revealPreviewAria", {
                                    provider: card.title,
                                  })
                            }
                            aria-pressed={isPreviewRevealed}
                            onClick={() =>
                              setRevealedPreviews((previous) => ({
                                ...previous,
                                [card.fieldName]: !previous[card.fieldName],
                              }))
                            }
                            className="inline-flex h-4 w-4 items-center justify-center rounded hover:text-foreground cursor-pointer"
                          >
                            {isPreviewRevealed ? (
                              <EyeOff className="h-3 w-3" aria-hidden="true" />
                            ) : (
                              <Eye className="h-3 w-3" aria-hidden="true" />
                            )}
                          </button>
                        </span>
                      ) : null}
                      {isCardLoadingCatalog ? (
                        <Badge variant="muted" className="gap-1 font-mono">
                          <Loader2
                            className="h-2.5 w-2.5 animate-spin"
                            aria-hidden="true"
                          />
                          {t("settings.apiKeys.loadingModels")}
                        </Badge>
                      ) : catalog?.ok ? (
                        <Badge variant="success" className="font-mono">
                          {t("settings.apiKeys.connectedModels", {
                            count: catalog.models_count,
                          })}
                        </Badge>
                      ) : catalog && status.configured ? (
                        <Badge variant="warning" className="font-mono">
                          {t("settings.apiKeys.catalogFailed")}
                        </Badge>
                      ) : null}
                    </div>
                    <p id={helpId} className="text-xs text-muted-foreground">
                      {card.description}
                    </p>
                  </div>
                  <span className="font-mono text-[11px] text-muted-foreground">
                    {card.keyPortalHint}
                  </span>
                </div>

                {isOpenAICard ? (
                  <div className="space-y-1.5">
                    <label
                      htmlFor={baseUrlId}
                      className="block text-xs font-medium text-foreground"
                    >
                      {t("settings.apiKeys.baseUrlLabel")}
                    </label>
                    <input
                      id={baseUrlId}
                      name="openai_base_url"
                      type="text"
                      value={draftOpenAIBaseUrl}
                      onChange={(changeEvent) => {
                        setDraftOpenAIBaseUrl(changeEvent.target.value);
                        if (feedback) {
                          setFeedbackByProvider((previous) => ({
                            ...previous,
                            [card.provider]: undefined,
                          }));
                        }
                      }}
                      autoComplete="off"
                      autoCorrect="off"
                      autoCapitalize="none"
                      spellCheck={false}
                      placeholder={t("settings.apiKeys.baseUrlPlaceholder")}
                      className="w-full rounded-md border border-border bg-input px-3 py-2 font-mono text-xs text-foreground placeholder:text-muted-foreground/70 focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-primary"
                    />
                    {settings.presets.openai_base_urls &&
                    settings.presets.openai_base_urls.length > 0 ? (
                      <div className="flex flex-wrap gap-1.5">
                        {settings.presets.openai_base_urls.map((preset) => {
                          const isActive =
                            draftOpenAIBaseUrl.trim().replace(/\/+$/, "") ===
                            preset.url;
                          return (
                            <button
                              key={preset.url}
                              type="button"
                              onClick={() => setDraftOpenAIBaseUrl(preset.url)}
                              className={cn(
                                "rounded border px-2 py-0.5 text-[11px] cursor-pointer",
                                isActive
                                  ? "border-primary/70 bg-primary/15 text-primary"
                                  : "border-border bg-muted/40 text-muted-foreground hover:text-foreground",
                              )}
                            >
                              {preset.label}
                            </button>
                          );
                        })}
                      </div>
                    ) : null}
                  </div>
                ) : null}

                <div className="space-y-1.5">
                  <label
                    htmlFor={inputId}
                    className="block text-xs font-medium text-foreground"
                  >
                    {status.configured
                      ? t("settings.apiKeys.updateLabel")
                      : t("settings.apiKeys.enterLabel")}
                  </label>
                  <div className="flex items-center gap-2">
                    <input
                      id={inputId}
                      name={card.fieldName}
                      type={isDraftVisible ? "text" : "password"}
                      value={draftValue}
                      onChange={(changeEvent) => {
                        const nextValue = changeEvent.target.value;
                        setDraftKeys((previous) => ({
                          ...previous,
                          [card.fieldName]: nextValue,
                        }));
                        if (feedback) {
                          setFeedbackByProvider((previous) => ({
                            ...previous,
                            [card.provider]: undefined,
                          }));
                        }
                      }}
                      autoComplete="off"
                      autoCorrect="off"
                      autoCapitalize="none"
                      spellCheck={false}
                      aria-describedby={helpId}
                      placeholder={card.placeholder}
                      className="flex-1 min-w-0 rounded-md border border-border bg-input px-3 py-2 font-mono text-xs text-foreground placeholder:text-muted-foreground/70 focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-primary"
                    />
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon"
                      aria-label={
                        isDraftVisible
                          ? t("settings.apiKeys.hideKeyAria", {
                              provider: card.title,
                            })
                          : t("settings.apiKeys.showKeyAria", {
                              provider: card.title,
                            })
                      }
                      aria-pressed={isDraftVisible}
                      onClick={() =>
                        setVisibleDraftKeys((previous) => ({
                          ...previous,
                          [card.fieldName]: !previous[card.fieldName],
                        }))
                      }
                      className="h-9 w-9 shrink-0"
                    >
                      {isDraftVisible ? (
                        <EyeOff className="h-4 w-4" aria-hidden="true" />
                      ) : (
                        <Eye className="h-4 w-4" aria-hidden="true" />
                      )}
                    </Button>
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <Button
                    type="submit"
                    variant="primary"
                    size="sm"
                    disabled={
                      isCardBusy || (!draftValue.trim() && !baseUrlChanged)
                    }
                  >
                    {busyProvider === card.provider ? (
                      <Loader2
                        className="h-3.5 w-3.5 animate-spin"
                        aria-hidden="true"
                      />
                    ) : null}
                    {isOpenAICard
                      ? t("settings.apiKeys.saveEndpoint")
                      : t("settings.apiKeys.save")}
                  </Button>

                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    disabled={
                      isCardTesting ||
                      (!draftValue.trim() && !status.configured)
                    }
                    onClick={() => void handleTestProviderKey(card)}
                  >
                    {isCardTesting ? (
                      <Loader2
                        className="h-3.5 w-3.5 animate-spin"
                        aria-hidden="true"
                      />
                    ) : (
                      <PlugZap className="h-3.5 w-3.5" aria-hidden="true" />
                    )}
                    {t("settings.apiKeys.test")}
                  </Button>

                  {status.configured ? (
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      disabled={isCardLoadingCatalog}
                      onClick={() => void handleRefreshSingleCatalog(card)}
                    >
                      <RefreshCw
                        className={cn(
                          "h-3.5 w-3.5",
                          isCardLoadingCatalog && "animate-spin",
                        )}
                        aria-hidden="true"
                      />
                      {t("settings.apiKeys.refreshModels")}
                    </Button>
                  ) : null}

                  {status.source === "user_settings" ? (
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      disabled={isCardBusy}
                      onClick={() => void handleClearProviderKey(card)}
                      className="text-muted-foreground hover:text-destructive"
                    >
                      <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                      {t("settings.apiKeys.clearSaved")}
                    </Button>
                  ) : null}
                </div>

                {feedback ? (
                  <div
                    role={feedback.kind === "error" ? "alert" : "status"}
                    className={
                      feedback.kind === "error"
                        ? "rounded-md border border-destructive/40 bg-destructive/12 px-2.5 py-1.5 text-xs text-destructive"
                        : "rounded-md border border-success/40 bg-success/10 px-2.5 py-1.5 text-xs text-success"
                    }
                  >
                    {feedback.text}
                  </div>
                ) : null}

                {testResult ? (
                  <div
                    role={testResult.ok ? "status" : "alert"}
                    className={
                      testResult.ok
                        ? "flex items-center gap-2 rounded-md border border-success/40 bg-success/10 px-2.5 py-1.5 text-xs text-success"
                        : "flex items-center gap-2 rounded-md border border-destructive/40 bg-destructive/12 px-2.5 py-1.5 text-xs text-destructive"
                    }
                  >
                    {testResult.ok ? (
                      <CheckCircle2
                        className="h-3.5 w-3.5 shrink-0"
                        aria-hidden="true"
                      />
                    ) : (
                      <XCircle
                        className="h-3.5 w-3.5 shrink-0"
                        aria-hidden="true"
                      />
                    )}
                    <span className="min-w-0 flex-1 break-words">
                      {testResult.detail}
                      {testResult.latency_seconds > 0
                        ? ` (${Math.round(testResult.latency_seconds * 1000)} ms)`
                        : ""}
                    </span>
                  </div>
                ) : null}
              </form>
            );
          })}
        </div>

        <div className="rounded-md border border-border/70 bg-sidebar/70 px-3 py-2 text-[11px] text-muted-foreground">
          {t("settings.apiKeys.configPathLabel")}{" "}
          <span className="font-mono break-all text-foreground/85">
            {settings.settings_path}
          </span>
        </div>
      </section>

      <div className="border-t border-border" />

      {/* Zone 2: Role Model Assignment (clearly separated below API Connections) */}
      <form
        aria-labelledby={`${idPrefix}-roles-heading`}
        onSubmit={(event) => void handleSaveRoleModels(event)}
        className="space-y-4"
      >
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div>
            <h2
              id={`${idPrefix}-roles-heading`}
              className="text-base font-semibold text-foreground"
            >
              {t("settings.providers.rolesHeading")}
            </h2>
            <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
              {t("settings.providers.rolesDesc")}
            </p>
          </div>
          <Button
            type="button"
            variant="secondary"
            size="sm"
            disabled={isSaving || !settings.has_any_llm_key}
            onClick={() => void handleAutoMatchRoles()}
          >
            <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
            {t("settings.providers.autoMatch")}
          </Button>
        </div>

        {activeSessionRunning ? (
          <div
            role="status"
            className="flex items-start gap-2 rounded-md border border-primary/35 bg-primary/10 px-3 py-2 text-xs text-foreground"
          >
            <Info
              className="mt-0.5 h-3.5 w-3.5 shrink-0 text-primary"
              aria-hidden="true"
            />
            <span>{t("settings.models.activeSessionNotice")}</span>
          </div>
        ) : null}

        <div className="rounded-lg border border-border bg-card/65 p-4 space-y-4">
          <div className="space-y-1.5">
            <label
              htmlFor={`${idPrefix}-high`}
              className="block text-xs font-medium text-foreground"
            >
              {t("settings.providers.highLabel")}
            </label>
            <ModelPickerCombobox
              id={`${idPrefix}-high`}
              ariaLabel={t("settings.providers.highLabel")}
              value={strongSpec}
              onChange={setStrongSpec}
              models={chatGenerationModels}
              providerLabels={providerLabels}
              recommendedSpec={recommendedModels.strong}
              defaultVisionOnly={true}
            />
          </div>

          <div className="space-y-1.5">
            <label
              htmlFor={`${idPrefix}-mid`}
              className="block text-xs font-medium text-foreground"
            >
              {t("settings.providers.midLabel")}
            </label>
            <ModelPickerCombobox
              id={`${idPrefix}-mid`}
              ariaLabel={t("settings.providers.midLabel")}
              value={mediumSpec}
              onChange={setMediumSpec}
              models={chatGenerationModels}
              providerLabels={providerLabels}
              recommendedSpec={recommendedModels.medium}
              defaultVisionOnly={true}
            />
          </div>

          <div className="space-y-1.5">
            <label
              htmlFor={`${idPrefix}-low`}
              className="block text-xs font-medium text-foreground"
            >
              {t("settings.providers.lowLabel")}
            </label>
            <ModelPickerCombobox
              id={`${idPrefix}-low`}
              ariaLabel={t("settings.providers.lowLabel")}
              value={fastSpec}
              onChange={setFastSpec}
              models={chatGenerationModels}
              providerLabels={providerLabels}
              recommendedSpec={recommendedModels.fast}
              defaultVisionOnly={true}
            />
          </div>

          <div className="space-y-1.5">
            <label
              htmlFor={`${idPrefix}-decision`}
              className="block text-xs font-medium text-foreground"
            >
              {t("settings.providers.decisionLabel")}
            </label>
            <ModelPickerCombobox
              id={`${idPrefix}-decision`}
              ariaLabel={t("settings.providers.decisionLabel")}
              value={decisionSpec}
              onChange={setDecisionSpec}
              models={decisionSpecialistModels}
              providerLabels={providerLabels}
              recommendedSpec={recommendedModels.decision}
              defaultVisionOnly={false}
              allowCustomInput={false}
              emptyHint={t("settings.providers.decisionEmptyHint")}
              specialOption={{
                value: "disabled",
                label: t("settings.providers.decisionDisabledLabel"),
                hint: t("settings.providers.decisionDisabledHint"),
              }}
            />
          </div>

          <div className="rounded-md border border-border/80 bg-background/50 px-3 py-2.5">
            <label className="inline-flex select-none items-start gap-2.5 text-xs text-foreground cursor-pointer">
              <input
                type="checkbox"
                checked={agentAutoRouting}
                onChange={(changeEvent) =>
                  setAgentAutoRouting(changeEvent.target.checked)
                }
                className="mt-0.5 h-3.5 w-3.5 rounded border-border"
              />
              <span className="space-y-0.5">
                <span className="block font-medium">
                  {t("settings.models.agentAutoRoutingLabel")}
                </span>
                <span className="block text-[11px] leading-relaxed text-muted-foreground">
                  {t("settings.models.agentAutoRoutingDesc")}
                </span>
              </span>
            </label>
          </div>

          <Collapsible
            open={advancedOpen}
            onOpenChange={setAdvancedOpen}
            className="rounded-md border border-border/80 bg-background/50"
          >
            <CollapsibleTrigger asChild>
              <button
                type="button"
                className="flex w-full select-none items-center justify-between gap-2 px-3 py-2 text-xs font-medium text-muted-foreground hover:text-foreground focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-primary cursor-pointer"
              >
                <span>{t("settings.models.advancedToggle")}</span>
                <ChevronDown
                  className={cn(
                    "h-3.5 w-3.5 transition-transform duration-150",
                    advancedOpen && "rotate-180",
                  )}
                  aria-hidden="true"
                />
              </button>
            </CollapsibleTrigger>

            <CollapsibleContent className="space-y-3 border-t border-border/70 px-3 py-3">
              <div className="space-y-1.5">
                <label
                  htmlFor={`${idPrefix}-utility`}
                  className="block text-xs text-muted-foreground"
                >
                  {t("settings.providers.utilityLabel")}
                </label>
                <ModelPickerCombobox
                  id={`${idPrefix}-utility`}
                  ariaLabel={t("settings.providers.utilityLabel")}
                  value={utilitySpec}
                  onChange={setUtilitySpec}
                  models={chatGenerationModels}
                  providerLabels={providerLabels}
                  defaultVisionOnly={true}
                  specialOption={{
                    value: "",
                    label: t("settings.providers.followMidLabel"),
                    hint: t("settings.providers.followMidHint"),
                  }}
                />
              </div>

              <div className="space-y-1.5">
                <label
                  htmlFor={`${idPrefix}-agent`}
                  className="block text-xs text-muted-foreground"
                >
                  {t("settings.providers.agentLabel")}
                </label>
                <ModelPickerCombobox
                  id={`${idPrefix}-agent`}
                  ariaLabel={t("settings.providers.agentLabel")}
                  value={agentModel}
                  onChange={setAgentModel}
                  models={chatGenerationModels}
                  providerLabels={providerLabels}
                  defaultVisionOnly={false}
                  specialOption={{
                    value: "",
                    label: t("settings.providers.followMidLabel"),
                    hint: t("settings.providers.followMidHint"),
                  }}
                />
              </div>

              {showOpenRouterReasoningToggle ? (
                <label className="inline-flex select-none items-center gap-2 text-xs text-foreground cursor-pointer">
                  <input
                    type="checkbox"
                    checked={openrouterReasoningEnabled}
                    onChange={(changeEvent) =>
                      setOpenrouterReasoningEnabled(changeEvent.target.checked)
                    }
                    className="h-3.5 w-3.5 rounded border-border"
                  />
                  {t("settings.models.openrouterReasoning")}
                </label>
              ) : null}
            </CollapsibleContent>
          </Collapsible>
        </div>

        {roleStatusMessage ? (
          <div
            role={roleStatusMessage.kind === "error" ? "alert" : "status"}
            className={
              roleStatusMessage.kind === "error"
                ? "rounded-md border border-destructive/40 bg-destructive/12 px-3 py-2 text-xs text-destructive"
                : "rounded-md border border-success/40 bg-success/10 px-3 py-2 text-xs text-success"
            }
          >
            {roleStatusMessage.text}
          </div>
        ) : null}

        <div className="flex flex-wrap items-center gap-2">
          <Button type="submit" variant="primary" size="md" disabled={isSaving}>
            {isSaving ? (
              <Loader2
                className="h-3.5 w-3.5 animate-spin"
                aria-hidden="true"
              />
            ) : null}
            {t("settings.models.save")}
          </Button>
          <Button
            type="button"
            variant="ghost"
            size="md"
            disabled={isSaving}
            onClick={() => void handleResetModels()}
            className="text-muted-foreground hover:text-foreground"
          >
            <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
            {t("settings.models.reset")}
          </Button>
        </div>
      </form>
    </div>
  );
}
