import { AlertCircle, CheckCircle2, Loader2, Mic } from "lucide-react";
import { m } from "motion/react";
import { Streamdown } from "streamdown/core";
import { cn } from "../lib/cn";
import type { ChatMessageItem } from "../lib/sessionReducer";
import type {
  DecisionEventPayload,
  EngineTier,
  ToolActivityItem,
} from "../types/events";
import { Badge } from "./ui/badge";

export interface ChatMessageRowProps {
  item: ChatMessageItem;
  showTelemetry: boolean;
  matchingDecision?: DecisionEventPayload | null;
}

const TIER_SHORT_LABELS: Record<EngineTier, string> = {
  fast: "快答",
  medium: "战术",
  strong: "教练",
  utility: "笔记",
  agent: "Agent",
};

const TOOL_DISPLAY_LABELS: Record<string, string> = {
  web_search_game_info: "联网检索游戏资料",
  build_or_update_game_wiki: "构建/更新游戏 Wiki",
  read_game_knowledge: "读取本地档案与复盘日志",
  get_watch_status_and_state: "读取当前观战与局势状态",
  inspect_live_game_media: "查看实时画面/回放片段",
  bootstrap_match_roster_and_state: "开局阵容与身份建档",
  calibrate_game_hud_ocr: "校准 HUD 本地 OCR",
  control_watch_session: "控制观战会话",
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

function renderToolActivityPill(
  activity: ToolActivityItem,
  showTelemetry: boolean,
) {
  const displayLabel =
    TOOL_DISPLAY_LABELS[activity.tool_name] ?? activity.tool_name;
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
            {showTelemetry && TOOL_DISPLAY_LABELS[activity.tool_name] ? (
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
              {item.inputSource === "voice" ? (
                <Badge
                  variant="muted"
                  title="语音提问"
                  className="inline-flex items-center gap-1 text-[10px]"
                >
                  <Mic className="h-2.5 w-2.5" aria-hidden="true" />
                  语音
                </Badge>
              ) : null}
              <Badge variant="muted" className="font-mono text-[10px]">
                {TIER_SHORT_LABELS[item.tier]}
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

  let roleLabel = "陪玩";
  let roleVariant: "companion" | "tactical" | "coach" | "ask" | "agent" =
    "companion";
  let leftAccentClass = "border-amber-400/50";

  if (item.origin === "agent_chat") {
    roleLabel = "助手";
    roleVariant = "agent";
    leftAccentClass = "border-emerald-400/65";
  } else if (item.origin === "user_ask") {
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

        {/* Intentionally omit aria-live on streaming tool pills to avoid screen-reader churn. */}
        {hasToolActivities ? (
          <div className="mt-2 space-y-1.5" aria-label="工具调用过程">
            {item.toolActivities.map((activity) =>
              renderToolActivityPill(activity, showTelemetry),
            )}
          </div>
        ) : null}

        {isCancelled && !hasVisibleText ? (
          <p className="mt-1.5 text-xs italic text-muted-foreground">
            [开口前已打断]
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
