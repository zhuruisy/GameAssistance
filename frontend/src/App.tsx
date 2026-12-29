import { LazyMotion, domAnimation } from "motion/react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ChatFeed } from "./components/ChatFeed";
import { ConnectWindowCard } from "./components/ConnectWindowCard";
import { GameWikiDialog } from "./components/GameWikiDialog";
import { MatchStateDrawer } from "./components/MatchStateDrawer";
import { QuestionComposer } from "./components/QuestionComposer";
import { SessionHeader } from "./components/SessionHeader";
import {
  SettingsView,
  type SettingsTabId,
} from "./components/settings/SettingsView";
import { AppNotificationBanners } from "./components/workbench/AppNotificationBanners";
import { WideWorkbenchSidebar } from "./components/workbench/WideWorkbenchSidebar";
import { useAppSettings, type UseAppSettingsResult } from "./hooks/useAppSettings";
import { useMediaQuery } from "./hooks/useMediaQuery";
import {
  useWatchSession,
  type UseWatchSessionOptions,
  type WatchSessionActions,
} from "./hooks/useWatchSession";
import { I18nProvider, useI18n, type AppLanguage } from "./i18n";
import {
  applyColorPalette,
  COLOR_PALETTE_STORAGE_KEY,
  loadSavedColorPalette,
  normalizeColorPalette,
} from "./lib/colorPalettes";
import { resolveActivityPulseIconVariant } from "./lib/eventIconMap";
import type { WatchSessionState } from "./lib/sessionReducer";
import {
  applyDesktopWindowLayoutMode,
  fetchDesktopBackendStatus,
  isTauriDesktopRuntime,
  loadSavedDesktopLayoutMode,
  readWindowAlwaysOnTop,
  setDesktopOverlayInteractive,
  setDesktopShortcutsSuspended,
  setWindowAlwaysOnTop,
  syncDesktopGlobalShortcuts,
  syncDesktopOverlayTarget,
  type BackendStatusSnapshot,
  type DesktopWindowLayoutMode,
  type ShortcutRegistrationStatusPayload,
} from "./lib/tauriDesktop";

export interface AppProps {
  sessionOptions?: UseWatchSessionOptions;
}

interface AppContentProps {
  state: WatchSessionState;
  actions: WatchSessionActions;
  appSettings: UseAppSettingsResult;
  isDesktopShell: boolean;
  backendStatus: BackendStatusSnapshot | null;
  apiBaseUrl?: string;
  fetchImplementation?: typeof fetch;
}

