import {
  ChevronDown,
  Loader2,
  Play,
  RefreshCw,
  RotateCcw,
  Volume2,
  VolumeX,
} from "lucide-react";
import { useEffect, useId, useState, type CSSProperties, type FormEvent } from "react";
import { useI18n } from "../../i18n";
import { cn } from "../../lib/cn";
import type {
  AppSettingsViewPayload,
  AudioOutputDevicePayload,
  SettingsUpdateRequestPayload,
  SettingsUpdateResponsePayload,
  TTSPreviewRequestPayload,
  TTSPreviewResponsePayload,
  TTSStatusPayload,
} from "../../types/events";
import { Button } from "../ui/button";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "../ui/collapsible";

export interface VoiceAudioSectionProps {
  settings: AppSettingsViewPayload;
  ttsStatus: TTSStatusPayload;
  audioDevices: AudioOutputDevicePayload[];
  isLoadingDevices: boolean;
  liveVolume: number;
  isSaving: boolean;
  isPreviewing: boolean;
  onLiveVolumeChange: (volume: number, options?: { commit?: boolean }) => void;
  onToggleMute: () => Promise<void>;
  onRefreshAudioDevices: () => Promise<AudioOutputDevicePayload[]>;
  onSaveSettings: (
    patch: SettingsUpdateRequestPayload,
  ) => Promise<SettingsUpdateResponsePayload>;
  onPreviewVoice: (
    payload?: TTSPreviewRequestPayload,
  ) => Promise<TTSPreviewResponsePayload>;
}

const VOICE_RESET_FIELDS = [
  "tts_volume",
  "tts_output_device",
  "tts_enabled_default",
  "tts_model",
  "tts_voice",
  "tts_speed",
  "tts_instructions",
  "assistant_persona_prompt",
];

