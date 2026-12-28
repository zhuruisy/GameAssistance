import { AlertOctagon, Crosshair, Footprints } from "lucide-react";
import { useI18n, type TranslateFn } from "../../i18n";
import { cn } from "../../lib/cn";
import type {
  ThreatPriority,
  ThreatTargetCardPayload,
} from "../../types/events";

export interface ThreatTargetCardProps {
  card: ThreatTargetCardPayload;
  surface: "overlay" | "chat";
}

function getPriorityStyle(
  priority: ThreatPriority,
  t: TranslateFn,
  surface: "overlay" | "chat",
): { label: string; Icon: typeof Crosshair; badgeClass: string; rowClass: string } {
  const isOverlay = surface === "overlay";
  switch (priority) {
    case "kill_first":
      return {
        label: t("smart.threatPriority.kill_first"),
        Icon: Crosshair,
        badgeClass: isOverlay
          ? "border-rose-400/55 bg-rose-500/25 text-rose-100"
          : "border-rose-500/45 bg-rose-500/15 text-rose-400",
        rowClass: isOverlay ? "border-rose-400/30" : "border-rose-500/25",
      };
    case "interrupt":
      return {
        label: t("smart.threatPriority.interrupt"),
        Icon: AlertOctagon,
        badgeClass: isOverlay
          ? "border-amber-400/55 bg-amber-500/25 text-amber-100"
          : "border-amber-500/45 bg-amber-500/15 text-amber-400",
        rowClass: isOverlay ? "border-amber-400/30" : "border-amber-500/25",
      };
    default:
      return {
        label: t("smart.threatPriority.kite_avoid"),
        Icon: Footprints,
        badgeClass: isOverlay
          ? "border-sky-400/55 bg-sky-500/25 text-sky-100"
          : "border-sky-500/45 bg-sky-500/15 text-sky-400",
        rowClass: isOverlay ? "border-sky-400/30" : "border-sky-500/25",
      };
  }
}

export function ThreatTargetCard({ card, surface }: ThreatTargetCardProps) {
  const { t } = useI18n();
  const isOverlay = surface === "overlay";

  return (
    <section
      data-testid="smart-card-threat-target"
      className={cn(
        "rounded-lg border p-2.5",
        isOverlay
          ? "border-white/15 bg-white/5 text-white"
          : "border-border/80 bg-card/75 text-foreground",
      )}
    >
      <div className="flex items-center justify-between gap-2">
        <h4 className="truncate text-xs font-semibold">{card.title}</h4>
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
        {card.targets.map((target, targetIndex) => {
          const style = getPriorityStyle(target.priority, t, surface);
          const PriorityIcon = style.Icon;

          return (
            <li
              key={`${target.target_name}-${targetIndex}`}
              className={cn(
                "rounded-md border px-2 py-1.5",
                style.rowClass,
                isOverlay ? "bg-black/40" : "bg-background/60",
              )}
            >
              <div className="flex flex-wrap items-center justify-between gap-1.5">
                <div className="flex min-w-0 items-center gap-1.5">
                  <span
                    className={cn(
                      "inline-flex shrink-0 items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] font-semibold leading-none",
                      style.badgeClass,
                    )}
                  >
                    <PriorityIcon className="h-2.5 w-2.5" aria-hidden="true" />
                    {style.label}
                  </span>
                  <span className="truncate text-xs font-semibold">
                    {target.target_name}
                  </span>
                </div>
                <span
                  className={cn(
                    "text-[11px]",
                    isOverlay ? "text-white/80" : "text-muted-foreground",
                  )}
                >
                  {target.action_hint}
                </span>
              </div>

              {target.danger_tags.length > 0 ? (
                <div className="mt-1 flex flex-wrap gap-1">
                  {target.danger_tags.map((tag, tagIndex) => (
                    <span
                      key={`${tag}-${tagIndex}`}
                      className={cn(
                        "rounded border px-1.5 py-0.5 text-[10px] leading-none",
                        isOverlay
                          ? "border-white/15 bg-white/10 text-white/75"
                          : "border-border/70 bg-muted/60 text-muted-foreground",
                      )}
                    >
                      {tag}
                    </span>
                  ))}
                </div>
              ) : null}
            </li>
          );
        })}
      </ul>
    </section>
  );
}
