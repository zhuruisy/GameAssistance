import { ChevronRight } from "lucide-react";
import { useI18n, type TranslateFn } from "../../i18n";
import { cn } from "../../lib/cn";
import type {
  ItemRecommendationCardPayload,
  ItemRecommendationStatus,
} from "../../types/events";
import { SemanticCategoryIcon } from "./SemanticCategoryIcon";

export interface ItemRecommendationCardProps {
  card: ItemRecommendationCardPayload;
  surface: "overlay" | "chat";
}

function getStatusBadgeInfo(
  status: ItemRecommendationStatus,
  t: TranslateFn,
  surface: "overlay" | "chat",
): { label: string; className: string } {
  switch (status) {
    case "buy_now":
      return {
        label: t("smart.itemStatus.buy_now"),
        className:
          surface === "overlay"
            ? "border-emerald-400/50 bg-emerald-500/20 text-emerald-200"
            : "border-emerald-500/40 bg-emerald-500/15 text-emerald-400",
      };
    case "owned":
      return {
        label: t("smart.itemStatus.owned"),
        className:
          surface === "overlay"
            ? "border-white/25 bg-white/10 text-white/75"
            : "border-border bg-muted text-muted-foreground",
      };
    case "next":
      return {
        label: t("smart.itemStatus.next"),
        className:
          surface === "overlay"
            ? "border-sky-400/50 bg-sky-500/20 text-sky-200"
            : "border-sky-500/40 bg-sky-500/15 text-sky-400",
      };
    default:
      return {
        label: t("smart.itemStatus.situational"),
        className:
          surface === "overlay"
            ? "border-amber-400/50 bg-amber-500/20 text-amber-200"
            : "border-amber-500/40 bg-amber-500/15 text-amber-400",
      };
  }
}

export function ItemRecommendationCard({
  card,
  surface,
}: ItemRecommendationCardProps) {
  const { t } = useI18n();
  const isOverlay = surface === "overlay";

  return (
    <section
      data-testid="smart-card-item-recommendation"
      className={cn(
        "rounded-lg border p-2.5",
        isOverlay
          ? "border-white/15 bg-white/5 text-white"
          : "border-border/80 bg-card/75 text-foreground",
      )}
    >
      <div className="flex items-center justify-between gap-2">
        <h4 className="truncate text-xs font-semibold tracking-tight">
          {card.title}
        </h4>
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

      <div className="mt-2 flex flex-wrap items-stretch gap-1.5">
        {card.items.map((item, itemIndex) => {
          const statusBadge = getStatusBadgeInfo(item.status, t, surface);
          const isHighlighted = item.status === "buy_now";

          return (
            <div
              key={`${item.name}-${itemIndex}`}
              className="flex items-center gap-1.5"
            >
              <div
                className={cn(
                  "flex min-w-[116px] max-w-[172px] items-center gap-2 rounded-lg border px-2 py-1.5",
                  isHighlighted
                    ? isOverlay
                      ? "border-emerald-400/55 bg-emerald-500/12 shadow-[0_0_12px_rgba(52,211,153,0.18)]"
                      : "border-emerald-500/45 bg-emerald-500/10"
                    : isOverlay
                      ? "border-white/12 bg-black/35"
                      : "border-border/70 bg-background/60",
                )}
              >
                <SemanticCategoryIcon
                  iconSrc={item.icon_src}
                  category={item.category}
                  alt={item.name}
                  sizeClassName={isOverlay ? "h-11 w-11" : "h-12 w-12"}
                  surface={surface}
                />
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-1">
                    <span
                      className={cn(
                        "rounded border px-1 py-0.2 text-[9.5px] font-medium leading-tight",
                        statusBadge.className,
                      )}
                    >
                      {statusBadge.label}
                    </span>
                  </div>
                  <div className="mt-0.5 truncate text-xs font-semibold leading-snug">
                    {item.name}
                  </div>
                  {item.reason_tag || item.subtitle ? (
                    <div
                      className={cn(
                        "truncate text-[10.5px] leading-snug",
                        isOverlay ? "text-white/70" : "text-muted-foreground",
                      )}
                    >
                      {item.reason_tag || item.subtitle}
                    </div>
                  ) : null}
                </div>
              </div>

              {itemIndex < card.items.length - 1 ? (
                <ChevronRight
                  className={cn(
                    "h-3.5 w-3.5 shrink-0",
                    isOverlay ? "text-white/45" : "text-muted-foreground/70",
                  )}
                  aria-hidden="true"
                />
              ) : null}
            </div>
          );
        })}
      </div>

      {card.why_tags.length > 0 ? (
        <div className="mt-2 flex flex-wrap gap-1">
          {card.why_tags.map((tag, tagIndex) => (
            <span
              key={`${tag}-${tagIndex}`}
              className={cn(
                "rounded-full border px-2 py-0.5 text-[10.5px] leading-none",
                isOverlay
                  ? "border-primary/35 bg-primary/15 text-white/90"
                  : "border-primary/30 bg-primary/10 text-foreground/90",
              )}
            >
              {tag}
            </span>
          ))}
        </div>
      ) : null}
    </section>
  );
}
