import {
  GripHorizontal,
  Lock,
  Pin,
  RotateCcw,
  VolumeX,
} from "lucide-react";
import { AnimatePresence, LazyMotion, domAnimation, m } from "motion/react";
import { useEffect, useMemo, useRef, useState } from "react";
import { Streamdown } from "streamdown/core";
import { AnimatedEventIcon } from "../components/ui/AnimatedEventIcon";
import { useAppSettings } from "../hooks/useAppSettings";
import {
  useWatchSession,
  type UseWatchSessionOptions,
} from "../hooks/useWatchSession";
import { I18nProvider, useI18n, type TranslateFn } from "../i18n";
import { cn } from "../lib/cn";
import {
  applyColorPalette,
  COLOR_PALETTE_STORAGE_KEY,
  loadSavedColorPalette,
  normalizeColorPalette,
} from "../lib/colorPalettes";
import { resolveOverlayThinkingPresentation } from "../lib/eventIconMap";
import type {
  AssistantChatMessageItem,
  WatchSessionState,
} from "../lib/sessionReducer";
import {
  fetchDesktopBackendStatus,
  fetchDesktopOverlayStatus,
  isTauriDesktopRuntime,
  setDesktopOverlayInteractive,
  subscribeDesktopOverlayInteractive,
} from "../lib/tauriDesktop";
import {
  applyOverlayAnchorPreset,
  clearCustomOverlayAnchor,
  CUSTOM_ANCHOR_STORAGE_PREFIX,
  getOverlayAnchorStorageKey,
  loadCustomOverlayAnchor,
  resolveOverlayAnchorStyle,
  saveCustomOverlayAnchor,
  type CustomOverlayAnchor,
  type OverlayAnchorPresetId,
} from "./overlayPlacement";
import {
  DEFAULT_OVERLAY_AUTO_FADE_SECONDS,
  deriveOverlayHudState,
} from "./overlayState";
import { SmartVisualCardView } from "../components/smart/SmartVisualCardView";
import { SpatialAnnotationCanvas } from "../components/smart/SpatialAnnotationCanvas";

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
  toggleShortcutLabel?: string | null;
  onLockInteractive?: () => void;
}

const OVERLAY_TOOLBAR_PRESETS: readonly {
  readonly id: OverlayAnchorPresetId;
  readonly labelKey:
    | "overlay.preset.top_left"
    | "overlay.preset.top_center"
    | "overlay.preset.top_right"
    | "overlay.preset.bottom_left"
    | "overlay.preset.bottom_right";
}[] = [
  { id: "top_left", labelKey: "overlay.preset.top_left" },
  { id: "top_center", labelKey: "overlay.preset.top_center" },
  { id: "top_right", labelKey: "overlay.preset.top_right" },
  { id: "bottom_left", labelKey: "overlay.preset.bottom_left" },
  { id: "bottom_right", labelKey: "overlay.preset.bottom_right" },
];

function resolveInitialAnchor(gameSlug: string | null): CustomOverlayAnchor | null {
  const perGame = loadCustomOverlayAnchor(gameSlug);
  if (perGame) {
    return perGame;
  }
  return gameSlug ? loadCustomOverlayAnchor(null) : null;
}

