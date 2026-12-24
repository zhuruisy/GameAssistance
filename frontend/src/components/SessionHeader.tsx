import {
  Activity,
  PanelLeftClose,
  PanelLeftOpen,
  Pause,
  Pin,
  PinOff,
  Play,
  Settings,
  Square,
  Trash2,
  Volume2,
  VolumeX,
} from "lucide-react";
import { cn } from "../lib/cn";
import type { DesktopWindowLayoutMode } from "../lib/tauriDesktop";
import type {
  ConnectionState,
  PacingMode,
  SessionStatus,
  TTSStatusPayload,
} from "../types/events";
import { Badge } from "./ui/badge";
import { Button } from "./ui/button";

export interface SessionHeaderProps {
  connectionState: ConnectionState;
  active: boolean;
  status: SessionStatus;
  gameSlug: string | null;
  targetLabel: string | null;
  pacingMode: PacingMode | null;
  dryRun: boolean;
  activityPulse: string;
  tts: TTSStatusPayload;
  showTelemetry: boolean;
  isControlBusy: boolean;
  showAlwaysOnTopToggle?: boolean;
  isAlwaysOnTop?: boolean;
  isAlwaysOnTopBusy?: boolean;
  showLayoutModeToggle?: boolean;
  desktopLayoutMode?: DesktopWindowLayoutMode;
  isSettingsOpen?: boolean;
  canClearChat?: boolean;
  onToggleTelemetry: () => void;
  onToggleAlwaysOnTop?: () => void;
  onToggleDesktopLayoutMode?: () => void;
  onToggleSettings?: () => void;
  onClearChat?: () => void;
  onToggleMute: () => void;
  onPauseOrResume: () => void;
  onStop: () => void;
}

const PACING_LABELS: Record<PacingMode, string> = {
  fast: "快节奏",
  balanced: "均衡",
  strategy: "策略",
};

const TTS_DISABLED_REASONS: Record<string, string> = {
  idle: "语音待命（发送消息或开始观战时自动按需唤醒）",
  dry_run: "Dry-run 模式下未启用语音",
  disabled_by_request: "本次会话已手动关闭语音",
  missing_api_key: "未配置 OPENROUTER_API_KEY，已降级为纯文字",
  audio_device_unavailable: "未检测到可用扬声器设备，已降级为纯文字",
  tts_unavailable: "TTS 服务暂不可用，已降级为纯文字",
};

function getStatusDotClass(
  connectionState: ConnectionState,
  status: SessionStatus,
): string {
  if (connectionState === "reconnecting") {
    return "bg-warning";
  }
  if (connectionState === "connecting") {
    return "bg-muted-foreground/60";
  }
  if (status === "running") {
    return "bg-success";
  }
  if (status === "paused" || status === "stopping") {
    return "bg-warning";
  }
  return "bg-muted-foreground/50";
}

function getStatusTitle(
  connectionState: ConnectionState,
  status: SessionStatus,
): string {
  if (connectionState === "reconnecting") {
    return "连接断开，正在重连";
  }
  if (connectionState === "connecting") {
    return "正在连接后端";
  }
  if (status === "running") {
    return "实时观战中";
  }
  if (status === "paused") {
    return "已暂停自动观战";
  }
  if (status === "stopping") {
    return "正在停止";
  }
  if (status === "stopped") {
    return "观战已结束";
  }
  return "等待连接游戏窗口";
}

