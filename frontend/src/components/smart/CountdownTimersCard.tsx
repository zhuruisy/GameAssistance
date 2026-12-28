import { Clock } from "lucide-react";
import { useEffect, useState } from "react";
import { useI18n } from "../../i18n";
import { cn } from "../../lib/cn";
import type {
  CountdownTimersCardPayload,
  SpatialAnnotationTone,
} from "../../types/events";

export interface CountdownTimersCardProps {
  card: CountdownTimersCardPayload;
  surface: "overlay" | "chat";
  nowEpochSeconds?: number;
}

function formatRemainingClock(remainingSeconds: number): string {
  const clamped = Math.max(0, Math.ceil(remainingSeconds));
  const minutes = Math.floor(clamped / 60);
  const seconds = clamped % 60;
  return `${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`;
}

function getTimerBarClass(tone: SpatialAnnotationTone, isReady: boolean): string {
  if (isReady) {
    return "bg-emerald-400";
  }
  switch (tone) {
    case "recommend":
      return "bg-emerald-400";
    case "info":
      return "bg-sky-400";
    default:
      return "bg-amber-400";
  }
}

export function CountdownTimersCard({
  card,
  surface,
  nowEpochSeconds: controlledNowEpochSeconds,
}: CountdownTimersCardProps) {
  const { t } = useI18n();
  const isOverlay = surface === "overlay";
  const [internalNowEpochSeconds, setInternalNowEpochSeconds] = useState(
    () => Date.now() / 1000,
  );
  const effectiveNowEpochSeconds =
    controlledNowEpochSeconds ?? internalNowEpochSeconds;

  const hasActiveTimers = card.timers.some(
    (timer) =>
      timer.started_at_epoch + timer.duration_seconds > effectiveNowEpochSeconds,
  );

  useEffect(() => {
    if (controlledNowEpochSeconds !== undefined || !hasActiveTimers) {
      return;
    }
    const intervalId = window.setInterval(() => {
      setInternalNowEpochSeconds(Date.now() / 1000);
    }, 1000);
    return () => {
      window.clearInterval(intervalId);
    };
  }, [controlledNowEpochSeconds, hasActiveTimers]);

  return (
    <section
      data-testid="smart-card-countdown-timers"
      className={cn(
        "rounded-lg border p-2.5",
        isOverlay
          ? "border-white/15 bg-white/5 text-white"
          : "border-border/80 bg-card/75 text-foreground",
      )}
    >
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-1.5">
          <Clock
            className={cn(
              "h-3.5 w-3.5 shrink-0",
              isOverlay ? "text-amber-300" : "text-primary",
            )}
            aria-hidden="true"
          />
          <h4 className="truncate text-xs font-semibold">{card.title}</h4>
        </div>
        {card.source_label ? (
          <span
            className={cn(
              "shrink-0 rounded border px-1.5 py-0.5 text-[10px] font-medium",
              isOverlay
                ? "border-white/15 bg-white/5 text-white/65"
                : "border-border/70 bg-muted/50 text-muted-foreground",
            )}
          >
            {card.source_label}
          </span>
        ) : null}
      </div>

      <ul className="mt-2 space-y-1.5">
        {card.timers.map((timer) => {
          const elapsedSeconds = Math.max(
            0,
            effectiveNowEpochSeconds - timer.started_at_epoch,
          );
          const remainingSeconds = Math.max(
            0,
            timer.duration_seconds - elapsedSeconds,
          );
          const isReady = remainingSeconds <= 0.01;
          const progressPercent = Math.max(
            0,
            Math.min(100, (remainingSeconds / timer.duration_seconds) * 100),
          );

          return (
            <li
              key={timer.timer_id}
              data-timer-ready={isReady ? "true" : "false"}
              className={cn(
                "space-y-1 rounded-md border px-2 py-1.5",
                isOverlay
                  ? "border-white/12 bg-black/35"
                  : "border-border/70 bg-background/60",
              )}
            >
              <div className="flex items-center justify-between gap-2 text-[11.5px]">
                <span className="truncate font-medium">{timer.label}</span>
                {isReady ? (
                  <span className="shrink-0 animate-pulse rounded border border-emerald-400/50 bg-emerald-500/20 px-1.5 py-0.5 font-mono text-[10px] font-bold text-emerald-300">
                    {t("smart.timerReady")}
                  </span>
                ) : (
                  <span className="shrink-0 font-mono text-xs font-semibold tabular-nums">
                    {formatRemainingClock(remainingSeconds)}
                  </span>
                )}
              </div>
              <div
                className={cn(
                  "h-1.5 overflow-hidden rounded-full",
                  isOverlay ? "bg-white/15" : "bg-muted",
                )}
                aria-hidden="true"
              >
                <div
                  className={cn(
                    "h-full transition-[width] duration-300",
                    getTimerBarClass(timer.tone, isReady),
                  )}
                  style={{ width: `${isReady ? 100 : progressPercent}%` }}
                />
              </div>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
