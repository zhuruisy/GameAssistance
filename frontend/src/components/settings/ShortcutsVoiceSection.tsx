import {
  AlertTriangle,
  CheckCircle2,
  Keyboard,
  Loader2,
  Mic,
  RefreshCw,
  RotateCcw,
  Trash2,
} from "lucide-react";
import {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useState,
  type FormEvent,
} from "react";
import type {
  ShortcutActionId,
  ShortcutRegistrationStatusPayload,
} from "../../lib/tauriDesktop";
import type {
  AppSettingsViewPayload,
  AskMode,
  AudioInputDevicePayload,
  SettingsUpdateRequestPayload,
  SettingsUpdateResponsePayload,
  VoiceSttProvider,
  VoiceTestRequestPayload,
  VoiceTestResponsePayload,
  VoiceTriggerMode,
} from "../../types/events";
import { Badge } from "../ui/badge";
import { Button } from "../ui/button";
import { RadioPills, type RadioPillOption } from "../ui/radio-pills";

type ShortcutFieldKey =
  | "shortcut_ptt"
  | "shortcut_cancel"
  | "shortcut_mute"
  | "shortcut_pause";

interface ShortcutRowDefinition {
  readonly field: ShortcutFieldKey;
  readonly action: ShortcutActionId;
  readonly label: string;
  readonly description: string;
  readonly defaultValue: string;
}

const SHORTCUT_ROWS: readonly ShortcutRowDefinition[] = [
  {
    field: "shortcut_ptt",
    action: "push_to_talk",
    label: "按键说话 / 语音提问",
    description: "游戏内免切屏语音提问，按下瞬时打断当前播报并收音",
    defaultValue: "F8",
  },
  {
    field: "shortcut_cancel",
    action: "cancel",
    label: "立即闭嘴 / 打断回复",
    description: "中止正在生成的回复、正在录制的语音及语音播报尾音",
    defaultValue: "Alt+Shift+X",
  },
  {
    field: "shortcut_mute",
    action: "mute",
    label: "静音 / 恢复语音播报",
    description: "静音后跳过云端 TTS 合成以节省费用，文字仍实时输出",
    defaultValue: "Alt+Shift+M",
  },
  {
    field: "shortcut_pause",
    action: "toggle_pause",
    label: "暂停 / 恢复自动观战",
    description: "切换定时主动发言开关，暂停时仍保持抓屏并可随时语音提问",
    defaultValue: "Alt+Shift+P",
  },
];

const TRIGGER_MODE_OPTIONS: readonly RadioPillOption<VoiceTriggerMode>[] = [
  { value: "hold", label: "按住说话", hint: "Hold" },
  { value: "toggle", label: "轻按开关", hint: "Toggle" },
];

const IN_GAME_MODE_OPTIONS: readonly RadioPillOption<AskMode>[] = [
  { value: "fast", label: "快答", hint: "Fast" },
  { value: "medium", label: "战术", hint: "Helium · 推荐" },
  { value: "strong", label: "教练", hint: "Neon" },
  { value: "agent", label: "Agent", hint: "带工具" },
];

const STT_PROVIDER_OPTIONS: readonly RadioPillOption<VoiceSttProvider>[] = [
  { value: "auto", label: "自动首选", hint: "推荐" },
  { value: "gemini", label: "Gemini", hint: "3.5 Transcribe" },
  { value: "openrouter", label: "OpenRouter", hint: "统一转写" },
  { value: "openai", label: "OpenAI", hint: "原生转写" },
];

const SHORTCUT_VOICE_RESET_FIELDS = [
  "shortcut_ptt",
  "shortcut_cancel",
  "shortcut_mute",
  "shortcut_pause",
  "voice_trigger_mode",
  "voice_in_game_mode",
  "voice_input_device",
  "voice_stt_provider",
  "voice_stt_model",
  "voice_cue_enabled",
];

const MODIFIER_CODES = new Set([
  "ControlLeft",
  "ControlRight",
  "AltLeft",
  "AltRight",
  "ShiftLeft",
  "ShiftRight",
  "MetaLeft",
  "MetaRight",
]);

