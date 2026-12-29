import { Info, Loader2, RotateCcw, Sparkles } from "lucide-react";
import type { FormEvent } from "react";
import { useI18n } from "../../../i18n";
import type {
  ApiKeyProvider,
  DiscoveredModelPayload,
  RecommendedRoleModelsPayload,
} from "../../../types/events";
import { Button } from "../../ui/button";
import { ModelPickerCombobox } from "../ModelPickerCombobox";

export interface RoleModelsAssignmentFormProps {
  idPrefix: string;
  hasAnyLlmKey: boolean;
  activeSessionRunning: boolean;
  isSaving: boolean;
  strongSpec: string;
  mediumSpec: string;
  decisionSpec: string;
  agentAutoRouting: boolean;
  openrouterReasoningEnabled: boolean;
  showOpenRouterReasoningToggle: boolean;
  chatGenerationModels: DiscoveredModelPayload[];
  decisionSpecialistModels: DiscoveredModelPayload[];
  providerLabels: Record<ApiKeyProvider, string>;
  recommendedModels: RecommendedRoleModelsPayload;
  roleStatusMessage: { kind: "success" | "error"; text: string } | null;
  onStrongSpecChange: (value: string) => void;
  onMediumSpecChange: (value: string) => void;
  onDecisionSpecChange: (value: string) => void;
  onAgentAutoRoutingChange: (value: boolean) => void;
  onOpenrouterReasoningEnabledChange: (value: boolean) => void;
  onAutoMatch: () => void;
  onSubmit: (event: FormEvent<HTMLFormElement>) => void;
  onReset: () => void;
}

export function RoleModelsAssignmentForm({
  idPrefix,
  hasAnyLlmKey,
  activeSessionRunning,
  isSaving,
  strongSpec,
  mediumSpec,
  decisionSpec,
  agentAutoRouting,
  openrouterReasoningEnabled,
  showOpenRouterReasoningToggle,
  chatGenerationModels,
  decisionSpecialistModels,
  providerLabels,
  recommendedModels,
  roleStatusMessage,
  onStrongSpecChange,
  onMediumSpecChange,
  onDecisionSpecChange,
  onAgentAutoRoutingChange,
  onOpenrouterReasoningEnabledChange,
  onAutoMatch,
  onSubmit,
  onReset,
}: RoleModelsAssignmentFormProps) {
  const { t } = useI18n();

  return (
    <form
      aria-labelledby={`${idPrefix}-roles-heading`}
      onSubmit={onSubmit}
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
          disabled={isSaving || !hasAnyLlmKey}
          onClick={onAutoMatch}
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
            htmlFor={`${idPrefix}-deep`}
            className="block text-xs font-medium text-foreground"
          >
            {t("settings.providers.deepLabel")}
          </label>
          <ModelPickerCombobox
            id={`${idPrefix}-deep`}
            ariaLabel={t("settings.providers.deepLabel")}
            value={strongSpec}
            onChange={onStrongSpecChange}
            models={chatGenerationModels}
            providerLabels={providerLabels}
            recommendedSpec={recommendedModels.strong}
            defaultVisionOnly={true}
          />
        </div>

        <div className="space-y-1.5">
          <label
            htmlFor={`${idPrefix}-light`}
            className="block text-xs font-medium text-foreground"
          >
            {t("settings.providers.lightLabel")}
          </label>
          <ModelPickerCombobox
            id={`${idPrefix}-light`}
            ariaLabel={t("settings.providers.lightLabel")}
            value={mediumSpec}
            onChange={onMediumSpecChange}
            models={chatGenerationModels}
            providerLabels={providerLabels}
            recommendedSpec={recommendedModels.medium}
            defaultVisionOnly={true}
          />
        </div>

        <div className="space-y-1.5">
          <label
            htmlFor={`${idPrefix}-router`}
            className="block text-xs font-medium text-foreground"
          >
            {t("settings.providers.routerLabel")}
          </label>
          <ModelPickerCombobox
            id={`${idPrefix}-router`}
            ariaLabel={t("settings.providers.routerLabel")}
            value={decisionSpec}
            onChange={onDecisionSpecChange}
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
                onAgentAutoRoutingChange(changeEvent.target.checked)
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

        {showOpenRouterReasoningToggle ? (
          <label className="inline-flex select-none items-center gap-2 text-xs text-foreground cursor-pointer">
            <input
              type="checkbox"
              checked={openrouterReasoningEnabled}
              onChange={(changeEvent) =>
                onOpenrouterReasoningEnabledChange(changeEvent.target.checked)
              }
              className="h-3.5 w-3.5 rounded border-border"
            />
            {t("settings.models.openrouterReasoning")}
          </label>
        ) : null}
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
            <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
          ) : null}
          {t("settings.models.save")}
        </Button>
        <Button
          type="button"
          variant="ghost"
          size="md"
          disabled={isSaving}
          onClick={onReset}
          className="text-muted-foreground hover:text-foreground"
        >
          <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
          {t("settings.models.reset")}
        </Button>
      </div>
    </form>
  );
}
