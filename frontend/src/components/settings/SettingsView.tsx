import {
  ArrowLeft,
  Keyboard,
  KeyRound,
  Loader2,
  Sliders,
  Volume2,
} from "lucide-react";
import { useI18n, type AppLanguage, type TranslationKey } from "../../i18n";
import { cn } from "../../lib/cn";
import type {
  DesktopWindowLayoutMode,
  ShortcutRegistrationStatusPayload,
} from "../../lib/tauriDesktop";
import type {
  AppSettingsViewPayload,
  AudioInputDevicePayload,
  AudioOutputDevicePayload,
  ProviderCatalogsOverviewPayload,
  ProviderModelsRequestPayload,
  SettingsUpdateRequestPayload,
  SettingsUpdateResponsePayload,
  SingleProviderCatalogResponsePayload,
  TestApiKeyRequestPayload,
  TestApiKeyResponsePayload,
  TTSPreviewRequestPayload,
  TTSPreviewResponsePayload,
  TTSStatusPayload,
  VoiceTestRequestPayload,
  VoiceTestResponsePayload,
} from "../../types/events";
import { Button } from "../ui/button";
import { GeneralSection } from "./GeneralSection";
import { ProvidersModelsSection } from "./ProvidersModelsSection";
import { ShortcutsVoiceSection } from "./ShortcutsVoiceSection";
import { VoiceAudioSection } from "./VoiceAudioSection";

export type SettingsTabId =
  | "providers_models"
  | "voice_audio"
  | "shortcuts_voice"
  | "general";

interface SettingsTabItem {
  readonly id: SettingsTabId;
  readonly labelKey: TranslationKey;
  readonly icon: typeof KeyRound;
}

const SETTINGS_TABS: readonly SettingsTabItem[] = [
  {
    id: "providers_models",
    labelKey: "settings.tab.providers_models",
    icon: KeyRound,
  },
  { id: "voice_audio", labelKey: "settings.tab.voice_audio", icon: Volume2 },
  {
    id: "shortcuts_voice",
    labelKey: "settings.tab.shortcuts_voice",
    icon: Keyboard,
  },
  { id: "general", labelKey: "settings.tab.general", icon: Sliders },
];

export interface SettingsViewProps {
  activeTab: SettingsTabId;
  onTabChange: (nextTab: SettingsTabId) => void;
  onClose: () => void;
  settings: AppSettingsViewPayload | null;
  isLoadingSettings: boolean;
  activeSessionRunning: boolean;
  ttsStatus: TTSStatusPayload;
  audioDevices: AudioOutputDevicePayload[];
  audioInputDevices: AudioInputDevicePayload[];
  isLoadingDevices: boolean;
  liveVolume: number;
  isSaving: boolean;
  isPreviewing: boolean;
  isTestingVoice: boolean;
  isDesktopShell: boolean;
  desktopLayoutMode: DesktopWindowLayoutMode;
  activeGameSlug?: string | null;
  shortcutStatuses: ShortcutRegistrationStatusPayload[];
  onToggleOverlayInteractive?: () => Promise<void>;
  onRefreshSettings: () => Promise<AppSettingsViewPayload | null>;
  onRefreshAudioDevices: () => Promise<AudioOutputDevicePayload[]>;
  onLiveVolumeChange: (volume: number, options?: { commit?: boolean }) => void;
  onToggleMute: () => Promise<void>;
  onSaveSettings: (
    patch: SettingsUpdateRequestPayload,
  ) => Promise<SettingsUpdateResponsePayload>;
  onPreviewVoice: (
    payload?: TTSPreviewRequestPayload,
  ) => Promise<TTSPreviewResponsePayload>;
  onTestApiKey: (
    payload: TestApiKeyRequestPayload,
  ) => Promise<TestApiKeyResponsePayload>;
  onLoadAllProviderModels: (options?: {
    refresh?: boolean;
  }) => Promise<ProviderCatalogsOverviewPayload>;
  onLoadProviderModels: (
    payload: ProviderModelsRequestPayload,
  ) => Promise<SingleProviderCatalogResponsePayload>;
  onTestVoiceInput: (
    payload?: VoiceTestRequestPayload,
  ) => Promise<VoiceTestResponsePayload>;
  onSuspendGlobalShortcuts: (suspended: boolean) => Promise<void>;
  onCaptureShortcutChange?: (capturing: boolean) => void;
  onChangeDesktopLayoutMode: (mode: DesktopWindowLayoutMode) => Promise<void>;
  onChangeAppLanguage?: (language: AppLanguage) => Promise<void>;
}

