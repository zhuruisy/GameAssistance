import {
  ArrowLeft,
  Cpu,
  Keyboard,
  KeyRound,
  Loader2,
  Sliders,
  Volume2,
} from "lucide-react";
import type {
  DesktopWindowLayoutMode,
  ShortcutRegistrationStatusPayload,
} from "../../lib/tauriDesktop";
import { cn } from "../../lib/cn";
import type {
  AppSettingsViewPayload,
  AudioInputDevicePayload,
  AudioOutputDevicePayload,
  SettingsUpdateRequestPayload,
  SettingsUpdateResponsePayload,
  TestApiKeyRequestPayload,
  TestApiKeyResponsePayload,
  TTSPreviewRequestPayload,
  TTSPreviewResponsePayload,
  TTSStatusPayload,
  VoiceTestRequestPayload,
  VoiceTestResponsePayload,
} from "../../types/events";
import { Button } from "../ui/button";
import { ApiKeysSection } from "./ApiKeysSection";
import { GeneralSection } from "./GeneralSection";
import { ModelsSection } from "./ModelsSection";
import { ShortcutsVoiceSection } from "./ShortcutsVoiceSection";
import { VoiceAudioSection } from "./VoiceAudioSection";

export type SettingsTabId =
  | "api_keys"
  | "voice_audio"
  | "shortcuts_voice"
  | "models"
  | "general";

interface SettingsTabItem {
  readonly id: SettingsTabId;
  readonly label: string;
  readonly icon: typeof KeyRound;
}

const SETTINGS_TABS: readonly SettingsTabItem[] = [
  { id: "api_keys", label: "API 密钥", icon: KeyRound },
  { id: "voice_audio", label: "语音与声音", icon: Volume2 },
  { id: "shortcuts_voice", label: "快捷键与语音", icon: Keyboard },
  { id: "models", label: "模型偏好", icon: Cpu },
  { id: "general", label: "常规默认", icon: Sliders },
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
  shortcutStatuses: ShortcutRegistrationStatusPayload[];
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
  onTestVoiceInput: (
    payload?: VoiceTestRequestPayload,
  ) => Promise<VoiceTestResponsePayload>;
  onSuspendGlobalShortcuts: (suspended: boolean) => Promise<void>;
  onCaptureShortcutChange?: (capturing: boolean) => void;
  onChangeDesktopLayoutMode: (mode: DesktopWindowLayoutMode) => Promise<void>;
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
  shortcutStatuses,
  onRefreshSettings,
  onRefreshAudioDevices,
  onLiveVolumeChange,
  onToggleMute,
  onSaveSettings,
  onPreviewVoice,
  onTestApiKey,
  onTestVoiceInput,
  onSuspendGlobalShortcuts,
  onCaptureShortcutChange,
  onChangeDesktopLayoutMode,
}: SettingsViewProps) {
  return (
    <section
      aria-label="应用设置中心"
      className="flex min-h-0 flex-1 flex-col bg-background"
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
            返回对话
          </Button>
          <span className="truncate text-sm font-semibold text-foreground">
            应用设置中心
          </span>
        </div>
        <span className="hidden sm:inline text-[11px] text-muted-foreground">
          按 Esc 返回 · 后台观战持续运行
        </span>
      </div>

      {/* Body: Left Rail on >=768px, Top Horizontal Tab Strip below 768px */}
      <div className="flex min-h-0 flex-1 flex-col md:flex-row">
        <nav
          aria-label="设置分类导航"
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
                <span className="whitespace-nowrap">{tab.label}</span>
              </button>
            );
          })}
        </nav>

        <div className="min-h-0 flex-1 overflow-y-auto px-4 py-4 md:px-6 md:py-5">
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
                      正在载入应用设置...
                    </p>
                  </>
                ) : (
                  <>
                    <p className="text-sm font-medium text-foreground">
                      暂未获取到后端配置
                    </p>
                    <p className="mt-1 text-xs text-muted-foreground">
                      请确认本地 Python 后端服务（:8000）已连接后重试。
                    </p>
                    <Button
                      type="button"
                      variant="secondary"
                      size="sm"
                      onClick={() => void onRefreshSettings()}
                      className="mt-3"
                    >
                      重新载入
                    </Button>
                  </>
                )}
              </div>
            ) : activeTab === "api_keys" ? (
              <ApiKeysSection
                settings={settings}
                isSaving={isSaving}
                onSaveSettings={onSaveSettings}
                onTestApiKey={onTestApiKey}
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
            ) : activeTab === "models" ? (
              <ModelsSection
                settings={settings}
                activeSessionRunning={activeSessionRunning}
                isSaving={isSaving}
                onSaveSettings={onSaveSettings}
              />
            ) : (
              <GeneralSection
                settings={settings}
                isDesktopShell={isDesktopShell}
                desktopLayoutMode={desktopLayoutMode}
                isSaving={isSaving}
                onChangeDesktopLayoutMode={onChangeDesktopLayoutMode}
                onSaveSettings={onSaveSettings}
              />
            )}
          </div>
        </div>
      </div>
    </section>
  );
}
