import { BrainCircuit, ChevronDown } from "lucide-react";
import { useState } from "react";
import { Streamdown } from "streamdown/core";
import { useI18n, type TranslateFn } from "../i18n";
import { cn } from "../lib/cn";
import type { MatchStatePayload } from "../types/events";
import { Badge } from "./ui/badge";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "./ui/collapsible";

export interface MatchStateDrawerProps {
  matchState: MatchStatePayload | null;
  notesMarkdown: string;
  lastStateUpdateFrame: number | null;
  variant?: "drawer" | "panel";
}

function formatFieldValue(value: unknown, t: TranslateFn): string {
  if (typeof value === "boolean") {
    return value ? t("state.boolTrue") : t("state.boolFalse");
  }
  if (value === null || value === undefined) {
    return t("state.unknown");
  }
  if (Array.isArray(value)) {
    return value.map((entry) => String(entry)).join(" / ");
  }
  if (typeof value === "object") {
    try {
      return JSON.stringify(value);
    } catch {
      return String(value);
    }
  }
  return String(value);
}

function formatSourceLabel(source: string, t: TranslateFn): string {
  if (source === "bootstrap") {
    return t("state.source.bootstrap");
  }
  if (source === "ocr") {
    return t("state.source.ocr");
  }
  if (source === "decision") {
    return t("state.source.decision");
  }
  if (source === "vision") {
    return t("state.source.vision");
  }
  if (source === "log") {
    return t("state.source.log");
  }
  return source;
}

function getFieldBadgeVariant(
  source: string,
): "default" | "bootstrap" | "ocr" {
  if (source === "bootstrap") {
    return "bootstrap";
  }
  if (source === "ocr") {
    return "ocr";
  }
  return "default";
}

export function MatchStateDrawer({
  matchState,
  notesMarkdown,
  lastStateUpdateFrame,
  variant = "drawer",
}: MatchStateDrawerProps) {
  const { t } = useI18n();
  const [isOpen, setIsOpen] = useState(false);

  const structuredEntries = matchState
    ? Object.entries(matchState.structured_fields)
    : [];
  const hasNotes = notesMarkdown.trim().length > 0;
  const statusSummary =
    lastStateUpdateFrame !== null && lastStateUpdateFrame > 0
      ? t("state.updatedAt", { frame: lastStateUpdateFrame })
      : structuredEntries.length > 0 || hasNotes
        ? t("state.loaded")
        : t("state.waiting");

  const contentBody = (
    <>
      {structuredEntries.length > 0 ? (
        <div className="mb-2 flex flex-wrap gap-1.5">
          {structuredEntries.map(([fieldName, fieldRecord]) => (
            <Badge
              key={fieldName}
              variant={getFieldBadgeVariant(fieldRecord.source)}
              className="max-w-full whitespace-normal break-words font-mono text-[11px] font-normal"
              title={t("state.fieldTooltip", {
                source: fieldRecord.source,
                frame: fieldRecord.frame_sequence,
              })}
            >
              <span className="opacity-80">{fieldRecord.label}:</span>
              <span className="font-medium">
                {formatFieldValue(fieldRecord.value, t)}
              </span>
              <span className="text-[10px] opacity-75">
                [{formatSourceLabel(fieldRecord.source, t)}]
              </span>
            </Badge>
          ))}
        </div>
      ) : null}

      {hasNotes ? (
        <div className="prose-chat text-xs text-foreground/90">
          <Streamdown>{notesMarkdown}</Streamdown>
        </div>
      ) : (
        <p className="text-xs text-muted-foreground">{t("state.emptyNotes")}</p>
      )}
    </>
  );

  if (variant === "panel") {
    return (
      <section
        aria-label={t("state.panelAria")}
        className="flex min-h-0 flex-1 flex-col bg-card/30"
      >
        <div className="flex shrink-0 items-center justify-between gap-2 border-b border-border/70 px-3 py-2 text-xs">
          <span className="flex min-w-0 items-center gap-1.5">
            <BrainCircuit
              className="h-3.5 w-3.5 shrink-0 text-primary/85"
              aria-hidden="true"
            />
            <span className="font-medium text-foreground/90">
              {t("state.title")}
            </span>
            <span className="truncate font-mono text-[11px] tabular-nums text-muted-foreground">
              · {statusSummary}
            </span>
          </span>
          {structuredEntries.length > 0 ? (
            <Badge variant="muted" className="shrink-0 font-mono text-[10px]">
              {t("state.fieldCount", { count: structuredEntries.length })}
            </Badge>
          ) : null}
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto px-3 py-2.5">
          {contentBody}
        </div>
      </section>
    );
  }

  return (
    <Collapsible
      open={isOpen}
      onOpenChange={setIsOpen}
      className="shrink-0 border-b border-border bg-card/45"
    >
      <CollapsibleTrigger asChild>
        <button
          type="button"
          className="flex w-full select-none items-center justify-between gap-2 px-3 py-2 text-left text-xs text-muted-foreground transition-colors hover:bg-muted/40 hover:text-foreground focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-primary cursor-pointer"
        >
          <span className="flex min-w-0 items-center gap-1.5">
            <BrainCircuit
              className="h-3.5 w-3.5 shrink-0 text-primary/85"
              aria-hidden="true"
            />
            <span className="font-medium text-foreground/90">
              {t("state.title")}
            </span>
            <span className="truncate font-mono text-[11px] tabular-nums text-muted-foreground">
              · {statusSummary}
            </span>
          </span>

          <span className="flex shrink-0 items-center gap-1.5">
            {structuredEntries.length > 0 ? (
              <Badge variant="muted" className="font-mono text-[10px]">
                {t("state.fieldCount", { count: structuredEntries.length })}
              </Badge>
            ) : null}
            <ChevronDown
              className={cn(
                "h-3.5 w-3.5 transition-transform duration-150",
                isOpen && "rotate-180",
              )}
              aria-hidden="true"
            />
          </span>
        </button>
      </CollapsibleTrigger>

      <CollapsibleContent className="border-t border-border/70 bg-background/70 px-3 py-2.5">
        {contentBody}
      </CollapsibleContent>
    </Collapsible>
  );
}
