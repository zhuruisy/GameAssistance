import { ChevronDown, Info, Loader2, RotateCcw } from "lucide-react";
import { useEffect, useId, useState, type FormEvent } from "react";
import { cn } from "../../lib/cn";
import type {
  AppSettingsViewPayload,
  EngineName,
  SettingsUpdateRequestPayload,
  SettingsUpdateResponsePayload,
} from "../../types/events";
import { Button } from "../ui/button";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "../ui/collapsible";
import { RadioPills, type RadioPillOption } from "../ui/radio-pills";

const ENGINE_OPTIONS: readonly RadioPillOption<EngineName>[] = [
  { value: "gemini", label: "Gemini", hint: "推荐" },
  { value: "openrouter", label: "OpenRouter", hint: "多模型" },
  { value: "openai", label: "OpenAI", hint: "备用" },
];

const MODEL_RESET_FIELDS = [
  "engine",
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
];

export interface ModelsSectionProps {
  settings: AppSettingsViewPayload;
  activeSessionRunning: boolean;
  isSaving: boolean;
  onSaveSettings: (
    patch: SettingsUpdateRequestPayload,
  ) => Promise<SettingsUpdateResponsePayload>;
}

export function ModelsSection({
  settings,
  activeSessionRunning,
  isSaving,
  onSaveSettings,
}: ModelsSectionProps) {
  const idPrefix = useId();
  const [engine, setEngine] = useState<EngineName>(settings.values.engine);
  const [fastModel, setFastModel] = useState<string>("");
  const [mediumModel, setMediumModel] = useState<string>("");
  const [strongModel, setStrongModel] = useState<string>("");
  const [utilityModel, setUtilityModel] = useState<string>("");
  const [agentModel, setAgentModel] = useState<string>(
    settings.values.agent_model ?? "",
  );
  const [decisionModel, setDecisionModel] = useState<string>(
    settings.values.gemini_decision_model,
  );
  const [openrouterReasoningEnabled, setOpenrouterReasoningEnabled] =
    useState<boolean>(settings.values.openrouter_reasoning_enabled);
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [statusMessage, setStatusMessage] = useState<{
    kind: "success" | "error";
    text: string;
  } | null>(null);

  const syncTierFieldsForEngine = (
    targetEngine: EngineName,
    sourceSettings: AppSettingsViewPayload,
  ) => {
    if (targetEngine === "openrouter") {
      setFastModel(sourceSettings.values.openrouter_model);
      setMediumModel(sourceSettings.values.openrouter_medium_model);
      setStrongModel(sourceSettings.values.openrouter_strong_model);
      setUtilityModel(sourceSettings.values.openrouter_utility_model ?? "");
    } else if (targetEngine === "openai") {
      setFastModel(sourceSettings.values.openai_model);
      setMediumModel(sourceSettings.values.openai_medium_model ?? "");
      setStrongModel(sourceSettings.values.openai_strong_model);
      setUtilityModel("");
    } else {
      setFastModel(sourceSettings.values.gemini_model);
      setMediumModel(sourceSettings.values.gemini_medium_model);
      setStrongModel(sourceSettings.values.gemini_strong_model);
      setUtilityModel(sourceSettings.values.gemini_utility_model);
    }
  };

  useEffect(() => {
    setEngine(settings.values.engine);
    syncTierFieldsForEngine(settings.values.engine, settings);
    setAgentModel(settings.values.agent_model ?? "");
    setDecisionModel(settings.values.gemini_decision_model);
    setOpenrouterReasoningEnabled(settings.values.openrouter_reasoning_enabled);
  }, [settings]);

  const handleEngineSwitch = (nextEngine: EngineName) => {
    setEngine(nextEngine);
    syncTierFieldsForEngine(nextEngine, settings);
    setStatusMessage(null);
  };

  const presetsForEngine = settings.presets.llm_models[engine] ?? {};

  const handleSaveModels = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setStatusMessage(null);

    const patch: SettingsUpdateRequestPayload = {
      engine,
      agent_model: agentModel.trim() ? agentModel.trim() : null,
    };

    if (engine === "openrouter") {
      patch.openrouter_model = fastModel.trim() || null;
      patch.openrouter_medium_model = mediumModel.trim() || null;
      patch.openrouter_strong_model = strongModel.trim() || null;
      patch.openrouter_utility_model = utilityModel.trim()
        ? utilityModel.trim()
        : null;
      patch.openrouter_reasoning_enabled = openrouterReasoningEnabled;
    } else if (engine === "openai") {
      patch.openai_model = fastModel.trim() || null;
      patch.openai_medium_model = mediumModel.trim()
        ? mediumModel.trim()
        : null;
      patch.openai_strong_model = strongModel.trim() || null;
    } else {
      patch.gemini_model = fastModel.trim() || null;
      patch.gemini_medium_model = mediumModel.trim() || null;
      patch.gemini_strong_model = strongModel.trim() || null;
      patch.gemini_utility_model = utilityModel.trim() || null;
      patch.gemini_decision_model = decisionModel.trim() || null;
    }

    try {
      const result = await onSaveSettings(patch);
      setStatusMessage({
        kind: "success",
        text: result.hot_reload.requires_session_restart_for_models
          ? "模型偏好已保存：外层 Agent 对话下一条即生效；当前运行中的观战模型将在下次重新连接观战时生效。"
          : "模型偏好已保存，下次对话与观战将自动使用新配置。",
      });
    } catch (error) {
      setStatusMessage({
        kind: "error",
        text:
          error instanceof Error && error.message
            ? error.message
            : "保存模型偏好失败。",
      });
    }
  };

  const handleResetModels = async () => {
    setStatusMessage(null);
    try {
      await onSaveSettings({ reset_fields: MODEL_RESET_FIELDS });
      setStatusMessage({
        kind: "success",
        text: "已恢复推荐模型配置。",
      });
    } catch (error) {
      setStatusMessage({
        kind: "error",
        text:
          error instanceof Error && error.message
            ? error.message
            : "恢复模型默认配置失败。",
      });
    }
  };

  const renderSuggestionChips = (
    tierKey: string,
    currentValue: string,
    onSelect: (modelId: string) => void,
  ) => {
    const options = presetsForEngine[tierKey];
    if (!options || options.length === 0) {
      return null;
    }
    return (
      <div className="flex flex-wrap gap-1.5">
        {options.map((modelId) => {
          const isSelected = currentValue === modelId;
          return (
            <button
              key={modelId}
              type="button"
              onClick={() => onSelect(modelId)}
              className={
                isSelected
                  ? "rounded border border-primary/70 bg-primary/15 px-2 py-0.5 font-mono text-[11px] text-primary cursor-pointer"
                  : "rounded border border-border bg-muted/40 px-2 py-0.5 font-mono text-[11px] text-muted-foreground hover:text-foreground cursor-pointer"
              }
            >
              {modelId}
            </button>
          );
        })}
      </div>
    );
  };

  return (
    <form
      aria-labelledby={`${idPrefix}-heading`}
      onSubmit={(event) => void handleSaveModels(event)}
      className="space-y-4"
    >
      <div>
        <h2
          id={`${idPrefix}-heading`}
          className="text-base font-semibold text-foreground"
        >
          模型偏好
        </h2>
        <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
          选择默认主力引擎并按职责分配模型档位。Gemini 引擎下也可直接在「陪玩快答」填入 OpenRouter 的
          <code className="mx-1 rounded bg-muted px-1 py-0.5 font-mono text-[11px]">
            vendor/model
          </code>
          实现低成本混搭。
        </p>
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
          <span>
            当前正在观战中：修改内层 4 档模型将在下次重新连接观战时生效，外层 Agent 聊天下一条即生效。
          </span>
        </div>
      ) : null}

      <div className="rounded-lg border border-border bg-card/65 p-4 space-y-4">
        <div className="space-y-1.5">
          <div className="text-xs font-medium text-foreground">默认主力引擎</div>
          <RadioPills
            name="settings-default-engine"
            legend="选择默认主力引擎"
            value={engine}
            options={ENGINE_OPTIONS}
            onChange={handleEngineSwitch}
          />
        </div>

        {/* Fast companion slot */}
        <div className="space-y-1.5">
          <label
            htmlFor={`${idPrefix}-fast`}
            className="block text-xs font-medium text-foreground"
          >
            陪玩快答（Fast）· 纯情绪反应与极速看图
          </label>
          {renderSuggestionChips("fast", fastModel, setFastModel)}
          <input
            id={`${idPrefix}-fast`}
            type="text"
            value={fastModel}
            onChange={(changeEvent) => setFastModel(changeEvent.target.value)}
            autoCorrect="off"
            autoCapitalize="none"
            spellCheck={false}
            className="w-full rounded-md border border-border bg-input px-3 py-2 font-mono text-xs text-foreground focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-primary"
          />
        </div>

        {/* Medium tactical slot */}
        <div className="space-y-1.5">
          <label
            htmlFor={`${idPrefix}-medium`}
            className="block text-xs font-medium text-foreground"
          >
            战术建议（Medium）· 1–2 分钟局内提醒与快问
          </label>
          {renderSuggestionChips("medium", mediumModel, setMediumModel)}
          <input
            id={`${idPrefix}-medium`}
            type="text"
            value={mediumModel}
            onChange={(changeEvent) => setMediumModel(changeEvent.target.value)}
            autoCorrect="off"
            autoCapitalize="none"
            spellCheck={false}
            placeholder={engine === "openai" ? "留空跟随强模型" : ""}
            className="w-full rounded-md border border-border bg-input px-3 py-2 font-mono text-xs text-foreground placeholder:text-muted-foreground/70 focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-primary"
          />
        </div>

        {/* Strong coach slot */}
        <div className="space-y-1.5">
          <label
            htmlFor={`${idPrefix}-strong`}
            className="block text-xs font-medium text-foreground"
          >
            宏观教练（Strong）· 3–5 分钟大局观与开局阵容锁定
          </label>
          {renderSuggestionChips("strong", strongModel, setStrongModel)}
          <input
            id={`${idPrefix}-strong`}
            type="text"
            value={strongModel}
            onChange={(changeEvent) => setStrongModel(changeEvent.target.value)}
            autoCorrect="off"
            autoCapitalize="none"
            spellCheck={false}
            className="w-full rounded-md border border-border bg-input px-3 py-2 font-mono text-xs text-foreground focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-primary"
          />
        </div>

        {/* Outer Agent model slot */}
        <div className="space-y-1.5">
          <label
            htmlFor={`${idPrefix}-agent`}
            className="block text-xs font-medium text-foreground"
          >
            外层 Agent 对话模型（可选，留空自动跟随战术档）
          </label>
          {renderSuggestionChips("agent", agentModel, setAgentModel)}
          <input
            id={`${idPrefix}-agent`}
            type="text"
            value={agentModel}
            onChange={(changeEvent) => setAgentModel(changeEvent.target.value)}
            autoCorrect="off"
            autoCapitalize="none"
            spellCheck={false}
            placeholder="留空自动使用当前引擎战术档模型"
            className="w-full rounded-md border border-border bg-input px-3 py-2 font-mono text-xs text-foreground placeholder:text-muted-foreground/70 focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-primary"
          />
        </div>

        {/* Advanced Utility & Decision Slots */}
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
              <span>高级模型槽位（后台局势笔记 / 决策路由）</span>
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
            {engine !== "openai" ? (
              <div className="space-y-1">
                <label
                  htmlFor={`${idPrefix}-utility`}
                  className="block text-xs text-muted-foreground"
                >
                  局势笔记模型（Utility，与陪玩档解耦以防记忆幻觉）
                </label>
                <input
                  id={`${idPrefix}-utility`}
                  type="text"
                  value={utilityModel}
                  onChange={(changeEvent) =>
                    setUtilityModel(changeEvent.target.value)
                  }
                  autoCorrect="off"
                  autoCapitalize="none"
                  spellCheck={false}
                  placeholder={
                    engine === "openrouter"
                      ? "留空跟随 OpenRouter 陪玩档"
                      : "gemini-4-helium"
                  }
                  className="w-full rounded-md border border-border bg-input px-2.5 py-1.5 font-mono text-xs text-foreground placeholder:text-muted-foreground/70 focus-visible:outline-2 focus-visible:outline-primary"
                />
              </div>
            ) : null}

            {engine === "gemini" ? (
              <div className="space-y-1">
                <label
                  htmlFor={`${idPrefix}-decision`}
                  className="block text-xs text-muted-foreground"
                >
                  决策路由模型（Gemini Decisions API）
                </label>
                <input
                  id={`${idPrefix}-decision`}
                  type="text"
                  value={decisionModel}
                  onChange={(changeEvent) =>
                    setDecisionModel(changeEvent.target.value)
                  }
                  autoCorrect="off"
                  autoCapitalize="none"
                  spellCheck={false}
                  className="w-full rounded-md border border-border bg-input px-2.5 py-1.5 font-mono text-xs text-foreground focus-visible:outline-2 focus-visible:outline-primary"
                />
              </div>
            ) : null}

            {engine === "openrouter" ? (
              <label className="inline-flex select-none items-center gap-2 text-xs text-foreground cursor-pointer">
                <input
                  type="checkbox"
                  checked={openrouterReasoningEnabled}
                  onChange={(changeEvent) =>
                    setOpenrouterReasoningEnabled(changeEvent.target.checked)
                  }
                  className="h-3.5 w-3.5 rounded border-border"
                />
                允许 OpenRouter 模型开启深度思考（关闭可显著降低首字延迟）
              </label>
            ) : null}
          </CollapsibleContent>
        </Collapsible>
      </div>

      {statusMessage ? (
        <div
          role={statusMessage.kind === "error" ? "alert" : "status"}
          className={
            statusMessage.kind === "error"
              ? "rounded-md border border-destructive/40 bg-destructive/12 px-3 py-2 text-xs text-destructive"
              : "rounded-md border border-success/40 bg-success/10 px-3 py-2 text-xs text-success"
          }
        >
          {statusMessage.text}
        </div>
      ) : null}

      <div className="flex flex-wrap items-center gap-2">
        <Button type="submit" variant="primary" size="md" disabled={isSaving}>
          {isSaving ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
          ) : null}
          保存模型偏好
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
          恢复推荐默认
        </Button>
      </div>
    </form>
  );
}