export function SettingsView({
  activeTab,
  onTabChange,
  onClose,
  settings,
  isLoadingSettings,
  activeSessionRunning,
  ttsStatus,
  audioDevices,
  audioInputDevices,
  isLoadingDevices,
  liveVolume,
  isSaving,
  isPreviewing,
  isTestingVoice,
  isDesktopShell,
  desktopLayoutMode,
  activeGameSlug = null,
  shortcutStatuses,
  onToggleOverlayInteractive,
  onRefreshSettings,
  onRefreshAudioDevices,
  onLiveVolumeChange,
  onToggleMute,
  onSaveSettings,
  onPreviewVoice,
  onTestApiKey,
  onLoadAllProviderModels,
  onLoadProviderModels,
  onTestVoiceInput,
  onSuspendGlobalShortcuts,
  onCaptureShortcutChange,
  onChangeDesktopLayoutMode,
  onChangeAppLanguage,
}: SettingsViewProps) {
  const { t } = useI18n();

  return (
    <section
      aria-label={t("settings.sectionAria")}
      className="flex min-h-0 flex-1 flex-col overflow-clip bg-background"
    >
      {/* Settings Header */}
      <div className="flex shrink-0 items-center justify-between gap-2 border-b border-border bg-sidebar/70 px-4 py-2.5">
        <div className="flex items-center gap-2 min-w-0">
          <Button
            type="button"
            variant="secondary"
            size="sm"
            onClick={onClose}
            className="h-8 px-2.5"
          >
            <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
            {t("settings.backToChat")}
          </Button>
          <span className="truncate text-sm font-semibold text-foreground">
            {t("settings.title")}
          </span>
        </div>
        <span className="hidden sm:inline text-[11px] text-muted-foreground">
          {t("settings.escHint")}
        </span>
      </div>

      {/* Body: Left Rail on >=768px, Top Horizontal Tab Strip below 768px */}
      <div className="flex min-h-0 flex-1 flex-col overflow-clip md:flex-row">
        <nav
          aria-label={t("settings.navAria")}
          className="flex shrink-0 gap-1 overflow-x-auto border-b border-border bg-sidebar/45 p-2 md:w-52 md:flex-col md:overflow-x-visible md:border-r md:border-b-0 md:p-3"
        >
          {SETTINGS_TABS.map((tab) => {
            const Icon = tab.icon;
            const isSelected = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                aria-current={isSelected ? "page" : undefined}
                onClick={() => onTabChange(tab.id)}
                className={cn(
                  "flex shrink-0 items-center gap-2 rounded-md px-3 py-2 text-xs font-medium transition-colors cursor-pointer focus-visible:outline-2 focus-visible:outline-primary",
                  isSelected
                    ? "bg-primary/15 text-primary border border-primary/40"
                    : "text-muted-foreground border border-transparent hover:bg-muted/60 hover:text-foreground",
                )}
              >
                <Icon className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span className="whitespace-nowrap">{t(tab.labelKey)}</span>
              </button>
            );
          })}
        </nav>

        <div className="relative min-h-0 flex-1 overflow-y-auto overscroll-contain [scrollbar-gutter:stable] px-4 py-4 md:px-6 md:py-5">
          <div className="mx-auto max-w-2xl">
            {!settings ? (
              <div className="flex flex-col items-center justify-center rounded-lg border border-border bg-card/50 px-6 py-10 text-center">
                {isLoadingSettings ? (
                  <>
                    <Loader2
                      className="h-5 w-5 animate-spin text-primary"
                      aria-hidden="true"
                    />
                    <p className="mt-2 text-xs text-muted-foreground">
                      {t("settings.loading")}
                    </p>
                  </>
                ) : (
                  <>
                    <p className="text-sm font-medium text-foreground">
                      {t("settings.unavailableTitle")}
                    </p>
                    <p className="mt-1 text-xs text-muted-foreground">
                      {t("settings.unavailableBody")}
                    </p>
                    <Button
                      type="button"
                      variant="secondary"
                      size="sm"
                      onClick={() => void onRefreshSettings()}
                      className="mt-3"
                    >
                      {t("settings.reload")}
                    </Button>
                  </>
                )}
              </div>
            ) : activeTab === "providers_models" ? (
              <ProvidersModelsSection
                settings={settings}
                activeSessionRunning={activeSessionRunning}
                isSaving={isSaving}
                onSaveSettings={onSaveSettings}
                onTestApiKey={onTestApiKey}
                onLoadAllProviderModels={onLoadAllProviderModels}
                onLoadProviderModels={onLoadProviderModels}
              />
            ) : activeTab === "voice_audio" ? (
              <VoiceAudioSection
                settings={settings}
                ttsStatus={ttsStatus}
                audioDevices={audioDevices}
                isLoadingDevices={isLoadingDevices}
                liveVolume={liveVolume}
                isSaving={isSaving}
                isPreviewing={isPreviewing}
                onLiveVolumeChange={onLiveVolumeChange}
                onToggleMute={onToggleMute}
                onRefreshAudioDevices={onRefreshAudioDevices}
                onSaveSettings={onSaveSettings}
                onPreviewVoice={onPreviewVoice}
              />
            ) : activeTab === "shortcuts_voice" ? (
              <ShortcutsVoiceSection
                settings={settings}
                isDesktopShell={isDesktopShell}
                audioInputDevices={audioInputDevices}
                isLoadingDevices={isLoadingDevices}
                isSaving={isSaving}
                isTestingVoice={isTestingVoice}
                shortcutStatuses={shortcutStatuses}
                onRefreshAudioDevices={onRefreshAudioDevices}
                onSaveSettings={onSaveSettings}
                onTestVoiceInput={onTestVoiceInput}
                onSuspendGlobalShortcuts={onSuspendGlobalShortcuts}
                onCaptureStateChange={onCaptureShortcutChange}
              />
            ) : (
              <GeneralSection
                settings={settings}
                isDesktopShell={isDesktopShell}
                desktopLayoutMode={desktopLayoutMode}
                activeSessionRunning={activeSessionRunning}
                activeGameSlug={activeGameSlug}
                isSaving={isSaving}
                onChangeDesktopLayoutMode={onChangeDesktopLayoutMode}
                onChangeAppLanguage={onChangeAppLanguage}
                onNavigateToShortcuts={() => onTabChange("shortcuts_voice")}
                onToggleOverlayInteractive={onToggleOverlayInteractive}
                onSaveSettings={onSaveSettings}
              />
            )}
          </div>
        </div>
      </div>
    </section>
  );
}