const SPECIAL_CODE_MAP: Record<string, string> = {
  Space: "Space",
  Backquote: "Backquote",
  Minus: "Minus",
  Equal: "Equal",
  BracketLeft: "BracketLeft",
  BracketRight: "BracketRight",
  Backslash: "Backslash",
  Semicolon: "Semicolon",
  Quote: "Quote",
  Comma: "Comma",
  Period: "Period",
  Slash: "Slash",
  Tab: "Tab",
  Pause: "Pause",
  Insert: "Insert",
  Delete: "Delete",
  Home: "Home",
  End: "End",
  PageUp: "PageUp",
  PageDown: "PageDown",
  ArrowUp: "ArrowUp",
  ArrowDown: "ArrowDown",
  ArrowLeft: "ArrowLeft",
  ArrowRight: "ArrowRight",
  CapsLock: "CapsLock",
  ScrollLock: "ScrollLock",
};

/**
 * Normalize a browser KeyboardEvent into a Tauri / global-hotkey shortcut string
 * (e.g. "F8", "Alt+Shift+X", "Ctrl+Space"). Returns null for standalone modifiers
 * or unsupported keys.
 */
export function formatKeyboardEventToShortcut(
  keyboardEvent: globalThis.KeyboardEvent,
): string | null {
  const code = keyboardEvent.code;
  if (!code || MODIFIER_CODES.has(code)) {
    return null;
  }

  let primaryKey: string | null = null;
  if (/^F([1-9]|1[0-9]|2[0-4])$/.test(code)) {
    primaryKey = code;
  } else if (/^Key[A-Z]$/.test(code)) {
    primaryKey = code.slice(3);
  } else if (/^Digit[0-9]$/.test(code)) {
    primaryKey = code.slice(5);
  } else if (/^Numpad[0-9]$/.test(code)) {
    primaryKey = code;
  } else if (code in SPECIAL_CODE_MAP) {
    primaryKey = SPECIAL_CODE_MAP[code];
  }

  if (!primaryKey) {
    return null;
  }

  const modifiers: string[] = [];
  if (keyboardEvent.ctrlKey) {
    modifiers.push("Ctrl");
  }
  if (keyboardEvent.altKey) {
    modifiers.push("Alt");
  }
  if (keyboardEvent.shiftKey) {
    modifiers.push("Shift");
  }
  if (keyboardEvent.metaKey) {
    modifiers.push("Super");
  }

  return modifiers.length > 0
    ? `${modifiers.join("+")}+${primaryKey}`
    : primaryKey;
}

export interface ShortcutsVoiceSectionProps {
  settings: AppSettingsViewPayload;
  isDesktopShell: boolean;
  audioInputDevices: AudioInputDevicePayload[];
  isLoadingDevices: boolean;
  isSaving: boolean;
  isTestingVoice: boolean;
  shortcutStatuses: ShortcutRegistrationStatusPayload[];
  onRefreshAudioDevices: () => Promise<unknown>;
  onSaveSettings: (
    patch: SettingsUpdateRequestPayload,
  ) => Promise<SettingsUpdateResponsePayload>;
  onTestVoiceInput: (
    payload?: VoiceTestRequestPayload,
  ) => Promise<VoiceTestResponsePayload>;
  onSuspendGlobalShortcuts: (suspended: boolean) => Promise<void>;
  onCaptureStateChange?: (capturing: boolean) => void;
}

