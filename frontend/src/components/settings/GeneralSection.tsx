import { Keyboard, Loader2, Monitor, RotateCcw } from "lucide-react";
import { useEffect, useId, useState, type FormEvent } from "react";
import type { DesktopWindowLayoutMode } from "../../lib/tauriDesktop";
import type {
  AppSettingsViewPayload,
  PacingRequestOption,
  SettingsUpdateRequestPayload,
  SettingsUpdateResponsePayload,
  VideoEscalationMode,
} from "../../types/events";
import { Button } from "../ui/button";
import { RadioPills, type RadioPillOption } from "../ui/radio-pills";

const PACING_OPTIONS: readonly RadioPillOption<PacingRequestOption>[] = [
  { value: "auto", label: "自动推断", hint: "auto" },
  { value: "fast", label: "快节奏", hint: "fast" },
  { value: "balanced", label: "均衡", hint: "balanced" },
  { value: "strategy", label: "策略", hint: "strategy" },
];

const VIDEO_MODE_OPTIONS: readonly RadioPillOption<VideoEscalationMode>[] = [
  { value: "dual_frame", label: "双帧对比", hint: "推荐" },
  { value: "mp4", label: "短视频", hint: "mp4" },
  { value: "off", label: "关闭", hint: "单帧" },
];

const DESKTOP_LAYOUT_OPTIONS: readonly RadioPillOption<DesktopWindowLayoutMode>[] =
  [
    { value: "standard", label: "标准双栏", hint: "1080×720" },
    { value: "compact", label: "伴玩窄栏", hint: "420×780" },
  ];

const GENERAL_RESET_FIELDS = [
  "default_pacing",
  "default_video_mode",
  "enable_session_log_default",
];

export interface GeneralSectionProps {
  settings: AppSettingsViewPayload;
  isDesktopShell: boolean;
  desktopLayoutMode: DesktopWindowLayoutMode;
  isSaving: boolean;
  onChangeDesktopLayoutMode: (mode: DesktopWindowLayoutMode) => Promise<void>;
  onSaveSettings: (
    patch: SettingsUpdateRequestPayload,
  ) => Promise<SettingsUpdateResponsePayload>;
}

