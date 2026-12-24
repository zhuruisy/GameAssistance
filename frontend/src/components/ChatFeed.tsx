import { ArrowDown, Sparkles } from "lucide-react";
import { AnimatePresence, m } from "motion/react";
import { useCallback, useEffect, useRef, useState } from "react";
import { useI18n } from "../i18n";
import type { ChatMessageItem } from "../lib/sessionReducer";
import type { DecisionEventPayload } from "../types/events";
import { ChatMessageRow } from "./ChatMessageRow";
import { Button } from "./ui/button";

export interface ChatFeedProps {
  active: boolean;
  messages: ChatMessageItem[];
  showTelemetry: boolean;
  lastDecision: DecisionEventPayload | null;
  isPaused: boolean;
}

const STICKY_BOTTOM_THRESHOLD_PIXELS = 48;

export function ChatFeed({
  active,
  messages,
  showTelemetry,
  lastDecision,
  isPaused,
}: ChatFeedProps) {
  const { t } = useI18n();
  const scrollContainerReference = useRef<HTMLDivElement | null>(null);
  const [isPinnedToBottom, setIsPinnedToBottom] = useState(true);

  const lastMessage = messages[messages.length - 1];
  const lastMessageTextLength = lastMessage?.text.length ?? 0;
  const lastMessageToolCount =
    lastMessage?.kind === "assistant" ? lastMessage.toolActivities.length : 0;
  const lastToolStatus =
    lastMessage?.kind === "assistant" && lastMessage.toolActivities.length > 0
      ? lastMessage.toolActivities[lastMessage.toolActivities.length - 1].status
      : "";

  const scrollToBottom = useCallback(() => {
    const container = scrollContainerReference.current;
    if (!container) {
      return;
    }
    container.scrollTop = container.scrollHeight;
    setIsPinnedToBottom(true);
  }, []);

  const handleScroll = useCallback(() => {
    const container = scrollContainerReference.current;
    if (!container) {
      return;
    }
    const distanceFromBottom =
      container.scrollHeight - container.scrollTop - container.clientHeight;
    setIsPinnedToBottom(distanceFromBottom <= STICKY_BOTTOM_THRESHOLD_PIXELS);
  }, []);

  useEffect(() => {
    if (!isPinnedToBottom) {
      return;
    }
    const container = scrollContainerReference.current;
    if (container) {
      container.scrollTop = container.scrollHeight;
    }
  }, [
    isPinnedToBottom,
    messages.length,
    lastMessageTextLength,
    lastMessageToolCount,
    lastToolStatus,
  ]);

  return (
    <div className="relative flex min-h-0 flex-1 flex-col">
      <div
        ref={scrollContainerReference}
        onScroll={handleScroll}
        className="flex-1 overflow-y-auto pb-14"
        aria-label={t("chat.feedAria")}
      >
        {messages.length === 0 ? (
          <div className="flex h-full flex-col items-center justify-center px-6 py-10 text-center">
            <div className="flex h-9 w-9 items-center justify-center rounded-full border border-border bg-card text-primary">
              <Sparkles className="h-4 w-4" aria-hidden="true" />
            </div>
            <p className="mt-3 text-sm font-medium text-foreground">
              {!active
                ? t("chat.emptyIdleTitle")
                : isPaused
                  ? t("chat.emptyPausedTitle")
                  : t("chat.emptyWatchingTitle")}
            </p>
            <p className="mt-1 max-w-xs text-xs leading-relaxed text-muted-foreground">
              {!active
                ? t("chat.emptyIdleBody")
                : isPaused
                  ? t("chat.emptyPausedBody")
                  : t("chat.emptyWatchingBody")}
            </p>
          </div>
        ) : (
          <div className="mx-auto w-full max-w-3xl">
            {messages.map((item) => {
              const matchingDecision =
                item.kind === "assistant" &&
                item.origin === "proactive" &&
                lastDecision !== null &&
                lastDecision.frame_sequence === item.frameSequence
                  ? lastDecision
                  : null;
              return (
                <ChatMessageRow
                  key={item.itemId}
                  item={item}
                  showTelemetry={showTelemetry}
                  matchingDecision={matchingDecision}
                />
              );
            })}
          </div>
        )}
      </div>

      <AnimatePresence>
        {!isPinnedToBottom && messages.length > 0 ? (
          <m.div
            initial={{ opacity: 0, y: 8 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: 8 }}
            transition={{ duration: 0.14 }}
            className="pointer-events-none absolute inset-x-0 bottom-3 flex justify-center"
          >
            <Button
              variant="secondary"
              size="sm"
              onClick={scrollToBottom}
              className="pointer-events-auto rounded-full shadow-md"
            >
              <ArrowDown className="h-3.5 w-3.5" aria-hidden="true" />
              {t("chat.jumpToLatest")}
            </Button>
          </m.div>
        ) : null}
      </AnimatePresence>
    </div>
  );
}
