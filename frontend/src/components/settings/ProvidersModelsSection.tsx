import {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useState,
  type FormEvent,
} from "react";
import { useI18n } from "../../i18n";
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
import {
  EMPTY_RECOMMENDED,
  isProviderConfigured,
  MODEL_RESET_FIELDS,
  PROVIDER_ORDER,
  type ProviderCardSpec,
} from "./providers-models/constants";
import { ProviderConnectionCard } from "./providers-models/ProviderConnectionCard";
import { RoleModelsAssignmentForm } from "./providers-models/RoleModelsAssignmentForm";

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

  // Bottom zone state (3-role model assignment + entrance router toggle)
  const [strongSpec, setStrongSpec] = useState<string>(
    settings.values.strong_model_spec ?? settings.resolved_models?.strong.spec ?? "",
  );
  const [mediumSpec, setMediumSpec] = useState<string>(
    settings.values.medium_model_spec ?? settings.resolved_models?.medium.spec ?? "",
  );
  const [decisionSpec, setDecisionSpec] = useState<string>(
    settings.values.decision_model_spec ??
      (settings.resolved_models?.decision.disabled
        ? "disabled"
        : (settings.resolved_models?.decision.spec ?? "disabled")),
  );
  const [agentAutoRouting, setAgentAutoRouting] = useState<boolean>(
    settings.values.agent_auto_routing ?? true,
  );
  const [openrouterReasoningEnabled, setOpenrouterReasoningEnabled] =
    useState<boolean>(settings.values.openrouter_reasoning_enabled);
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
    setDecisionSpec(
      settings.values.decision_model_spec ??
        (settings.resolved_models?.decision.disabled
          ? "disabled"
          : (settings.resolved_models?.decision.spec ?? "disabled")),
    );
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
              | "decision_model_spec";
            role: "strong" | "medium" | "decision";
          }> = [
            { field: "strong_model_spec", role: "strong" },
            { field: "medium_model_spec", role: "medium" },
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

          if (autoPatch.medium_model_spec) {
            autoPatch.fast_model_spec = autoPatch.medium_model_spec;
            autoPatch.utility_model_spec = null;
            autoPatch.agent_model = null;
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
      fast_model_spec: recommendations.medium,
      utility_model_spec: null,
      agent_model: null,
      decision_model_spec: recommendations.decision ?? "disabled",
    };
    if (recommendations.strong) {
      setStrongSpec(recommendations.strong);
    }
    if (recommendations.medium) {
      setMediumSpec(recommendations.medium);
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

    const normalizedMediumSpec = mediumSpec.trim() ? mediumSpec.trim() : null;
    const patch: SettingsUpdateRequestPayload = {
      strong_model_spec: strongSpec.trim() ? strongSpec.trim() : null,
      medium_model_spec: normalizedMediumSpec,
      fast_model_spec: normalizedMediumSpec,
      decision_model_spec: decisionSpec.trim()
        ? decisionSpec.trim()
        : "disabled",
      utility_model_spec: null,
      agent_model: null,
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
    mediumSpec.startsWith("openrouter:");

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
            const feedback = feedbackByProvider[card.provider];
            return (
              <ProviderConnectionCard
                key={card.provider}
                card={card}
                idPrefix={idPrefix}
                status={settings.api_keys[card.fieldName]}
                draftValue={draftKeys[card.fieldName]}
                draftOpenAIBaseUrl={draftOpenAIBaseUrl}
                existingOpenAIBaseUrl={settings.values.openai_base_url ?? ""}
                openAIBaseUrlPresets={settings.presets.openai_base_urls}
                isDraftVisible={visibleDraftKeys[card.fieldName]}
                isPreviewRevealed={revealedPreviews[card.fieldName]}
                isCardBusy={isSaving || busyProvider === card.provider}
                isCardTesting={testingProvider === card.provider}
                isCardLoadingCatalog={Boolean(
                  loadingCatalogProviders[card.provider],
                )}
                isBusyOnThisProvider={busyProvider === card.provider}
                catalog={catalogs[card.provider]}
                testResult={testResults[card.provider]}
                feedback={feedback}
                onDraftValueChange={(nextValue) => {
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
                onDraftOpenAIBaseUrlChange={(nextValue) => {
                  setDraftOpenAIBaseUrl(nextValue);
                  if (feedback) {
                    setFeedbackByProvider((previous) => ({
                      ...previous,
                      [card.provider]: undefined,
                    }));
                  }
                }}
                onToggleDraftVisible={() =>
                  setVisibleDraftKeys((previous) => ({
                    ...previous,
                    [card.fieldName]: !previous[card.fieldName],
                  }))
                }
                onTogglePreviewRevealed={() =>
                  setRevealedPreviews((previous) => ({
                    ...previous,
                    [card.fieldName]: !previous[card.fieldName],
                  }))
                }
                onSubmit={(event) =>
                  void handleSaveProviderConnection(event, card)
                }
                onTest={() => void handleTestProviderKey(card)}
                onRefreshCatalog={() => void handleRefreshSingleCatalog(card)}
                onClearSaved={() => void handleClearProviderKey(card)}
              />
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
      <RoleModelsAssignmentForm
        idPrefix={idPrefix}
        hasAnyLlmKey={settings.has_any_llm_key}
        activeSessionRunning={activeSessionRunning}
        isSaving={isSaving}
        strongSpec={strongSpec}
        mediumSpec={mediumSpec}
        decisionSpec={decisionSpec}
        agentAutoRouting={agentAutoRouting}
        openrouterReasoningEnabled={openrouterReasoningEnabled}
        showOpenRouterReasoningToggle={showOpenRouterReasoningToggle}
        chatGenerationModels={chatGenerationModels}
        decisionSpecialistModels={decisionSpecialistModels}
        providerLabels={providerLabels}
        recommendedModels={recommendedModels}
        roleStatusMessage={roleStatusMessage}
        onStrongSpecChange={setStrongSpec}
        onMediumSpecChange={setMediumSpec}
        onDecisionSpecChange={setDecisionSpec}
        onAgentAutoRoutingChange={setAgentAutoRouting}
        onOpenrouterReasoningEnabledChange={setOpenrouterReasoningEnabled}
        onAutoMatch={() => void handleAutoMatchRoles()}
        onSubmit={(event) => void handleSaveRoleModels(event)}
        onReset={() => void handleResetModels()}
      />
    </div>
  );
}
