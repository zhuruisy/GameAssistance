import { ArrowRight } from "lucide-react";
import { cn } from "../../lib/cn";
import type { ComboSequenceCardPayload } from "../../types/events";
import { SemanticCategoryIcon } from "./SemanticCategoryIcon";

export interface ComboSequenceCardProps {
  card: ComboSequenceCardPayload;
  surface: "overlay" | "chat";
}

export function ComboSequenceCard({ card, surface }: ComboSequenceCardProps) {
  const isOverlay = surface === "overlay";

  return (
    <section
      data-testid="smart-card-combo-sequence"
      className={cn(
        "rounded-lg border p-2.5",
        isOverlay
          ? "border-white/15 bg-white/5 text-white"
          : "border-border/80 bg-card/75 text-foreground",
      )}
    >
      <div className="flex items-center justify-between gap-2">
        <h4 className="truncate text-xs font-semibold">{card.title}</h4>
        {card.summary_badge ? (
          <span
            className={cn(
              "shrink-0 rounded-full border px-2 py-0.5 text-[10px] font-medium",
              isOverlay
                ? "border-violet-400/50 bg-violet-500/20 text-violet-100"
                : "border-violet-500/40 bg-violet-500/10 text-violet-300",
            )}
          >
            {card.summary_badge}
          </span>
        ) : null}
      </div>

      <div className="mt-2 flex flex-wrap items-center gap-1">
        {card.steps.map((step, stepIndex) => (
          <div
            key={`${step.key_label}-${step.action_label}-${stepIndex}`}
            className="flex items-center gap-1"
          >
            <div
              className={cn(
                "flex flex-col items-center gap-1 rounded-md border px-2 py-1.5 min-w-[54px]",
                isOverlay
                  ? "border-white/18 bg-black/45"
                  : "border-border/75 bg-background/60",
              )}
            >
              <kbd
                className={cn(
                  "rounded border px-1.5 py-0.5 font-mono text-[10.5px] font-bold leading-none shadow-sm",
                  isOverlay
                    ? "border-white/35 border-b-2 bg-white/15 text-white"
                    : "border-border border-b-2 bg-muted text-foreground",
                )}
              >
                {step.key_label}
              </kbd>
              <SemanticCategoryIcon
                iconSrc={step.icon_src}
                category={step.category}
                alt={step.action_label}
                sizeClassName="h-7 w-7"
                surface={surface}
              />
              <span className="max-w-[68px] truncate text-[10px] font-medium leading-tight">
                {step.action_label}
              </span>
            </div>

            {stepIndex < card.steps.length - 1 ? (
              <div className="flex flex-col items-center justify-center px-0.5">
                <ArrowRight
                  className={cn(
                    "h-3 w-3 shrink-0",
                    isOverlay ? "text-primary" : "text-primary",
                  )}
                  aria-hidden="true"
                />
                {step.timing_note ? (
                  <span
                    className={cn(
                      "mt-0.5 whitespace-nowrap text-[9.5px] font-mono leading-none",
                      isOverlay ? "text-white/65" : "text-muted-foreground",
                    )}
                  >
                    {step.timing_note}
                  </span>
                ) : null}
              </div>
            ) : null}
          </div>
        ))}
      </div>

      {card.tip || card.source_label ? (
        <div className="mt-1.5 flex items-center justify-between gap-2 text-[10.5px]">
          <span
            className={cn(
              "truncate",
              isOverlay ? "text-white/75" : "text-muted-foreground",
            )}
          >
            {card.tip ?? ""}
          </span>
          {card.source_label ? (
            <span
              className={cn(
                "shrink-0 text-[10px]",
                isOverlay ? "text-white/55" : "text-muted-foreground",
              )}
            >
              {card.source_label}
            </span>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}
