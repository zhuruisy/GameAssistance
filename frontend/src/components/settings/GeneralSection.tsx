import { Languages, Loader2, Monitor, RotateCcw } from "lucide-react";
import { useEffect, useId, useMemo, useState, type FormEvent } from "react";
import { useI18n, type AppLanguage } from "../../i18n";
import type { DesktopWindowLayoutMode } from "../../lib/tauriDesktop";
import type {
  AppSettingsViewPayload,
  SettingsUpdateRequestPayload,
  SettingsUpdateResponsePayload,
} from "../../types/events";
import { Button } from "../ui/button";
import { RadioPills, type RadioPillOption } from "../ui/radio-pills";

const LANGUAGE_OPTIONS: readonly RadioPillOption<AppLanguage>[] = [
  { value: "en", label: "English", hint: "EN" },
  { value: "zh-CN", label: "简体中文", hint: "ZH" },
];

const GENERAL_RESET_FIELDS = [
  "enable_session_log_default",
  "proactive_commentary_enabled",
  "show_telemetry",
  "overlay_enabled",
  "overlay_opacity",
  "overlay_auto_fade_seconds",
];

const OVERLAY_FADE_OPTIONS: readonly RadioPillOption<string>[] = [
  { value: "10", label: "10s", hint: "fast" },
  { value: "15", label: "15s", hint: "default" },
  { value: "25", label: "25s", hint: "long" },
  { value: "45", label: "45s", hint: "max" },
];

