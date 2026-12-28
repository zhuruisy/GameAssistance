import { ShieldAlert, Sparkles } from "lucide-react";
import { useI18n, type TranslateFn } from "../../i18n";
import { cn } from "../../lib/cn";
import type {
  WinConditionCardPayload,
  WinConditionVerdict,
} from "../../types/events";

export interface WinConditionCardProps {
  card: WinConditionCardPayload;
  surface: "overlay" | "chat";
}

function getVerdictStyle(
  verdict: WinConditionVerdict,
  t: TranslateFn,
  surface: "overlay" | "chat",
): { label: string; badgeClass: string; barClass: string } {
  const isOverlay = surface === "overlay";
  switch (verdict) {
    case "fight":
      return {
        label: t("smart.winVerdict.fight"),
        badgeClass: isOverlay
          ? "border-emerald-400/60 bg-emerald-500/25 text-emerald-200"
          : "border-emerald-500/45 bg-emerald-500/15 text-emerald-400",
        barClass: "bg-emerald-400",
      };
    case "smoke_gank":
      return {
        label: t("smart.winVerdict.smoke_gank"),
        badgeClass: isOverlay
          ? "border-violet-400/60 bg-violet-500/25 text-violet-200"
          : "border-violet-500/45 bg-violet-500/15 text-violet-400",
        barClass: "bg-violet-400",
      };
    case "poke":
      return {
        label: t("smart.winVerdict.poke"),
        badgeClass: isOverlay
          ? "border-sky-400/60 bg-sky-500/25 text-sky-200"
          : "border-sky-500/45 bg-sky-500/15 text-sky-400",
        barClass: "bg-sky-400",
      };
    case "farm_avoid":
      return {
        label: t("smart.winVerdict.farm_avoid"),
        badgeClass: isOverlay
          ? "border-amber-400/60 bg-amber-500/25 text-amber-200"
          : "border-amber-500/45 bg-amber-500/15 text-amber-400",
        barClass: "bg-amber-400",
      };
    default:
      return {
        label: t("smart.winVerdict.retreat"),
        badgeClass: isOverlay
          ? "border-rose-400/60 bg-rose-500/25 text-rose-200"
          : "border-rose-500/45 bg-rose-500/15 text-rose-400",
        barClass: "bg-rose-400",
      };
  }
}

export function WinConditionCard({ card, surface }: WinConditionCardProps) {
  const { t } = useI18n();
  const isOverlay = surface === "overlay";
  const verdictStyle = getVerdictStyle(card.verdict, t, surface);
  const clampedScore = Math.max(-100, Math.min(100, card.advantage_score));
  const fillWidthPercent = Math.abs(clampedScore) / 2;
  const isPositive = clampedScore >= 0;

  return (
    <section
      data-testid="smart-card-win-condition"
      className={cn(
        "rounded-lg border p-2.5",
        isOverlay
          ? "border-white/15 bg-white/5 text-white"
          : "border-border/80 bg-card/75 text-foreground",
      )}
    >
      <div className="flex items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-1.5">
          <span
            className={cn(
              "shrink-0 rounded border px-1.5 py-0.5 text-[10px] font-bold tracking-wide",
              verdictStyle.badgeClass,
            )}
          >
            {verdictStyle.label}
          </span>
          <h4 className="truncate text-xs font-semibold">{card.headline}</h4>
        </div>
        <span className="shrink-0 font-mono text-[11px] font-semibold tabular-nums">
          {clampedScore > 0 ? `+${clampedScore}` : clampedScore}
        </span>
      </div>

      {/* Bidirectional tug-of-war advantage bar */}
      <div
        className={cn(
          "relative mt-2 h-2 overflow-hidden rounded-full",
          isOverlay ? "bg-white/15" : "bg-muted",
        )}
        aria-label={t("smart.winAdvantageAria", { score: clampedScore })}
      >
        <div
          className={cn(
            "absolute top-0 h-full transition-[width] duration-300",
            isPositive ? "bg-emerald-400" : "bg-rose-400",
          )}
          style={{
            left: isPositive ? "50%" : `${50 - fillWidthPercent}%`,
            width: `${fillWidthPercent}%`,
          }}
        />
        <div
          className={cn(
            "absolute bottom-0 top-0 left-1/2 w-0.5 -translate-x-1/2",
            isOverlay ? "bg-white/70" : "bg-foreground/60",
          )}
          aria-hidden="true"
        />
      </div>

      {card.ally_edge_tags.length > 0 || card.enemy_risk_tags.length > 0 ? (
        <div className="mt-2 grid grid-cols-2 gap-1.5 text-[10.5px]">
          <div className="space-y-1">
            {card.ally_edge_tags.map((tag, tagIndex) => (
              <div
                key={`ally-${tag}-${tagIndex}`}
                className={cn(
                  "flex items-center gap-1 rounded border px-1.5 py-0.5 leading-snug",
                  isOverlay
                    ? "border-emerald-400/30 bg-emerald-500/12 text-emerald-100"
                    : "border-emerald-500/30 bg-emerald-500/10 text-emerald-300",
                )}
              >
                <Sparkles className="h-3 w-3 shrink-0" aria-hidden="true" />
                <span className="truncate">{tag}</span>
              </div>
            ))}
          </div>
          <div className="space-y-1">
            {card.enemy_risk_tags.map((tag, tagIndex) => (
              <div
                key={`enemy-${tag}-${tagIndex}`}
                className={cn(
                  "flex items-center gap-1 rounded border px-1.5 py-0.5 leading-snug",
                  isOverlay
                    ? "border-rose-400/30 bg-rose-500/12 text-rose-100"
                    : "border-rose-500/30 bg-rose-500/10 text-rose-300",
                )}
              >
                <ShieldAlert className="h-3 w-3 shrink-0" aria-hidden="true" />
                <span className="truncate">{tag}</span>
              </div>
            ))}
          </div>
        </div>
      ) : null}

      {card.source_label ? (
        <p
          className={cn(
            "mt-1.5 text-right text-[10px]",
            isOverlay ? "text-white/55" : "text-muted-foreground",
          )}
        >
          {card.source_label}
        </p>
      ) : null}
    </section>
  );
}