export function OverlayApp({
  state,
  nowEpochSeconds: controlledNowEpochSeconds,
  autoFadeSeconds = DEFAULT_OVERLAY_AUTO_FADE_SECONDS,
  overlayEnabled = true,
  overlayOpacity = 0.92,
  interactive = false,
  toggleShortcutLabel = "Alt+Shift+O",
  onLockInteractive,
}: OverlayAppProps) {
  const { t } = useI18n();
  const [internalNowEpochSeconds, setInternalNowEpochSeconds] = useState(
    () => Date.now() / 1000,
  );
  const [customAnchor, setCustomAnchor] = useState<CustomOverlayAnchor | null>(
    () => resolveInitialAnchor(state.gameSlug),
  );
  const anchorContainerReference = useRef<HTMLDivElement | null>(null);
  const latestAnchorReference = useRef<CustomOverlayAnchor | null>(customAnchor);
  latestAnchorReference.current = customAnchor;
  const dragOriginReference = useRef<{
    startX: number;
    startY: number;
    rectLeft: number;
    rectTop: number;
    rectWidth: number;
    rectHeight: number;
  } | null>(null);

  useEffect(() => {
    setCustomAnchor(resolveInitialAnchor(state.gameSlug));
  }, [state.gameSlug]);

  // Synchronize preset/reset edits saved from the Main Window Settings immediately.
  useEffect(() => {
    const activeKey = getOverlayAnchorStorageKey(state.gameSlug);
    const defaultKey = getOverlayAnchorStorageKey(null);
    const handleStorage = (storageEvent: StorageEvent) => {
      if (
        storageEvent.key === null ||
        storageEvent.key === activeKey ||
        storageEvent.key === defaultKey ||
        storageEvent.key.startsWith(CUSTOM_ANCHOR_STORAGE_PREFIX)
      ) {
        setCustomAnchor(resolveInitialAnchor(state.gameSlug));
      }
    };
    window.addEventListener("storage", handleStorage);
    return () => {
      window.removeEventListener("storage", handleStorage);
    };
  }, [state.gameSlug]);

  // Pressing Escape while unlocked immediately re-locks click-through.
  useEffect(() => {
    if (!interactive || !onLockInteractive) {
      return;
    }
    const handleKeyDown = (keyboardEvent: KeyboardEvent) => {
      if (keyboardEvent.key === "Escape") {
        keyboardEvent.preventDefault();
        onLockInteractive();
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => {
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [interactive, onLockInteractive]);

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
  // 100% stationary position: fixed top-left unless manually dragged via hotkey or preset.
  const {
    style: containerStyle,
    alignRight,
    alignBottom,
  } = resolveOverlayAnchorStyle(
    customAnchor,
    hud.mode === "idle" ? undefined : clampedOpacity,
  );

  const handleDragPointerDown = (
    pointerEvent: React.PointerEvent<HTMLDivElement>,
  ) => {
    if (!interactive) {
      return;
    }
    const eventTarget = pointerEvent.target as HTMLElement | null;
    if (eventTarget?.closest("[data-no-drag='true']")) {
      return;
    }
    pointerEvent.preventDefault();
    const anchorElement = anchorContainerReference.current;
    const rawRect = anchorElement?.getBoundingClientRect();
    const hasMeasuredRect = Boolean(rawRect && rawRect.width > 0 && rawRect.height > 0);
    const rectLeft = hasMeasuredRect && rawRect ? rawRect.left : 16;
    const rectTop = hasMeasuredRect && rawRect ? rawRect.top : 16;
    const rectWidth = hasMeasuredRect && rawRect ? rawRect.width : 220;
    const rectHeight = hasMeasuredRect && rawRect ? rawRect.height : 80;

    pointerEvent.currentTarget.setPointerCapture?.(pointerEvent.pointerId);
    const viewportWidth = Math.max(1, window.innerWidth);
    const viewportHeight = Math.max(1, window.innerHeight);

    dragOriginReference.current = {
      startX: pointerEvent.clientX,
      startY: pointerEvent.clientY,
      rectLeft,
      rectTop,
      rectWidth,
      rectHeight,
    };

    const handleMove = (moveEvent: PointerEvent) => {
      const origin = dragOriginReference.current;
      if (!origin) {
        return;
      }
      const maxLeft = Math.max(8, viewportWidth - origin.rectWidth - 8);
      const maxTop = Math.max(8, viewportHeight - origin.rectHeight - 8);
      const nextLeft = Math.max(
        8,
        Math.min(maxLeft, origin.rectLeft + (moveEvent.clientX - origin.startX)),
      );
      const nextTop = Math.max(
        8,
        Math.min(maxTop, origin.rectTop + (moveEvent.clientY - origin.startY)),
      );
      const centerX = nextLeft + origin.rectWidth / 2;
      const centerY = nextTop + origin.rectHeight / 2;
      const alignX: "left" | "right" =
        centerX > viewportWidth * 0.58 ? "right" : "left";
      const alignY: "top" | "bottom" =
        centerY > viewportHeight * 0.68 ? "bottom" : "top";

      const nextAnchor: CustomOverlayAnchor = {
        leftFraction:
          alignX === "right"
            ? (nextLeft + origin.rectWidth) / viewportWidth
            : nextLeft / viewportWidth,
        topFraction:
          alignY === "bottom"
            ? (nextTop + origin.rectHeight) / viewportHeight
            : nextTop / viewportHeight,
        alignX,
        alignY,
      };
      latestAnchorReference.current = nextAnchor;
      setCustomAnchor(nextAnchor);
    };

    const handleUp = () => {
      window.removeEventListener("pointermove", handleMove);
      window.removeEventListener("pointerup", handleUp);
      dragOriginReference.current = null;
      if (latestAnchorReference.current) {
        saveCustomOverlayAnchor(state.gameSlug, latestAnchorReference.current);
      }
    };

    window.addEventListener("pointermove", handleMove);
    window.addEventListener("pointerup", handleUp);
  };

  const handleApplyPreset = (presetId: OverlayAnchorPresetId) => {
    const applied = applyOverlayAnchorPreset(state.gameSlug, presetId);
    latestAnchorReference.current = applied;
    setCustomAnchor(applied);
  };

  const handleResetAnchor = () => {
    clearCustomOverlayAnchor(state.gameSlug);
    latestAnchorReference.current = null;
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
  const thinkingPresentation =
    hud.mode === "thinking"
      ? resolveOverlayThinkingPresentation(state, hud, t)
      : null;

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
          ref={anchorContainerReference}
          style={containerStyle}
          data-testid="overlay-hud-anchor"
          onPointerDown={handleDragPointerDown}
          className={cn(
            "fixed flex gap-2",
            alignBottom ? "flex-col-reverse" : "flex-col",
            alignRight ? "items-end" : "items-start",
            interactive
              ? "pointer-events-auto cursor-grab rounded-2xl bg-black/25 p-1.5 ring-1 ring-dashed ring-primary/70 active:cursor-grabbing"
              : "pointer-events-none",
          )}
        >
          {interactive && hud.mode !== "hidden" ? (
            <div
              data-testid="overlay-interactive-toolbar"
              className="flex flex-wrap items-center gap-1 rounded-xl border border-primary/60 bg-black/88 px-2 py-1 text-[11px] text-white shadow-xl backdrop-blur-md"
            >
              <span
                className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 font-medium text-primary"
                title={t("overlay.dragHint")}
              >
                <GripHorizontal className="h-3.5 w-3.5" aria-hidden="true" />
                <Pin className="h-3 w-3" aria-hidden="true" />
                <span>{t("overlay.pinned")}</span>
              </span>
              <div className="flex items-center gap-0.5 border-l border-white/15 pl-1">
                {OVERLAY_TOOLBAR_PRESETS.map((preset) => (
                  <button
                    key={preset.id}
                    type="button"
                    data-no-drag="true"
                    onClick={() => handleApplyPreset(preset.id)}
                    className="rounded px-1.5 py-0.5 text-[10px] text-white/80 hover:bg-white/12 hover:text-white cursor-pointer"
                  >
                    {t(preset.labelKey)}
                  </button>
                ))}
              </div>
              {customAnchor ? (
                <button
                  type="button"
                  data-no-drag="true"
                  onClick={handleResetAnchor}
                  className="inline-flex items-center gap-1 rounded border-l border-white/15 pl-2 pr-1.5 py-0.5 text-white/80 hover:bg-white/10 hover:text-white cursor-pointer"
                >
                  <RotateCcw className="h-3 w-3" aria-hidden="true" />
                  <span>{t("overlay.resetPosition")}</span>
                </button>
              ) : null}
              <button
                type="button"
                data-no-drag="true"
                onClick={onLockInteractive}
                className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-emerald-300 hover:bg-emerald-500/20 cursor-pointer"
              >
                <Lock className="h-3 w-3" aria-hidden="true" />
                <span>
                  {toggleShortcutLabel
                    ? `${t("overlay.lock")} (${toggleShortcutLabel})`
                    : t("overlay.lock")}
                </span>
              </button>
            </div>
          ) : null}

          <AnimatePresence mode="wait">
            {hud.mode === "idle" ? (
              <m.div
                key="overlay-idle"
                initial={{ opacity: 0, scale: 0.9 }}
                animate={{ opacity: interactive ? 1 : 0.45, scale: 1 }}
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
                <AnimatedEventIcon
                  variant={hud.isPaused ? "watching_paused" : "watching_live"}
                  size={15}
                  className={hud.isPaused ? "text-amber-300" : "text-primary"}
                />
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
                  <AnimatedEventIcon
                    variant="voice_recording"
                    size={15}
                    className="text-emerald-300"
                  />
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

            {hud.mode === "thinking" && thinkingPresentation ? (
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
                  <AnimatedEventIcon
                    variant={thinkingPresentation.variant}
                    size={16}
                    className="text-primary"
                  />
                  <span>{thinkingPresentation.label}</span>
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
                    <AnimatedEventIcon
                      variant={hud.isStreaming ? "phase_streaming" : "tool_completed"}
                      size={15}
                      className="text-primary"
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
                      <AnimatedEventIcon
                        variant="tts_speaking"
                        size={14}
                        className="text-emerald-300"
                      />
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

          {interactive && hud.mode === "idle" ? (
            <div
              data-testid="overlay-card-footprint-preview"
              className="flex h-[84px] w-[320px] max-w-[calc(100vw-2rem)] items-center justify-center rounded-xl border border-dashed border-primary/55 bg-black/45 px-3 text-center text-[11px] text-white/80 backdrop-blur-sm"
            >
              {t("overlay.footprintPreview")}
            </div>
          ) : null}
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
