import {
  CheckCircle2,
  Eye,
  EyeOff,
  KeyRound,
  Loader2,
  PlugZap,
  RefreshCw,
  ShieldCheck,
  Trash2,
  XCircle,
} from "lucide-react";
import type { FormEvent } from "react";
import { useI18n } from "../../../i18n";
import { cn } from "../../../lib/cn";
import type {
  ApiKeyStatusPayload,
  OpenAIBaseUrlPresetPayload,
  ProviderCatalogPayload,
  TestApiKeyResponsePayload,
} from "../../../types/events";
import { Badge } from "../../ui/badge";
import { Button } from "../../ui/button";
import type { ProviderCardSpec } from "./constants";

export interface ProviderConnectionCardProps {
  card: ProviderCardSpec;
  idPrefix: string;
  status: ApiKeyStatusPayload;
  draftValue: string;
  draftOpenAIBaseUrl: string;
  existingOpenAIBaseUrl: string;
  openAIBaseUrlPresets?: OpenAIBaseUrlPresetPayload[];
  isDraftVisible: boolean;
  isPreviewRevealed: boolean;
  isCardBusy: boolean;
  isCardTesting: boolean;
  isCardLoadingCatalog: boolean;
  isBusyOnThisProvider: boolean;
  catalog?: ProviderCatalogPayload;
  testResult?: TestApiKeyResponsePayload;
  feedback?: { kind: "success" | "error"; text: string };
  onDraftValueChange: (value: string) => void;
  onDraftOpenAIBaseUrlChange: (value: string) => void;
  onToggleDraftVisible: () => void;
  onTogglePreviewRevealed: () => void;
  onSubmit: (event: FormEvent<HTMLFormElement>) => void;
  onTest: () => void;
  onRefreshCatalog: () => void;
  onClearSaved: () => void;
}

export function ProviderConnectionCard({
  card,
  idPrefix,
  status,
  draftValue,
  draftOpenAIBaseUrl,
  existingOpenAIBaseUrl,
  openAIBaseUrlPresets,
  isDraftVisible,
  isPreviewRevealed,
  isCardBusy,
  isCardTesting,
  isCardLoadingCatalog,
  isBusyOnThisProvider,
  catalog,
  testResult,
  feedback,
  onDraftValueChange,
  onDraftOpenAIBaseUrlChange,
  onToggleDraftVisible,
  onTogglePreviewRevealed,
  onSubmit,
  onTest,
  onRefreshCatalog,
  onClearSaved,
}: ProviderConnectionCardProps) {
  const { t } = useI18n();
  const inputId = `${idPrefix}-${card.fieldName}`;
  const baseUrlId = `${idPrefix}-openai-base-url`;
  const helpId = `${inputId}-help`;
  const isOpenAICard = card.provider === "openai";
  const baseUrlChanged =
    isOpenAICard && draftOpenAIBaseUrl.trim() !== existingOpenAIBaseUrl;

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
      aria-labelledby={`${inputId}-title`}
      onSubmit={onSubmit}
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
                  onClick={onTogglePreviewRevealed}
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
            onChange={(changeEvent) =>
              onDraftOpenAIBaseUrlChange(changeEvent.target.value)
            }
            autoComplete="off"
            autoCorrect="off"
            autoCapitalize="none"
            spellCheck={false}
            placeholder={t("settings.apiKeys.baseUrlPlaceholder")}
            className="w-full rounded-md border border-border bg-input px-3 py-2 font-mono text-xs text-foreground placeholder:text-muted-foreground/70 focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-primary"
          />
          {openAIBaseUrlPresets && openAIBaseUrlPresets.length > 0 ? (
            <div className="flex flex-wrap gap-1.5">
              {openAIBaseUrlPresets.map((preset) => {
                const isActive =
                  draftOpenAIBaseUrl.trim().replace(/\/+$/, "") === preset.url;
                return (
                  <button
                    key={preset.url}
                    type="button"
                    onClick={() => onDraftOpenAIBaseUrlChange(preset.url)}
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
            onChange={(changeEvent) =>
              onDraftValueChange(changeEvent.target.value)
            }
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
            onClick={onToggleDraftVisible}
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
          disabled={isCardBusy || (!draftValue.trim() && !baseUrlChanged)}
        >
          {isBusyOnThisProvider ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
          ) : null}
          {isOpenAICard
            ? t("settings.apiKeys.saveEndpoint")
            : t("settings.apiKeys.save")}
        </Button>

        <Button
          type="button"
          variant="secondary"
          size="sm"
          disabled={isCardTesting || (!draftValue.trim() && !status.configured)}
          onClick={onTest}
        >
          {isCardTesting ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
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
            onClick={onRefreshCatalog}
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
            onClick={onClearSaved}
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
            <XCircle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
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
}
