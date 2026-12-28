import {
  GripHorizontal,
  Loader2,
  Lock,
  Mic,
  Pin,
  RotateCcw,
  Sparkles,
  Volume2,
  VolumeX,
} from "lucide-react";
import { AnimatePresence, LazyMotion, domAnimation, m } from "motion/react";
import { useEffect, useMemo, useRef, useState } from "react";
import { Streamdown } from "streamdown/core";
import { useAppSettings } from "../hooks/useAppSettings";
import {
  useWatchSession,
  type UseWatchSessionOptions,
} from "../hooks/useWatchSession";
import { I18nProvider, useI18n, type TranslateFn } from "../i18n";
import { cn } from "../lib/cn";
import type {
  AssistantChatMessageItem,
  WatchSessionState,
} from "../lib/sessionReducer";
import {
  fetchDesktopBackendStatus,
  fetchDesktopOverlayStatus,
  isTauriDesktopRuntime,
  setDesktopOverlayInteractive,
} from "../lib/tauriDesktop";
import {
  clearCustomOverlayAnchor,
  loadCustomOverlayAnchor,
  saveCustomOverlayAnchor,
  type CustomOverlayAnchor,
} from "./overlayPlacement";
import {
  DEFAULT_OVERLAY_AUTO_FADE_SECONDS,
  deriveOverlayHudState,
} from "./overlayState";
import { SmartVisualCardView } from "../components/smart/SmartVisualCardView";
import { SpatialAnnotationCanvas } from "../components/smart/SpatialAnnotationCanvas";

function getToolDisplayText(toolName: string, t: TranslateFn): string {
  switch (toolName) {
    case "web_search_game_info":
      return t("chat.tool.web_search_game_info");
    case "build_or_update_game_wiki":
      return t("chat.tool.build_or_update_game_wiki");
    case "read_game_knowledge":
      return t("chat.tool.read_game_knowledge");
    case "get_watch_status_and_state":
      return t("chat.tool.get_watch_status_and_state");
    case "inspect_live_game_media":
      return t("chat.tool.inspect_live_game_media");
    case "bootstrap_match_roster_and_state":
      return t("chat.tool.bootstrap_match_roster_and_state");
    case "calibrate_game_hud_ocr":
      return t("chat.tool.calibrate_game_hud_ocr");
    case "control_watch_session":
      return t("chat.tool.control_watch_session");
    case "present_smart_overlay":
      return t("chat.tool.present_smart_overlay");
    default:
      return t("overlay.toolFallback", { tool: toolName });
  }
}

function getReplyRoleTitle(
  reply: AssistantChatMessageItem,
  t: TranslateFn,
): string {
  if (reply.origin === "agent_chat") {
    return t("overlay.replyTitleAgent");
  }
  if (reply.origin === "user_ask") {
    return t("overlay.replyTitleAsk");
  }
  if (reply.route === "strong_advice") {
    return t("overlay.replyTitleCoach");
  }
  if (reply.route === "tactical_advice") {
    return t("overlay.replyTitleTactical");
  }
  return t("overlay.replyTitleCompanion");
}

function getReplyAccentClass(reply: AssistantChatMessageItem): string {
  if (reply.origin === "agent_chat") {
    return "border-emerald-400/50";
  }
  if (reply.origin === "user_ask") {
    return "border-primary/55";
  }
  if (reply.route === "strong_advice") {
    return "border-violet-400/50";
  }
  if (reply.route === "tactical_advice") {
    return "border-sky-400/50";
  }
  return "border-amber-400/50";
}

export interface OverlayAppProps {
  state: WatchSessionState;
  nowEpochSeconds?: number;
  autoFadeSeconds?: number;
  overlayEnabled?: boolean;
  overlayOpacity?: number;
  interactive?: boolean;
  onLockInteractive?: () => void;
}