export function VoiceAudioSection({
  settings,
  ttsStatus,
  audioDevices,
  isLoadingDevices,
  liveVolume,
  isSaving,
  isPreviewing,
  onLiveVolumeChange,
  onToggleMute,
  onRefreshAudioDevices,
  onSaveSettings,
  onPreviewVoice,
}: VoiceAudioSectionProps) {
  const { t } = useI18n();
  const idPrefix = useId();
  const volumeSliderId = `${idPrefix}-volume`;
  const speedSliderId = `${idPrefix}-speed`;
  const deviceSelectId = `${idPrefix}-device`;
  const modelInputId = `${idPrefix}-model`;
  const voiceInputId = `${idPrefix}-voice`;
  const personaInputId = `${idPrefix}-persona`;

  const [selectedDevice, setSelectedDevice] = useState<string>(
    settings.values.tts_output_device ?? "",
  );
  const [ttsModel, setTtsModel] = useState<string>(settings.values.tts_model);
  const [ttsVoice, setTtsVoice] = useState<string>(settings.values.tts_voice);
  const [ttsSpeed, setTtsSpeed] = useState<number>(settings.values.tts_speed);
  const [ttsEnabledDefault, setTtsEnabledDefault] = useState<boolean>(
    settings.values.tts_enabled_default,
  );
  const [assistantPersonaPrompt, setAssistantPersonaPrompt] = useState<string>(
    settings.values.assistant_persona_prompt ?? "",
  );
  const [customIdsOpen, setCustomIdsOpen] = useState(false);
  const [statusMessage, setStatusMessage] = useState<{
    kind: "success" | "error";
    text: string;
  } | null>(null);

  useEffect(() => {
    setSelectedDevice(settings.values.tts_output_device ?? "");
    setTtsModel(settings.values.tts_model);
    setTtsVoice(settings.values.tts_voice);
    setTtsSpeed(settings.values.tts_speed);
    setTtsEnabledDefault(settings.values.tts_enabled_default);
    setAssistantPersonaPrompt(settings.values.assistant_persona_prompt ?? "");
  }, [settings]);

  useEffect(() => {
    void onRefreshAudioDevices();
  }, [onRefreshAudioDevices]);

  const volumePercent = Math.round(liveVolume * 100);
  const volumeSliderProgress = `${Math.max(0, Math.min(100, (volumePercent / 150) * 100))}%`;
  const clampedSpeed = Math.max(0.5, Math.min(2.0, ttsSpeed));
  const speedSliderProgress = `${((clampedSpeed - 0.5) / 1.5) * 100}%`;

  const handleSaveAudioForm = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setStatusMessage(null);
    try {
      await onSaveSettings({
        tts_volume: liveVolume,
        tts_output_device: selectedDevice.trim() ? selectedDevice.trim() : null,
        tts_enabled_default: ttsEnabledDefault,
        tts_model: ttsModel.trim() || null,
        tts_voice: ttsVoice.trim() || null,
        tts_speed: Number(ttsSpeed.toFixed(2)),
        tts_instructions: null,
        assistant_persona_prompt: assistantPersonaPrompt.trim()
          ? assistantPersonaPrompt.trim()
          : null,
      });
      setStatusMessage({
        kind: "success",
        text: t("settings.voice.savedMsg"),
      });
    } catch (error) {
      setStatusMessage({
        kind: "error",
        text:
          error instanceof Error && error.message
            ? error.message
            : t("settings.voice.saveFailed"),
      });
    }
  };

  const handleResetDefaults = async () => {
    setStatusMessage(null);
    try {
      await onSaveSettings({ reset_fields: VOICE_RESET_FIELDS });
      setStatusMessage({
        kind: "success",
        text: t("settings.voice.resetMsg"),
      });
    } catch (error) {
      setStatusMessage({
        kind: "error",
        text:
          error instanceof Error && error.message
            ? error.message
            : t("settings.voice.resetFailed"),
      });
    }
  };

  const handlePreview = async () => {
    setStatusMessage(null);
    try {
      const response = await onPreviewVoice({
        model: ttsModel.trim() || null,
        voice: ttsVoice.trim() || null,
        speed: Number(ttsSpeed.toFixed(2)),
        volume: liveVolume,
        output_device: selectedDevice.trim() ? selectedDevice.trim() : null,
      });
      setStatusMessage({
        kind: "success",
        text: t("settings.voice.previewSuccess", {
          ttfa: Math.round(response.ttfa_seconds * 1000),
          device:
            response.output_device ?? t("settings.voice.previewFallbackDevice"),
        }),
      });
    } catch (error) {
      setStatusMessage({
        kind: "error",
        text:
          error instanceof Error && error.message
            ? error.message
            : t("settings.voice.previewFailed"),
      });
    }
  };

  const deviceNames = new Set(audioDevices.map((device) => device.name));
  const hasSavedMissingDevice =
    Boolean(selectedDevice) && !deviceNames.has(selectedDevice);

  return (
    <form
      aria-labelledby={`${idPrefix}-heading`}
      onSubmit={(event) => void handleSaveAudioForm(event)}
      className="space-y-4"
    >
      <div>
        <h2
          id={`${idPrefix}-heading`}
          className="text-base font-semibold text-foreground"
        >
          {t("settings.voice.title")}
        </h2>
        <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
          {t("settings.voice.subtitle")}
        </p>
      </div>

      {/* Real-time Volume Card */}
      <div className="rounded-lg border border-border bg-card/65 p-4 space-y-3">
        <div className="flex items-center justify-between gap-2">
          <label
            htmlFor={volumeSliderId}
            className="text-sm font-medium text-foreground"
          >
            {t("settings.voice.liveVolume")}
          </label>
          <div className="flex items-center gap-2">
            <span className="font-mono text-xs tabular-nums text-primary">
              {volumePercent}%
            </span>
            <Button
              type="button"
              variant={ttsStatus.muted ? "dangerSoft" : "secondary"}
              size="sm"
              aria-pressed={ttsStatus.muted}
              onClick={() => void onToggleMute()}
              className="h-7 px-2"
            >
              {ttsStatus.muted ? (
                <VolumeX className="h-3.5 w-3.5" aria-hidden="true" />
              ) : (
                <Volume2 className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              {ttsStatus.muted
                ? t("settings.voice.muted")
                : t("settings.voice.mute")}
            </Button>
          </div>
        </div>

        <input
          id={volumeSliderId}
          name="tts_volume"
          type="range"
          min={0}
          max={150}
          step={5}
          value={volumePercent}
          aria-valuetext={`${volumePercent}%`}
          onChange={(changeEvent) =>
            onLiveVolumeChange(Number(changeEvent.target.value) / 100, {
              commit: false,
            })
          }
          onPointerUp={(pointerEvent) =>
            onLiveVolumeChange(
              Number((pointerEvent.currentTarget as HTMLInputElement).value) /
                100,
              { commit: true },
            )
          }
          onKeyUp={(keyEvent) =>
            onLiveVolumeChange(
              Number((keyEvent.currentTarget as HTMLInputElement).value) / 100,
              { commit: true },
            )
          }
          onBlur={(blurEvent) =>
            onLiveVolumeChange(Number(blurEvent.currentTarget.value) / 100, {
              commit: true,
            })
          }
          style={
            {
              "--slider-progress": volumeSliderProgress,
            } as CSSProperties
          }
          className="range-slider"
        />

        <div className="flex items-center justify-between text-[11px] text-muted-foreground">
          <span>{t("settings.voice.volZero")}</span>
          <span>{t("settings.voice.volNormal")}</span>
          <span className={volumePercent > 100 ? "text-warning" : ""}>
            {t("settings.voice.volBoost")}
          </span>
        </div>
      </div>

      {/* AI Personality & Speaking Tone (LLM replies — live hot-reload for Watch & Agent) */}
      <div className="rounded-lg border border-border bg-card/65 p-4 space-y-2.5">
        <div className="space-y-1">
          <label
            htmlFor={personaInputId}
            className="block text-sm font-medium text-foreground"
          >
            {t("settings.voice.personaTitle")}
          </label>
          <p className="text-[11px] leading-relaxed text-muted-foreground">
            {t("settings.voice.personaDesc")}
          </p>
        </div>

        {settings.presets.persona_presets &&
        settings.presets.persona_presets.length > 0 ? (
          <div className="flex flex-wrap gap-1.5">
            {settings.presets.persona_presets.map((preset) => {
              const isSelected =
                assistantPersonaPrompt.trim() === preset.prompt.trim();
              return (
                <button
                  key={preset.id}
                  type="button"
                  onClick={() => setAssistantPersonaPrompt(preset.prompt)}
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

        <textarea
          id={personaInputId}
          name="assistant_persona_prompt"
          rows={2}
          maxLength={400}
          value={assistantPersonaPrompt}
          onChange={(changeEvent) =>
            setAssistantPersonaPrompt(changeEvent.target.value)
          }
          placeholder={t("settings.voice.personaPlaceholder")}
          className="w-full resize-y rounded-md border border-border bg-input px-3 py-2 text-xs text-foreground placeholder:text-muted-foreground/70 focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-primary"
        />
      </div>

      {/* Output Device & Voice Synthesis Config */}
      <div className="rounded-lg border border-border bg-card/65 p-4 space-y-4">
        <div className="space-y-1.5">
          <div className="flex items-center justify-between gap-2">
            <label
              htmlFor={deviceSelectId}
              className="text-xs font-medium text-foreground"
            >
              {t("settings.voice.outputDevice")}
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
            id={deviceSelectId}
            name="tts_output_device"
            value={selectedDevice}
            onChange={(changeEvent) => setSelectedDevice(changeEvent.target.value)}
            className="w-full rounded-md border border-border bg-input px-3 py-2 text-xs text-foreground focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-primary"
          >
            <option value="">{t("settings.voice.systemDefaultDevice")}</option>
            {hasSavedMissingDevice ? (
              <option value={selectedDevice}>
                {t("settings.voice.missingDevice", { name: selectedDevice })}
              </option>
            ) : null}
            {audioDevices.map((device) => (
              <option key={device.name} value={device.name}>
                {device.name}
                {device.is_default ? t("settings.voice.defaultTag") : ""}
              </option>
            ))}
          </select>
        </div>

        {/* Speed Slider */}
        <div className="space-y-1.5">
          <div className="flex items-center justify-between">
            <label
              htmlFor={speedSliderId}
              className="text-xs font-medium text-foreground"
            >
              {t("settings.voice.speed")}
            </label>
            <span className="font-mono text-xs tabular-nums text-foreground">
              {ttsSpeed.toFixed(2)}×
            </span>
          </div>
          <input
            id={speedSliderId}
            name="tts_speed"
            type="range"
            min={0.5}
            max={2.0}
            step={0.02}
            value={clampedSpeed}
            aria-valuetext={t("settings.voice.speedAria", {
              speed: ttsSpeed.toFixed(2),
            })}
            onChange={(changeEvent) => setTtsSpeed(Number(changeEvent.target.value))}
            style={
              {
                "--slider-progress": speedSliderProgress,
              } as CSSProperties
            }
            className="range-slider"
          />
          <div className="flex items-center justify-between text-[11px] text-muted-foreground">
            <span>{t("settings.voice.speedSlow")}</span>
            <span>{t("settings.voice.speedRecommended")}</span>
            <span>{t("settings.voice.speedFast")}</span>
          </div>
        </div>

        {/* TTS Model */}
        <div className="space-y-1.5">
          <div className="text-xs font-medium text-foreground">
            {t("settings.voice.model")}
          </div>
          <div className="flex flex-wrap gap-1.5">
            {settings.presets.tts_models.map((preset) => {
              const isSelected = ttsModel === preset.id;
              return (
                <button
                  key={preset.id}
                  type="button"
                  onClick={() => {
                    setTtsModel(preset.id);
                    setTtsVoice(preset.default_voice);
                  }}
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
        </div>

        {/* TTS Voice */}
        <div className="space-y-1.5">
          <div className="text-xs font-medium text-foreground">
            {t("settings.voice.voiceId")}
          </div>
          <div className="flex flex-wrap gap-1.5">
            {settings.presets.tts_voices.map((voicePreset) => {
              const isSelected = ttsVoice === voicePreset.id;
              return (
                <button
                  key={voicePreset.id}
                  type="button"
                  onClick={() => {
                    setTtsModel(voicePreset.model);
                    setTtsVoice(voicePreset.id);
                  }}
                  className={
                    isSelected
                      ? "rounded-md border border-primary/70 bg-primary/15 px-2.5 py-1 text-xs font-medium text-primary cursor-pointer"
                      : "rounded-md border border-border bg-muted/40 px-2.5 py-1 text-xs text-muted-foreground hover:text-foreground cursor-pointer"
                  }
                >
                  {voicePreset.label}
                </button>
              );
            })}
          </div>
        </div>

        {/* Custom Raw Model / Voice ID (collapsed by default) */}
        <Collapsible
          open={customIdsOpen}
          onOpenChange={setCustomIdsOpen}
          className="rounded-md border border-border/80 bg-background/50"
        >
          <CollapsibleTrigger asChild>
            <button
              type="button"
              className="flex w-full select-none items-center justify-between gap-2 px-3 py-2 text-xs font-medium text-muted-foreground hover:text-foreground focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-primary cursor-pointer"
            >
              <span>{t("settings.voice.customIdToggle")}</span>
              <ChevronDown
                className={cn(
                  "h-3.5 w-3.5 transition-transform duration-150",
                  customIdsOpen && "rotate-180",
                )}
                aria-hidden="true"
              />
            </button>
          </CollapsibleTrigger>

          <CollapsibleContent className="space-y-3 border-t border-border/70 px-3 py-3">
            <div className="space-y-1.5">
              <label
                htmlFor={modelInputId}
                className="block text-xs text-muted-foreground"
              >
                {t("settings.voice.model")}
              </label>
              <input
                id={modelInputId}
                name="tts_model"
                type="text"
                value={ttsModel}
                onChange={(changeEvent) => setTtsModel(changeEvent.target.value)}
                autoCorrect="off"
                autoCapitalize="none"
                spellCheck={false}
                placeholder="bytedance-seed/seed-tts-3-0"
                className="w-full rounded-md border border-border bg-input px-3 py-2 font-mono text-xs text-foreground placeholder:text-muted-foreground/70 focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-primary"
              />
            </div>

            <div className="space-y-1.5">
              <label
                htmlFor={voiceInputId}
                className="block text-xs text-muted-foreground"
              >
                {t("settings.voice.voiceId")}
              </label>
              <input
                id={voiceInputId}
                name="tts_voice"
                type="text"
                value={ttsVoice}
                onChange={(changeEvent) => setTtsVoice(changeEvent.target.value)}
                autoCorrect="off"
                autoCapitalize="none"
                spellCheck={false}
                placeholder="multi_female_kailangjiejie_v3_uranus_bigtts"
                className="w-full rounded-md border border-border bg-input px-3 py-2 font-mono text-xs text-foreground placeholder:text-muted-foreground/70 focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-primary"
              />
            </div>
          </CollapsibleContent>
        </Collapsible>

        <label className="inline-flex select-none items-center gap-2 text-xs text-foreground cursor-pointer">
          <input
            type="checkbox"
            checked={ttsEnabledDefault}
            onChange={(changeEvent) =>
              setTtsEnabledDefault(changeEvent.target.checked)
            }
            className="h-3.5 w-3.5 rounded border-border"
          />
          {t("settings.voice.enableByDefault")}
        </label>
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
        <Button
          type="button"
          variant="secondary"
          size="md"
          disabled={isPreviewing}
          onClick={() => void handlePreview()}
        >
          {isPreviewing ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
          ) : (
            <Play className="h-3.5 w-3.5" aria-hidden="true" />
          )}
          {t("settings.voice.preview")}
        </Button>

        <Button type="submit" variant="primary" size="md" disabled={isSaving}>
          {isSaving ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
          ) : null}
          {t("settings.voice.save")}
        </Button>

        <Button
          type="button"
          variant="ghost"
          size="md"
          disabled={isSaving}
          onClick={() => void handleResetDefaults()}
          className="text-muted-foreground hover:text-foreground"
        >
          <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
          {t("settings.voice.reset")}
        </Button>
      </div>
    </form>
  );
}
