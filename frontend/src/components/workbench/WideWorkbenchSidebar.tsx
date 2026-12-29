import { Pause, Play, Square, Volume2, VolumeX } from "lucide-react";
import { useId, type CSSProperties } from "react";
import type { UseAppSettingsResult } from "../../hooks/useAppSettings";
import type { WatchSessionActions } from "../../hooks/useWatchSession";
import { useI18n } from "../../i18n";
import type { WatchSessionState } from "../../lib/sessionReducer";
import { ConnectWindowCard } from "../ConnectWindowCard";
import { MatchStateDrawer } from "../MatchStateDrawer";
import { Badge } from "../ui/badge";
import { Button } from "../ui/button";

export interface WideWorkbenchSidebarProps {
  state: WatchSessionState;
  isDesktopShell: boolean;
  isControlBusy: boolean;
  proactiveCommentaryEnabled: boolean;
  defaultEnableTts: boolean;
  defaultEnableSessionLog: boolean;
  liveVolume: number;
  shouldShowMatchStateDrawer: boolean;
  onWindowPickerOpenChange: (open: boolean) => void;
  onStartSession: WatchSessionActions["startSession"];
  onPauseOrResume: () => void;
  onStop: () => void;
  onLiveVolumeChange: UseAppSettingsResult["setLiveVolume"];
}

export function WideWorkbenchSidebar({
  state,
  isDesktopShell,
  isControlBusy,
  proactiveCommentaryEnabled,
  defaultEnableTts,
  defaultEnableSessionLog,
  liveVolume,
  shouldShowMatchStateDrawer,
  onWindowPickerOpenChange,
  onStartSession,
  onPauseOrResume,
  onStop,
  onLiveVolumeChange,
}: WideWorkbenchSidebarProps) {
  const { t } = useI18n();
  const sidebarVolumeId = useId();
  const sidebarVolumePercent = Math.round(liveVolume * 100);
  const sidebarVolumeProgress = `${Math.max(
    0,
    Math.min(100, (sidebarVolumePercent / 150) * 100),
  )}%`;

  return (
    <aside
      aria-label={t("app.workbenchAriaLabel")}
      className="flex w-80 shrink-0 flex-col border-r border-border bg-sidebar/55 min-h-0 overflow-hidden"
    >
      {!state.active ? (
        <ConnectWindowCard
          variant="panel"
          connectionState={state.connectionState}
          isDesktopShell={isDesktopShell}
          onWindowPickerOpenChange={onWindowPickerOpenChange}
          defaultEnableTts={defaultEnableTts}
          defaultEnableSessionLog={defaultEnableSessionLog}
          onStartSession={onStartSession}
        />
      ) : (
        <div className="shrink-0 border-b border-border bg-card/55 p-3 space-y-2.5">
          <div className="flex items-center justify-between gap-2">
            <div className="min-w-0">
              <div className="text-[11px] text-muted-foreground">
                {t("app.activeWatchWindow")}
              </div>
              <div className="truncate text-sm font-semibold text-foreground">
                {state.targetLabel ||
                  state.gameSlug ||
                  t("app.connectedGameFallback")}
              </div>
            </div>
            <Badge
              variant={state.status === "paused" ? "warning" : "success"}
              className="shrink-0 font-mono"
            >
              {state.status === "paused" ? "PAUSED" : "RUNNING"}
            </Badge>
          </div>

          <div className="flex items-center gap-1.5">
            {proactiveCommentaryEnabled || state.status === "paused" ? (
              <Button
                type="button"
                variant="secondary"
                size="sm"
                disabled={isControlBusy || state.status === "stopping"}
                onClick={onPauseOrResume}
                className="flex-1 h-8"
              >
                {state.status === "paused" ? (
                  <Play className="h-3.5 w-3.5" aria-hidden="true" />
                ) : (
                  <Pause className="h-3.5 w-3.5" aria-hidden="true" />
                )}
                {state.status === "paused"
                  ? t("app.resumeWatch")
                  : t("app.pauseAutoTalk")}
              </Button>
            ) : null}
            <Button
              type="button"
              variant="ghost"
              size="sm"
              disabled={isControlBusy || state.status === "stopping"}
              onClick={onStop}
              className={
                proactiveCommentaryEnabled || state.status === "paused"
                  ? "h-8 text-muted-foreground hover:text-destructive"
                  : "flex-1 h-8 text-muted-foreground hover:text-destructive"
              }
            >
              <Square className="h-3.5 w-3.5" aria-hidden="true" />
              {t("app.stop")}
            </Button>
          </div>
        </div>
      )}

      {/* Live quick TTS Volume strip always accessible in wide workbench */}
      <div className="shrink-0 border-b border-border bg-sidebar/80 px-3 py-2.5 space-y-1.5">
        <div className="flex items-center justify-between gap-2 text-xs">
          <label
            htmlFor={sidebarVolumeId}
            className="flex items-center gap-1.5 font-medium text-foreground"
          >
            {state.tts.muted ? (
              <VolumeX
                className="h-3.5 w-3.5 text-destructive"
                aria-hidden="true"
              />
            ) : (
              <Volume2
                className="h-3.5 w-3.5 text-primary"
                aria-hidden="true"
              />
            )}
            {t("app.quickVoiceVolume")}
          </label>
          <span className="font-mono text-[11px] tabular-nums text-muted-foreground">
            {sidebarVolumePercent}%
          </span>
        </div>
        <input
          id={sidebarVolumeId}
          type="range"
          min={0}
          max={150}
          step={5}
          value={sidebarVolumePercent}
          aria-valuetext={`${sidebarVolumePercent}%`}
          disabled={state.connectionState !== "connected"}
          onChange={(changeEvent) =>
            onLiveVolumeChange(Number(changeEvent.target.value) / 100, {
              commit: false,
            })
          }
          onPointerUp={(pointerEvent) =>
            onLiveVolumeChange(
              Number((pointerEvent.currentTarget as HTMLInputElement).value) /
                100,
              { commit: true },
            )
          }
          onKeyUp={(keyEvent) =>
            onLiveVolumeChange(
              Number((keyEvent.currentTarget as HTMLInputElement).value) / 100,
              { commit: true },
            )
          }
          onBlur={(blurEvent) =>
            onLiveVolumeChange(Number(blurEvent.currentTarget.value) / 100, {
              commit: true,
            })
          }
          style={
            {
              "--slider-progress": sidebarVolumeProgress,
            } as CSSProperties
          }
          className="range-slider"
        />
      </div>

      {shouldShowMatchStateDrawer ? (
        <MatchStateDrawer
          variant="panel"
          matchState={state.matchState}
          notesMarkdown={state.notesMarkdown}
          lastStateUpdateFrame={state.lastStateUpdateFrame}
        />
      ) : null}
    </aside>
  );
}
