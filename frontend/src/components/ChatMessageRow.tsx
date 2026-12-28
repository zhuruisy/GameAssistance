import { AlertCircle, CheckCircle2, Loader2, Mic } from "lucide-react";
import { m } from "motion/react";
import { Streamdown } from "streamdown/core";
import { useI18n, type AppLanguage, type TranslateFn } from "../i18n";
import { cn } from "../lib/cn";
import type { ChatMessageItem } from "../lib/sessionReducer";
import type {
  DecisionEventPayload,
  EngineTier,
  ToolActivityItem,
} from "../types/events";
import { Badge } from "./ui/badge";
import { SmartVisualCardView } from "./smart/SmartVisualCardView";

export interface ChatMessageRowProps {
  item: ChatMessageItem;
  showTelemetry: boolean;
  matchingDecision?: DecisionEventPayload | null;
}

function getTierShortLabel(tier: EngineTier, t: TranslateFn): string {
  switch (tier) {
    case "fast":
      return t("chat.tier.fast");
    case "medium":
      return t("chat.tier.medium");
    case "strong":
      return t("chat.tier.strong");
    case "utility":
      return t("chat.tier.utility");
    default:
      return t("chat.tier.agent");
  }
}

function getToolDisplayLabel(
  toolName: string,
  t: TranslateFn,
): string | null {
  switch (toolName) {
    case "web_search_game_info":
      return t("chat.tool.web_search_game_info");
    case "build_or_update_game_wiki":
      return t("chat.tool.build_or_update_game_wiki");
    case "read_game_knowledge":
      return t("chat.tool.read_game_knowledge");
    case "get_watch_status_and_state":
      return t("chat.tool.get_watch_status_and_state");
    case "inspect_live_game_media":
      return t("chat.tool.inspect_live_game_media");
    case "bootstrap_match_roster_and_state":
      return t("chat.tool.bootstrap_match_roster_and_state");
    case "calibrate_game_hud_ocr":
      return t("chat.tool.calibrate_game_hud_ocr");
    case "control_watch_session":
      return t("chat.tool.control_watch_session");
    case "present_smart_overlay":
      return t("chat.tool.present_smart_overlay");
    default:
      return null;
  }
}