function AppContent({
  state,
  actions,
  appSettings,
  isDesktopShell,
  backendStatus,
  apiBaseUrl,
  fetchImplementation,
}: AppContentProps) {
  const { setLanguage, t } = useI18n();
  const isWideLayout = useMediaQuery("(min-width: 840px)");
  const [desktopLayoutMode, setDesktopLayoutMode] =
    useState<DesktopWindowLayoutMode>(() => loadSavedDesktopLayoutMode());
  const [isAlwaysOnTop, setIsAlwaysOnTop] = useState(false);
  const [isAlwaysOnTopBusy, setIsAlwaysOnTopBusy] = useState(false);
  const hasUserToggledAlwaysOnTopReference = useRef(false);
  const [isControlBusy, setIsControlBusy] = useState(false);
  const [activeView, setActiveView] = useState<"chat" | "settings">("chat");
  const [settingsTab, setSettingsTab] =
    useState<SettingsTabId>("providers_models");
  const [shortcutStatuses, setShortcutStatuses] = useState<
    ShortcutRegistrationStatusPayload[]
  >([]);
  const [isCapturingShortcut, setIsCapturingShortcut] = useState(false);
  const [isWindowPickerOpen, setIsWindowPickerOpen] = useState(false);
  const [isWikiDialogOpen, setIsWikiDialogOpen] = useState(false);

  const hasChatMessages = state.chatMessages.length > 0;
  const [isConnectCardOpen, setIsConnectCardOpen] = useState(!hasChatMessages);
  const previousHasChatMessagesReference = useRef(hasChatMessages);
  const previousActiveReference = useRef(state.active);

  useEffect(() => {
    const hadMessages = previousHasChatMessagesReference.current;
    const wasActive = previousActiveReference.current;
    previousHasChatMessagesReference.current = hasChatMessages;
    previousActiveReference.current = state.active;

    if (!hadMessages && hasChatMessages) {
      setIsConnectCardOpen(false);
    } else if (hadMessages && !hasChatMessages) {
      setIsConnectCardOpen(true);
    } else if (wasActive && !state.active) {
      setIsConnectCardOpen(!hasChatMessages);
    }
  }, [hasChatMessages, state.active]);

  // Restore saved compact mode on Tauri desktop launch (default window is 1080x720 standard).
  useEffect(() => {
    if (!isDesktopShell) {
      return;
    }
    const savedMode = loadSavedDesktopLayoutMode();
    if (savedMode === "compact") {
      void applyDesktopWindowLayoutMode("compact").catch(() => {
        // Ignore non-fatal resize errors during desktop initialization.
      });
    }
  }, [isDesktopShell]);

  useEffect(() => {
    if (!isDesktopShell) {
      return;
    }
    let isDisposed = false;
    void readWindowAlwaysOnTop()
      .then((pinned) => {
        if (!isDisposed && !hasUserToggledAlwaysOnTopReference.current) {
          setIsAlwaysOnTop(pinned);
        }
      })
      .catch(() => {
        // Ignore non-fatal desktop pin read errors during initialization.
      });
    return () => {
      isDisposed = true;
    };
  }, [isDesktopShell]);

  // Sync OS global shortcuts inside Tauri whenever saved settings change.
  const shortcutPtt = appSettings.settings?.values.shortcut_ptt;
  const shortcutCancel = appSettings.settings?.values.shortcut_cancel;
  const shortcutMute = appSettings.settings?.values.shortcut_mute;
  const shortcutPause = appSettings.settings?.values.shortcut_pause;
  const shortcutOverlayToggle =
    appSettings.settings?.values.shortcut_overlay_toggle;
  const overlayEnabled = appSettings.settings?.values.overlay_enabled ?? true;
  const proactiveCommentaryEnabled = Boolean(
    appSettings.settings?.values.proactive_commentary_enabled,
  );
  const showTelemetry = Boolean(appSettings.settings?.values.show_telemetry);
  const voiceTriggerMode =
    appSettings.settings?.values.voice_trigger_mode ?? "hold";

  useEffect(() => {
    if (!isDesktopShell || !appSettings.settings) {
      return;
    }
    let isDisposed = false;
    void syncDesktopGlobalShortcuts({
      shortcut_ptt: shortcutPtt ?? null,
      shortcut_cancel: shortcutCancel ?? null,
      shortcut_mute: shortcutMute ?? null,
      shortcut_pause: proactiveCommentaryEnabled
        ? (shortcutPause ?? null)
        : null,
      shortcut_overlay_toggle: shortcutOverlayToggle ?? null,
      voice_trigger_mode: voiceTriggerMode,
    })
      .then((statuses) => {
        if (!isDisposed && Array.isArray(statuses)) {
          setShortcutStatuses(statuses);
        }
      })
      .catch(() => {
        // Ignore non-fatal IPC sync errors in dev/test environments.
      });
    return () => {
      isDisposed = true;
    };
  }, [
    isDesktopShell,
    appSettings.settings,
    shortcutPtt,
    shortcutCancel,
    shortcutMute,
    shortcutPause,
    shortcutOverlayToggle,
    proactiveCommentaryEnabled,
    voiceTriggerMode,
  ]);

  // Keep the click-through desktop overlay aligned with the active game window.
  useEffect(() => {
    if (!isDesktopShell) {
      return;
    }
    void syncDesktopOverlayTarget({
      active: state.active,
      enabled: overlayEnabled,
      target_hwnd: state.targetHwnd,
      target_title: state.targetLabel,
    }).catch(() => {
      // Ignore non-fatal IPC sync errors in dev/test environments.
    });
  }, [
    isDesktopShell,
    state.active,
    overlayEnabled,
    state.targetHwnd,
    state.targetLabel,
  ]);

  const handleSuspendGlobalShortcuts = useCallback(
    async (suspended: boolean): Promise<void> => {
      if (!isDesktopShell) {
        return;
      }
      try {
        await setDesktopShortcutsSuspended(suspended);
      } catch {
        // Ignore non-fatal IPC errors.
      }
    },
    [isDesktopShell],
  );

  // Pressing Escape in Settings view returns cleanly to Chat without firing watch cancel.
  useEffect(() => {
    if (activeView !== "settings" || isCapturingShortcut) {
      return;
    }
    const handleSettingsEscape = (keyboardEvent: globalThis.KeyboardEvent) => {
      if (keyboardEvent.key !== "Escape") {
        return;
      }
      if (keyboardEvent.isComposing || keyboardEvent.keyCode === 229) {
        return;
      }
      keyboardEvent.preventDefault();
      setActiveView("chat");
    };
    window.addEventListener("keydown", handleSettingsEscape);
    return () => {
      window.removeEventListener("keydown", handleSettingsEscape);
    };
  }, [activeView, isCapturingShortcut]);

  const handleToggleAlwaysOnTop = async (): Promise<void> => {
    if (!isDesktopShell || isAlwaysOnTopBusy) {
      return;
    }
    hasUserToggledAlwaysOnTopReference.current = true;
    setIsAlwaysOnTopBusy(true);
    try {
      const nextAlwaysOnTop = !isAlwaysOnTop;
      const updated = await setWindowAlwaysOnTop(nextAlwaysOnTop);
      setIsAlwaysOnTop(updated);
    } catch {
      // Leave current pin state unchanged if window manager rejects the call.
    } finally {
      setIsAlwaysOnTopBusy(false);
    }
  };

  const handleChangeDesktopLayoutMode = async (
    nextMode: DesktopWindowLayoutMode,
  ): Promise<void> => {
    setDesktopLayoutMode(nextMode);
    try {
      await applyDesktopWindowLayoutMode(nextMode);
    } catch {
      // Ignore window manager rejection without breaking UI state.
    }
  };

  const handleToggleDesktopLayoutMode = (): void => {
    const nextMode: DesktopWindowLayoutMode =
      desktopLayoutMode === "compact" ? "standard" : "compact";
    void handleChangeDesktopLayoutMode(nextMode);
  };

  const handleSwitchAppLanguage = useCallback(
    async (nextLanguage: AppLanguage): Promise<void> => {
      setLanguage(nextLanguage);
      try {
        await appSettings.saveSettings({ app_language: nextLanguage });
      } catch {
        // Keep local UI language active even if backend is offline or stubbed.
      }
    },
    [appSettings, setLanguage],
  );

  const handleOpenSettings = (tab?: SettingsTabId): void => {
    if (tab) {
      setSettingsTab(tab);
    }
    setActiveView("settings");
    void appSettings.refreshSettings();
  };

  const handleToggleSettings = (): void => {
    if (activeView === "settings") {
      setActiveView("chat");
    } else {
      handleOpenSettings();
    }
  };

  const handleToggleMute = async (): Promise<void> => {
    setIsControlBusy(true);
    try {
      await actions.setMute();
    } catch {
      // Handled gracefully by SSE state.
    } finally {
      setIsControlBusy(false);
    }
  };

  const handlePauseOrResume = async (): Promise<void> => {
    setIsControlBusy(true);
    try {
      if (state.status === "paused") {
        await actions.resumeSession();
      } else {
        await actions.pauseSession();
      }
    } catch {
      // Handled gracefully by SSE state.
    } finally {
      setIsControlBusy(false);
    }
  };

  const handleStop = async (): Promise<void> => {
    setIsControlBusy(true);
    try {
      await actions.stopSession();
    } catch {
      // Handled gracefully by SSE state.
    } finally {
      setIsControlBusy(false);
    }
  };

  const handleClearChat = async (): Promise<void> => {
    setIsControlBusy(true);
    try {
      await actions.clearChat();
    } catch {
      // Handled gracefully by SSE state.
    } finally {
      setIsControlBusy(false);
    }
  };

  const shouldShowMatchStateDrawer =
    state.active ||
    state.notesMarkdown.trim().length > 0 ||
    (state.matchState !== null &&
      Object.keys(state.matchState.structured_fields).length > 0);

  const shouldShowMissingKeyBanner =
    activeView === "chat" &&
    state.connectionState === "connected" &&
    appSettings.settings !== null &&
    !appSettings.settings.has_any_llm_key;

  const handleToggleOverlayInteractive = useCallback(async (): Promise<void> => {
    if (!isDesktopShell) {
      return;
    }
    try {
      await setDesktopOverlayInteractive(null);
    } catch {
      // Ignore non-fatal IPC errors.
    }
  }, [isDesktopShell]);

  const savedValues = appSettings.settings?.values;
  useEffect(() => {
    if (savedValues?.color_palette) {
      applyColorPalette(savedValues.color_palette);
    }
  }, [savedValues?.color_palette]);

  useEffect(() => {
    const handleStorage = (storageEvent: StorageEvent) => {
      if (storageEvent.key === COLOR_PALETTE_STORAGE_KEY) {
        applyColorPalette(
          storageEvent.newValue
            ? normalizeColorPalette(storageEvent.newValue)
            : loadSavedColorPalette(),
          { persist: false },
        );
      }
    };
    window.addEventListener("storage", handleStorage);
    return () => {
      window.removeEventListener("storage", handleStorage);
    };
  }, []);

  const localizedActivityPulse = t(
    state.activityPulseDescriptor.key,
    state.activityPulseDescriptor.params,
  );
  const pulseIcon = resolveActivityPulseIconVariant(state);

  return (
    <LazyMotion features={domAnimation}>
      <div className="app-shell-ambient flex h-full w-full flex-col overflow-clip text-foreground @container">
        <SessionHeader
          connectionState={state.connectionState}
          active={state.active}
          status={state.status}
          gameSlug={state.gameSlug}
          targetLabel={state.targetLabel}
          pacingMode={state.pacingMode}
          dryRun={state.dryRun}
          activityPulse={localizedActivityPulse}
          pulseIconVariant={pulseIcon.variant}
          pulseIconAnimating={pulseIcon.animating}
          tts={state.tts}
          isControlBusy={isControlBusy}
          proactiveCommentaryEnabled={proactiveCommentaryEnabled}
          showAlwaysOnTopToggle={isDesktopShell}
          isAlwaysOnTop={isAlwaysOnTop}
          isAlwaysOnTopBusy={isAlwaysOnTopBusy}
          showLayoutModeToggle={isDesktopShell}
          desktopLayoutMode={desktopLayoutMode}
          isSettingsOpen={activeView === "settings"}
          isWikiOpen={isWikiDialogOpen}
          canClearChat={
            hasChatMessages && state.connectionState === "connected"
          }
          onToggleAlwaysOnTop={() => void handleToggleAlwaysOnTop()}
          onToggleDesktopLayoutMode={handleToggleDesktopLayoutMode}
          onOpenWiki={() => setIsWikiDialogOpen(true)}
          onToggleSettings={handleToggleSettings}
          onClearChat={() => void handleClearChat()}
          onToggleMute={() => void handleToggleMute()}
          onPauseOrResume={() => void handlePauseOrResume()}
          onStop={() => void handleStop()}
        />

        <AppNotificationBanners
          isDesktopShell={isDesktopShell}
          connectionState={state.connectionState}
          backendStatus={backendStatus}
          shouldShowMissingKeyBanner={shouldShowMissingKeyBanner}
          lastError={state.lastError}
          onConfigureApiKeys={() => handleOpenSettings("providers_models")}
          onDismissError={actions.dismissError}
        />

        {activeView === "settings" ? (
          <SettingsView
            activeTab={settingsTab}
            onTabChange={setSettingsTab}
            onClose={() => setActiveView("chat")}
            settings={appSettings.settings}
            isLoadingSettings={appSettings.isLoadingSettings}
            activeSessionRunning={state.active}
            ttsStatus={state.tts}
            audioDevices={appSettings.audioDevices}
            audioInputDevices={appSettings.audioInputDevices}
            isLoadingDevices={appSettings.isLoadingDevices}
            liveVolume={appSettings.liveVolume}
            isSaving={appSettings.isSaving}
            isPreviewing={appSettings.isPreviewing}
            isTestingVoice={appSettings.isTestingVoice}
            isDesktopShell={isDesktopShell}
            desktopLayoutMode={desktopLayoutMode}
            activeGameSlug={state.gameSlug}
            shortcutStatuses={shortcutStatuses}
            onToggleOverlayInteractive={handleToggleOverlayInteractive}
            onRefreshSettings={appSettings.refreshSettings}
            onRefreshAudioDevices={appSettings.refreshAudioDevices}
            onLiveVolumeChange={appSettings.setLiveVolume}
            onToggleMute={handleToggleMute}
            onSaveSettings={appSettings.saveSettings}
            onPreviewVoice={appSettings.previewVoice}
            onTestApiKey={appSettings.runTestApiKey}
            onLoadAllProviderModels={appSettings.loadAllProviderModels}
            onLoadProviderModels={appSettings.loadProviderModels}
            onTestVoiceInput={appSettings.runTestVoiceInput}
            onSuspendGlobalShortcuts={handleSuspendGlobalShortcuts}
            onCaptureShortcutChange={setIsCapturingShortcut}
            onChangeDesktopLayoutMode={handleChangeDesktopLayoutMode}
            onChangeAppLanguage={handleSwitchAppLanguage}
          />
        ) : (
          <div className="flex min-h-0 flex-1 flex-row overflow-hidden">
            {isWideLayout ? (
              <WideWorkbenchSidebar
                state={state}
                isDesktopShell={isDesktopShell}
                isControlBusy={isControlBusy}
                proactiveCommentaryEnabled={proactiveCommentaryEnabled}
                defaultEnableTts={savedValues?.tts_enabled_default ?? true}
                defaultEnableSessionLog={
                  savedValues?.enable_session_log_default ?? true
                }
                liveVolume={appSettings.liveVolume}
                shouldShowMatchStateDrawer={shouldShowMatchStateDrawer}
                onWindowPickerOpenChange={setIsWindowPickerOpen}
                onStartSession={actions.startSession}
                onPauseOrResume={() => void handlePauseOrResume()}
                onStop={() => void handleStop()}
                onLiveVolumeChange={appSettings.setLiveVolume}
              />
            ) : null}

            <main className="flex min-h-0 flex-1 flex-col min-w-0">
              {!isWideLayout && shouldShowMatchStateDrawer ? (
                <MatchStateDrawer
                  variant="drawer"
                  matchState={state.matchState}
                  notesMarkdown={state.notesMarkdown}
                  lastStateUpdateFrame={state.lastStateUpdateFrame}
                />
              ) : null}

              {!isWideLayout && !state.active ? (
                <ConnectWindowCard
                  variant="collapsible"
                  connectionState={state.connectionState}
                  open={isConnectCardOpen}
                  onOpenChange={setIsConnectCardOpen}
                  isDesktopShell={isDesktopShell}
                  onWindowPickerOpenChange={setIsWindowPickerOpen}
                  defaultEnableTts={savedValues?.tts_enabled_default ?? true}
                  defaultEnableSessionLog={
                    savedValues?.enable_session_log_default ?? true
                  }
                  onStartSession={actions.startSession}
                />
              ) : null}

              <ChatFeed
                active={state.active}
                messages={state.chatMessages}
                showTelemetry={showTelemetry}
                lastDecision={state.lastDecision}
                isPaused={state.status === "paused"}
              />

              <QuestionComposer
                connectionState={state.connectionState}
                active={state.active}
                isReplyStreaming={state.isReplyStreaming}
                isTtsSpeaking={Boolean(state.tts.stats?.is_speaking)}
                disableEscapeShortcut={isWindowPickerOpen || isWikiDialogOpen}
                voice={state.voice}
                voiceTriggerMode={voiceTriggerMode}
                shortcutPttLabel={savedValues?.shortcut_ptt ?? null}
                isDesktopShell={isDesktopShell}
                onSendChat={actions.sendChat}
                onCancel={actions.cancelReply}
                onStartVoicePtt={actions.startVoicePtt}
                onStopVoicePtt={actions.stopVoicePtt}
                onToggleVoicePtt={actions.toggleVoicePtt}
                onCancelVoicePtt={actions.cancelVoicePtt}
              />
            </main>
          </div>
        )}

        <GameWikiDialog
          open={isWikiDialogOpen}
          onOpenChange={setIsWikiDialogOpen}
          activeGameSlug={state.gameSlug}
          apiBaseUrl={apiBaseUrl}
          fetchImplementation={fetchImplementation}
        />
      </div>
    </LazyMotion>
  );
}

