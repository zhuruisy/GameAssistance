import { AlertTriangle, CheckCircle2, Info } from "lucide-react";
import { cn } from "../../lib/cn";
import type {
  SpatialAnnotationTone,
  TacticalQuickCardPayload,
} from "../../types/events";

export interface TacticalQuickCardProps {
  card: TacticalQuickCardPayload;
  surface: "overlay" | "chat";
}

function getToneIconAndClass(
  tone: SpatialAnnotationTone,
  surface: "overlay" | "chat",
): { Icon: typeof Info; iconClass: string } {
  switch (tone) {
    case "recommend":
      return {
        Icon: CheckCircle2,
        iconClass: surface === "overlay" ? "text-emerald-300" : "text-emerald-400",
      };
    case "warning":
      return {
        Icon: AlertTriangle,
        iconClass: surface === "overlay" ? "text-rose-300" : "text-rose-400",
      };
    default:
      return {
        Icon: Info,
        iconClass: surface === "overlay" ? "text-sky-300" : "text-sky-400",
      };
  }
}

export function TacticalQuickCard({ card, surface }: TacticalQuickCardProps) {
  const isOverlay = surface === "overlay";

  return (
    <section
      data-testid="smart-card-tactical-quick"
      className={cn(
        "rounded-lg border p-2.5",
        isOverlay
          ? "border-white/15 bg-white/5 text-white"
          : "border-border/80 bg-card/75 text-foreground",
      )}
    >
      <div className="flex items-center justify-between gap-2">
        <h4 className="text-xs font-semibold leading-snug">{card.headline}</h4>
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

      <ul className="mt-1.5 space-y-1">
        {card.bullets.map((bullet, bulletIndex) => {
          const { Icon, iconClass } = getToneIconAndClass(bullet.tone, surface);
          return (
            <li
              key={`${bullet.text}-${bulletIndex}`}
              className="flex items-start gap-1.5 text-[11.5px] leading-snug"
            >
              <Icon
                className={cn("mt-0.5 h-3.5 w-3.5 shrink-0", iconClass)}
                aria-hidden="true"
              />
              <span>{bullet.text}</span>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