function formatClock(
  timestampIso: string | null,
  timestampEpoch: number,
  language: AppLanguage,
): string {
  const dateValue = timestampIso
    ? new Date(timestampIso)
    : timestampEpoch > 0
      ? new Date(timestampEpoch * 1000)
      : null;
  if (!dateValue || Number.isNaN(dateValue.getTime())) {
    return "";
  }
  return dateValue.toLocaleTimeString(language === "zh-CN" ? "zh-CN" : "en-US", {
    hour12: false,
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

function renderToolActivityPill(
  activity: ToolActivityItem,
  showTelemetry: boolean,
  t: TranslateFn,
) {
  const localizedLabel = getToolDisplayLabel(activity.tool_name, t);
  const displayLabel = localizedLabel ?? activity.tool_name;
  const summaryText =
    activity.status === "started"
      ? activity.arguments_summary
      : activity.result_summary || activity.arguments_summary;

  return (
    <div
      key={activity.call_id}
      title={`${activity.tool_name}${summaryText ? ` · ${summaryText}` : ""}`}
      className={cn(
        "flex items-start justify-between gap-2 rounded-md border px-2 py-1.5 text-xs",
        activity.status === "failed"
          ? "border-destructive/40 bg-destructive/10 text-destructive"
          : "border-border/75 bg-card/65 text-foreground/90",
      )}
    >
      <div className="flex min-w-0 items-start gap-1.5">
        {activity.status === "started" ? (
          <Loader2
            className="mt-0.5 h-3.5 w-3.5 shrink-0 animate-spin text-primary"
            aria-hidden="true"
          />
        ) : activity.status === "failed" ? (
          <AlertCircle
            className="mt-0.5 h-3.5 w-3.5 shrink-0 text-destructive"
            aria-hidden="true"
          />
        ) : (
          <CheckCircle2
            className="mt-0.5 h-3.5 w-3.5 shrink-0 text-success"
            aria-hidden="true"
          />
        )}

        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="font-medium leading-snug">{displayLabel}</span>
            {showTelemetry && localizedLabel ? (
              <span className="font-mono text-[10.5px] text-muted-foreground">
                {activity.tool_name}
              </span>
            ) : null}
          </div>
          {summaryText ? (
            <p className="mt-0.5 line-clamp-2 break-words text-[11px] leading-snug text-muted-foreground">
              {summaryText}
            </p>
          ) : null}
        </div>
      </div>

      {showTelemetry && activity.latency_seconds !== null ? (
        <span className="shrink-0 font-mono text-[10.5px] tabular-nums text-muted-foreground">
          {activity.latency_seconds.toFixed(2)}s
        </span>
      ) : null}
    </div>
  );
}

export function ChatMessageRow({
  item,
  showTelemetry,
  matchingDecision,
}: ChatMessageRowProps) {
  const { language, t } = useI18n();
  const clockLabel = formatClock(item.timestampIso, item.timestampEpoch, language);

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
              <Badge variant="user">{t("chat.userBadge")}</Badge>
              {item.inputSource === "voice" ? (
                <Badge
                  variant="muted"
                  title={t("chat.voiceBadgeTitle")}
                  className="inline-flex items-center gap-1 text-[10px]"
                >
                  <Mic className="h-2.5 w-2.5" aria-hidden="true" />
                  {t("chat.voiceBadge")}
                </Badge>
              ) : null}
              <Badge variant="muted" className="font-mono text-[10px]">
                {getTierShortLabel(item.tier, t)}
              </Badge>
              {item.frameSequence !== null && item.frameSequence > 0 ? (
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

  let roleLabel = t("chat.role.companion");
  let roleVariant: "companion" | "tactical" | "coach" | "ask" | "agent" =
    "companion";
  let leftAccentClass = "border-amber-400/50";

  if (item.origin === "agent_chat") {
    roleLabel = t("chat.role.agent");
    roleVariant = "agent";
    leftAccentClass = "border-emerald-400/65";
  } else if (item.origin === "user_ask") {
    roleLabel = t("chat.role.ask");
    roleVariant = "ask";
    leftAccentClass = "border-primary/80";
  } else if (item.route === "strong_advice") {
    roleLabel = t("chat.role.coach");
    roleVariant = "coach";
    leftAccentClass = "border-violet-400/65";
  } else if (item.route === "tactical_advice") {
    roleLabel = t("chat.role.tactical");
    roleVariant = "tactical";
    leftAccentClass = "border-sky-400/65";
  }

  const isStreaming = item.status === "streaming";
  const isCancelled = item.status === "cancelled";
  const hasVisibleText = item.text.trim().length > 0;
  const hasToolActivities = item.toolActivities.length > 0;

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
            {item.origin === "user_ask" || item.origin === "agent_chat" ? (
              <Badge variant="muted" className="font-mono text-[10px]">
                {getTierShortLabel(item.tier, t)}
              </Badge>
            ) : null}
            {isStreaming ? (
              <span className="font-mono text-[11px] text-primary">
                {t("chat.streaming")}
              </span>
            ) : null}
            {isCancelled ? (
              <Badge variant="warning">{t("chat.cancelled")}</Badge>
            ) : null}
          </div>

          {clockLabel ? (
            <time className="font-mono text-[11px] tabular-nums text-muted-foreground">
              {clockLabel}
            </time>
          ) : null}
        </div>

        {/* Intentionally omit aria-live on streaming tool pills to avoid screen-reader churn. */}
        {hasToolActivities ? (
          <div className="mt-2 space-y-1.5" aria-label={t("chat.toolActivityAria")}>
            {item.toolActivities.map((activity) =>
              renderToolActivityPill(activity, showTelemetry, t),
            )}
          </div>
        ) : null}

        {isCancelled && !hasVisibleText ? (
          <p className="mt-1.5 text-xs italic text-muted-foreground">
            {t("chat.cancelledBeforeSpeaking")}
          </p>
        ) : isStreaming && !hasVisibleText && hasToolActivities ? null : (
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

        {item.overlayScene ? (
          <SmartVisualCardView scene={item.overlayScene} surface="chat" />
        ) : null}

        {showTelemetry ? (
          <div className="mt-2 flex flex-wrap items-center gap-x-2.5 gap-y-1 font-mono text-[11px] tabular-nums text-muted-foreground">
            {item.frameSequence > 0 ? <span>#{item.frameSequence}</span> : null}
            {item.model ? <span>{item.model}</span> : null}
            {item.sceneToFirstTextSeconds !== null ? (
              <span>
                {t("chat.telemetry.ttft", {
                  seconds: item.sceneToFirstTextSeconds.toFixed(2),
                })}
              </span>
            ) : null}
            {item.llmTotalSeconds !== null ? (
              <span>
                {t("chat.telemetry.total", {
                  seconds: item.llmTotalSeconds.toFixed(2),
                })}
              </span>
            ) : null}
            {item.usedVideoEscalation ? (
              <span>{t("chat.telemetry.video")}</span>
            ) : null}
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
