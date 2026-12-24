import {
  AlertTriangle,
  AppWindow,
  ChevronDown,
  Keyboard,
  Loader2,
  MonitorPlay,
  SlidersHorizontal,
  X,
} from "lucide-react";
import { useEffect, useId, useMemo, useRef, useState, type FormEvent } from "react";
import { useI18n } from "../i18n";
import { ApiClientError } from "../lib/apiClient";
import { cn } from "../lib/cn";
import {
  isTauriDesktopRuntime,
  type CapturableWindowInfo,
  type WindowThumbnailResult,
} from "../lib/tauriDesktop";
import type {
  ConnectionState,
  EngineName,
  PacingRequestOption,
  SessionStartRequestPayload,
  VideoEscalationMode,
} from "../types/events";
import { Badge } from "./ui/badge";
import { Button } from "./ui/button";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "./ui/collapsible";
import { RadioPills, type RadioPillOption } from "./ui/radio-pills";
import {
  WindowPickerDialog,
  formatWindowResolution,
} from "./WindowPickerDialog";

export const RECENT_WINDOWS_STORAGE_KEY = "game_assistance.recent_windows";
const MAX_RECENT_WINDOWS = 5;

type EngineOption = "default" | EngineName;

export function loadRecentWindows(): string[] {
  try {
    const raw = globalThis.localStorage?.getItem(RECENT_WINDOWS_STORAGE_KEY);
    if (!raw) {
      return [];
    }
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) {
      return [];
    }
    return parsed
      .filter((entry): entry is string => typeof entry === "string")
      .map((entry) => entry.trim())
      .filter(Boolean)
      .slice(0, MAX_RECENT_WINDOWS);
  } catch {
    return [];
  }
}

export function saveRecentWindow(
  windowName: string,
  previousList: string[],
): string[] {
  const trimmed = windowName.trim();
  if (!trimmed) {
    return previousList;
  }
  const deduplicated = [
    trimmed,
    ...previousList.filter(
      (item) => item.toLowerCase() !== trimmed.toLowerCase(),
    ),
  ].slice(0, MAX_RECENT_WINDOWS);
  try {
    globalThis.localStorage?.setItem(
      RECENT_WINDOWS_STORAGE_KEY,
      JSON.stringify(deduplicated),
    );
  } catch {
    // Ignore storage quota / private-browsing failures.
  }
  return deduplicated;
}

export function removeRecentWindow(
  targetTitle: string,
  previousList: string[],
): string[] {
  const nextList = previousList.filter((item) => item !== targetTitle);
  try {
    globalThis.localStorage?.setItem(
      RECENT_WINDOWS_STORAGE_KEY,
      JSON.stringify(nextList),
    );
  } catch {
    // Ignore storage failures.
  }
  return nextList;
}

export interface ConnectWindowCardProps {
  connectionState: ConnectionState;
  open?: boolean;
  onOpenChange?: (nextOpen: boolean) => void;
  variant?: "collapsible" | "panel";
  isDesktopShell?: boolean;
  onWindowPickerOpenChange?: (isOpen: boolean) => void;
  listCapturableWindows?: () => Promise<CapturableWindowInfo[]>;
  captureWindowThumbnail?: (
    hwnd: number,
    maxWidth?: number,
  ) => Promise<WindowThumbnailResult>;
  defaultPacing?: PacingRequestOption;
  defaultVideoMode?: VideoEscalationMode;
  defaultEnableTts?: boolean;
  defaultEnableSessionLog?: boolean;
  onStartSession: (requestBody: SessionStartRequestPayload) => Promise<unknown>;
}

