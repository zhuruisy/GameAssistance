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
import { useId, useState, type FormEvent } from "react";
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

const PROVIDER_CARDS: readonly ProviderCardSpec[] = [
  {
    provider: "gemini",
    fieldName: "gemini_api_key",
    title: "Google Gemini",
    description:
      "主力视觉理解、Decision 2 路由与内置 Google 联网搜索（推荐必配）。",
    placeholder: "粘贴 Google AI Studio API Key（AIza...）",
    keyPortalHint: "aistudio.google.com/apikey",
  },
  {
    provider: "openrouter",
    fieldName: "openrouter_api_key",
    title: "OpenRouter",
    description:
      "驱动实时语音播报（Seed-TTS 3.0）及 Qwen / DeepSeek 等开源视觉模型混搭。",
    placeholder: "粘贴 OpenRouter API Key（sk-or-v1-...）",
    keyPortalHint: "openrouter.ai/keys",
  },
  {
    provider: "openai",
    fieldName: "openai_api_key",
    title: "OpenAI",
    description: "可选备用视觉与外层 Agent 模型引擎（Responses API，store=False）。",
    placeholder: "粘贴 OpenAI API Key（sk-...）",
    keyPortalHint: "platform.openai.com/api-keys",
  },
];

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
  const idPrefix = useId();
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
          text: "请先粘贴新的 API Key 再保存。",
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
            ? "已使用 Windows DPAPI 加密保存，立即生效。"
            : "已保存至本地应用配置，立即生效。",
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
              : "保存密钥失败，请稍后重试。",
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
            ? "已清除应用内保存的密钥，现已回退使用 .env / 环境变量。"
            : "已清除应用内保存的密钥。",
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
              : "清除密钥失败。",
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
              : "测试连接失败，请检查本地后端服务。",
        },
      }));
    } finally {
      setTestingProvider(null);
    }
  };

  return (
    <div className="space-y-4">
      <div>
        <h2 className="text-base font-semibold text-foreground">API 密钥</h2>
        <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
          填写的密钥仅保存在本机用户目录，绝不会随代码提交，后端也永远不会向界面回传明文。
          {settings.dpapi_supported
            ? " Windows 下自动使用系统 DPAPI（当前登录账号）加密落盘。"
            : ""}
        </p>
      </div>

      <div className="space-y-3">
        {PROVIDER_CARDS.map((card) => {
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
              未配置
            </Badge>
          );
          if (status.source === "user_settings") {
            statusBadge = (
              <Badge variant="success" className="gap-1 font-mono">
                <ShieldCheck className="h-3 w-3" aria-hidden="true" />
                {status.storage_protection === "dpapi"
                  ? "已加密保存 (DPAPI)"
                  : "已保存"}
              </Badge>
            );
          } else if (status.source === "env") {
            statusBadge = (
              <Badge variant="muted" className="font-mono">
                来自 .env / 环境变量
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
                  {status.configured ? "更新密钥（留空保持当前配置）" : "填写 API Key"}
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
                    aria-label={isVisible ? `隐藏 ${card.title} 密钥` : `显示 ${card.title} 密钥`}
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
                    <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                  ) : null}
                  保存密钥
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
                    <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                  ) : (
                    <PlugZap className="h-3.5 w-3.5" aria-hidden="true" />
                  )}
                  测试连接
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
                    清除已保存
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
                    <CheckCircle2 className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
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
        })}
      </div>

      <div className="rounded-md border border-border/70 bg-sidebar/70 px-3 py-2 text-[11px] text-muted-foreground">
        本地配置文件路径：<span className="font-mono break-all text-foreground/85">{settings.settings_path}</span>
      </div>
    </div>
  );
}
