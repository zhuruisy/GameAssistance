import { CheckCircle2, Circle } from "lucide-react";
import { useI18n } from "../../i18n";
import { cn } from "../../lib/cn";
import type { CraftingRecipeCardPayload } from "../../types/events";
import { SemanticCategoryIcon } from "./SemanticCategoryIcon";

export interface CraftingRecipeCardProps {
  card: CraftingRecipeCardPayload;
  surface: "overlay" | "chat";
}

export function CraftingRecipeCard({ card, surface }: CraftingRecipeCardProps) {
  const { t } = useI18n();
  const isOverlay = surface === "overlay";
  const ownedCount = card.components.filter((component) => component.owned).length;
  const computedPercent =
    card.progress_percent !== null
      ? Math.max(0, Math.min(100, card.progress_percent))
      : Math.round((ownedCount / Math.max(1, card.components.length)) * 100);

  return (
    <section
      data-testid="smart-card-crafting-recipe"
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
            iconSrc={card.target_icon_src}
            category={card.target_category}
            alt={card.target_item_name}
            sizeClassName="h-10 w-10"
            surface={surface}
          />
          <div className="min-w-0">
            <h4 className="truncate text-xs font-semibold">
              {card.target_item_name}
            </h4>
            <div className="flex flex-wrap items-center gap-1.5 text-[10.5px]">
              {card.total_cost_label ? (
                <span
                  className={cn(
                    "font-mono",
                    isOverlay ? "text-amber-200" : "text-amber-400",
                  )}
                >
                  {card.total_cost_label}
                </span>
              ) : null}
              {card.deficit_label ? (
                <span
                  className={cn(
                    "rounded border px-1 py-0.2 font-medium",
                    isOverlay
                      ? "border-amber-400/45 bg-amber-500/20 text-amber-100"
                      : "border-amber-500/40 bg-amber-500/12 text-amber-400",
                  )}
                >
                  {card.deficit_label}
                </span>
              ) : null}
            </div>
          </div>
        </div>
        <span className="shrink-0 font-mono text-xs font-semibold tabular-nums">
          {computedPercent}%
        </span>
      </div>

      {/* Progress bar */}
      <div
        className={cn(
          "mt-2 h-1.5 overflow-hidden rounded-full",
          isOverlay ? "bg-white/15" : "bg-muted",
        )}
        aria-hidden="true"
      >
        <div
          className="h-full rounded-full bg-emerald-400 transition-[width] duration-300"
          style={{ width: `${computedPercent}%` }}
        />
      </div>

      <div className="mt-2 grid grid-cols-1 gap-1 sm:grid-cols-2">
        {card.components.map((component, componentIndex) => (
          <div
            key={`${component.name}-${componentIndex}`}
            className={cn(
              "flex items-center justify-between gap-1.5 rounded-md border px-2 py-1 text-[11px]",
              component.owned
                ? isOverlay
                  ? "border-emerald-400/35 bg-emerald-500/12 text-emerald-100"
                  : "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
                : isOverlay
                  ? "border-white/12 bg-black/35 text-white/90"
                  : "border-border/70 bg-background/60 text-foreground",
            )}
          >
            <div className="flex min-w-0 items-center gap-1.5">
              {component.owned ? (
                <CheckCircle2
                  className="h-3.5 w-3.5 shrink-0 text-emerald-400"
                  aria-label={t("smart.recipeOwned")}
                />
              ) : (
                <Circle
                  className={cn(
                    "h-3.5 w-3.5 shrink-0",
                    isOverlay ? "text-white/40" : "text-muted-foreground",
                  )}
                  aria-label={t("smart.recipeMissing")}
                />
              )}
              <SemanticCategoryIcon
                iconSrc={component.icon_src}
                category={component.category}
                alt={component.name}
                sizeClassName="h-6 w-6"
                surface={surface}
              />
              <span
                className={cn(
                  "truncate",
                  component.owned && "opacity-80 line-through",
                )}
              >
                {component.name}
              </span>
            </div>
            {component.cost_label ? (
              <span
                className={cn(
                  "shrink-0 font-mono text-[10px]",
                  isOverlay ? "text-white/65" : "text-muted-foreground",
                )}
              >
                {component.cost_label}
              </span>
            ) : null}
          </div>
        ))}
      </div>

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
