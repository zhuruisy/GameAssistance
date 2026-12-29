import {
  AlertTriangle,
  CheckCircle2,
  Loader2,
  Mic,
  RefreshCw,
} from "lucide-react";
import { useI18n } from "../../../i18n";
import type {
  AudioInputDevicePayload,
  SttModelPresetPayload,
  VoiceSttProvider,
  VoiceTestResponsePayload,
  VoiceTriggerMode,
} from "../../../types/events";
import { Button } from "../../ui/button";
import { RadioPills, type RadioPillOption } from "../../ui/radio-pills";

export interface VoiceInputSttCardProps {
  micSelectId: string;
  sttModelInputId: string;
  voiceTriggerMode: VoiceTriggerMode;
  triggerModeOptions: readonly RadioPillOption<VoiceTriggerMode>[];
  audioInputDevices: AudioInputDevicePayload[];
  voiceInputDevice: string;
  hasSavedMissingMic: boolean;
  isLoadingDevices: boolean;
  voiceSttProvider: VoiceSttProvider;
  sttProviderOptions: readonly RadioPillOption<VoiceSttProvider>[];
  sttPresetSuggestions: SttModelPresetPayload[];
  voiceSttModel: string;
  voiceCueEnabled: boolean;
  isTestingVoice: boolean;
  voiceTestResult: VoiceTestResponsePayload | null;
  signalPercent: number;
  onVoiceTriggerModeChange: (value: VoiceTriggerMode) => void;
  onRefreshAudioDevices: () => void;
  onVoiceInputDeviceChange: (value: string) => void;
  onVoiceSttProviderChange: (value: VoiceSttProvider) => void;
  onVoiceSttModelChange: (value: string) => void;
  onVoiceCueEnabledChange: (checked: boolean) => void;
  onTestVoice: () => void;
}

export function VoiceInputSttCard({
  micSelectId,
  sttModelInputId,
  voiceTriggerMode,
  triggerModeOptions,
  audioInputDevices,
  voiceInputDevice,
  hasSavedMissingMic,
  isLoadingDevices,
  voiceSttProvider,
  sttProviderOptions,
  sttPresetSuggestions,
  voiceSttModel,
  voiceCueEnabled,
  isTestingVoice,
  voiceTestResult,
  signalPercent,
  onVoiceTriggerModeChange,
  onRefreshAudioDevices,
  onVoiceInputDeviceChange,
  onVoiceSttProviderChange,
  onVoiceSttModelChange,
  onVoiceCueEnabledChange,
  onTestVoice,
}: VoiceInputSttCardProps) {
  const { t } = useI18n();

  return (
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
          onChange={onVoiceTriggerModeChange}
        />
        <p className="text-[11px] text-muted-foreground">
          {t("settings.shortcuts.triggerModeHint")}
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
            onClick={onRefreshAudioDevices}
            className="h-7 px-2 text-xs text-muted-foreground hover:text-foreground"
          >
            <RefreshCw
              className={isLoadingDevices ? "h-3 w-3 animate-spin" : "h-3 w-3"}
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
            onVoiceInputDeviceChange(changeEvent.target.value)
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
          onChange={onVoiceSttProviderChange}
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
                    onClick={() => onVoiceSttModelChange(preset.id)}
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
            onChange={(changeEvent) =>
              onVoiceSttModelChange(changeEvent.target.value)
            }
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
            onVoiceCueEnabledChange(changeEvent.target.checked)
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
            onClick={onTestVoice}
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
  );
}