export function GeneralSection({
  settings,
  isDesktopShell,
  desktopLayoutMode,
  isSaving,
  onChangeDesktopLayoutMode,
  onSaveSettings,
}: GeneralSectionProps) {
  const idPrefix = useId();
  const [defaultPacing, setDefaultPacing] = useState<PacingRequestOption>(
    settings.values.default_pacing,
  );
  const [defaultVideoMode, setDefaultVideoMode] = useState<VideoEscalationMode>(
    settings.values.default_video_mode,
  );
  const [enableSessionLogDefault, setEnableSessionLogDefault] =
    useState<boolean>(settings.values.enable_session_log_default);
  const [statusMessage, setStatusMessage] = useState<{
    kind: "success" | "error";
    text: string;
  } | null>(null);

  useEffect(() => {
    setDefaultPacing(settings.values.default_pacing);
    setDefaultVideoMode(settings.values.default_video_mode);
    setEnableSessionLogDefault(settings.values.enable_session_log_default);
  }, [settings]);

  const handleSaveGeneral = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setStatusMessage(null);
    try {
      await onSaveSettings({
        default_pacing: defaultPacing,
        default_video_mode: defaultVideoMode,
        enable_session_log_default: enableSessionLogDefault,
      });
      setStatusMessage({
        kind: "success",
        text: "常规观战默认项已保存，新建观战连接时将自动沿用。",
      });
    } catch (error) {
      setStatusMessage({
        kind: "error",
        text:
          error instanceof Error && error.message
            ? error.message
            : "保存常规设置失败。",
      });
    }
  };

  const handleResetGeneral = async () => {
    setStatusMessage(null);
    try {
      await onSaveSettings({ reset_fields: GENERAL_RESET_FIELDS });
      setStatusMessage({
        kind: "success",
        text: "已恢复常规观战默认值。",
      });
    } catch (error) {
      setStatusMessage({
        kind: "error",
        text:
          error instanceof Error && error.message
            ? error.message
            : "恢复默认失败。",
      });
    }
  };

  return (
    <form
      aria-labelledby={`${idPrefix}-heading`}
      onSubmit={(event) => void handleSaveGeneral(event)}
      className="space-y-4"
    >
      <div>
        <h2
          id={`${idPrefix}-heading`}
          className="text-base font-semibold text-foreground"
        >
          常规与观战默认项
        </h2>
        <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
          设定每次连接游戏窗口时的默认观战参数；你依然可以在具体连接窗口时临时覆写。
        </p>
      </div>

      <div className="rounded-lg border border-border bg-card/65 p-4 space-y-4">
        <div className="space-y-1.5">
          <div className="text-xs font-medium text-foreground">
            默认游戏节奏预设
          </div>
          <RadioPills
            name="settings-default-pacing"
            legend="选择默认游戏节奏预设"
            value={defaultPacing}
            options={PACING_OPTIONS}
            onChange={setDefaultPacing}
          />
        </div>

        <div className="space-y-1.5">
          <div className="text-xs font-medium text-foreground">
            默认动态画面升级（video_mode）
          </div>
          <RadioPills
            name="settings-default-video-mode"
            legend="选择默认动态画面升级模式"
            value={defaultVideoMode}
            options={VIDEO_MODE_OPTIONS}
            onChange={setDefaultVideoMode}
          />
        </div>

        <label className="inline-flex select-none items-center gap-2 text-xs text-foreground cursor-pointer">
          <input
            type="checkbox"
            checked={enableSessionLogDefault}
            onChange={(changeEvent) =>
              setEnableSessionLogDefault(changeEvent.target.checked)
            }
            className="h-3.5 w-3.5 rounded border-border"
          />
          默认自动保存增量对局 JSON 日志（用于赛后复盘与延迟分析）
        </label>
      </div>

      {isDesktopShell ? (
        <div className="rounded-lg border border-border bg-card/65 p-4 space-y-2.5">
          <div className="flex items-center gap-2 text-xs font-medium text-foreground">
            <Monitor className="h-4 w-4 text-primary" aria-hidden="true" />
            桌面窗口形态偏好
          </div>
          <p className="text-xs text-muted-foreground">
            切换后立即调整桌面窗口尺寸并记住偏好，也可以随时点击顶栏按钮或直接拖拽窗口边框。
          </p>
          <RadioPills
            name="settings-desktop-layout"
            legend="选择桌面窗口形态"
            value={desktopLayoutMode}
            options={DESKTOP_LAYOUT_OPTIONS}
            onChange={(nextMode) => void onChangeDesktopLayoutMode(nextMode)}
          />
        </div>
      ) : null}

      <div className="rounded-lg border border-dashed border-border/80 bg-sidebar/50 p-3.5">
        <div className="flex items-center gap-2 text-xs font-medium text-muted-foreground">
          <Keyboard className="h-3.5 w-3.5" aria-hidden="true" />
          快捷键与语音提问（Task 016 预留）
        </div>
        <p className="mt-1 text-xs leading-relaxed text-muted-foreground/85">
          下一步将在本设置中心接入全局快捷键自定义与游戏内免切屏按键说话（Push-to-Talk）配置。
        </p>
      </div>

      {statusMessage ? (
        <div
          role={statusMessage.kind === "error" ? "alert" : "status"}
          className={
            statusMessage.kind === "error"
              ? "rounded-md border border-destructive/40 bg-destructive/12 px-3 py-2 text-xs text-destructive"
              : "rounded-md border border-success/40 bg-success/10 px-3 py-2 text-xs text-success"
          }
        >
          {statusMessage.text}
        </div>
      ) : null}

      <div className="flex flex-wrap items-center gap-2">
        <Button type="submit" variant="primary" size="md" disabled={isSaving}>
          {isSaving ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
          ) : null}
          保存常规设置
        </Button>
        <Button
          type="button"
          variant="ghost"
          size="md"
          disabled={isSaving}
          onClick={() => void handleResetGeneral()}
          className="text-muted-foreground hover:text-foreground"
        >
          <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
          恢复默认
        </Button>
      </div>
    </form>
  );
}
