import { ArrowDown, Sparkles } from "lucide-react";
import { AnimatePresence, m } from "motion/react";
import { useCallback, useEffect, useRef, useState } from "react";
import type { ChatMessageItem } from "../lib/sessionReducer";
import type { DecisionEventPayload } from "../types/events";
import { ChatMessageRow } from "./ChatMessageRow";
import { Button } from "./ui/button";

export interface ChatFeedProps {
  messages: ChatMessageItem[];
  showTelemetry: boolean;
  lastDecision: DecisionEventPayload | null;
  isPaused: boolean;
}

const STICKY_BOTTOM_THRESHOLD_PIXELS = 48;

export function ChatFeed({
  messages,
  showTelemetry,
  lastDecision,
  isPaused,
}: ChatFeedProps) {
  const scrollContainerReference = useRef<HTMLDivElement | null>(null);
  const [isPinnedToBottom, setIsPinnedToBottom] = useState(true);

  const lastMessage = messages[messages.length - 1];
  const lastMessageTextLength = lastMessage?.text.length ?? 0;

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
  }, [isPinnedToBottom, messages.length, lastMessageTextLength]);

  return (
    <div className="relative flex min-h-0 flex-1 flex-col">
      <div
        ref={scrollContainerReference}
        onScroll={handleScroll}
        className="flex-1 overflow-y-auto pb-14"
        aria-label="聊天与陪玩消息流"
      >
        {messages.length === 0 ? (
          <div className="flex h-full flex-col items-center justify-center px-6 py-10 text-center">
            <div className="flex h-9 w-9 items-center justify-center rounded-full border border-border bg-card text-primary">
              <Sparkles className="h-4 w-4" aria-hidden="true" />
            </div>
            <p className="mt-3 text-sm font-medium text-foreground">
              {isPaused ? "自动观战已暂停" : "正在安静盯着游戏画面"}
            </p>
            <p className="mt-1 max-w-xs text-xs leading-relaxed text-muted-foreground">
              {isPaused
                ? "你可以随时在下方输入问题，按下 Enter 附带当前截图直接提问。"
                : "出现精彩操作或局势转折时会自动开口；你也可以随时输入问题按 Enter 看图提问。"}
            </p>
          </div>
        ) : (
          <div>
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
              回到最新
            </Button>
          </m.div>
        ) : null}
      </AnimatePresence>
    </div>
  );
}
