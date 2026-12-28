import {
  Activity,
  BookOpen,
  Languages,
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
import { useI18n, type TranslateFn } from "../i18n";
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
  isWikiOpen?: boolean;
  canClearChat?: boolean;
  onToggleTelemetry: () => void;
  onToggleAlwaysOnTop?: () => void;
  onToggleDesktopLayoutMode?: () => void;
  onToggleLanguage?: () => void;
  onOpenWiki?: () => void;
  onToggleSettings?: () => void;
  onClearChat?: () => void;
  onToggleMute: () => void;
  onPauseOrResume: () => void;
  onStop: () => void;
}

function getPacingLabel(pacingMode: PacingMode, t: TranslateFn): string {
  if (pacingMode === "fast") {
    return t("header.pacing.fast");
  }
  if (pacingMode === "balanced") {
    return t("header.pacing.balanced");
  }
  return t("header.pacing.strategy");
}

function getTtsDisabledReason(reason: string, t: TranslateFn): string {
  switch (reason) {
    case "idle":
      return t("header.ttsDisabled.idle");
    case "dry_run":
      return t("header.ttsDisabled.dry_run");
    case "disabled_by_request":
      return t("header.ttsDisabled.disabled_by_request");
    case "missing_api_key":
      return t("header.ttsDisabled.missing_api_key");
    case "audio_device_unavailable":
      return t("header.ttsDisabled.audio_device_unavailable");
    case "tts_unavailable":
      return t("header.ttsDisabled.tts_unavailable");
    default:
      return t("header.ttsDisabled.default");
  }
}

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
  t: TranslateFn,
): string {
  if (connectionState === "reconnecting") {
    return t("header.status.reconnecting");
  }
  if (connectionState === "connecting") {
    return t("header.status.connecting");
  }
  if (status === "running") {
    return t("header.status.running");
  }
  if (status === "paused") {
    return t("header.status.paused");
  }
  if (status === "stopping") {
    return t("header.status.stopping");
  }
  if (status === "stopped") {
    return t("header.status.stopped");
  }
  return t("header.status.idle");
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
  isWikiOpen = false,
  canClearChat = false,
  onToggleTelemetry,
  onToggleAlwaysOnTop,
  onToggleDesktopLayoutMode,
  onToggleLanguage,
  onOpenWiki,
  onToggleSettings,
  onClearChat,
  onToggleMute,
  onPauseOrResume,
  onStop,
}: SessionHeaderProps) {
  const { language, t } = useI18n();
  const displayTitle = gameSlug || targetLabel || "GameAssistance";
  const statusTitle = getStatusTitle(connectionState, status, t);
  const ttsDisabledReason = getTtsDisabledReason(tts.status_reason, t);
  const muteButtonTitle = tts.enabled
    ? tts.muted
      ? t("header.mute.unmuteTitle")
      : t("header.mute.muteTitle")
    : ttsDisabledReason;

  const isEnglish = language === "en";

  return (
    <header className="shrink-0 select-none border-b border-border bg-sidebar/95 px-3 py-2.5">
      <div className="flex items-center justify-between gap-2">
        <div className="flex min-w-0 flex-1 items-center gap-2">
          <span
            className={cn(
              "inline-block h-2.5 w-2.5 shrink-0 rounded-full",
              getStatusDotClass(connectionState, status),
            )}
            title={statusTitle}
            aria-label={statusTitle}
          />
          <h1 className="truncate text-sm font-semibold tracking-tight text-foreground">
            {displayTitle}
          </h1>
          {pacingMode ? (
            <Badge variant="muted" className="font-mono">
              {getPacingLabel(pacingMode, t)}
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
          aria-label={t("header.toolbarAriaLabel")}
          className="flex shrink-0 items-center gap-1"
        >
          {showLayoutModeToggle && onToggleDesktopLayoutMode ? (
            <Button
              variant="ghost"
              size="sm"
              aria-label={t("header.layout.ariaLabel")}
              aria-pressed={desktopLayoutMode === "compact"}
              title={
                desktopLayoutMode === "compact"
                  ? t("header.layout.toStandardTitle")
                  : t("header.layout.toCompactTitle")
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
                {desktopLayoutMode === "compact"
                  ? t("header.layout.standard")
                  : t("header.layout.compact")}
              </span>
            </Button>
          ) : null}

          {showAlwaysOnTopToggle ? (
            <Button
              variant={isAlwaysOnTop ? "secondary" : "ghost"}
              size="sm"
              aria-label={t("header.pin.ariaLabel")}
              aria-pressed={isAlwaysOnTop}
              title={
                isAlwaysOnTop
                  ? t("header.pin.unpinTitle")
                  : t("header.pin.pinTitle")
              }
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
                {isAlwaysOnTop ? t("header.pin.pinned") : t("header.pin.pin")}
              </span>
            </Button>
          ) : null}

          <Button
            variant={showTelemetry ? "secondary" : "ghost"}
            size="sm"
            aria-label={t("header.telemetry.ariaLabel")}
            aria-pressed={showTelemetry}
            title={t("header.telemetry.title")}
            onClick={onToggleTelemetry}
            className="h-8 min-w-8 px-2"
          >
            <Activity className="h-3.5 w-3.5" aria-hidden="true" />
            <span className="hidden @[440px]:inline">
              {t("header.telemetry.label")}
            </span>
          </Button>

          {canClearChat && onClearChat ? (
            <Button
              variant="ghost"
              size="sm"
              aria-label={t("header.clearChat.ariaLabel")}
              title={t("header.clearChat.title")}
              disabled={isControlBusy}
              onClick={onClearChat}
              className="h-8 min-w-8 px-2 text-muted-foreground hover:text-foreground"
            >
              <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
              <span className="hidden @[440px]:inline">
                {t("header.clearChat.label")}
              </span>
            </Button>
          ) : null}

          <Button
            variant={tts.muted ? "dangerSoft" : "ghost"}
            size="sm"
            aria-label={t("header.voice.ariaLabel")}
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
              {!tts.enabled
                ? t("header.voice.noVoice")
                : tts.muted
                  ? t("header.voice.muted")
                  : t("header.voice.active")}
            </span>
          </Button>

          {active ? (
            <>
              <Button
                variant="secondary"
                size="sm"
                aria-label={
                  status === "paused"
                    ? t("header.pause.resumeAria")
                    : t("header.pause.pauseAria")
                }
                title={
                  status === "paused"
                    ? t("header.pause.resumeTitle")
                    : t("header.pause.pauseTitle")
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
                  {status === "paused"
                    ? t("header.pause.resume")
                    : t("header.pause.pause")}
                </span>
              </Button>

              <Button
                variant="ghost"
                size="sm"
                aria-label={t("header.stop.ariaLabel")}
                title={t("header.stop.title")}
                disabled={isControlBusy || status === "stopping"}
                onClick={onStop}
                className="h-8 min-w-8 px-2 text-muted-foreground hover:text-destructive"
              >
                <Square className="h-3.5 w-3.5" aria-hidden="true" />
                <span className="hidden @[440px]:inline">
                  {t("header.stop.label")}
                </span>
              </Button>
            </>
          ) : null}

          {onOpenWiki ? (
            <Button
              variant={isWikiOpen ? "secondary" : "ghost"}
              size="sm"
              aria-label={t("header.wiki.ariaLabel")}
              aria-pressed={isWikiOpen}
              title={t("header.wiki.title")}
              onClick={onOpenWiki}
              className="h-8 min-w-8 px-2"
            >
              <BookOpen
                className={cn("h-3.5 w-3.5", isWikiOpen && "text-primary")}
                aria-hidden="true"
              />
              <span className="hidden @[440px]:inline">
                {t("header.wiki.label")}
              </span>
            </Button>
          ) : null}

          {onToggleLanguage ? (
            <Button
              variant="ghost"
              size="sm"
              aria-label={
                isEnglish
                  ? t("header.language.switchToZhAria")
                  : t("header.language.switchToEnAria")
              }
              title={
                isEnglish
                  ? t("header.language.switchToZhTitle")
                  : t("header.language.switchToEnTitle")
              }
              onClick={onToggleLanguage}
              className="h-8 min-w-8 px-2 font-mono text-[11px]"
            >
              <Languages className="h-3.5 w-3.5" aria-hidden="true" />
              <span lang={isEnglish ? "zh-CN" : "en"}>
                {isEnglish ? "中文" : "EN"}
              </span>
            </Button>
          ) : null}

          {onToggleSettings ? (
            <Button
              variant={isSettingsOpen ? "secondary" : "ghost"}
              size="sm"
              aria-label={t("header.settings.ariaLabel")}
              aria-pressed={isSettingsOpen}
              title={
                isSettingsOpen
                  ? t("header.settings.closeTitle")
                  : t("header.settings.openTitle")
              }
              onClick={onToggleSettings}
              className="h-8 min-w-8 px-2"
            >
              <Settings
                className={cn("h-3.5 w-3.5", isSettingsOpen && "text-primary")}
                aria-hidden="true"
              />
              <span className="hidden @[440px]:inline">
                {t("header.settings.label")}
              </span>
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
            {t("header.ttsSpeaking")}
          </span>
        ) : null}
      </div>
    </header>
  );
}