export interface GeneralSectionProps {
  settings: AppSettingsViewPayload;
  isDesktopShell: boolean;
  desktopLayoutMode: DesktopWindowLayoutMode;
  isSaving: boolean;
  onChangeDesktopLayoutMode: (mode: DesktopWindowLayoutMode) => Promise<void>;
  onChangeAppLanguage?: (language: AppLanguage) => Promise<void>;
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
  onChangeAppLanguage,
  onSaveSettings,
}: GeneralSectionProps) {
  const { language, setLanguage, t } = useI18n();
  const idPrefix = useId();

  const desktopLayoutOptions = useMemo<
    readonly RadioPillOption<DesktopWindowLayoutMode>[]
  >(
    () => [
      {
        value: "standard",
        label: t("settings.general.layoutStandard"),
        hint: "1080×720",
      },
      {
        value: "compact",
        label: t("settings.general.layoutCompact"),
        hint: "420×780",
      },
    ],
    [t],
  );

  const [proactiveCommentaryEnabled, setProactiveCommentaryEnabled] =
    useState<boolean>(Boolean(settings.values.proactive_commentary_enabled));
  const [showTelemetry, setShowTelemetry] = useState<boolean>(
    Boolean(settings.values.show_telemetry),
  );
  const [enableSessionLogDefault, setEnableSessionLogDefault] =
    useState<boolean>(settings.values.enable_session_log_default);
  const [overlayEnabled, setOverlayEnabled] = useState<boolean>(
    settings.values.overlay_enabled ?? true,
  );
  const [overlayOpacity, setOverlayOpacity] = useState<number>(
    settings.values.overlay_opacity ?? 0.92,
  );
  const [overlayAutoFadeSeconds, setOverlayAutoFadeSeconds] = useState<number>(
    settings.values.overlay_auto_fade_seconds ?? 15,
  );
  const [statusMessage, setStatusMessage] = useState<{
    kind: "success" | "error";
    text: string;
  } | null>(null);

  useEffect(() => {
    setProactiveCommentaryEnabled(
      Boolean(settings.values.proactive_commentary_enabled),
    );
    setShowTelemetry(Boolean(settings.values.show_telemetry));
    setEnableSessionLogDefault(settings.values.enable_session_log_default);
    setOverlayEnabled(settings.values.overlay_enabled ?? true);
    setOverlayOpacity(settings.values.overlay_opacity ?? 0.92);
    setOverlayAutoFadeSeconds(settings.values.overlay_auto_fade_seconds ?? 15);
  }, [settings]);

  const handleLanguageSelect = async (nextLanguage: AppLanguage) => {
    setStatusMessage(null);
    if (onChangeAppLanguage) {
      await onChangeAppLanguage(nextLanguage);
    } else {
      setLanguage(nextLanguage);
      await onSaveSettings({ app_language: nextLanguage });
    }
  };

  const handleSaveGeneral = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setStatusMessage(null);
    try {
      await onSaveSettings({
        proactive_commentary_enabled: proactiveCommentaryEnabled,
        show_telemetry: showTelemetry,
        enable_session_log_default: enableSessionLogDefault,
        overlay_enabled: overlayEnabled,
        overlay_opacity: overlayOpacity,
        overlay_auto_fade_seconds: overlayAutoFadeSeconds,
      });
      setStatusMessage({
        kind: "success",
        text: t("settings.general.savedMsg"),
      });
    } catch (error) {
      setStatusMessage({
        kind: "error",
        text:
          error instanceof Error && error.message
            ? error.message
            : t("settings.general.saveFailed"),
      });
    }
  };

  const handleResetGeneral = async () => {
    setStatusMessage(null);
    try {
      await onSaveSettings({ reset_fields: GENERAL_RESET_FIELDS });
      setStatusMessage({
        kind: "success",
        text: t("settings.general.resetMsg"),
      });
    } catch (error) {
      setStatusMessage({
        kind: "error",
        text:
          error instanceof Error && error.message
            ? error.message
            : t("settings.general.resetFailed"),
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
          {t("settings.general.title")}
        </h2>
        <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
          {t("settings.general.subtitle")}
        </p>
      </div>

      {/* App UI & AI Reply Language */}
      <div className="rounded-lg border border-border bg-card/65 p-4 space-y-2.5">
        <div className="flex items-center gap-2 text-xs font-medium text-foreground">
          <Languages className="h-4 w-4 text-primary" aria-hidden="true" />
          {t("settings.general.languageTitle")}
        </div>
        <p className="text-xs text-muted-foreground">
          {t("settings.general.languageHint")}
        </p>
        <RadioPills
          name="settings-app-language"
          legend={t("settings.general.languageLegend")}
          value={language}
          options={LANGUAGE_OPTIONS}
          onChange={(nextLang) => void handleLanguageSelect(nextLang)}
        />
      </div>

      <div className="rounded-lg border border-border bg-card/65 p-4 space-y-3.5">
        <label className="inline-flex select-none items-start gap-2.5 text-xs text-foreground cursor-pointer">
          <input
            type="checkbox"
            checked={proactiveCommentaryEnabled}
            onChange={(changeEvent) =>
              setProactiveCommentaryEnabled(changeEvent.target.checked)
            }
            className="mt-0.5 h-3.5 w-3.5 rounded border-border"
          />
          <span className="space-y-0.5">
            <span className="block font-medium">
              {t("settings.general.proactiveCommentaryLabel")}
            </span>
            <span className="block text-[11px] leading-relaxed text-muted-foreground">
              {t("settings.general.proactiveCommentaryHint")}
            </span>
          </span>
        </label>

        <label className="inline-flex select-none items-start gap-2.5 text-xs text-foreground cursor-pointer">
          <input
            type="checkbox"
            checked={showTelemetry}
            onChange={(changeEvent) =>
              setShowTelemetry(changeEvent.target.checked)
            }
            className="mt-0.5 h-3.5 w-3.5 rounded border-border"
          />
          <span className="space-y-0.5">
            <span className="block font-medium">
              {t("settings.general.showTelemetryLabel")}
            </span>
            <span className="block text-[11px] leading-relaxed text-muted-foreground">
              {t("settings.general.showTelemetryHint")}
            </span>
          </span>
        </label>

        <label className="inline-flex select-none items-center gap-2.5 text-xs text-foreground cursor-pointer">
          <input
            type="checkbox"
            checked={enableSessionLogDefault}
            onChange={(changeEvent) =>
              setEnableSessionLogDefault(changeEvent.target.checked)
            }
            className="h-3.5 w-3.5 rounded border-border"
          />
          {t("settings.general.enableSessionLog")}
        </label>
      </div>

      {/* Smart Overlay Settings */}
      <div className="rounded-lg border border-border bg-card/65 p-4 space-y-3">
        <div className="text-xs font-medium text-foreground">
          {t("settings.general.overlayTitle")}
        </div>
        <p className="text-xs text-muted-foreground">
          {t("settings.general.overlayDesc")}
        </p>

        <label className="inline-flex select-none items-center gap-2 text-xs text-foreground cursor-pointer">
          <input
            type="checkbox"
            checked={overlayEnabled}
            onChange={(changeEvent) =>
              setOverlayEnabled(changeEvent.target.checked)
            }
            className="h-3.5 w-3.5 rounded border-border"
          />
          {t("settings.general.overlayEnabledLabel")}
        </label>

        <div className="space-y-1">
          <label
            htmlFor={`${idPrefix}-overlay-opacity`}
            className="flex items-center justify-between text-xs text-foreground"
          >
            <span>{t("settings.general.overlayOpacityLabel")}</span>
            <span className="font-mono tabular-nums text-muted-foreground">
              {Math.round(overlayOpacity * 100)}%
            </span>
          </label>
          <input
            id={`${idPrefix}-overlay-opacity`}
            type="range"
            min={0.35}
            max={1}
            step={0.01}
            value={overlayOpacity}
            onChange={(changeEvent) =>
              setOverlayOpacity(Number(changeEvent.target.value))
            }
            className="w-full accent-primary"
          />
        </div>

        <div className="space-y-1.5">
          <div className="text-xs font-medium text-foreground">
            {t("settings.general.overlayFadeLabel")}
          </div>
          <RadioPills
            name="settings-overlay-fade"
            legend={t("settings.general.overlayFadeLabel")}
            value={String(overlayAutoFadeSeconds)}
            options={OVERLAY_FADE_OPTIONS}
            onChange={(nextValue) =>
              setOverlayAutoFadeSeconds(Number(nextValue))
            }
          />
        </div>
      </div>

      {isDesktopShell ? (
        <div className="rounded-lg border border-border bg-card/65 p-4 space-y-2.5">
          <div className="flex items-center gap-2 text-xs font-medium text-foreground">
            <Monitor className="h-4 w-4 text-primary" aria-hidden="true" />
            {t("settings.general.desktopLayoutTitle")}
          </div>
          <p className="text-xs text-muted-foreground">
            {t("settings.general.desktopLayoutDesc")}
          </p>
          <RadioPills
            name="settings-desktop-layout"
            legend={t("settings.general.desktopLayoutLegend")}
            value={desktopLayoutMode}
            options={desktopLayoutOptions}
            onChange={(nextMode) => void onChangeDesktopLayoutMode(nextMode)}
          />
        </div>
      ) : null}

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
          {t("settings.general.save")}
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
          {t("settings.general.reset")}
        </Button>
      </div>
    </form>
  );
}