export function SessionHeader({
  connectionState,
  active,
  status,
  gameSlug,
  targetLabel,
  pacingMode,
  dryRun,
  activityPulse,
  tts,
  showTelemetry,
  isControlBusy,
  showAlwaysOnTopToggle = false,
  isAlwaysOnTop = false,
  isAlwaysOnTopBusy = false,
  showLayoutModeToggle = false,
  desktopLayoutMode = "standard",
  isSettingsOpen = false,
  canClearChat = false,
  onToggleTelemetry,
  onToggleAlwaysOnTop,
  onToggleDesktopLayoutMode,
  onToggleSettings,
  onClearChat,
  onToggleMute,
  onPauseOrResume,
  onStop,
}: SessionHeaderProps) {
  const displayTitle = gameSlug || targetLabel || "GameAssistance";
  const ttsDisabledReason =
    TTS_DISABLED_REASONS[tts.status_reason] ?? "当前未启用语音输出";
  const muteButtonTitle = tts.enabled
    ? tts.muted
      ? "取消静音（恢复语音播报）"
      : "静音语音播报（节省 TTS 费用）"
    : ttsDisabledReason;

  return (
    <header className="shrink-0 select-none border-b border-border bg-sidebar/95 px-3 py-2.5">
      <div className="flex items-center justify-between gap-2">
        <div className="flex min-w-0 flex-1 items-center gap-2">
          <span
            className={cn(
              "inline-block h-2.5 w-2.5 shrink-0 rounded-full",
              getStatusDotClass(connectionState, status),
            )}
            title={getStatusTitle(connectionState, status)}
            aria-label={getStatusTitle(connectionState, status)}
          />
          <h1 className="truncate text-sm font-semibold tracking-tight text-foreground">
            {displayTitle}
          </h1>
          {pacingMode ? (
            <Badge variant="muted" className="font-mono">
              {PACING_LABELS[pacingMode]}
            </Badge>
          ) : null}
          {dryRun ? (
            <Badge variant="warning" className="font-mono">
              dry-run
            </Badge>
          ) : null}
        </div>

        <div
          role="toolbar"
          aria-label="会话控制"
          className="flex shrink-0 items-center gap-1"
        >
          {showLayoutModeToggle && onToggleDesktopLayoutMode ? (
            <Button
              variant="ghost"
              size="sm"
              aria-label="切换标准窗与伴玩窄栏"
              aria-pressed={desktopLayoutMode === "compact"}
              title={
                desktopLayoutMode === "compact"
                  ? "展开为标准双栏窗口 (1080×720)"
                  : "收窄为伴玩窄栏窗口 (420×780)"
              }
              onClick={onToggleDesktopLayoutMode}
              className="h-8 min-w-8 px-2"
            >
              {desktopLayoutMode === "compact" ? (
                <PanelLeftOpen className="h-3.5 w-3.5" aria-hidden="true" />
              ) : (
                <PanelLeftClose className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              <span className="hidden @[560px]:inline">
                {desktopLayoutMode === "compact" ? "标准窗" : "窄栏"}
              </span>
            </Button>
          ) : null}

          {showAlwaysOnTopToggle ? (
            <Button
              variant={isAlwaysOnTop ? "secondary" : "ghost"}
              size="sm"
              aria-label="窗口置顶"
              aria-pressed={isAlwaysOnTop}
              title={isAlwaysOnTop ? "取消窗口置顶" : "将窗口置顶钉在最前"}
              disabled={isAlwaysOnTopBusy}
              onClick={onToggleAlwaysOnTop}
              className="h-8 min-w-8 px-2"
            >
              {isAlwaysOnTop ? (
                <Pin className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
              ) : (
                <PinOff className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              <span className="hidden @[480px]:inline">
                {isAlwaysOnTop ? "已置顶" : "置顶"}
              </span>
            </Button>
          ) : null}

          <Button
            variant={showTelemetry ? "secondary" : "ghost"}
            size="sm"
            aria-label="显示遥测信息"
            aria-pressed={showTelemetry}
            title="切换帧号、模型与耗时遥测显示"
            onClick={onToggleTelemetry}
            className="h-8 min-w-8 px-2"
          >
            <Activity className="h-3.5 w-3.5" aria-hidden="true" />
            <span className="hidden @[440px]:inline">遥测</span>
          </Button>

          {canClearChat && onClearChat ? (
            <Button
              variant="ghost"
              size="sm"
              aria-label="清空对话"
              title="清空当前对话历史"
              disabled={isControlBusy}
              onClick={onClearChat}
              className="h-8 min-w-8 px-2 text-muted-foreground hover:text-foreground"
            >
              <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
              <span className="hidden @[440px]:inline">清空</span>
            </Button>
          ) : null}

          <Button
            variant={tts.muted ? "dangerSoft" : "ghost"}
            size="sm"
            aria-label="语音静音"
            aria-pressed={tts.muted}
            title={muteButtonTitle}
            disabled={!tts.enabled || isControlBusy}
            onClick={onToggleMute}
            className="h-8 min-w-8 px-2"
          >
            {tts.muted || !tts.enabled ? (
              <VolumeX className="h-3.5 w-3.5" aria-hidden="true" />
            ) : (
              <Volume2 className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            <span className="hidden @[440px]:inline">
              {!tts.enabled ? "无语音" : tts.muted ? "已静音" : "语音"}
            </span>
          </Button>

          {active ? (
            <>
              <Button
                variant="secondary"
                size="sm"
                aria-label={status === "paused" ? "恢复观战" : "暂停观战"}
                title={
                  status === "paused"
                    ? "恢复定时主动观察"
                    : "暂停主动发言（保持抓屏，仍可看图提问）"
                }
                disabled={isControlBusy || status === "stopping"}
                onClick={onPauseOrResume}
                className="h-8 min-w-8 px-2"
              >
                {status === "paused" ? (
                  <Play className="h-3.5 w-3.5" aria-hidden="true" />
                ) : (
                  <Pause className="h-3.5 w-3.5" aria-hidden="true" />
                )}
                <span className="hidden @[440px]:inline">
                  {status === "paused" ? "恢复" : "暂停"}
                </span>
              </Button>

              <Button
                variant="ghost"
                size="sm"
                aria-label="停止观战"
                title="停止当前观战会话并释放采集子进程"
                disabled={isControlBusy || status === "stopping"}
                onClick={onStop}
                className="h-8 min-w-8 px-2 text-muted-foreground hover:text-destructive"
              >
                <Square className="h-3.5 w-3.5" aria-hidden="true" />
                <span className="hidden @[440px]:inline">停止</span>
              </Button>
            </>
          ) : null}

          {onToggleSettings ? (
            <Button
              variant={isSettingsOpen ? "secondary" : "ghost"}
              size="sm"
              aria-label="应用设置"
              aria-pressed={isSettingsOpen}
              title={isSettingsOpen ? "关闭设置并返回对话" : "打开应用设置中心"}
              onClick={onToggleSettings}
              className="h-8 min-w-8 px-2"
            >
              <Settings
                className={cn("h-3.5 w-3.5", isSettingsOpen && "text-primary")}
                aria-hidden="true"
              />
              <span className="hidden @[440px]:inline">设置</span>
            </Button>
          ) : null}
        </div>
      </div>

      {/* Single-line activity pulse: intentionally no aria-live to avoid tick spam */}
      <div className="mt-1.5 flex items-center justify-between gap-2 text-[11px] text-muted-foreground">
        <p
          className="min-w-0 flex-1 truncate font-mono tabular-nums"
          title={activityPulse}
        >
          {activityPulse}
        </p>
        {tts.enabled && tts.stats?.is_speaking ? (
          <span className="shrink-0 font-mono text-[10px] text-primary">
            TTS 播报中
          </span>
        ) : null}
      </div>
    </header>
  );
}
