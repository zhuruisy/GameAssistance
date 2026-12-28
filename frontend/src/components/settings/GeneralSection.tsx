import {
  Check,
  Languages,
  Loader2,
  Monitor,
  Move,
  Palette,
  RotateCcw,
} from "lucide-react";
import { useEffect, useId, useMemo, useState, type FormEvent } from "react";
import { useI18n, type AppLanguage } from "../../i18n";
import { cn } from "../../lib/cn";
import {
  applyColorPalette,
  COLOR_PALETTES,
  DEFAULT_COLOR_PALETTE,
  normalizeColorPalette,
  type ColorPaletteId,
} from "../../lib/colorPalettes";
import type { DesktopWindowLayoutMode } from "../../lib/tauriDesktop";
import {
  applyOverlayAnchorPreset,
  detectOverlayAnchorPreset,
  loadCustomOverlayAnchor,
  type OverlayAnchorPresetId,
} from "../../overlay/overlayPlacement";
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
  "color_palette",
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
  activeSessionRunning?: boolean;
  activeGameSlug?: string | null;
  isSaving: boolean;
  onChangeDesktopLayoutMode: (mode: DesktopWindowLayoutMode) => Promise<void>;
  onChangeAppLanguage?: (language: AppLanguage) => Promise<void>;
  onNavigateToShortcuts?: () => void;
  onToggleOverlayInteractive?: () => Promise<void>;
  onSaveSettings: (
    patch: SettingsUpdateRequestPayload,
  ) => Promise<SettingsUpdateResponsePayload>;
}

