import { AnimatePresence, LazyMotion, domAnimation } from "motion/react";
import {
  useEffect,
  useRef,
  useState,
  type PointerEvent as ReactPointerEvent,
} from "react";
import { SpatialAnnotationCanvas } from "../components/smart/SpatialAnnotationCanvas";
import { useI18n } from "../i18n";
import { cn } from "../lib/cn";
import { resolveOverlayThinkingPresentation } from "../lib/eventIconMap";
import type { WatchSessionState } from "../lib/sessionReducer";
import { OverlayAnswerCard } from "./components/OverlayAnswerCard";
import { OverlayInteractiveToolbar } from "./components/OverlayInteractiveToolbar";
import {
  OverlayIdleBadge,
  OverlayRecordingPill,
  OverlayThinkingPill,
} from "./components/OverlayStatusPills";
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

  const hud = deriveOverlayHudState(state, {
    nowEpochSeconds: effectiveNowEpochSeconds,
    autoFadeSeconds: interactive
      ? Math.max(autoFadeSeconds, 86400)
      : autoFadeSeconds,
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
    pointerEvent: ReactPointerEvent<HTMLDivElement>,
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
    !hud.isCompactTimer &&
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
        hud.reply.overlayScene?.playbook_step ||
        hud.isSpeaking ||
        interactive),
  );
  const hideStaleProseForPlaybookStep = Boolean(
    activeScene?.playbook_step && activeScene.playbook_step.step_index > 1,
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
            <OverlayInteractiveToolbar
              customAnchor={customAnchor}
              toggleShortcutLabel={toggleShortcutLabel}
              onApplyPreset={handleApplyPreset}
              onResetAnchor={handleResetAnchor}
              onLockInteractive={onLockInteractive}
            />
          ) : null}

          <AnimatePresence mode="wait">
            {hud.mode === "idle" ? (
              <OverlayIdleBadge
                key="overlay-idle"
                interactive={interactive}
                isPaused={hud.isPaused}
                isMuted={hud.isMuted}
              />
            ) : null}

            {hud.mode === "recording" ? (
              <OverlayRecordingPill
                key="overlay-recording"
                recordingElapsedSeconds={hud.recordingElapsedSeconds}
              />
            ) : null}

            {hud.mode === "thinking" && thinkingPresentation ? (
              <OverlayThinkingPill
                key="overlay-thinking"
                thinkingPresentation={thinkingPresentation}
                questionText={hud.questionText}
              />
            ) : null}

            {shouldRenderCardShell && hud.reply ? (
              <OverlayAnswerCard
                key={`overlay-card-${hud.reply.replyId}`}
                reply={hud.reply}
                isCompactTimer={hud.isCompactTimer}
                isStreaming={hud.isStreaming}
                isSpeaking={hud.isSpeaking}
                remainingFadeSeconds={hud.remainingFadeSeconds}
                fadeProgress={hud.fadeProgress}
                hideStaleProseForPlaybookStep={hideStaleProseForPlaybookStep}
                interactive={interactive}
                nowEpochSeconds={effectiveNowEpochSeconds}
              />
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

export { OverlayRoot, default, type OverlayRootProps } from "./OverlayRoot";
