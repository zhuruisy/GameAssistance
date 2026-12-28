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
import { useI18n } from "../../i18n";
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
  | "shortcut_pause"
  | "shortcut_overlay_toggle";

interface ShortcutRowDefinition {
  readonly field: ShortcutFieldKey;
  readonly action: ShortcutActionId;
  readonly label: string;
  readonly description: string;
  readonly defaultValue: string;
}

const SHORTCUT_VOICE_RESET_FIELDS = [
  "shortcut_ptt",
  "shortcut_cancel",
  "shortcut_mute",
  "shortcut_pause",
  "shortcut_overlay_toggle",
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
  const { t } = useI18n();
  const idPrefix = useId();
  const micSelectId = `${idPrefix}-mic-device`;
  const sttModelInputId = `${idPrefix}-stt-model`;

  const shortcutRows = useMemo<readonly ShortcutRowDefinition[]>(
    () => [
      {
        field: "shortcut_ptt",
        action: "push_to_talk",
        label: t("settings.shortcuts.pttLabel"),
        description: t("settings.shortcuts.pttDesc"),
        defaultValue: "F8",
      },
      {
        field: "shortcut_cancel",
        action: "cancel",
        label: t("settings.shortcuts.cancelLabel"),
        description: t("settings.shortcuts.cancelDesc"),
        defaultValue: "Alt+Shift+X",
      },
      {
        field: "shortcut_mute",
        action: "mute",
        label: t("settings.shortcuts.muteLabel"),
        description: t("settings.shortcuts.muteDesc"),
        defaultValue: "Alt+Shift+M",
      },
      {
        field: "shortcut_pause",
        action: "toggle_pause",
        label: t("settings.shortcuts.pauseLabel"),
        description: t("settings.shortcuts.pauseDesc"),
        defaultValue: "Alt+Shift+P",
      },
      {
        field: "shortcut_overlay_toggle",
        action: "toggle_overlay_interactive",
        label: t("settings.shortcuts.overlayToggleLabel"),
        description: t("settings.shortcuts.overlayToggleDesc"),
        defaultValue: "Alt+Shift+O",
      },
    ],
    [t],
  );

  const triggerModeOptions = useMemo<readonly RadioPillOption<VoiceTriggerMode>[]>(
    () => [
      { value: "hold", label: t("settings.shortcuts.triggerHold"), hint: "Hold" },
      {
        value: "toggle",
        label: t("settings.shortcuts.triggerToggle"),
        hint: "Toggle",
      },
    ],
    [t],
  );

  const inGameModeOptions = useMemo<readonly RadioPillOption<AskMode>[]>(
    () => [
      { value: "fast", label: t("composer.mode.fast"), hint: "Fast" },
      {
        value: "medium",
        label: t("composer.mode.medium"),
        hint: t("settings.shortcuts.inGameMediumHint"),
      },
      { value: "strong", label: t("composer.mode.strong"), hint: "Neon" },
      {
        value: "agent",
        label: t("composer.mode.agent"),
        hint: t("settings.shortcuts.inGameAgentHint"),
      },
    ],
    [t],
  );

  const sttProviderOptions = useMemo<readonly RadioPillOption<VoiceSttProvider>[]>(
    () => [
      {
        value: "auto",
        label: t("settings.shortcuts.sttAuto"),
        hint: t("settings.shortcuts.sttAutoHint"),
      },
      { value: "gemini", label: "Gemini", hint: "3.5 Transcribe" },
      {
        value: "openrouter",
        label: "OpenRouter",
        hint: t("settings.shortcuts.sttOpenRouterHint"),
      },
      {
        value: "openai",
        label: "OpenAI",
        hint: t("settings.shortcuts.sttOpenAIHint"),
      },
    ],
    [t],
  );

  const [shortcutDrafts, setShortcutDrafts] = useState<
    Record<ShortcutFieldKey, string>
  >({
    shortcut_ptt: settings.values.shortcut_ptt ?? "",
    shortcut_cancel: settings.values.shortcut_cancel ?? "",
    shortcut_mute: settings.values.shortcut_mute ?? "",
    shortcut_pause: settings.values.shortcut_pause ?? "",
    shortcut_overlay_toggle: settings.values.shortcut_overlay_toggle ?? "",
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
      shortcut_overlay_toggle: settings.values.shortcut_overlay_toggle ?? "",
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

      if (
        keyboardEvent.key === "Backspace" &&
        !keyboardEvent.ctrlKey &&
        !keyboardEvent.altKey &&
        !keyboardEvent.shiftKey
      ) {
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
        shortcut_overlay_toggle:
          shortcutDrafts.shortcut_overlay_toggle.trim() || null,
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
          ? t("settings.shortcuts.savedDesktop")
          : t("settings.shortcuts.savedBrowser"),
      });
    } catch (error) {
      setStatusMessage({
        kind: "error",
        text:
          error instanceof Error && error.message
            ? error.message
            : t("settings.shortcuts.saveFailed"),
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
        text: t("settings.shortcuts.resetMsg"),
      });
    } catch (error) {
      setStatusMessage({
        kind: "error",
        text:
          error instanceof Error && error.message
            ? error.message
            : t("settings.shortcuts.resetFailed"),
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
            : t("settings.shortcuts.micTestErrorFallback"),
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
          {t("settings.shortcuts.title")}
        </h2>
        <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
          {t("settings.shortcuts.subtitle")}
        </p>
      </div>

      {/* Global Shortcuts Card */}
      <div className="rounded-lg border border-border bg-card/65 p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2 text-sm font-medium text-foreground">
            <Keyboard className="h-4 w-4 text-primary" aria-hidden="true" />
            {t("settings.shortcuts.cardTitle")}
          </div>
          {!isDesktopShell ? (
            <Badge variant="muted">
              {t("settings.shortcuts.desktopOnlyBadge")}
            </Badge>
          ) : null}
        </div>

        {!isDesktopShell ? (
          <p className="rounded-md border border-border/70 bg-sidebar/60 px-3 py-2 text-xs text-muted-foreground">
            {t("settings.shortcuts.browserNotice")}
          </p>
        ) : null}

        <div className="divide-y divide-border/60">
          {shortcutRows.map((row) => {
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
                        <Badge variant="success">
                          {t("settings.shortcuts.statusRegistered")}
                        </Badge>
                      ) : liveStatus.state === "disabled" ? (
                        <Badge variant="muted">
                          {t("settings.shortcuts.statusDisabled")}
                        </Badge>
                      ) : (
                        <Badge
                          variant="warning"
                          title={
                            liveStatus.detail ??
                            t("settings.shortcuts.conflictFallback")
                          }
                        >
                          {liveStatus.state === "conflict"
                            ? t("settings.shortcuts.statusConflict")
                            : t("settings.shortcuts.statusInvalid")}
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
                    aria-label={t("settings.shortcuts.recordAria", {
                      label: row.label,
                    })}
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
                      ? t("settings.shortcuts.capturing")
                      : currentValue || t("settings.shortcuts.unbound")}
                  </button>

                  {currentValue ? (
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon"
                      aria-label={t("settings.shortcuts.clearAria", {
                        label: row.label,
                      })}
                      title={t("settings.shortcuts.clearTitle")}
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
          {t("settings.shortcuts.tip")}
        </p>
      </div>

      {/* Voice Input & STT Card */}
      <div className="rounded-lg border border-border bg-card/65 p-4 space-y-4">
        <div className="flex items-center gap-2 text-sm font-medium text-foreground">
          <Mic className="h-4 w-4 text-primary" aria-hidden="true" />
          {t("settings.shortcuts.voiceCardTitle")}
        </div>

        <div className="space-y-1.5">
          <div className="text-xs font-medium text-foreground">
            {t("settings.shortcuts.triggerModeLabel")}
          </div>
          <RadioPills
            name="settings-voice-trigger-mode"
            legend={t("settings.shortcuts.triggerModeLegend")}
            value={voiceTriggerMode}
            options={triggerModeOptions}
            onChange={setVoiceTriggerMode}
          />
          <p className="text-[11px] text-muted-foreground">
            {t("settings.shortcuts.triggerModeHint")}
          </p>
        </div>

        <div className="space-y-1.5">
          <div className="text-xs font-medium text-foreground">
            {t("settings.shortcuts.inGameModeLabel")}
          </div>
          <RadioPills
            name="settings-voice-in-game-mode"
            legend={t("settings.shortcuts.inGameModeLegend")}
            value={voiceInGameMode}
            options={inGameModeOptions}
            onChange={setVoiceInGameMode}
          />
          <p className="text-[11px] text-muted-foreground">
            {t("settings.shortcuts.inGameModeHint")}
          </p>
        </div>

        {/* Microphone Selector */}
        <div className="space-y-1.5">
          <div className="flex items-center justify-between gap-2">
            <label
              htmlFor={micSelectId}
              className="text-xs font-medium text-foreground"
            >
              {t("settings.shortcuts.micLabel")}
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
              {t("settings.voice.refreshDevices")}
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
            <option value="">{t("settings.shortcuts.micDefault")}</option>
            {hasSavedMissingMic ? (
              <option value={voiceInputDevice}>
                {t("settings.shortcuts.micMissing", { name: voiceInputDevice })}
              </option>
            ) : null}
            {audioInputDevices.map((device) => (
              <option key={device.name} value={device.name}>
                {device.name}
                {device.is_default ? t("settings.voice.defaultTag") : ""}
              </option>
            ))}
          </select>
        </div>

        {/* STT Provider & Model */}
        <div className="space-y-2">
          <div className="text-xs font-medium text-foreground">
            {t("settings.shortcuts.sttProviderLabel")}
          </div>
          <RadioPills
            name="settings-voice-stt-provider"
            legend={t("settings.shortcuts.sttProviderLegend")}
            value={voiceSttProvider}
            options={sttProviderOptions}
            onChange={setVoiceSttProvider}
          />

          <div className="space-y-1.5 pt-1">
            <label
              htmlFor={sttModelInputId}
              className="block text-xs font-medium text-foreground"
            >
              {t("settings.shortcuts.sttModelLabel")}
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
              placeholder={t("settings.shortcuts.sttModelPlaceholder")}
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
          {t("settings.shortcuts.cueEnabled")}
        </label>

        {/* Diagnostic 3-second Mic + STT test box */}
        <div className="rounded-md border border-border/80 bg-sidebar/60 p-3 space-y-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <div className="text-xs font-medium text-foreground">
                {t("settings.shortcuts.micTestTitle")}
              </div>
              <p className="text-[11px] text-muted-foreground">
                {t("settings.shortcuts.micTestDesc")}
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
              {isTestingVoice
                ? t("settings.shortcuts.micTestRunning")
                : t("settings.shortcuts.micTestButton")}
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
                  {voiceTestResult.ok
                    ? t("settings.shortcuts.micTestPassed")
                    : t("settings.shortcuts.micTestFailed")}
                </span>
                <span className="font-mono text-[11px] text-muted-foreground">
                  {voiceTestResult.device_name ??
                    t("settings.shortcuts.micTestDefaultDevice")}{" "}
                  ·{" "}
                  {t("settings.shortcuts.micTestLevel", {
                    percent: signalPercent,
                  })}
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
                  {t("settings.shortcuts.micTestTranscript")}
                  <span className="font-medium">
                    {voiceTestResult.transcript ||
                      t("settings.shortcuts.micTestEmptyTranscript")}
                  </span>
                </p>
              ) : (
                <p className="text-destructive">
                  {voiceTestResult.error ??
                    t("settings.shortcuts.micTestErrorFallback")}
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
          {t("settings.shortcuts.save")}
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
          {t("settings.voice.reset")}
        </Button>
      </div>
    </form>
  );
}
