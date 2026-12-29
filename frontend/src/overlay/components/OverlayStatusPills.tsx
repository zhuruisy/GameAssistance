import { VolumeX } from "lucide-react";
import { m } from "motion/react";
import { AnimatedEventIcon } from "../../components/ui/AnimatedEventIcon";
import { useI18n } from "../../i18n";
import { cn } from "../../lib/cn";
import type { resolveOverlayThinkingPresentation } from "../../lib/eventIconMap";

export interface OverlayIdleBadgeProps {
  interactive: boolean;
  isPaused: boolean;
  isMuted: boolean;
}

export function OverlayIdleBadge({
  interactive,
  isPaused,
  isMuted,
}: OverlayIdleBadgeProps) {
  const { t } = useI18n();

  return (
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
          isPaused ? "bg-amber-400" : "bg-emerald-400",
        )}
        aria-hidden="true"
      />
      <AnimatedEventIcon
        variant={isPaused ? "watching_paused" : "watching_live"}
        size={15}
        className={isPaused ? "text-amber-300" : "text-primary"}
      />
      <span>
        {isPaused ? t("overlay.idlePaused") : t("overlay.idleWatching")}
      </span>
      {isMuted ? (
        <VolumeX
          className="h-3 w-3 text-white/75"
          aria-label={t("overlay.muted")}
        />
      ) : null}
    </m.div>
  );
}

export interface OverlayRecordingPillProps {
  recordingElapsedSeconds: number;
}

export function OverlayRecordingPill({
  recordingElapsedSeconds,
}: OverlayRecordingPillProps) {
  const { t } = useI18n();

  return (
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
        {recordingElapsedSeconds.toFixed(1)}s
      </span>
    </m.div>
  );
}

export interface OverlayThinkingPillProps {
  thinkingPresentation: ReturnType<typeof resolveOverlayThinkingPresentation>;
  questionText: string | null;
}

export function OverlayThinkingPill({
  thinkingPresentation,
  questionText,
}: OverlayThinkingPillProps) {
  return (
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
      {questionText ? (
        <p className="line-clamp-1 text-[11px] text-white/75">{questionText}</p>
      ) : null}
    </m.div>
  );
}
