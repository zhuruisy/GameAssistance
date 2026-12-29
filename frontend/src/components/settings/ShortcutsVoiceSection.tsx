import { Loader2, RotateCcw } from "lucide-react";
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
  AudioInputDevicePayload,
  SettingsUpdateRequestPayload,
  SettingsUpdateResponsePayload,
  VoiceSttProvider,
  VoiceTestRequestPayload,
  VoiceTestResponsePayload,
  VoiceTriggerMode,
} from "../../types/events";
import { Button } from "../ui/button";
import type { RadioPillOption } from "../ui/radio-pills";
import { GlobalShortcutsCard } from "./shortcuts-voice/GlobalShortcutsCard";
import {
  formatKeyboardEventToShortcut,
  SHORTCUT_VOICE_RESET_FIELDS,
  type ShortcutFieldKey,
  type ShortcutRowDefinition,
} from "./shortcuts-voice/shortcutFormatting";
import { VoiceInputSttCard } from "./shortcuts-voice/VoiceInputSttCard";

export { formatKeyboardEventToShortcut } from "./shortcuts-voice/shortcutFormatting";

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

  const proactiveCommentaryEnabled = Boolean(
    settings.values.proactive_commentary_enabled,
  );

  const shortcutRows = useMemo<readonly ShortcutRowDefinition[]>(() => {
    const baseRows: ShortcutRowDefinition[] = [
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
    ];
    if (proactiveCommentaryEnabled) {
      baseRows.push({
        field: "shortcut_pause",
        action: "toggle_pause",
        label: t("settings.shortcuts.pauseLabel"),
        description: t("settings.shortcuts.pauseDesc"),
        defaultValue: "Alt+Shift+P",
      });
    }
    baseRows.push({
      field: "shortcut_overlay_toggle",
      action: "toggle_overlay_interactive",
      label: t("settings.shortcuts.overlayToggleLabel"),
      description: t("settings.shortcuts.overlayToggleDesc"),
      defaultValue: "Alt+Shift+O",
    });
    return baseRows;
  }, [proactiveCommentaryEnabled, t]);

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
        voice_in_game_mode: "agent",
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

      <GlobalShortcutsCard
        isDesktopShell={isDesktopShell}
        shortcutRows={shortcutRows}
        shortcutDrafts={shortcutDrafts}
        capturingField={capturingField}
        statusByAction={statusByAction}
        onStartCapture={startCapturing}
        onStopCapture={stopCapturing}
        onClearShortcut={(field) =>
          setShortcutDrafts((previous) => ({
            ...previous,
            [field]: "",
          }))
        }
      />

      <VoiceInputSttCard
        micSelectId={micSelectId}
        sttModelInputId={sttModelInputId}
        voiceTriggerMode={voiceTriggerMode}
        triggerModeOptions={triggerModeOptions}
        audioInputDevices={audioInputDevices}
        voiceInputDevice={voiceInputDevice}
        hasSavedMissingMic={hasSavedMissingMic}
        isLoadingDevices={isLoadingDevices}
        voiceSttProvider={voiceSttProvider}
        sttProviderOptions={sttProviderOptions}
        sttPresetSuggestions={sttPresetSuggestions}
        voiceSttModel={voiceSttModel}
        voiceCueEnabled={voiceCueEnabled}
        isTestingVoice={isTestingVoice}
        voiceTestResult={voiceTestResult}
        signalPercent={signalPercent}
        onVoiceTriggerModeChange={setVoiceTriggerMode}
        onRefreshAudioDevices={() => void onRefreshAudioDevices()}
        onVoiceInputDeviceChange={setVoiceInputDevice}
        onVoiceSttProviderChange={setVoiceSttProvider}
        onVoiceSttModelChange={setVoiceSttModel}
        onVoiceCueEnabledChange={setVoiceCueEnabled}
        onTestVoice={() => void handleTestVoice()}
      />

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