export function ConnectWindowCard({
  connectionState,
  open,
  onOpenChange,
  variant = "collapsible",
  isDesktopShell,
  onWindowPickerOpenChange,
  listCapturableWindows,
  captureWindowThumbnail,
  defaultPacing = "auto",
  defaultVideoMode = "dual_frame",
  defaultEnableTts = true,
  defaultEnableSessionLog = true,
  onStartSession,
}: ConnectWindowCardProps) {
  const { t } = useI18n();
  const windowInputId = useId();
  const gameNameInputId = useId();
  const fastModelInputId = useId();
  const ttsSpeedInputId = useId();

  const resolvedDesktopShell = isDesktopShell ?? isTauriDesktopRuntime();

  const pacingOptions = useMemo<readonly RadioPillOption<PacingRequestOption>[]>(
    () => [
      { value: "auto", label: t("connect.pacing.auto"), hint: "auto" },
      { value: "fast", label: t("connect.pacing.fast"), hint: "fast" },
      { value: "balanced", label: t("connect.pacing.balanced"), hint: "balanced" },
      { value: "strategy", label: t("connect.pacing.strategy"), hint: "strategy" },
    ],
    [t],
  );

  const engineOptions = useMemo<readonly RadioPillOption<EngineOption>[]>(
    () => [
      { value: "default", label: t("connect.engine.default") },
      { value: "gemini", label: "Gemini" },
      { value: "openrouter", label: "OpenRouter" },
      { value: "openai", label: "OpenAI" },
    ],
    [t],
  );

  const videoModeOptions = useMemo<readonly RadioPillOption<VideoEscalationMode>[]>(
    () => [
      { value: "dual_frame", label: t("connect.videoMode.dual"), hint: "dual" },
      { value: "mp4", label: t("connect.videoMode.mp4"), hint: "mp4" },
      { value: "off", label: t("connect.videoMode.off"), hint: "off" },
    ],
    [t],
  );

  const [internalOpen, setInternalOpen] = useState(true);
  const resolvedOpen = open ?? internalOpen;
  const handleOpenChange = (nextOpen: boolean) => {
    if (onOpenChange) {
      onOpenChange(nextOpen);
    } else {
      setInternalOpen(nextOpen);
    }
  };

  const [selectedWindow, setSelectedWindow] =
    useState<CapturableWindowInfo | null>(null);
  const [selectedWindowThumbnailUrl, setSelectedWindowThumbnailUrl] = useState<
    string | null
  >(null);
  const [isPickerOpen, setIsPickerOpen] = useState(false);
  const [manualInputOpen, setManualInputOpen] = useState(!resolvedDesktopShell);
  const [windowName, setWindowName] = useState("");
  const [recentWindows, setRecentWindows] = useState<string[]>(() =>
    loadRecentWindows(),
  );
  const [pacing, setPacing] = useState<PacingRequestOption>(defaultPacing);
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [gameNameOverride, setGameNameOverride] = useState("");
  const [fastModelOverride, setFastModelOverride] = useState("");
  const [engineOption, setEngineOption] = useState<EngineOption>("default");
  const [videoMode, setVideoMode] =
    useState<VideoEscalationMode>(defaultVideoMode);
  const [enableTts, setEnableTts] = useState(defaultEnableTts);
  const [ttsSpeedText, setTtsSpeedText] = useState("");
  const [dryRun, setDryRun] = useState(false);

  const hasUserEditedDefaultsReference = useRef(false);
  useEffect(() => {
    if (hasUserEditedDefaultsReference.current) {
      return;
    }
    setPacing(defaultPacing);
    setVideoMode(defaultVideoMode);
    setEnableTts(defaultEnableTts);
  }, [defaultPacing, defaultVideoMode, defaultEnableTts]);

  const handlePickerOpenChange = (nextOpen: boolean) => {
    setIsPickerOpen(nextOpen);
    onWindowPickerOpenChange?.(nextOpen);
  };

  useEffect(() => {
    return () => {
      onWindowPickerOpenChange?.(false);
    };
  }, [onWindowPickerOpenChange]);

  const [isSubmitting, setIsSubmitting] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const submitSessionStart = async (
    targetWindow: CapturableWindowInfo | null,
    manualTitle: string,
  ): Promise<void> => {
    const trimmedWindowName = manualTitle.trim();
    if (!targetWindow && !trimmedWindowName) {
      setErrorMessage(
        resolvedDesktopShell
          ? t("connect.errorNeedWindowDesktop")
          : t("connect.errorNeedWindowBrowser"),
      );
      return;
    }

    const requestBody: SessionStartRequestPayload = {
      pacing,
      video_mode: videoMode,
      enable_tts: enableTts,
      dry_run: dryRun,
    };

    if (targetWindow) {
      requestBody.window_hwnd = targetWindow.hwnd;
      requestBody.game_name = gameNameOverride.trim() || targetWindow.title;
    } else {
      requestBody.window_name = trimmedWindowName;
      if (gameNameOverride.trim()) {
        requestBody.game_name = gameNameOverride.trim();
      }
    }

    if (!defaultEnableSessionLog) {
      requestBody.enable_session_log = false;
    }
    if (fastModelOverride.trim()) {
      requestBody.fast_model = fastModelOverride.trim();
    }
    if (engineOption !== "default") {
      requestBody.engine = engineOption;
    }
    if (ttsSpeedText.trim()) {
      const parsedSpeed = Number(ttsSpeedText.trim());
      if (Number.isNaN(parsedSpeed) || parsedSpeed < 0.25 || parsedSpeed > 4.0) {
        setErrorMessage(t("connect.errorInvalidSpeed"));
        return;
      }
      requestBody.tts_speed = parsedSpeed;
    }

    setErrorMessage(null);
    setIsSubmitting(true);
    try {
      await onStartSession(requestBody);
      const recentTitleToSave = targetWindow
        ? targetWindow.title
        : trimmedWindowName;
      const updatedRecent = saveRecentWindow(recentTitleToSave, recentWindows);
      setRecentWindows(updatedRecent);
    } catch (error) {
      if (error instanceof ApiClientError) {
        setErrorMessage(error.detail);
      } else if (error instanceof Error && error.message) {
        setErrorMessage(error.message);
      } else {
        setErrorMessage(t("connect.errorStartFailed"));
      }
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleSubmit = async (submitEvent: FormEvent<HTMLFormElement>) => {
    submitEvent.preventDefault();
    await submitSessionStart(selectedWindow, windowName);
  };

  const handleSelectPickedWindow = (
    windowInfo: CapturableWindowInfo,
    thumbnailDataUrl: string | null,
  ) => {
    setSelectedWindow(windowInfo);
    setSelectedWindowThumbnailUrl(thumbnailDataUrl);
    setErrorMessage(null);
  };

  const handleQuickStartPickedWindow = (
    windowInfo: CapturableWindowInfo,
    thumbnailDataUrl: string | null,
  ) => {
    setSelectedWindow(windowInfo);
    setSelectedWindowThumbnailUrl(thumbnailDataUrl);
    setErrorMessage(null);
    void submitSessionStart(windowInfo, "");
  };

  const selectedResolutionText = selectedWindow
    ? formatWindowResolution(selectedWindow.width, selectedWindow.height)
    : null;

  const manualInputBlock = (
    <div>
      <label
        htmlFor={windowInputId}
        className="block text-xs font-medium text-foreground"
      >
        {t("connect.windowKeywordLabel")}
      </label>
      <input
        id={windowInputId}
        type="text"
        required={!selectedWindow && (!resolvedDesktopShell || manualInputOpen)}
        value={windowName}
        onChange={(changeEvent) => {
          setWindowName(changeEvent.target.value);
          if (selectedWindow) {
            setSelectedWindow(null);
            setSelectedWindowThumbnailUrl(null);
          }
          if (errorMessage) {
            setErrorMessage(null);
          }
        }}
        autoCorrect="off"
        autoCapitalize="none"
        spellCheck={false}
        placeholder={t("connect.windowKeywordPlaceholder")}
        className="validated-input mt-1.5 w-full rounded-md border border-border bg-input px-3 py-2 text-sm text-foreground placeholder:text-muted-foreground/75 focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-primary"
      />
    </div>
  );

  const formContent = (
    <>
      <p className="text-xs leading-relaxed text-muted-foreground">
        {resolvedDesktopShell
          ? t("connect.privacyDesktop")
          : t("connect.privacyBrowser")}
      </p>

      <form onSubmit={handleSubmit} className="mt-3 space-y-3">
        {resolvedDesktopShell ? (
          <div className="space-y-2">
            {selectedWindow ? (
              <div className="rounded-lg border border-primary/55 bg-primary/10 p-2.5 space-y-2">
                {selectedWindowThumbnailUrl ? (
                  <div className="overflow-hidden rounded-md border border-border/70 bg-black/60">
                    <img
                      src={selectedWindowThumbnailUrl}
                      alt=""
                      draggable={false}
                      className="aspect-video max-h-32 w-full object-contain"
                    />
                  </div>
                ) : null}
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0 flex-1 space-y-1">
                    <div
                      className="truncate text-xs font-semibold text-foreground"
                      title={selectedWindow.title}
                    >
                      {selectedWindow.title}
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground">
                      <span className="max-w-[11rem] truncate rounded bg-muted/90 px-1.5 py-0.5 font-mono text-[10.5px] text-foreground/85">
                        {selectedWindow.process_name ??
                          t("connect.protectedProcess")}
                      </span>
                      {selectedResolutionText ? (
                        <span className="font-mono tabular-nums text-[10.5px]">
                          {selectedResolutionText}
                        </span>
                      ) : null}
                      <span className="font-mono tabular-nums text-[10px] text-muted-foreground/80">
                        HWND {selectedWindow.hwnd}
                      </span>
                      {selectedWindow.is_minimized ? (
                        <Badge
                          variant="warning"
                          className="px-1.5 py-0 text-[10px]"
                        >
                          {t("connect.minimizedBadge")}
                        </Badge>
                      ) : null}
                    </div>
                  </div>
                  <button
                    type="button"
                    aria-label={t("connect.clearWindow")}
                    title={t("connect.clearWindow")}
                    onClick={() => {
                      setSelectedWindow(null);
                      setSelectedWindowThumbnailUrl(null);
                    }}
                    className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded text-muted-foreground hover:bg-muted hover:text-foreground focus-visible:outline-2 focus-visible:outline-primary cursor-pointer"
                  >
                    <X className="h-3.5 w-3.5" aria-hidden="true" />
                  </button>
                </div>

                {selectedWindow.is_minimized ? (
                  <p className="flex items-start gap-1.5 text-[11px] leading-relaxed text-warning">
                    <AlertTriangle
                      className="mt-0.5 h-3 w-3 shrink-0"
                      aria-hidden="true"
                    />
                    <span>{t("connect.minimizedWarning")}</span>
                  </p>
                ) : null}

                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  onClick={() => handlePickerOpenChange(true)}
                  className="h-7 w-full text-xs"
                >
                  <AppWindow className="h-3.5 w-3.5" aria-hidden="true" />
                  {t("connect.changeWindow")}
                </Button>
              </div>
            ) : (
              <Button
                type="button"
                variant="secondary"
                size="lg"
                onClick={() => handlePickerOpenChange(true)}
                className="w-full justify-center border-primary/40 bg-card hover:border-primary/70 hover:bg-muted/70"
              >
                <AppWindow
                  className="h-4 w-4 text-primary"
                  aria-hidden="true"
                />
                {t("connect.pickWindow")}
              </Button>
            )}
          </div>
        ) : (
          manualInputBlock
        )}

        {recentWindows.length > 0 ? (
          <div className="space-y-1.5">
            <div className="text-[11px] font-medium text-muted-foreground">
              {t("connect.recentWindows")}
            </div>
            <div className="flex flex-wrap gap-1.5">
              {recentWindows.map((recentTitle) => (
                <span
                  key={recentTitle}
                  className="inline-flex items-center rounded-md border border-border bg-muted/50 text-xs text-foreground"
                >
                  <button
                    type="button"
                    onClick={() => {
                      setSelectedWindow(null);
                      setSelectedWindowThumbnailUrl(null);
                      setWindowName(recentTitle);
                      if (resolvedDesktopShell) {
                        setManualInputOpen(true);
                      }
                      setErrorMessage(null);
                    }}
                    className="px-2 py-1 text-xs hover:text-primary focus-visible:outline-2 focus-visible:outline-primary cursor-pointer"
                  >
                    {recentTitle}
                  </button>
                  <button
                    type="button"
                    aria-label={t("connect.removeRecentAria", {
                      title: recentTitle,
                    })}
                    title={t("connect.removeRecentTitle", {
                      title: recentTitle,
                    })}
                    onClick={() =>
                      setRecentWindows((previous) =>
                        removeRecentWindow(recentTitle, previous),
                      )
                    }
                    className="inline-flex h-6 w-6 items-center justify-center border-l border-border/70 text-muted-foreground hover:text-destructive focus-visible:outline-2 focus-visible:outline-primary cursor-pointer"
                  >
                    <X className="h-3 w-3" aria-hidden="true" />
                  </button>
                </span>
              ))}
            </div>
          </div>
        ) : null}

        {resolvedDesktopShell ? (
          <Collapsible
            open={manualInputOpen}
            onOpenChange={setManualInputOpen}
            className="rounded-md border border-border/80 bg-background/50"
          >
            <CollapsibleTrigger asChild>
              <button
                type="button"
                className="flex w-full select-none items-center justify-between gap-2 px-3 py-2 text-xs font-medium text-muted-foreground hover:text-foreground focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-primary cursor-pointer"
              >
                <span className="flex items-center gap-1.5">
                  <Keyboard className="h-3.5 w-3.5" aria-hidden="true" />
                  {t("connect.manualToggle")}
                </span>
                <ChevronDown
                  className={cn(
                    "h-3.5 w-3.5 transition-transform duration-150",
                    manualInputOpen && "rotate-180",
                  )}
                  aria-hidden="true"
                />
              </button>
            </CollapsibleTrigger>
            <CollapsibleContent className="border-t border-border/70 px-3 py-2.5">
              {manualInputBlock}
            </CollapsibleContent>
          </Collapsible>
        ) : null}

        <div className="space-y-1.5">
          <div className="text-xs font-medium text-foreground">
            {t("connect.pacingLabel")}
          </div>
          <RadioPills
            name="session-pacing"
            legend={t("connect.pacingLegend")}
            value={pacing}
            options={pacingOptions}
            onChange={(nextPacing) => {
              hasUserEditedDefaultsReference.current = true;
              setPacing(nextPacing);
            }}
            compact
          />
        </div>

        <Collapsible
          open={advancedOpen}
          onOpenChange={setAdvancedOpen}
          className="rounded-md border border-border/80 bg-background/50"
        >
          <CollapsibleTrigger asChild>
            <button
              type="button"
              className="flex w-full select-none items-center justify-between gap-2 px-3 py-2 text-xs font-medium text-muted-foreground hover:text-foreground focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-primary cursor-pointer"
            >
              <span className="flex items-center gap-1.5">
                <SlidersHorizontal className="h-3.5 w-3.5" aria-hidden="true" />
                {t("connect.advancedToggle")}
              </span>
              <ChevronDown
                className={cn(
                  "h-3.5 w-3.5 transition-transform duration-150",
                  advancedOpen && "rotate-180",
                )}
                aria-hidden="true"
              />
            </button>
          </CollapsibleTrigger>

          <CollapsibleContent className="space-y-3 border-t border-border/70 px-3 py-3 text-xs">
            <div>
              <label
                htmlFor={gameNameInputId}
                className="block text-xs text-muted-foreground"
              >
                {t("connect.gameNameLabel")}
              </label>
              <input
                id={gameNameInputId}
                type="text"
                value={gameNameOverride}
                onChange={(changeEvent) =>
                  setGameNameOverride(changeEvent.target.value)
                }
                autoCorrect="off"
                autoCapitalize="none"
                spellCheck={false}
                placeholder={t("connect.gameNamePlaceholder")}
                className="mt-1 w-full rounded-md border border-border bg-input px-2.5 py-1.5 text-xs text-foreground placeholder:text-muted-foreground/70 focus-visible:outline-2 focus-visible:outline-primary"
              />
            </div>

            <div>
              <label
                htmlFor={fastModelInputId}
                className="block text-xs text-muted-foreground"
              >
                {t("connect.fastModelLabel")}
              </label>
              <input
                id={fastModelInputId}
                type="text"
                value={fastModelOverride}
                onChange={(changeEvent) =>
                  setFastModelOverride(changeEvent.target.value)
                }
                autoCorrect="off"
                autoCapitalize="none"
                spellCheck={false}
                placeholder={t("connect.fastModelPlaceholder")}
                className="mt-1 w-full rounded-md border border-border bg-input px-2.5 py-1.5 font-mono text-xs text-foreground placeholder:text-muted-foreground/70 focus-visible:outline-2 focus-visible:outline-primary"
              />
            </div>

            <div className="space-y-1">
              <div className="text-xs text-muted-foreground">
                {t("connect.engineLabel")}
              </div>
              <RadioPills
                name="session-engine"
                legend={t("connect.engineLegend")}
                value={engineOption}
                options={engineOptions}
                onChange={setEngineOption}
                compact
              />
            </div>

            <div className="space-y-1">
              <div className="text-xs text-muted-foreground">
                {t("connect.videoModeLabel")}
              </div>
              <RadioPills
                name="session-video-mode"
                legend={t("connect.videoModeLegend")}
                value={videoMode}
                options={videoModeOptions}
                onChange={(nextMode) => {
                  hasUserEditedDefaultsReference.current = true;
                  setVideoMode(nextMode);
                }}
                compact
              />
            </div>

            <div className="flex flex-wrap items-center justify-between gap-3 pt-0.5">
              <label className="inline-flex select-none items-center gap-2 text-xs text-foreground cursor-pointer">
                <input
                  type="checkbox"
                  checked={enableTts}
                  onChange={(changeEvent) => {
                    hasUserEditedDefaultsReference.current = true;
                    setEnableTts(changeEvent.target.checked);
                  }}
                  className="h-3.5 w-3.5 rounded border-border"
                />
                {t("connect.enableTts")}
              </label>

              <label className="inline-flex select-none items-center gap-2 text-xs text-foreground cursor-pointer">
                <input
                  type="checkbox"
                  checked={dryRun}
                  onChange={(changeEvent) =>
                    setDryRun(changeEvent.target.checked)
                  }
                  className="h-3.5 w-3.5 rounded border-border"
                />
                {t("connect.dryRun")}
              </label>
            </div>

            <div className="flex items-center justify-between gap-2">
              <label
                htmlFor={ttsSpeedInputId}
                className="text-xs text-muted-foreground"
              >
                {t("connect.ttsSpeedLabel")}
              </label>
              <input
                id={ttsSpeedInputId}
                type="number"
                min={0.25}
                max={4.0}
                step={0.05}
                value={ttsSpeedText}
                onChange={(changeEvent) =>
                  setTtsSpeedText(changeEvent.target.value)
                }
                placeholder="1.12"
                className="w-24 rounded-md border border-border bg-input px-2 py-1 font-mono text-xs tabular-nums text-foreground placeholder:text-muted-foreground/70 focus-visible:outline-2 focus-visible:outline-primary"
              />
            </div>
          </CollapsibleContent>
        </Collapsible>

        {errorMessage ? (
          <div
            role="alert"
            className="space-y-2 rounded-md border border-destructive/45 bg-destructive/12 px-3 py-2 text-xs leading-relaxed text-destructive"
          >
            <div>{errorMessage}</div>
            {resolvedDesktopShell && selectedWindow ? (
              <Button
                type="button"
                variant="secondary"
                size="sm"
                onClick={() => handlePickerOpenChange(true)}
                className="h-7 text-xs"
              >
                {t("connect.reselectWindow")}
              </Button>
            ) : null}
          </div>
        ) : null}

        {connectionState === "reconnecting" ? (
          <p className="text-[11px] text-warning">
            {t("connect.reconnectingHint")}
          </p>
        ) : null}

        <Button
          type="submit"
          variant="primary"
          size="lg"
          disabled={isSubmitting}
          className="w-full"
        >
          {isSubmitting ? (
            <>
              <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
              {t("connect.submitting")}
            </>
          ) : (
            t("connect.startWatching")
          )}
        </Button>
      </form>

      {resolvedDesktopShell ? (
        <WindowPickerDialog
          open={isPickerOpen}
          onOpenChange={handlePickerOpenChange}
          selectedHwnd={selectedWindow?.hwnd ?? null}
          isSubmitting={isSubmitting}
          listCapturableWindows={listCapturableWindows}
          captureWindowThumbnail={captureWindowThumbnail}
          onSelectWindow={handleSelectPickedWindow}
          onQuickStartWindow={handleQuickStartPickedWindow}
        />
      ) : null}
    </>
  );

  if (variant === "panel") {
    return (
      <section
        aria-label={t("connect.sectionAria")}
        className="flex min-h-0 flex-1 flex-col overflow-hidden"
      >
        <div className="flex shrink-0 items-center gap-1.5 border-b border-border/70 px-3 py-2.5 text-xs">
          <MonitorPlay
            className="h-3.5 w-3.5 shrink-0 text-primary"
            aria-hidden="true"
          />
          <span className="font-semibold text-foreground">
            {t("connect.title")}
          </span>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto px-3 py-3">
          {formContent}
        </div>
      </section>
    );
  }

  return (
    <section
      aria-label={t("connect.sectionAria")}
      className="shrink-0 border-b border-border bg-card/55"
    >
      <Collapsible open={resolvedOpen} onOpenChange={handleOpenChange}>
        <CollapsibleTrigger asChild>
          <button
            type="button"
            className="flex w-full select-none items-center justify-between gap-2 px-3 py-2 text-left text-xs text-muted-foreground transition-colors hover:bg-muted/40 hover:text-foreground focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-primary cursor-pointer"
          >
            <span className="flex min-w-0 items-center gap-1.5">
              <MonitorPlay
                className="h-3.5 w-3.5 shrink-0 text-primary"
                aria-hidden="true"
              />
              <span className="font-medium text-foreground">
                {t("connect.title")}
              </span>
              {!resolvedOpen ? (
                <span className="truncate text-[11px] text-muted-foreground">
                  {t("connect.expandHint")}
                </span>
              ) : null}
            </span>
            <ChevronDown
              className={cn(
                "h-3.5 w-3.5 shrink-0 text-muted-foreground transition-transform duration-150",
                resolvedOpen && "rotate-180",
              )}
              aria-hidden="true"
            />
          </button>
        </CollapsibleTrigger>

        <CollapsibleContent className="max-h-[58vh] overflow-y-auto border-t border-border/65 bg-background/65 px-3 py-3">
          {formContent}
        </CollapsibleContent>
      </Collapsible>
    </section>
  );
}