export function OverlayApp({
  state,
  nowEpochSeconds: controlledNowEpochSeconds,
  autoFadeSeconds = DEFAULT_OVERLAY_AUTO_FADE_SECONDS,
  overlayEnabled = true,
  overlayOpacity = 0.92,
  interactive = false,
  onLockInteractive,
}: OverlayAppProps) {
  const { t } = useI18n();
  const [internalNowEpochSeconds, setInternalNowEpochSeconds] = useState(
    () => Date.now() / 1000,
  );
  const [customAnchor, setCustomAnchor] = useState<CustomOverlayAnchor | null>(
    () => loadCustomOverlayAnchor(state.gameSlug),
  );
  const dragOriginReference = useRef<{
    startX: number;
    startY: number;
    originLeftFraction: number;
    originTopFraction: number;
  } | null>(null);

  useEffect(() => {
    setCustomAnchor(loadCustomOverlayAnchor(state.gameSlug));
  }, [state.gameSlug]);

  const effectiveNowEpochSeconds =
    controlledNowEpochSeconds ?? internalNowEpochSeconds;

  // When unlocked/pinned interactively, freeze auto-fade by using an arbitrarily large window.
  const effectiveAutoFadeSeconds = interactive
    ? Math.max(autoFadeSeconds, 86400)
    : autoFadeSeconds;

  const hud = deriveOverlayHudState(state, {
    nowEpochSeconds: effectiveNowEpochSeconds,
    autoFadeSeconds: effectiveAutoFadeSeconds,
  });

  // Only tick a lightweight timer while recording or counting down the auto-fade bar.
  useEffect(() => {
    if (controlledNowEpochSeconds !== undefined || interactive) {
      return;
    }
    if (hud.mode !== "recording" && hud.mode !== "card") {
      return;
    }
    const tickIntervalMilliseconds = hud.mode === "recording" ? 200 : 250;
    const intervalId = window.setInterval(() => {
      setInternalNowEpochSeconds(Date.now() / 1000);
    }, tickIntervalMilliseconds);
    return () => {
      window.clearInterval(intervalId);
    };
  }, [controlledNowEpochSeconds, hud.mode, interactive]);

  if (!overlayEnabled) {
    return (
      <div
        className="pointer-events-none fixed inset-0 bg-transparent"
        data-overlay-mode="hidden"
      />
    );
  }

  const clampedOpacity = Math.max(0.35, Math.min(1, overlayOpacity));
  // 100% stationary position: fixed top-left unless manually dragged via Alt+Shift+O.
  const containerStyle: React.CSSProperties = customAnchor
    ? {
        left: `${Math.round(customAnchor.leftFraction * 1000) / 10}%`,
        top: `${Math.round(customAnchor.topFraction * 1000) / 10}%`,
        opacity: hud.mode === "idle" ? undefined : clampedOpacity,
      }
    : {
        left: "16px",
        top: "16px",
        opacity: hud.mode === "idle" ? undefined : clampedOpacity,
      };

  const handleDragPointerDown = (
    pointerEvent: React.PointerEvent<HTMLButtonElement>,
  ) => {
    if (!interactive) {
      return;
    }
    pointerEvent.preventDefault();
    pointerEvent.currentTarget.setPointerCapture(pointerEvent.pointerId);
    const viewportWidth = Math.max(1, window.innerWidth);
    const viewportHeight = Math.max(1, window.innerHeight);
    const currentLeftFraction =
      customAnchor?.leftFraction ?? 16 / viewportWidth;
    const currentTopFraction =
      customAnchor?.topFraction ?? 16 / viewportHeight;
    dragOriginReference.current = {
      startX: pointerEvent.clientX,
      startY: pointerEvent.clientY,
      originLeftFraction: currentLeftFraction,
      originTopFraction: currentTopFraction,
    };

    const handleMove = (moveEvent: PointerEvent) => {
      const origin = dragOriginReference.current;
      if (!origin) {
        return;
      }
      const nextAnchor: CustomOverlayAnchor = {
        leftFraction: Math.max(
          0.01,
          Math.min(0.88, origin.originLeftFraction + (moveEvent.clientX - origin.startX) / viewportWidth),
        ),
        topFraction: Math.max(
          0.01,
          Math.min(0.88, origin.originTopFraction + (moveEvent.clientY - origin.startY) / viewportHeight),
        ),
      };
      setCustomAnchor(nextAnchor);
    };

    const handleUp = () => {
      window.removeEventListener("pointermove", handleMove);
      window.removeEventListener("pointerup", handleUp);
      dragOriginReference.current = null;
      setCustomAnchor((latest) => {
        if (latest) {
          saveCustomOverlayAnchor(state.gameSlug, latest);
        }
        return latest;
      });
    };

    window.addEventListener("pointermove", handleMove);
    window.addEventListener("pointerup", handleUp);
  };

  const handleResetAnchor = () => {
    clearCustomOverlayAnchor(state.gameSlug);
    setCustomAnchor(null);
  };

  const activeScene = hud.mode === "card" ? hud.reply?.overlayScene ?? null : null;
  const hasSpatialLayers = Boolean(
    activeScene &&
      (activeScene.annotations.length > 0 ||
        (activeScene.paths?.length ?? 0) > 0 ||
        (activeScene.text_overlays?.length ?? 0) > 0 ||
        (activeScene.zones?.length ?? 0) > 0),
  );
  const shouldRenderCardShell = Boolean(
    hud.mode === "card" &&
      hud.reply &&
      (hud.reply.text.trim().length > 0 ||
        hud.reply.overlayScene?.card ||
        hud.isSpeaking ||
        interactive),
  );

  return (
    <LazyMotion features={domAnimation}>
      <div
        className="pointer-events-none fixed inset-0 select-none bg-transparent"
        data-overlay-mode={hud.mode}
        data-overlay-interactive={interactive ? "true" : "false"}
      >
        {hasSpatialLayers && activeScene ? (
          <SpatialAnnotationCanvas
            annotations={activeScene.annotations}
            paths={activeScene.paths}
            textOverlays={activeScene.text_overlays}
            zones={activeScene.zones}
          />
        ) : null}

        <div
          style={containerStyle}
          data-testid="overlay-hud-anchor"
          className={cn(
            "fixed flex flex-col items-start gap-2",
            interactive ? "pointer-events-auto" : "pointer-events-none",
          )}
        >
          {interactive && hud.mode !== "hidden" ? (
            <div
              data-testid="overlay-interactive-toolbar"
              className="flex items-center gap-1 rounded-full border border-primary/60 bg-black/88 px-2 py-1 text-[11px] text-white shadow-xl backdrop-blur-md"
            >
              <button
                type="button"
                onPointerDown={handleDragPointerDown}
                className="inline-flex cursor-grab items-center gap-1 rounded px-1.5 py-0.5 font-medium text-primary hover:bg-white/10 active:cursor-grabbing"
                title={t("overlay.dragHint")}
              >
                <GripHorizontal className="h-3.5 w-3.5" aria-hidden="true" />
                <Pin className="h-3 w-3" aria-hidden="true" />
                <span>{t("overlay.pinned")}</span>
              </button>
              {customAnchor ? (
                <button
                  type="button"
                  onClick={handleResetAnchor}
                  className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-white/80 hover:bg-white/10 hover:text-white"
                >
                  <RotateCcw className="h-3 w-3" aria-hidden="true" />
                  <span>{t("overlay.resetPosition")}</span>
                </button>
              ) : null}
              <button
                type="button"
                onClick={onLockInteractive}
                className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-emerald-300 hover:bg-emerald-500/20"
              >
                <Lock className="h-3 w-3" aria-hidden="true" />
                <span>{t("overlay.lock")}</span>
              </button>
            </div>
          ) : null}

          <AnimatePresence mode="wait">
            {hud.mode === "idle" ? (
              <m.div
                key="overlay-idle"
                initial={{ opacity: 0, scale: 0.9 }}
                animate={{ opacity: 0.45, scale: 1 }}
                exit={{ opacity: 0, scale: 0.9 }}
                transition={{ duration: 0.16, ease: "easeOut" }}
                data-testid="overlay-idle-badge"
                className="flex items-center gap-1.5 rounded-full border border-white/15 bg-black/70 px-2.5 py-1 text-xs font-medium text-white shadow-lg backdrop-blur-md"
              >
                <span
                  className={cn(
                    "h-2 w-2 rounded-full",
                    hud.isPaused ? "bg-amber-400" : "bg-emerald-400",
                  )}
                  aria-hidden="true"
                />
                <Sparkles className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
                <span>
                  {hud.isPaused
                    ? t("overlay.idlePaused")
                    : t("overlay.idleWatching")}
                </span>
                {hud.isMuted ? (
                  <VolumeX
                    className="h-3 w-3 text-white/75"
                    aria-label={t("overlay.muted")}
                  />
                ) : null}
              </m.div>
            ) : null}

            {hud.mode === "recording" ? (
              <m.div
                key="overlay-recording"
                initial={{ opacity: 0, y: -4, scale: 0.96 }}
                animate={{ opacity: 1, y: 0, scale: 1 }}
                exit={{ opacity: 0, y: -4, scale: 0.96 }}
                transition={{ duration: 0.14, ease: "easeOut" }}
                data-testid="overlay-recording-pill"
                className="flex items-center gap-2.5 rounded-full border border-emerald-400/60 bg-black/82 px-3 py-1.5 text-xs font-medium text-white shadow-[0_0_20px_rgba(52,211,153,0.28)] backdrop-blur-md"
              >
                <span className="flex h-5 w-5 items-center justify-center rounded-full bg-emerald-500/20 text-emerald-300">
                  <Mic className="h-3.5 w-3.5" aria-hidden="true" />
                </span>
                <span className="flex h-3.5 items-center gap-0.5" aria-hidden="true">
                  <span
                    className="overlay-wave-bar h-3 w-0.5 rounded-full bg-emerald-300"
                    style={{ animationDelay: "0ms" }}
                  />
                  <span
                    className="overlay-wave-bar h-3.5 w-0.5 rounded-full bg-emerald-300"
                    style={{ animationDelay: "180ms" }}
                  />
                  <span
                    className="overlay-wave-bar h-2.5 w-0.5 rounded-full bg-emerald-300"
                    style={{ animationDelay: "360ms" }}
                  />
                </span>
                <span>{t("overlay.listening")}</span>
                <span className="font-mono text-[11px] tabular-nums text-emerald-200/90">
                  {hud.recordingElapsedSeconds.toFixed(1)}s
                </span>
              </m.div>
            ) : null}

            {hud.mode === "thinking" ? (
              <m.div
                key="overlay-thinking"
                initial={{ opacity: 0, y: -4, scale: 0.96 }}
                animate={{ opacity: 1, y: 0, scale: 1 }}
                exit={{ opacity: 0, y: -4, scale: 0.96 }}
                transition={{ duration: 0.14, ease: "easeOut" }}
                data-testid="overlay-thinking-pill"
                className="flex max-w-[340px] flex-col gap-1 rounded-xl border border-primary/55 bg-black/82 px-3 py-2 text-xs text-white shadow-xl backdrop-blur-md"
              >
                <div className="flex items-center gap-2 font-medium text-primary">
                  <Loader2
                    className="h-3.5 w-3.5 shrink-0 animate-spin"
                    aria-hidden="true"
                  />
                  <span>
                    {state.voice.state === "transcribing"
                      ? t("overlay.transcribing")
                      : hud.activeTool && hud.activeTool.status === "started"
                        ? getToolDisplayText(hud.activeTool.tool_name, t)
                        : t("overlay.thinking")}
                  </span>
                </div>
                {hud.questionText ? (
                  <p className="line-clamp-1 text-[11px] text-white/75">
                    {hud.questionText}
                  </p>
                ) : null}
              </m.div>
            ) : null}

            {shouldRenderCardShell && hud.reply ? (
              <m.article
                key={`overlay-card-${hud.reply.replyId}`}
                initial={{ opacity: 0, y: -6, scale: 0.97 }}
                animate={{ opacity: 1, y: 0, scale: 1 }}
                exit={{ opacity: 0, y: -6, scale: 0.97 }}
                transition={{ duration: 0.16, ease: "easeOut" }}
                data-testid="overlay-answer-card"
                className={cn(
                  "relative w-[340px] max-w-[calc(100vw-2rem)] overflow-hidden rounded-xl border bg-black/84 px-3.5 py-2.5 text-white shadow-2xl backdrop-blur-md",
                  getReplyAccentClass(hud.reply),
                )}
              >
                <div className="flex items-center justify-between gap-2 text-[11px] text-white/75">
                  <div className="flex min-w-0 items-center gap-1.5">
                    <Sparkles
                      className="h-3.5 w-3.5 shrink-0 text-primary"
                      aria-hidden="true"
                    />
                    <span className="font-semibold text-white/95">
                      {getReplyRoleTitle(hud.reply, t)}
                    </span>
                    {hud.reply.model ? (
                      <span className="truncate font-mono text-[10px] text-white/55">
                        {hud.reply.model}
                      </span>
                    ) : null}
                  </div>
                  {hud.isSpeaking ? (
                    <span className="inline-flex shrink-0 items-center gap-1 font-medium text-emerald-300">
                      <Volume2 className="h-3 w-3" aria-hidden="true" />
                      {t("overlay.speaking")}
                    </span>
                  ) : hud.remainingFadeSeconds !== null && !hud.isStreaming ? (
                    <span className="shrink-0 font-mono text-[10px] tabular-nums text-white/55">
                      {Math.ceil(hud.remainingFadeSeconds)}s
                    </span>
                  ) : null}
                </div>

                {hud.reply.text.trim().length > 0 ? (
                  <div className="prose-chat mt-1.5 max-h-[160px] overflow-hidden text-[13px] leading-relaxed text-white/95">
                    <Streamdown animated isAnimating={hud.isStreaming}>
                      {hud.reply.text}
                    </Streamdown>
                  </div>
                ) : null}

                {hud.reply.overlayScene ? (
                  <SmartVisualCardView
                    scene={hud.reply.overlayScene}
                    surface="overlay"
                    nowEpochSeconds={effectiveNowEpochSeconds}
                  />
                ) : null}

                {!interactive &&
                !hud.isStreaming &&
                !hud.isSpeaking &&
                hud.fadeProgress !== null ? (
                  <div
                    className="absolute inset-x-0 bottom-0 h-[1.5px] bg-white/15"
                    aria-hidden="true"
                  >
                    <div
                      className="h-full bg-primary transition-[width] duration-200 ease-linear"
                      style={{ width: `${Math.round(hud.fadeProgress * 100)}%` }}
                    />
                  </div>
                ) : null}
              </m.article>
            ) : null}
          </AnimatePresence>
        </div>
      </div>
    </LazyMotion>
  );
}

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
    const intervalId = window.setInterval(() => {
      void pollOverlay();
    }, 250);
    return () => {
      isDisposed = true;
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
