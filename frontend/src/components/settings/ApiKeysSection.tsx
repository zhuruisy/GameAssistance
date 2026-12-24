import {
  CheckCircle2,
  Eye,
  EyeOff,
  KeyRound,
  Loader2,
  PlugZap,
  ShieldCheck,
  Trash2,
  XCircle,
} from "lucide-react";
import { useId, useMemo, useState, type FormEvent } from "react";
import { useI18n } from "../../i18n";
import type {
  ApiKeyProvider,
  AppSettingsViewPayload,
  SecretFieldName,
  SettingsUpdateRequestPayload,
  SettingsUpdateResponsePayload,
  TestApiKeyRequestPayload,
  TestApiKeyResponsePayload,
} from "../../types/events";
import { Badge } from "../ui/badge";
import { Button } from "../ui/button";

interface ProviderCardSpec {
  readonly provider: ApiKeyProvider;
  readonly fieldName: SecretFieldName;
  readonly title: string;
  readonly description: string;
  readonly placeholder: string;
  readonly keyPortalHint: string;
}

export interface ApiKeysSectionProps {
  settings: AppSettingsViewPayload;
  isSaving: boolean;
  onSaveSettings: (
    patch: SettingsUpdateRequestPayload,
  ) => Promise<SettingsUpdateResponsePayload>;
  onTestApiKey: (
    payload: TestApiKeyRequestPayload,
  ) => Promise<TestApiKeyResponsePayload>;
}

export function ApiKeysSection({
  settings,
  isSaving,
  onSaveSettings,
  onTestApiKey,
}: ApiKeysSectionProps) {
  const { t } = useI18n();
  const idPrefix = useId();

  const providerCards = useMemo<readonly ProviderCardSpec[]>(
    () => [
      {
        provider: "gemini",
        fieldName: "gemini_api_key",
        title: "Google Gemini",
        description: t("settings.apiKeys.geminiDesc"),
        placeholder: t("settings.apiKeys.geminiPlaceholder"),
        keyPortalHint: "aistudio.google.com/apikey",
      },
      {
        provider: "openrouter",
        fieldName: "openrouter_api_key",
        title: "OpenRouter",
        description: t("settings.apiKeys.openrouterDesc"),
        placeholder: t("settings.apiKeys.openrouterPlaceholder"),
        keyPortalHint: "openrouter.ai/keys",
      },
      {
        provider: "openai",
        fieldName: "openai_api_key",
        title: "OpenAI",
        description: t("settings.apiKeys.openaiDesc"),
        placeholder: t("settings.apiKeys.openaiPlaceholder"),
        keyPortalHint: "platform.openai.com/api-keys",
      },
    ],
    [t],
  );

  const [draftKeys, setDraftKeys] = useState<Record<SecretFieldName, string>>({
    gemini_api_key: "",
    openrouter_api_key: "",
    openai_api_key: "",
  });
  const [visibleKeys, setVisibleKeys] = useState<
    Record<SecretFieldName, boolean>
  >({
    gemini_api_key: false,
    openrouter_api_key: false,
    openai_api_key: false,
  });
  const [busyProvider, setBusyProvider] = useState<ApiKeyProvider | null>(null);
  const [testingProvider, setTestingProvider] =
    useState<ApiKeyProvider | null>(null);
  const [testResults, setTestResults] = useState<
    Partial<Record<ApiKeyProvider, TestApiKeyResponsePayload>>
  >({});
  const [feedbackByProvider, setFeedbackByProvider] = useState<
    Partial<Record<ApiKeyProvider, { kind: "success" | "error"; text: string }>>
  >({});

  const handleSaveProviderKey = async (
    event: FormEvent<HTMLFormElement>,
    card: ProviderCardSpec,
  ) => {
    event.preventDefault();
    const trimmed = draftKeys[card.fieldName].trim();
    if (!trimmed) {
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
      await onSaveSettings({ [card.fieldName]: trimmed });
      setDraftKeys((previous) => ({ ...previous, [card.fieldName]: "" }));
      setVisibleKeys((previous) => ({ ...previous, [card.fieldName]: false }));
      setTestResults((previous) => ({ ...previous, [card.provider]: undefined }));
      setFeedbackByProvider((previous) => ({
        ...previous,
        [card.provider]: {
          kind: "success",
          text: settings.dpapi_supported
            ? t("settings.apiKeys.savedDpapi")
            : t("settings.apiKeys.savedPlain"),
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
      setTestResults((previous) => ({ ...previous, [card.provider]: undefined }));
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
    const draft = draftKeys[card.fieldName].trim();
    try {
      const result = await onTestApiKey({
        provider: card.provider,
        api_key: draft ? draft : null,
      });
      setTestResults((previous) => ({ ...previous, [card.provider]: result }));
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

  return (
    <div className="space-y-4">
      <div>
        <h2 className="text-base font-semibold text-foreground">
          {t("settings.apiKeys.title")}
        </h2>
        <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
          {t("settings.apiKeys.subtitle")}
          {settings.dpapi_supported ? t("settings.apiKeys.dpapiNote") : ""}
        </p>
      </div>

      <div className="space-y-3">
        {providerCards.map((card) => {
          const status = settings.api_keys[card.fieldName];
          const inputId = `${idPrefix}-${card.fieldName}`;
          const helpId = `${inputId}-help`;
          const isVisible = visibleKeys[card.fieldName];
          const draftValue = draftKeys[card.fieldName];
          const isCardBusy = isSaving || busyProvider === card.provider;
          const isCardTesting = testingProvider === card.provider;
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
              onSubmit={(event) => void handleSaveProviderKey(event, card)}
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
                      <span className="rounded bg-muted px-1.5 py-0.5 font-mono text-[11px] text-muted-foreground">
                        {status.masked_preview}
                      </span>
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
                    type={isVisible ? "text" : "password"}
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
                      isVisible
                        ? t("settings.apiKeys.hideKeyAria", {
                            provider: card.title,
                          })
                        : t("settings.apiKeys.showKeyAria", {
                            provider: card.title,
                          })
                    }
                    aria-pressed={isVisible}
                    onClick={() =>
                      setVisibleKeys((previous) => ({
                        ...previous,
                        [card.fieldName]: !previous[card.fieldName],
                      }))
                    }
                    className="h-9 w-9 shrink-0"
                  >
                    {isVisible ? (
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
                  disabled={isCardBusy || !draftValue.trim()}
                >
                  {busyProvider === card.provider ? (
                    <Loader2
                      className="h-3.5 w-3.5 animate-spin"
                      aria-hidden="true"
                    />
                  ) : null}
                  {t("settings.apiKeys.save")}
                </Button>

                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  disabled={
                    isCardTesting || (!draftValue.trim() && !status.configured)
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
    </div>
  );
}
