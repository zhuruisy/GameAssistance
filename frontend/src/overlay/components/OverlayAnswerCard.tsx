import { m } from "motion/react";
import { Streamdown } from "streamdown/core";
import { SmartVisualCardView } from "../../components/smart/SmartVisualCardView";
import { AnimatedEventIcon } from "../../components/ui/AnimatedEventIcon";
import { useI18n, type TranslateFn } from "../../i18n";
import { cn } from "../../lib/cn";
import type { AssistantChatMessageItem } from "../../lib/sessionReducer";

export function getReplyRoleTitle(
  reply: AssistantChatMessageItem,
  t: TranslateFn,
): string {
  if (reply.origin === "agent_chat") {
    return t("overlay.replyTitleAgent");
  }
  if (reply.origin === "user_ask") {
    return t("overlay.replyTitleAsk");
  }
  if (reply.route === "strong_advice") {
    return t("overlay.replyTitleCoach");
  }
  if (reply.route === "tactical_advice") {
    return t("overlay.replyTitleTactical");
  }
  return t("overlay.replyTitleCompanion");
}

export function getReplyAccentClass(reply: AssistantChatMessageItem): string {
  if (reply.origin === "agent_chat") {
    return "border-emerald-400/50";
  }
  if (reply.origin === "user_ask") {
    return "border-primary/55";
  }
  if (reply.route === "strong_advice") {
    return "border-violet-400/50";
  }
  if (reply.route === "tactical_advice") {
    return "border-sky-400/50";
  }
  return "border-amber-400/50";
}

export interface OverlayAnswerCardProps {
  reply: AssistantChatMessageItem;
  isCompactTimer: boolean;
  isStreaming: boolean;
  isSpeaking: boolean;
  remainingFadeSeconds: number | null;
  fadeProgress: number | null;
  hideStaleProseForPlaybookStep: boolean;
  interactive: boolean;
  nowEpochSeconds: number;
}

export function OverlayAnswerCard({
  reply,
  isCompactTimer,
  isStreaming,
  isSpeaking,
  remainingFadeSeconds,
  fadeProgress,
  hideStaleProseForPlaybookStep,
  interactive,
  nowEpochSeconds,
}: OverlayAnswerCardProps) {
  const { t } = useI18n();

  return (
    <m.article
      key={`overlay-card-${reply.replyId}`}
      initial={{ opacity: 0, y: -6, scale: 0.97 }}
      animate={{ opacity: 1, y: 0, scale: 1 }}
      exit={{ opacity: 0, y: -6, scale: 0.97 }}
      transition={{ duration: 0.16, ease: "easeOut" }}
      data-testid="overlay-answer-card"
      data-compact-timer={isCompactTimer ? "true" : "false"}
      className={cn(
        "relative max-w-[calc(100vw-2rem)] overflow-hidden rounded-xl border bg-black/84 text-white shadow-2xl backdrop-blur-md",
        isCompactTimer ? "w-[236px] px-2 py-1.5" : "w-[340px] px-3.5 py-2.5",
        getReplyAccentClass(reply),
      )}
    >
      {!isCompactTimer ? (
        <div className="flex items-center justify-between gap-2 text-[11px] text-white/75">
          <div className="flex min-w-0 items-center gap-1.5">
            <AnimatedEventIcon
              variant={isStreaming ? "phase_streaming" : "tool_completed"}
              size={15}
              className="text-primary"
            />
            <span className="font-semibold text-white/95">
              {getReplyRoleTitle(reply, t)}
            </span>
            {reply.model ? (
              <span className="truncate font-mono text-[10px] text-white/55">
                {reply.model}
              </span>
            ) : null}
          </div>
          {isSpeaking ? (
            <span className="inline-flex shrink-0 items-center gap-1 font-medium text-emerald-300">
              <AnimatedEventIcon
                variant="tts_speaking"
                size={14}
                className="text-emerald-300"
              />
              {t("overlay.speaking")}
            </span>
          ) : remainingFadeSeconds !== null &&
            fadeProgress !== null &&
            !isStreaming ? (
            <span className="shrink-0 font-mono text-[10px] tabular-nums text-white/55">
              {Math.ceil(remainingFadeSeconds)}s
            </span>
          ) : null}
        </div>
      ) : null}

      {!isCompactTimer &&
      !hideStaleProseForPlaybookStep &&
      reply.text.trim().length > 0 ? (
        <div className="prose-chat mt-1.5 max-h-[160px] overflow-hidden text-[13px] leading-relaxed text-white/95">
          <Streamdown animated isAnimating={isStreaming}>
            {reply.text}
          </Streamdown>
        </div>
      ) : null}

      {reply.overlayScene ? (
        <SmartVisualCardView
          scene={reply.overlayScene}
          surface="overlay"
          nowEpochSeconds={nowEpochSeconds}
        />
      ) : null}

      {!interactive &&
      !isCompactTimer &&
      !isStreaming &&
      !isSpeaking &&
      fadeProgress !== null ? (
        <div
          className="absolute inset-x-0 bottom-0 h-[1.5px] bg-white/15"
          aria-hidden="true"
        >
          <div
            className="h-full bg-primary transition-[width] duration-200 ease-linear"
            style={{ width: `${Math.round(fadeProgress * 100)}%` }}
          />
        </div>
      ) : null}
    </m.article>
  );
}
