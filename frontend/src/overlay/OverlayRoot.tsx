import { useEffect, useMemo, useState } from "react";
import { useAppSettings } from "../hooks/useAppSettings";
import {
  useWatchSession,
  type UseWatchSessionOptions,
} from "../hooks/useWatchSession";
import { I18nProvider } from "../i18n";
import {
  applyColorPalette,
  COLOR_PALETTE_STORAGE_KEY,
  loadSavedColorPalette,
  normalizeColorPalette,
} from "../lib/colorPalettes";
import {
  fetchDesktopBackendStatus,
  fetchDesktopOverlayStatus,
  isTauriDesktopRuntime,
  setDesktopOverlayInteractive,
  subscribeDesktopOverlayInteractive,
} from "../lib/tauriDesktop";
import { OverlayApp } from "./OverlayApp";
import { DEFAULT_OVERLAY_AUTO_FADE_SECONDS } from "./overlayState";

export interface OverlayRootProps {
  sessionOptions?: UseWatchSessionOptions;
}

export function OverlayRoot({ sessionOptions }: OverlayRootProps) {
  const [isDesktopShell] = useState(() => isTauriDesktopRuntime());
  const [desktopBackendBaseUrl, setDesktopBackendBaseUrl] = useState<
    string | null
  >(null);
  const [interactive, setInteractive] = useState(false);

  const effectiveApiBaseUrl =
    sessionOptions?.apiBaseUrl ?? desktopBackendBaseUrl ?? undefined;

  const resolvedSessionOptions = useMemo<UseWatchSessionOptions>(
    () => ({
      ...sessionOptions,
      apiBaseUrl: effectiveApiBaseUrl,
    }),
    [sessionOptions, effectiveApiBaseUrl],
  );

  const { state } = useWatchSession(resolvedSessionOptions);
  const appSettings = useAppSettings({
    connectionState: state.connectionState,
    sseSettingsSnapshot: state.settingsSnapshot,
    sseTtsVolume: state.tts.volume,
    apiBaseUrl: effectiveApiBaseUrl,
    fetchImplementation: sessionOptions?.fetchImplementation,
  });

  useEffect(() => {
    if (!isDesktopShell || !state.active) {
      setInteractive(false);
      return;
    }
    let isDisposed = false;
    let unlisten: (() => void) | null = null;
    const pollOverlay = async () => {
      try {
        const snapshot = await fetchDesktopOverlayStatus();
        if (isDisposed || !snapshot) {
          return;
        }
        setInteractive(Boolean(snapshot.interactive));
      } catch {
        // Ignore transient IPC read errors.
      }
    };
    void pollOverlay();
    void subscribeDesktopOverlayInteractive((snapshot) => {
      if (!isDisposed) {
        setInteractive(Boolean(snapshot.interactive));
      }
    }).then((dispose) => {
      if (isDisposed) {
        dispose();
      } else {
        unlisten = dispose;
      }
    });
    const intervalId = window.setInterval(() => {
      void pollOverlay();
    }, 800);
    return () => {
      isDisposed = true;
      unlisten?.();
      window.clearInterval(intervalId);
    };
  }, [isDesktopShell, state.active]);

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
        // Ignore transient IPC read errors; SSE reconnect continues independently.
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

  const effectiveSettingsValues =
    state.settingsSnapshot?.values ?? appSettings.settings?.values;

  useEffect(() => {
    if (effectiveSettingsValues?.color_palette) {
      applyColorPalette(effectiveSettingsValues.color_palette);
    }
  }, [effectiveSettingsValues?.color_palette]);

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

  return (
    <I18nProvider syncedLanguage={effectiveSettingsValues?.app_language ?? null}>
      <OverlayApp
        state={state}
        overlayEnabled={effectiveSettingsValues?.overlay_enabled ?? true}
        overlayOpacity={effectiveSettingsValues?.overlay_opacity ?? 0.92}
        autoFadeSeconds={
          effectiveSettingsValues?.overlay_auto_fade_seconds ??
          DEFAULT_OVERLAY_AUTO_FADE_SECONDS
        }
        interactive={interactive}
        toggleShortcutLabel={
          effectiveSettingsValues?.shortcut_overlay_toggle ?? null
        }
        onLockInteractive={() => {
          void setDesktopOverlayInteractive(false).then((snapshot) => {
            setInteractive(Boolean(snapshot?.interactive));
          });
        }}
      />
    </I18nProvider>
  );
}

export default OverlayRoot;