export function App({ sessionOptions }: AppProps) {
  const [isDesktopShell] = useState(() => isTauriDesktopRuntime());
  const [backendStatus, setBackendStatus] =
    useState<BackendStatusSnapshot | null>(null);
  const [desktopBackendBaseUrl, setDesktopBackendBaseUrl] = useState<
    string | null
  >(null);

  const effectiveApiBaseUrl =
    sessionOptions?.apiBaseUrl ?? desktopBackendBaseUrl ?? undefined;

  const resolvedSessionOptions = useMemo<UseWatchSessionOptions>(
    () => ({
      ...sessionOptions,
      apiBaseUrl: effectiveApiBaseUrl,
    }),
    [sessionOptions, effectiveApiBaseUrl],
  );

  const { state, actions } = useWatchSession(resolvedSessionOptions);
  const appSettings = useAppSettings({
    connectionState: state.connectionState,
    sseSettingsSnapshot: state.settingsSnapshot,
    sseTtsVolume: state.tts.volume,
    apiBaseUrl: effectiveApiBaseUrl,
    fetchImplementation: sessionOptions?.fetchImplementation,
  });

  useEffect(() => {
    if (!isDesktopShell) {
      return;
    }
    let isDisposed = false;
    let pollTimerId: ReturnType<typeof setTimeout> | null = null;

    const pollStatus = async (): Promise<void> => {
      try {
        const snapshot = await fetchDesktopBackendStatus();
        if (isDisposed || !snapshot) {
          return;
        }
        setBackendStatus(snapshot);
        const trimmedBaseUrl = snapshot.base_url?.trim();
        if (trimmedBaseUrl) {
          setDesktopBackendBaseUrl((previous) =>
            previous === trimmedBaseUrl ? previous : trimmedBaseUrl,
          );
        }
        if (snapshot.mode === "starting") {
          pollTimerId = setTimeout(() => {
            pollTimerId = null;
            void pollStatus();
          }, 350);
        }
      } catch {
        // Ignore transient IPC read errors; SSE reconnect loop continues independently.
      }
    };

    void pollStatus();

    return () => {
      isDisposed = true;
      if (pollTimerId !== null) {
        clearTimeout(pollTimerId);
      }
    };
  }, [isDesktopShell, state.connectionState]);

  return (
    <I18nProvider syncedLanguage={appSettings.settings?.values.app_language ?? null}>
      <AppContent
        state={state}
        actions={actions}
        appSettings={appSettings}
        isDesktopShell={isDesktopShell}
        backendStatus={backendStatus}
        apiBaseUrl={effectiveApiBaseUrl}
        fetchImplementation={sessionOptions?.fetchImplementation}
      />
    </I18nProvider>
  );
}

export default App;
