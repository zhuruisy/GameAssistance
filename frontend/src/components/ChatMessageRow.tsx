import { m } from "motion/react";
import { Streamdown } from "streamdown/core";
import { cn } from "../lib/cn";
import type { ChatMessageItem } from "../lib/sessionReducer";
import type {
  AskTier,
  DecisionEventPayload,
  EngineTier,
} from "../types/events";
import { Badge } from "./ui/badge";

export interface ChatMessageRowProps {
  item: ChatMessageItem;
  showTelemetry: boolean;
  matchingDecision?: DecisionEventPayload | null;
}

const TIER_SHORT_LABELS: Record<AskTier | EngineTier, string> = {
  fast: "快答",
  medium: "战术",
  strong: "教练",
  utility: "笔记",
};

function formatClock(timestampIso: string | null, timestampEpoch: number): string {
  const dateValue = timestampIso
    ? new Date(timestampIso)
    : timestampEpoch > 0
      ? new Date(timestampEpoch * 1000)
      : null;
  if (!dateValue || Number.isNaN(dateValue.getTime())) {
    return "";
  }
  return dateValue.toLocaleTimeString("zh-CN", {
    hour12: false,
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

export function ChatMessageRow({
  item,
  showTelemetry,
  matchingDecision,
}: ChatMessageRowProps) {
  const clockLabel = formatClock(item.timestampIso, item.timestampEpoch);

  if (item.kind === "user") {
    return (
      <m.article
        initial={{ opacity: 0, y: 6 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.14, ease: "easeOut" }}
        className="border-b border-border/60 bg-card/45 px-3 py-2.5"
      >
        <div className="border-l-2 border-primary/80 pl-2.5">
          <div className="flex select-none flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-1.5">
              <Badge variant="user">你</Badge>
              <Badge variant="muted" className="font-mono text-[10px]">
                {TIER_SHORT_LABELS[item.tier]}
              </Badge>
              {item.frameSequence !== null ? (
                <span className="font-mono text-[11px] tabular-nums text-muted-foreground">
                  #{item.frameSequence}
                </span>
              ) : null}
            </div>
            {clockLabel ? (
              <time className="font-mono text-[11px] tabular-nums text-muted-foreground">
                {clockLabel}
              </time>
            ) : null}
          </div>

          <p className="mt-1.5 whitespace-pre-wrap break-words text-[13.5px] leading-relaxed text-foreground">
            {item.text}
          </p>
        </div>
      </m.article>
    );
  }

  let roleLabel = "陪玩";
  let roleVariant: "companion" | "tactical" | "coach" | "ask" = "companion";
  let leftAccentClass = "border-amber-400/50";

  if (item.origin === "user_ask") {
    roleLabel = "问答";
    roleVariant = "ask";
    leftAccentClass = "border-primary/80";
  } else if (item.route === "strong_advice") {
    roleLabel = "教练";
    roleVariant = "coach";
    leftAccentClass = "border-violet-400/65";
  } else if (item.route === "tactical_advice") {
    roleLabel = "战术";
    roleVariant = "tactical";
    leftAccentClass = "border-sky-400/65";
  }

  const isStreaming = item.status === "streaming";
  const isCancelled = item.status === "cancelled";
  const hasVisibleText = item.text.trim().length > 0;

  return (
    <m.article
      initial={{ opacity: 0, y: 6 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.16, ease: "easeOut" }}
      className="border-b border-border/55 px-3 py-3"
    >
      <div className={cn("border-l-2 pl-2.5", leftAccentClass)}>
        <div className="flex select-none flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-1.5">
            <Badge variant={roleVariant}>{roleLabel}</Badge>
            {item.origin === "user_ask" ? (
              <Badge variant="muted" className="font-mono text-[10px]">
                {TIER_SHORT_LABELS[item.tier]}
              </Badge>
            ) : null}
            {isStreaming ? (
              <span className="font-mono text-[11px] text-primary">
                生成中...
              </span>
            ) : null}
            {isCancelled ? <Badge variant="warning">已打断</Badge> : null}
          </div>

          {clockLabel ? (
            <time className="font-mono text-[11px] tabular-nums text-muted-foreground">
              {clockLabel}
            </time>
          ) : null}
        </div>

        {isCancelled && !hasVisibleText ? (
          <p className="mt-1.5 text-xs italic text-muted-foreground">
            [开口前已打断]
          </p>
        ) : (
          <div
            className={cn(
              "prose-chat mt-1.5 text-[13.5px] text-foreground",
              isCancelled && "opacity-65",
            )}
          >
            <Streamdown animated isAnimating={isStreaming}>
              {item.text}
            </Streamdown>
          </div>
        )}

        {showTelemetry ? (
          <div className="mt-2 flex flex-wrap items-center gap-x-2.5 gap-y-1 font-mono text-[11px] tabular-nums text-muted-foreground">
            {item.frameSequence > 0 ? <span>#{item.frameSequence}</span> : null}
            {item.model ? <span>{item.model}</span> : null}
            {item.sceneToFirstTextSeconds !== null ? (
              <span>首字 {item.sceneToFirstTextSeconds.toFixed(2)}s</span>
            ) : null}
            {item.llmTotalSeconds !== null ? (
              <span>耗时 {item.llmTotalSeconds.toFixed(2)}s</span>
            ) : null}
            {item.usedVideoEscalation ? <span>时序双帧/视频</span> : null}
            {matchingDecision ? (
              <span>
                P({matchingDecision.outcome.requested_route})=
                {matchingDecision.outcome.requested_route_confidence.toFixed(2)}
              </span>
            ) : null}
          </div>
        ) : null}
      </div>
    </m.article>
  );
}