export function ShortcutsVoiceSection({
  settings,
  isDesktopShell,
  audioInputDevices,
  isLoadingDevices,
  isSaving,
  isTestingVoice,
  shortcutStatuses,
  onRefreshAudioDevices,
  onSaveSettings,
  onTestVoiceInput,
  onSuspendGlobalShortcuts,
  onCaptureStateChange,
}: ShortcutsVoiceSectionProps) {
  const idPrefix = useId();
  const micSelectId = `${idPrefix}-mic-device`;
  const sttModelInputId = `${idPrefix}-stt-model`;

  const [shortcutDrafts, setShortcutDrafts] = useState<
    Record<ShortcutFieldKey, string>
  >({
    shortcut_ptt: settings.values.shortcut_ptt ?? "",
    shortcut_cancel: settings.values.shortcut_cancel ?? "",
    shortcut_mute: settings.values.shortcut_mute ?? "",
    shortcut_pause: settings.values.shortcut_pause ?? "",
  });
  const [capturingField, setCapturingField] = useState<ShortcutFieldKey | null>(
    null,
  );
  const [voiceTriggerMode, setVoiceTriggerMode] = useState<VoiceTriggerMode>(
    settings.values.voice_trigger_mode ?? "hold",
  );
  const [voiceInGameMode, setVoiceInGameMode] = useState<AskMode>(
    settings.values.voice_in_game_mode ?? "medium",
  );
  const [voiceInputDevice, setVoiceInputDevice] = useState<string>(
    settings.values.voice_input_device ?? "",
  );
  const [voiceSttProvider, setVoiceSttProvider] = useState<VoiceSttProvider>(
    settings.values.voice_stt_provider ?? "auto",
  );
  const [voiceSttModel, setVoiceSttModel] = useState<string>(
    settings.values.voice_stt_model ?? "",
  );
  const [voiceCueEnabled, setVoiceCueEnabled] = useState<boolean>(
    settings.values.voice_cue_enabled ?? true,
  );
  const [statusMessage, setStatusMessage] = useState<{
    kind: "success" | "error";
    text: string;
  } | null>(null);
  const [voiceTestResult, setVoiceTestResult] =
    useState<VoiceTestResponsePayload | null>(null);

  useEffect(() => {
    setShortcutDrafts({
      shortcut_ptt: settings.values.shortcut_ptt ?? "",
      shortcut_cancel: settings.values.shortcut_cancel ?? "",
      shortcut_mute: settings.values.shortcut_mute ?? "",
      shortcut_pause: settings.values.shortcut_pause ?? "",
    });
    setVoiceTriggerMode(settings.values.voice_trigger_mode ?? "hold");
    setVoiceInGameMode(settings.values.voice_in_game_mode ?? "medium");
    setVoiceInputDevice(settings.values.voice_input_device ?? "");
    setVoiceSttProvider(settings.values.voice_stt_provider ?? "auto");
    setVoiceSttModel(settings.values.voice_stt_model ?? "");
    setVoiceCueEnabled(settings.values.voice_cue_enabled ?? true);
  }, [settings]);

  useEffect(() => {
    void onRefreshAudioDevices();
  }, [onRefreshAudioDevices]);

  const stopCapturing = useCallback(() => {
    setCapturingField(null);
    onCaptureStateChange?.(false);
    void onSuspendGlobalShortcuts(false);
  }, [onCaptureStateChange, onSuspendGlobalShortcuts]);

  useEffect(() => {
    return () => {
      onCaptureStateChange?.(false);
      void onSuspendGlobalShortcuts(false);
    };
  }, [onCaptureStateChange, onSuspendGlobalShortcuts]);

  useEffect(() => {
    if (!capturingField) {
      return;
    }

    const handleKeyCapture = (keyboardEvent: globalThis.KeyboardEvent) => {
      keyboardEvent.preventDefault();
      keyboardEvent.stopPropagation();

      if (keyboardEvent.key === "Escape") {
        stopCapturing();
        return;
      }

      if (keyboardEvent.key === "Backspace" && !keyboardEvent.ctrlKey && !keyboardEvent.altKey && !keyboardEvent.shiftKey) {
        setShortcutDrafts((previous) => ({
          ...previous,
          [capturingField]: "",
        }));
        stopCapturing();
        return;
      }

      const formatted = formatKeyboardEventToShortcut(keyboardEvent);
      if (!formatted) {
        return;
      }
      setShortcutDrafts((previous) => ({
        ...previous,
        [capturingField]: formatted,
      }));
      stopCapturing();
    };

    window.addEventListener("keydown", handleKeyCapture, true);
    return () => {
      window.removeEventListener("keydown", handleKeyCapture, true);
    };
  }, [capturingField, stopCapturing]);

  const startCapturing = (field: ShortcutFieldKey) => {
    setStatusMessage(null);
    setCapturingField(field);
    onCaptureStateChange?.(true);
    void onSuspendGlobalShortcuts(true);
  };

  const statusByAction = useMemo(() => {
    const map = new Map<ShortcutActionId, ShortcutRegistrationStatusPayload>();
    for (const entry of shortcutStatuses) {
      map.set(entry.action, entry);
    }
    return map;
  }, [shortcutStatuses]);

  const sttPresetSuggestions = useMemo(() => {
    const presetsByProvider = settings.presets.stt_models;
    if (!presetsByProvider) {
      return [];
    }
    if (voiceSttProvider === "auto") {
      return [
        ...(presetsByProvider.gemini ?? []),
        ...(presetsByProvider.openrouter ?? []),
      ];
    }
    return presetsByProvider[voiceSttProvider] ?? [];
  }, [settings.presets.stt_models, voiceSttProvider]);

  const handleSave = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setStatusMessage(null);
    if (capturingField) {
      stopCapturing();
    }
    try {
      await onSaveSettings({
        shortcut_ptt: shortcutDrafts.shortcut_ptt.trim() || null,
        shortcut_cancel: shortcutDrafts.shortcut_cancel.trim() || null,
        shortcut_mute: shortcutDrafts.shortcut_mute.trim() || null,
        shortcut_pause: shortcutDrafts.shortcut_pause.trim() || null,
        voice_trigger_mode: voiceTriggerMode,
        voice_in_game_mode: voiceInGameMode,
        voice_input_device: voiceInputDevice.trim() || null,
        voice_stt_provider: voiceSttProvider,
        voice_stt_model: voiceSttModel.trim() || null,
        voice_cue_enabled: voiceCueEnabled,
      });
      setStatusMessage({
        kind: "success",
        text: isDesktopShell
          ? "快捷键与语音设置已保存，全局热键已同步重新注册。"
          : "快捷键与语音设置已保存（全局热键需在桌面客户端运行生效）。",
      });
    } catch (error) {
      setStatusMessage({
        kind: "error",
        text:
          error instanceof Error && error.message
            ? error.message
            : "保存快捷键与语音设置失败。",
      });
    }
  };

  const handleReset = async () => {
    setStatusMessage(null);
    if (capturingField) {
      stopCapturing();
    }
    try {
      await onSaveSettings({ reset_fields: SHORTCUT_VOICE_RESET_FIELDS });
      setStatusMessage({
        kind: "success",
        text: "已恢复快捷键与语音输入默认配置。",
      });
    } catch (error) {
      setStatusMessage({
        kind: "error",
        text:
          error instanceof Error && error.message
            ? error.message
            : "恢复默认设置失败。",
      });
    }
  };

  const handleTestVoice = async () => {
    setVoiceTestResult(null);
    setStatusMessage(null);
    try {
      const response = await onTestVoiceInput({
        duration_seconds: 3.0,
        input_device: voiceInputDevice.trim() || null,
        stt_provider: voiceSttProvider,
        stt_model: voiceSttModel.trim() || null,
      });
      setVoiceTestResult(response);
    } catch (error) {
      setVoiceTestResult({
        ok: false,
        device_name: voiceInputDevice.trim() || null,
        duration_seconds: 0,
        rms_level: 0,
        peak_level: 0,
        silence_detected: false,
        transcript: "",
        stt_provider: null,
        stt_model: null,
        stt_latency_seconds: null,
        error:
          error instanceof Error && error.message
            ? error.message
            : "麦克风与转写测试失败。",
      });
    }
  };

  const inputDeviceNames = new Set(audioInputDevices.map((d) => d.name));
  const hasSavedMissingMic =
    Boolean(voiceInputDevice) && !inputDeviceNames.has(voiceInputDevice);

  const signalPercent = voiceTestResult
    ? Math.min(100, Math.round(Math.min(1, voiceTestResult.rms_level * 8) * 100))
    : 0;

  return (
    <form
      aria-labelledby={`${idPrefix}-heading`}
      onSubmit={(event) => void handleSave(event)}
      className="space-y-4"
    >
      <div>
        <h2
          id={`${idPrefix}-heading`}
          className="text-base font-semibold text-foreground"
        >
          快捷键与语音输入
        </h2>
        <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
          在游戏内免切屏触发按键说话、打断闭嘴、静音或暂停自动观战；语音转写后自动接入局内看图快答或外层 Agent。
        </p>
      </div>

      {/* Global Shortcuts Card */}
      <div className="rounded-lg border border-border bg-card/65 p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2 text-sm font-medium text-foreground">
            <Keyboard className="h-4 w-4 text-primary" aria-hidden="true" />
            全局快捷键（Windows RegisterHotKey · 反作弊安全）
          </div>
          {!isDesktopShell ? (
            <Badge variant="muted">仅桌面端生效</Badge>
          ) : null}
        </div>

        {!isDesktopShell ? (
          <p className="rounded-md border border-border/70 bg-sidebar/60 px-3 py-2 text-xs text-muted-foreground">
            当前运行在浏览器开发模式，全局热键需使用 Tauri 桌面客户端生效；你仍可在此提前编辑保存键位，且下方的麦克风与输入框语音按钮在浏览器中同样可用。
          </p>
        ) : null}

        <div className="divide-y divide-border/60">
          {SHORTCUT_ROWS.map((row) => {
            const currentValue = shortcutDrafts[row.field];
            const isCapturingThis = capturingField === row.field;
            const liveStatus = statusByAction.get(row.action);

            return (
              <div
                key={row.field}
                className="flex flex-col gap-2 py-2.5 first:pt-0 last:pb-0 sm:flex-row sm:items-center sm:justify-between"
              >
                <div className="min-w-0 flex-1 space-y-0.5">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="text-xs font-medium text-foreground">
                      {row.label}
                    </span>
                    {isDesktopShell && liveStatus ? (
                      liveStatus.state === "registered" ? (
                        <Badge variant="success">已生效</Badge>
                      ) : liveStatus.state === "disabled" ? (
                        <Badge variant="muted">已禁用</Badge>
                      ) : (
                        <Badge
                          variant="warning"
                          title={liveStatus.detail ?? "快捷键冲突或无效"}
                        >
                          {liveStatus.state === "conflict" ? "键位冲突" : "格式无效"}
                        </Badge>
                      )
                    ) : null}
                  </div>
                  <p className="text-[11px] text-muted-foreground">
                    {row.description}
                  </p>
                  {isDesktopShell &&
                  liveStatus &&
                  (liveStatus.state === "conflict" ||
                    liveStatus.state === "invalid") &&
                  liveStatus.detail ? (
                    <p className="text-[11px] text-warning">
                      {liveStatus.detail}
                    </p>
                  ) : null}
                </div>

                <div className="flex shrink-0 items-center gap-1.5">
                  <button
                    type="button"
                    aria-label={`录制${row.label}快捷键`}
                    aria-pressed={isCapturingThis}
                    onClick={() =>
                      isCapturingThis ? stopCapturing() : startCapturing(row.field)
                    }
                    className={
                      isCapturingThis
                        ? "min-w-32 rounded-md border border-primary bg-primary/15 px-3 py-1.5 font-mono text-xs font-medium text-primary cursor-pointer focus-visible:outline-2 focus-visible:outline-primary"
                        : "min-w-32 rounded-md border border-border bg-input px-3 py-1.5 font-mono text-xs text-foreground hover:border-primary/60 cursor-pointer focus-visible:outline-2 focus-visible:outline-primary"
                    }
                  >
                    {isCapturingThis
                      ? "请按下快捷键... (Esc 取消)"
                      : currentValue || "未绑定（点击设置）"}
                  </button>

                  {currentValue ? (
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon"
                      aria-label={`清除${row.label}快捷键`}
                      title="清空并禁用此快捷键"
                      onClick={() =>
                        setShortcutDrafts((previous) => ({
                          ...previous,
                          [row.field]: "",
                        }))
                      }
                      className="h-8 w-8 text-muted-foreground hover:text-destructive"
                    >
                      <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                    </Button>
                  ) : null}
                </div>
              </div>
            );
          })}
        </div>

        <p className="text-[11px] leading-relaxed text-muted-foreground/85">
          提示：点击键位框后按下组合键或功能键（如 F8、Alt+Shift+X）即可录制，按 Backspace 可清空禁用。常规窗口化/无边框游戏内免切屏直达；以管理员权限运行的游戏受 Windows UIPI 限制，需同权限方可响应全局热键。
        </p>
      </div>

      {/* Voice Input & STT Card */}
      <div className="rounded-lg border border-border bg-card/65 p-4 space-y-4">
        <div className="flex items-center gap-2 text-sm font-medium text-foreground">
          <Mic className="h-4 w-4 text-primary" aria-hidden="true" />
          按键说话与语音转写（STT）
        </div>

        <div className="space-y-1.5">
          <div className="text-xs font-medium text-foreground">
            按键说话触发方式
          </div>
          <RadioPills
            name="settings-voice-trigger-mode"
            legend="选择按键说话触发方式"
            value={voiceTriggerMode}
            options={TRIGGER_MODE_OPTIONS}
            onChange={setVoiceTriggerMode}
          />
          <p className="text-[11px] text-muted-foreground">
            按住说话（Hold）：按住录音、松手发送；轻按开关（Toggle）：按一下开始、再按一下结束发送。
          </p>
        </div>

        <div className="space-y-1.5">
          <div className="text-xs font-medium text-foreground">
            游戏内语音提问默认回答档位
          </div>
          <RadioPills
            name="settings-voice-in-game-mode"
            legend="选择游戏内语音提问回答档位"
            value={voiceInGameMode}
            options={IN_GAME_MODE_OPTIONS}
            onChange={setVoiceInGameMode}
          />
          <p className="text-[11px] text-muted-foreground">
            默认走战术（Helium）低延迟看图快答；若更偏好查资料、锁阵容或综合分析，可随时切为 Agent。未连接游戏（闲时）固定走 Agent。
          </p>
        </div>

        {/* Microphone Selector */}
        <div className="space-y-1.5">
          <div className="flex items-center justify-between gap-2">
            <label
              htmlFor={micSelectId}
              className="text-xs font-medium text-foreground"
            >
              麦克风输入设备（Windows WASAPI）
            </label>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              disabled={isLoadingDevices}
              onClick={() => void onRefreshAudioDevices()}
              className="h-7 px-2 text-xs text-muted-foreground hover:text-foreground"
            >
              <RefreshCw
                className={
                  isLoadingDevices ? "h-3 w-3 animate-spin" : "h-3 w-3"
                }
                aria-hidden="true"
              />
              刷新设备
            </Button>
          </div>
          <select
            id={micSelectId}
            name="voice_input_device"
            value={voiceInputDevice}
            onChange={(changeEvent) =>
              setVoiceInputDevice(changeEvent.target.value)
            }
            className="w-full rounded-md border border-border bg-input px-3 py-2 text-xs text-foreground focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-primary"
          >
            <option value="">跟随系统默认麦克风（推荐）</option>
            {hasSavedMissingMic ? (
              <option value={voiceInputDevice}>
                {voiceInputDevice}（当前未连接，录音时将自动回退系统默认）
              </option>
            ) : null}
            {audioInputDevices.map((device) => (
              <option key={device.name} value={device.name}>
                {device.name}
                {device.is_default ? " [系统默认]" : ""}
              </option>
            ))}
          </select>
        </div>

        {/* STT Provider & Model */}
        <div className="space-y-2">
          <div className="text-xs font-medium text-foreground">
            语音转写引擎（STT）
          </div>
          <RadioPills
            name="settings-voice-stt-provider"
            legend="选择语音转写引擎"
            value={voiceSttProvider}
            options={STT_PROVIDER_OPTIONS}
            onChange={setVoiceSttProvider}
          />

          <div className="space-y-1.5 pt-1">
            <label
              htmlFor={sttModelInputId}
              className="block text-xs font-medium text-foreground"
            >
              自定义转写模型 ID（留空使用当前引擎默认推荐）
            </label>
            {sttPresetSuggestions.length > 0 ? (
              <div className="flex flex-wrap gap-1.5">
                {sttPresetSuggestions.map((preset) => {
                  const isSelected = voiceSttModel === preset.id;
                  return (
                    <button
                      key={preset.id}
                      type="button"
                      onClick={() => setVoiceSttModel(preset.id)}
                      className={
                        isSelected
                          ? "rounded-md border border-primary/70 bg-primary/15 px-2.5 py-1 text-xs font-medium text-primary cursor-pointer"
                          : "rounded-md border border-border bg-muted/40 px-2.5 py-1 text-xs text-muted-foreground hover:text-foreground cursor-pointer"
                      }
                    >
                      {preset.label}
                    </button>
                  );
                })}
              </div>
            ) : null}
            <input
              id={sttModelInputId}
              name="voice_stt_model"
              type="text"
              value={voiceSttModel}
              onChange={(changeEvent) => setVoiceSttModel(changeEvent.target.value)}
              autoCorrect="off"
              autoCapitalize="none"
              spellCheck={false}
              placeholder="留空默认（Gemini: gemini-3.5-transcribe · 自动注入局内词表）"
              className="w-full rounded-md border border-border bg-input px-3 py-2 font-mono text-xs text-foreground placeholder:text-muted-foreground/70 focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-primary"
            />
          </div>
        </div>

        <label className="inline-flex select-none items-center gap-2 text-xs text-foreground cursor-pointer">
          <input
            type="checkbox"
            checked={voiceCueEnabled}
            onChange={(changeEvent) =>
              setVoiceCueEnabled(changeEvent.target.checked)
            }
            className="h-3.5 w-3.5 rounded border-border"
          />
          开启按键说话（上升/下降音）与全局热键轻柔提示音
        </label>

        {/* Diagnostic 3-second Mic + STT test box */}
        <div className="rounded-md border border-border/80 bg-sidebar/60 p-3 space-y-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <div className="text-xs font-medium text-foreground">
                麦克风与转写连通性自测
              </div>
              <p className="text-[11px] text-muted-foreground">
                点击后录制 3 秒测试语音并跑一次转写（不会发送到聊天记录）。
              </p>
            </div>
            <Button
              type="button"
              variant="secondary"
              size="sm"
              disabled={isTestingVoice}
              onClick={() => void handleTestVoice()}
            >
              {isTestingVoice ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
              ) : (
                <Mic className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              {isTestingVoice ? "正在录音并转写 (3秒)..." : "测试麦克风与转写（3 秒）"}
            </Button>
          </div>

          {voiceTestResult ? (
            <div
              role={voiceTestResult.ok ? "status" : "alert"}
              className={
                voiceTestResult.ok
                  ? "rounded-md border border-success/40 bg-success/10 p-2.5 text-xs space-y-1.5"
                  : "rounded-md border border-destructive/40 bg-destructive/12 p-2.5 text-xs space-y-1.5"
              }
            >
              <div className="flex items-center justify-between gap-2">
                <span className="inline-flex items-center gap-1.5 font-medium text-foreground">
                  {voiceTestResult.ok ? (
                    <CheckCircle2
                      className="h-3.5 w-3.5 text-success"
                      aria-hidden="true"
                    />
                  ) : (
                    <AlertTriangle
                      className="h-3.5 w-3.5 text-destructive"
                      aria-hidden="true"
                    />
                  )}
                  {voiceTestResult.ok ? "测试通过" : "测试未通过"}
                </span>
                <span className="font-mono text-[11px] text-muted-foreground">
                  {voiceTestResult.device_name ?? "默认设备"} · 音量能量 {signalPercent}%
                  {voiceTestResult.stt_latency_seconds !== null
                    ? ` · ${voiceTestResult.stt_latency_seconds.toFixed(2)}s`
                    : ""}
                </span>
              </div>

              <div className="h-1.5 w-full overflow-hidden rounded-full bg-muted">
                <div
                  className={
                    voiceTestResult.silence_detected
                      ? "h-full bg-destructive transition-all"
                      : "h-full bg-success transition-all"
                  }
                  style={{ width: `${Math.max(4, signalPercent)}%` }}
                />
              </div>

              {voiceTestResult.ok ? (
                <p className="text-foreground">
                  识别结果：
                  <span className="font-medium">
                    {voiceTestResult.transcript || "（未识别出有效文字）"}
                  </span>
                </p>
              ) : (
                <p className="text-destructive">
                  {voiceTestResult.error ?? "未检测到声音或转写失败。"}
                </p>
              )}
            </div>
          ) : null}
        </div>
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
          保存快捷键与语音设置
        </Button>

        <Button
          type="button"
          variant="ghost"
          size="md"
          disabled={isSaving}
          onClick={() => void handleReset()}
          className="text-muted-foreground hover:text-foreground"
        >
          <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
          恢复默认
        </Button>
      </div>
    </form>
  );
}