export function GeneralSection({
  settings,
  isDesktopShell,
  desktopLayoutMode,
  activeSessionRunning = false,
  activeGameSlug = null,
  isSaving,
  onChangeDesktopLayoutMode,
  onChangeAppLanguage,
  onNavigateToShortcuts,
  onToggleOverlayInteractive,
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

  const overlayPositionOptions = useMemo<
    readonly RadioPillOption<OverlayAnchorPresetId>[]
  >(
    () => [
      { value: "top_left", label: t("overlay.preset.top_left") },
      { value: "top_center", label: t("overlay.preset.top_center") },
      { value: "top_right", label: t("overlay.preset.top_right") },
      { value: "bottom_left", label: t("overlay.preset.bottom_left") },
      { value: "bottom_right", label: t("overlay.preset.bottom_right") },
    ],
    [t],
  );

  const [selectedPalette, setSelectedPalette] = useState<ColorPaletteId>(() =>
    normalizeColorPalette(settings.values.color_palette ?? DEFAULT_COLOR_PALETTE),
  );
  const [overlayPreset, setOverlayPreset] = useState<
    OverlayAnchorPresetId | "custom"
  >(() =>
    detectOverlayAnchorPreset(
      loadCustomOverlayAnchor(activeGameSlug) ??
        (activeGameSlug ? loadCustomOverlayAnchor(null) : null),
    ),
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
    setSelectedPalette(
      normalizeColorPalette(
        settings.values.color_palette ?? DEFAULT_COLOR_PALETTE,
      ),
    );
    setProactiveCommentaryEnabled(
      Boolean(settings.values.proactive_commentary_enabled),
    );
    setShowTelemetry(Boolean(settings.values.show_telemetry));
    setEnableSessionLogDefault(settings.values.enable_session_log_default);
    setOverlayEnabled(settings.values.overlay_enabled ?? true);
    setOverlayOpacity(settings.values.overlay_opacity ?? 0.92);
    setOverlayAutoFadeSeconds(settings.values.overlay_auto_fade_seconds ?? 15);
  }, [settings]);

  useEffect(() => {
    setOverlayPreset(
      detectOverlayAnchorPreset(
        loadCustomOverlayAnchor(activeGameSlug) ??
          (activeGameSlug ? loadCustomOverlayAnchor(null) : null),
      ),
    );
  }, [activeGameSlug]);

  const handlePaletteSelect = async (nextPalette: ColorPaletteId) => {
    setStatusMessage(null);
    setSelectedPalette(nextPalette);
    applyColorPalette(nextPalette);
    try {
      await onSaveSettings({ color_palette: nextPalette });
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

  const handleOverlayPresetSelect = (nextPreset: OverlayAnchorPresetId) => {
    applyOverlayAnchorPreset(activeGameSlug, nextPreset);
    if (activeGameSlug) {
      applyOverlayAnchorPreset(null, nextPreset);
    }
    setOverlayPreset(nextPreset);
  };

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
        color_palette: selectedPalette,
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
      applyColorPalette(DEFAULT_COLOR_PALETTE);
      setSelectedPalette(DEFAULT_COLOR_PALETTE);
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

      {/* Color Palette Switcher */}
      <div className="rounded-lg border border-border bg-card/65 p-4 space-y-3">
        <div className="flex items-center gap-2 text-xs font-medium text-foreground">
          <Palette className="h-4 w-4 text-primary" aria-hidden="true" />
          {t("settings.general.paletteTitle")}
        </div>
        <p className="text-xs text-muted-foreground">
          {t("settings.general.paletteHint")}
        </p>
        <div
          role="radiogroup"
          aria-label={t("settings.general.paletteLegend")}
          className="grid grid-cols-2 gap-2 sm:grid-cols-3"
        >
          {COLOR_PALETTES.map((palette) => {
            const isSelected = selectedPalette === palette.id;
            return (
              <button
                key={palette.id}
                type="button"
                role="radio"
                aria-checked={isSelected}
                data-palette-option={palette.id}
                onClick={() => void handlePaletteSelect(palette.id)}
                className={cn(
                  "flex flex-col items-start gap-2 rounded-lg border p-2.5 text-left transition-colors cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary",
                  isSelected
                    ? "border-primary bg-primary/14 text-foreground"
                    : "border-border bg-input/60 text-muted-foreground hover:border-border/90 hover:bg-muted/60 hover:text-foreground",
                )}
              >
                <div className="flex w-full items-center justify-between gap-2">
                  <div className="flex items-center gap-1" aria-hidden="true">
                    <span
                      className="h-4 w-4 rounded-full border border-white/15"
                      style={{ backgroundColor: palette.surfaceSwatch }}
                    />
                    <span
                      className="h-4 w-4 rounded-full border border-white/15"
                      style={{ backgroundColor: palette.primarySwatch }}
                    />
                    <span
                      className="h-4 w-4 rounded-full border border-white/15"
                      style={{ backgroundColor: palette.accentSwatch }}
                    />
                  </div>
                  {isSelected ? (
                    <Check
                      className="h-3.5 w-3.5 shrink-0 text-primary"
                      aria-hidden="true"
                    />
                  ) : null}
                </div>
                <div className="min-w-0">
                  <div className="truncate text-xs font-medium text-foreground">
                    {t(palette.nameKey)}
                  </div>
                  <div className="truncate text-[10.5px] text-muted-foreground">
                    {t(palette.descKey)}
                  </div>
                </div>
              </button>
            );
          })}
        </div>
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

        <div className="space-y-1.5 border-t border-border/70 pt-3">
          <div className="flex items-center justify-between gap-2 text-xs font-medium text-foreground">
            <span>{t("settings.general.overlayPositionLabel")}</span>
            {overlayPreset === "custom" ? (
              <span className="rounded border border-primary/40 bg-primary/12 px-1.5 py-0.5 text-[10px] text-primary">
                {t("overlay.preset.custom")}
              </span>
            ) : null}
          </div>
          <RadioPills<OverlayAnchorPresetId | "custom">
            name="settings-overlay-position"
            legend={t("settings.general.overlayPositionLegend")}
            value={overlayPreset}
            options={overlayPositionOptions}
            onChange={(nextValue) => {
              if (nextValue !== "custom") {
                handleOverlayPresetSelect(nextValue);
              }
            }}
          />
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-border/80 bg-input/55 px-3 py-2 text-xs">
          <p className="min-w-0 flex-1 text-[11px] leading-relaxed text-muted-foreground">
            {settings.values.shortcut_overlay_toggle
              ? t("settings.general.overlayHotkeyHint", {
                  shortcut: settings.values.shortcut_overlay_toggle,
                })
              : t("settings.general.overlayHotkeyUnbound")}
          </p>
          <div className="flex shrink-0 items-center gap-1.5">
            {isDesktopShell && activeSessionRunning && onToggleOverlayInteractive ? (
              <Button
                type="button"
                variant="secondary"
                size="sm"
                onClick={() => void onToggleOverlayInteractive()}
                className="h-7 px-2"
              >
                <Move className="h-3 w-3" aria-hidden="true" />
                {t("settings.general.overlayUnlockNow")}
              </Button>
            ) : null}
            {onNavigateToShortcuts ? (
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={onNavigateToShortcuts}
                className="h-7 px-2 text-primary hover:text-primary"
              >
                {t("settings.general.overlayCustomizeHotkey")}
              </Button>
            ) : null}
          </div>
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
