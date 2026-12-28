import { ArrowRight, ArrowUpCircle, Check, RefreshCw } from "lucide-react";
import { useI18n, type TranslateFn } from "../../i18n";
import { cn } from "../../lib/cn";
import type { AffixDiffAction, AffixDiffCardPayload } from "../../types/events";
import { SemanticCategoryIcon } from "./SemanticCategoryIcon";

export interface AffixDiffCardProps {
  card: AffixDiffCardPayload;
  surface: "overlay" | "chat";
}

function getActionStyle(
  action: AffixDiffAction,
  t: TranslateFn,
  surface: "overlay" | "chat",
): {
  label: string;
  Icon: typeof Check;
  badgeClass: string;
  rowClass: string;
} {
  switch (action) {
    case "keep":
      return {
        label: t("smart.affixAction.keep"),
        Icon: Check,
        badgeClass:
          surface === "overlay"
            ? "border-emerald-400/45 bg-emerald-500/20 text-emerald-200"
            : "border-emerald-500/40 bg-emerald-500/15 text-emerald-400",
        rowClass:
          surface === "overlay" ? "border-emerald-400/20" : "border-emerald-500/20",
      };
    case "reroll":
      return {
        label: t("smart.affixAction.reroll"),
        Icon: RefreshCw,
        badgeClass:
          surface === "overlay"
            ? "border-amber-400/45 bg-amber-500/20 text-amber-200"
            : "border-amber-500/40 bg-amber-500/15 text-amber-400",
        rowClass:
          surface === "overlay" ? "border-amber-400/25" : "border-amber-500/25",
      };
    default:
      return {
        label: t("smart.affixAction.upgrade"),
        Icon: ArrowUpCircle,
        badgeClass:
          surface === "overlay"
            ? "border-sky-400/45 bg-sky-500/20 text-sky-200"
            : "border-sky-500/40 bg-sky-500/15 text-sky-400",
        rowClass:
          surface === "overlay" ? "border-sky-400/25" : "border-sky-500/25",
      };
  }
}

export function AffixDiffCard({ card, surface }: AffixDiffCardProps) {
  const { t } = useI18n();
  const isOverlay = surface === "overlay";

  return (
    <section
      data-testid="smart-card-affix-diff"
      className={cn(
        "rounded-lg border p-2.5",
        isOverlay
          ? "border-white/15 bg-white/5 text-white"
          : "border-border/80 bg-card/75 text-foreground",
      )}
    >
      <div className="flex items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2">
          <SemanticCategoryIcon
            iconSrc={card.icon_src}
            category={card.category}
            alt={card.item_name}
            sizeClassName="h-9 w-9"
            surface={surface}
          />
          <div className="min-w-0">
            <h4 className="truncate text-xs font-semibold">{card.item_name}</h4>
            {card.source_label ? (
              <p
                className={cn(
                  "truncate text-[10px]",
                  isOverlay ? "text-white/60" : "text-muted-foreground",
                )}
              >
                {card.source_label}
              </p>
            ) : null}
          </div>
        </div>
        {card.verdict_badge ? (
          <span
            className={cn(
              "shrink-0 rounded-full border px-2 py-0.5 text-[10.5px] font-medium",
              isOverlay
                ? "border-primary/45 bg-primary/20 text-white"
                : "border-primary/35 bg-primary/10 text-primary",
            )}
          >
            {card.verdict_badge}
          </span>
        ) : null}
      </div>

      <ul className="mt-2 space-y-1">
        {card.rows.map((row, rowIndex) => {
          const actionStyle = getActionStyle(row.action, t, surface);
          const ActionIcon = actionStyle.Icon;

          return (
            <li
              key={`${row.action}-${row.current_text}-${rowIndex}`}
              className={cn(
                "flex flex-wrap items-center justify-between gap-x-2 gap-y-0.5 rounded-md border px-2 py-1 text-[11.5px]",
                actionStyle.rowClass,
                isOverlay ? "bg-black/35" : "bg-background/60",
              )}
            >
              <div className="flex min-w-0 items-center gap-1.5">
                <span
                  className={cn(
                    "inline-flex shrink-0 items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] font-medium leading-none",
                    actionStyle.badgeClass,
                  )}
                >
                  <ActionIcon className="h-2.5 w-2.5" aria-hidden="true" />
                  {actionStyle.label}
                </span>
                <span
                  className={cn(
                    "truncate",
                    row.action === "reroll" &&
                      (isOverlay
                        ? "text-white/60 line-through"
                        : "text-muted-foreground line-through"),
                  )}
                >
                  {row.current_text}
                </span>
                {row.target_text ? (
                  <>
                    <ArrowRight
                      className={cn(
                        "h-3 w-3 shrink-0",
                        isOverlay ? "text-white/50" : "text-muted-foreground",
                      )}
                      aria-hidden="true"
                    />
                    <span className="truncate font-semibold">
                      {row.target_text}
                    </span>
                  </>
                ) : null}
              </div>
              {row.note ? (
                <span
                  className={cn(
                    "text-[10.5px]",
                    isOverlay ? "text-white/65" : "text-muted-foreground",
                  )}
                >
                  {row.note}
                </span>
              ) : null}
            </li>
          );
        })}
      </ul>
    </section>
  );
}
