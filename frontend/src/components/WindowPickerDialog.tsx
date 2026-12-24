import {
  AlertTriangle,
  AppWindow,
  Check,
  Loader2,
  Minimize2,
  MonitorOff,
  Play,
  RefreshCw,
  Search,
  ShieldCheck,
} from "lucide-react";
import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { useI18n } from "../i18n";
import { cn } from "../lib/cn";
import {
  captureDesktopWindowThumbnail,
  listDesktopCapturableWindows,
  type CapturableWindowInfo,
  type WindowThumbnailResult,
} from "../lib/tauriDesktop";
import { Badge } from "./ui/badge";
import { Button } from "./ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "./ui/dialog";

const THUMBNAIL_MAX_WIDTH_PIXELS = 360;
const THUMBNAIL_WORKER_CONCURRENCY = 3;

type ThumbnailSlotState =
  | { readonly state: "loading" }
  | { readonly state: "done"; readonly result: WindowThumbnailResult };

export interface WindowPickerDialogProps {
  open: boolean;
  onOpenChange: (nextOpen: boolean) => void;
  selectedHwnd: number | null;
  isSubmitting?: boolean;
  listCapturableWindows?: () => Promise<CapturableWindowInfo[]>;
  captureWindowThumbnail?: (
    hwnd: number,
    maxWidth?: number,
  ) => Promise<WindowThumbnailResult>;
  onSelectWindow: (
    windowInfo: CapturableWindowInfo,
    thumbnailDataUrl: string | null,
  ) => void;
  onQuickStartWindow: (
    windowInfo: CapturableWindowInfo,
    thumbnailDataUrl: string | null,
  ) => void;
}

export function formatWindowResolution(
  width: number,
  height: number,
): string | null {
  if (width <= 0 || height <= 0) {
    return null;
  }
  return `${width}×${height}`;
}

export function WindowPickerDialog({
  open,
  onOpenChange,
  selectedHwnd,
  isSubmitting = false,
  listCapturableWindows = listDesktopCapturableWindows,
  captureWindowThumbnail = captureDesktopWindowThumbnail,
  onSelectWindow,
  onQuickStartWindow,
}: WindowPickerDialogProps) {
  const { t } = useI18n();
  const searchInputId = useId();
  const requestSequenceReference = useRef(0);

  const [windows, setWindows] = useState<CapturableWindowInfo[]>([]);
  const [thumbnailsByHwnd, setThumbnailsByHwnd] = useState<
    Record<number, ThumbnailSlotState>
  >({});
  const [draftHwnd, setDraftHwnd] = useState<number | null>(selectedHwnd);
  const [searchQuery, setSearchQuery] = useState("");
  const [isLoading, setIsLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);

  const loadThumbnailsConcurrently = useCallback(
    async (
      discoveredWindows: CapturableWindowInfo[],
      requestId: number,
    ): Promise<void> => {
      const initialSlots: Record<number, ThumbnailSlotState> = {};
      const pendingTargets: CapturableWindowInfo[] = [];

      for (const windowInfo of discoveredWindows) {
        if (windowInfo.is_minimized) {
          initialSlots[windowInfo.hwnd] = {
            state: "done",
            result: {
              hwnd: windowInfo.hwnd,
              status: "minimized",
              data_url: null,
              width: 0,
              height: 0,
            },
          };
        } else {
          initialSlots[windowInfo.hwnd] = { state: "loading" };
          pendingTargets.push(windowInfo);
        }
      }
      setThumbnailsByHwnd(initialSlots);

      if (pendingTargets.length === 0) {
        return;
      }

      let nextCursor = 0;
      const workerCount = Math.min(
        THUMBNAIL_WORKER_CONCURRENCY,
        pendingTargets.length,
      );

      const runWorker = async (): Promise<void> => {
        while (true) {
          if (requestSequenceReference.current !== requestId) {
            return;
          }
          const currentIndex = nextCursor;
          nextCursor += 1;
          if (currentIndex >= pendingTargets.length) {
            return;
          }
          const target = pendingTargets[currentIndex];
          let result: WindowThumbnailResult;
          try {
            result = await captureWindowThumbnail(
              target.hwnd,
              THUMBNAIL_MAX_WIDTH_PIXELS,
            );
          } catch {
            result = {
              hwnd: target.hwnd,
              status: "unavailable",
              data_url: null,
              width: 0,
              height: 0,
            };
          }
          if (requestSequenceReference.current !== requestId) {
            return;
          }
          setThumbnailsByHwnd((previous) => ({
            ...previous,
            [target.hwnd]: { state: "done", result },
          }));
        }
      };

      await Promise.all(Array.from({ length: workerCount }, () => runWorker()));
    },
    [captureWindowThumbnail],
  );

  const refreshWindows = useCallback(async () => {
    const requestId = requestSequenceReference.current + 1;
    requestSequenceReference.current = requestId;
    setIsLoading(true);
    setLoadError(null);
    try {
      const discovered = await listCapturableWindows();
      if (requestSequenceReference.current !== requestId) {
        return;
      }
      const normalized = Array.isArray(discovered) ? discovered : [];
      setWindows(normalized);
      setDraftHwnd((previousHwnd) => {
        if (
          previousHwnd !== null &&
          normalized.some((item) => item.hwnd === previousHwnd)
        ) {
          return previousHwnd;
        }
        return normalized[0]?.hwnd ?? null;
      });
      setIsLoading(false);
      void loadThumbnailsConcurrently(normalized, requestId);
    } catch (error) {
      if (requestSequenceReference.current !== requestId) {
        return;
      }
      const message =
        error instanceof Error && error.message
          ? error.message
          : t("picker.loadErrorFallback");
      setLoadError(message);
      setWindows([]);
      setThumbnailsByHwnd({});
      setDraftHwnd(null);
      setIsLoading(false);
    }
  }, [listCapturableWindows, loadThumbnailsConcurrently, t]);

  useEffect(() => {
    if (!open) {
      requestSequenceReference.current += 1;
      setSearchQuery("");
      setLoadError(null);
      setThumbnailsByHwnd({});
      return;
    }
    setDraftHwnd(selectedHwnd);
    void refreshWindows();
  }, [open, selectedHwnd, refreshWindows]);

  const filteredWindows = useMemo(() => {
    const normalizedQuery = searchQuery.trim().toLowerCase();
    if (!normalizedQuery) {
      return windows;
    }
    return windows.filter((windowInfo) => {
      const titleMatch = windowInfo.title
        .toLowerCase()
        .includes(normalizedQuery);
      const processMatch = (windowInfo.process_name ?? "")
        .toLowerCase()
        .includes(normalizedQuery);
      return titleMatch || processMatch;
    });
  }, [windows, searchQuery]);

  const activeDraftWindow = useMemo(
    () =>
      filteredWindows.find((item) => item.hwnd === draftHwnd) ??
      windows.find((item) => item.hwnd === draftHwnd) ??
      null,
    [filteredWindows, windows, draftHwnd],
  );

  const getThumbnailDataUrl = (hwnd: number): string | null => {
    const slot = thumbnailsByHwnd[hwnd];
    if (slot?.state === "done" && slot.result.status === "ok") {
      return slot.result.data_url;
    }
    return null;
  };

  const handleConfirmSelection = () => {
    if (!activeDraftWindow) {
      return;
    }
    onSelectWindow(
      activeDraftWindow,
      getThumbnailDataUrl(activeDraftWindow.hwnd),
    );
    onOpenChange(false);
  };

  const handleQuickStart = (windowInfo: CapturableWindowInfo) => {
    if (isSubmitting) {
      return;
    }
    const previewUrl = getThumbnailDataUrl(windowInfo.hwnd);
    onSelectWindow(windowInfo, previewUrl);
    onOpenChange(false);
    onQuickStartWindow(windowInfo, previewUrl);
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-2xl">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <AppWindow
              className="h-4 w-4 shrink-0 text-primary"
              aria-hidden="true"
            />
            {t("picker.title")}
          </DialogTitle>
          <DialogDescription className="flex items-center gap-1.5">
            <ShieldCheck
              className="h-3.5 w-3.5 shrink-0 text-success"
              aria-hidden="true"
            />
            {t("picker.privacyDescription")}
          </DialogDescription>
        </DialogHeader>

        <div className="flex shrink-0 items-center gap-2 border-b border-border/70 bg-background/40 px-4 py-2.5">
          <div className="relative min-w-0 flex-1">
            <label htmlFor={searchInputId} className="sr-only">
              {t("picker.searchLabel")}
            </label>
            <Search
              className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground"
              aria-hidden="true"
            />
            <input
              id={searchInputId}
              type="search"
              autoFocus
              value={searchQuery}
              onChange={(changeEvent) => setSearchQuery(changeEvent.target.value)}
              autoCorrect="off"
              autoCapitalize="none"
              spellCheck={false}
              placeholder={t("picker.searchPlaceholder")}
              className="w-full rounded-md border border-border bg-input py-1.5 pl-8 pr-2.5 text-xs text-foreground placeholder:text-muted-foreground/75 focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-primary"
            />
          </div>
          <Button
            type="button"
            variant="secondary"
            size="sm"
            disabled={isLoading}
            onClick={() => void refreshWindows()}
            className="h-8 shrink-0 px-2.5"
          >
            <RefreshCw
              className={cn("h-3.5 w-3.5", isLoading && "animate-spin")}
              aria-hidden="true"
            />
            {t("picker.refresh")}
          </Button>
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-4 py-3">
          {isLoading && windows.length === 0 ? (
            <div className="flex flex-col items-center justify-center gap-2 py-10 text-xs text-muted-foreground">
              <Loader2
                className="h-5 w-5 animate-spin text-primary"
                aria-hidden="true"
              />
              <span>{t("picker.scanning")}</span>
            </div>
          ) : loadError ? (
            <div
              role="alert"
              className="space-y-3 rounded-lg border border-destructive/45 bg-destructive/12 p-4 text-xs text-destructive"
            >
              <div className="flex items-start gap-2">
                <AlertTriangle
                  className="mt-0.5 h-4 w-4 shrink-0"
                  aria-hidden="true"
                />
                <div className="min-w-0 space-y-1">
                  <div className="font-medium">{t("picker.loadErrorTitle")}</div>
                  <p className="leading-relaxed text-destructive/90">
                    {loadError}
                  </p>
                </div>
              </div>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                onClick={() => void refreshWindows()}
              >
                {t("picker.retry")}
              </Button>
            </div>
          ) : windows.length === 0 ? (
            <div className="flex flex-col items-center justify-center gap-2 py-10 text-center text-xs text-muted-foreground">
              <p>{t("picker.emptyTitle")}</p>
              <p className="text-[11px] text-muted-foreground/80">
                {t("picker.emptyHint")}
              </p>
            </div>
          ) : filteredWindows.length === 0 ? (
            <div className="flex flex-col items-center justify-center gap-2.5 py-10 text-center text-xs text-muted-foreground">
              <p>{t("picker.noMatch", { query: searchQuery.trim() })}</p>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                onClick={() => setSearchQuery("")}
              >
                {t("picker.clearFilter")}
              </Button>
            </div>
          ) : (
            <ul
              className="grid grid-cols-1 gap-3 sm:grid-cols-2"
              aria-label={t("picker.listAria")}
            >
              {filteredWindows.map((windowInfo) => {
                const isSelected = draftHwnd === windowInfo.hwnd;
                const resolutionText = formatWindowResolution(
                  windowInfo.width,
                  windowInfo.height,
                );
                const processLabel =
                  windowInfo.process_name ?? t("connect.protectedProcess");
                const thumbnailSlot = thumbnailsByHwnd[windowInfo.hwnd];

                return (
                  <li key={windowInfo.hwnd} className="min-w-0">
                    <button
                      type="button"
                      aria-pressed={isSelected}
                      onClick={() => setDraftHwnd(windowInfo.hwnd)}
                      onDoubleClick={() => handleQuickStart(windowInfo)}
                      className={cn(
                        "group flex w-full flex-col overflow-hidden rounded-lg border text-left transition-colors focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-primary cursor-pointer",
                        isSelected
                          ? "border-primary bg-primary/12 ring-1 ring-primary/50"
                          : "border-border/85 bg-background/65 hover:border-primary/55 hover:bg-muted/45",
                        windowInfo.is_minimized && "opacity-80",
                      )}
                    >
                      <div className="relative aspect-video w-full overflow-hidden border-b border-border/65 bg-background/95">
                        {!thumbnailSlot || thumbnailSlot.state === "loading" ? (
                          <div className="flex h-full w-full flex-col items-center justify-center gap-1.5 bg-muted/30 text-[11px] text-muted-foreground">
                            <Loader2
                              className="h-4 w-4 animate-spin text-primary/80"
                              aria-hidden="true"
                            />
                            <span>{t("picker.previewLoading")}</span>
                          </div>
                        ) : thumbnailSlot.result.status === "ok" &&
                          thumbnailSlot.result.data_url ? (
                          <img
                            src={thumbnailSlot.result.data_url}
                            alt=""
                            draggable={false}
                            className="h-full w-full bg-black/60 object-contain"
                          />
                        ) : thumbnailSlot.result.status === "minimized" ||
                          windowInfo.is_minimized ? (
                          <div className="flex h-full w-full flex-col items-center justify-center gap-1.5 px-3 text-center text-[11px] text-muted-foreground">
                            <Minimize2
                              className="h-4 w-4 text-warning"
                              aria-hidden="true"
                            />
                            <span>{t("picker.previewMinimized")}</span>
                          </div>
                        ) : thumbnailSlot.result.status === "blank_frame" ? (
                          <div className="flex h-full w-full flex-col items-center justify-center gap-1 px-3 text-center text-[11px] text-muted-foreground">
                            <MonitorOff
                              className="h-4 w-4 text-muted-foreground/80"
                              aria-hidden="true"
                            />
                            <span className="font-medium text-foreground/80">
                              {t("picker.previewBlankTitle")}
                            </span>
                            <span className="text-[10px] text-muted-foreground/85">
                              {t("picker.previewBlankHint")}
                            </span>
                          </div>
                        ) : (
                          <div className="flex h-full w-full flex-col items-center justify-center gap-1 px-3 text-center text-[11px] text-muted-foreground">
                            <AppWindow
                              className="h-4 w-4 text-muted-foreground/75"
                              aria-hidden="true"
                            />
                            <span>{t("picker.previewUnavailable")}</span>
                          </div>
                        )}

                        {resolutionText ? (
                          <span className="pointer-events-none absolute bottom-1.5 right-1.5 rounded bg-black/75 px-1.5 py-0.5 font-mono text-[10px] tabular-nums text-white/90 backdrop-blur-[2px]">
                            {resolutionText}
                          </span>
                        ) : null}

                        {isSelected ? (
                          <span className="pointer-events-none absolute right-1.5 top-1.5 inline-flex h-5 w-5 items-center justify-center rounded-full bg-primary text-primary-foreground shadow">
                            <Check className="h-3 w-3" aria-hidden="true" />
                          </span>
                        ) : null}
                      </div>

                      <div className="space-y-1 px-2.5 py-2">
                        <div
                          className="truncate text-xs font-semibold leading-snug text-foreground"
                          title={windowInfo.title}
                        >
                          {windowInfo.title}
                        </div>
                        <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground">
                          <span className="max-w-[11rem] truncate rounded bg-muted/85 px-1.5 py-0.5 font-mono text-[10px] text-foreground/85">
                            {processLabel}
                          </span>
                          {windowInfo.is_minimized ? (
                            <Badge
                              variant="warning"
                              className="px-1.5 py-0 text-[10px]"
                            >
                              {t("connect.minimizedBadge")}
                            </Badge>
                          ) : null}
                          {!windowInfo.is_minimized &&
                          windowInfo.is_likely_utility ? (
                            <Badge
                              variant="muted"
                              className="px-1.5 py-0 text-[10px]"
                            >
                              {t("picker.utilityBadge")}
                            </Badge>
                          ) : null}
                        </div>
                      </div>
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </div>

        <DialogFooter className="flex-wrap">
          <span className="text-[11px] text-muted-foreground">
            {isLoading
              ? t("picker.footerRefreshing")
              : t("picker.footerCount", { count: filteredWindows.length })}
          </span>
          <div className="flex items-center gap-1.5">
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => onOpenChange(false)}
            >
              {t("picker.cancel")}
            </Button>
            <Button
              type="button"
              variant="secondary"
              size="sm"
              disabled={!activeDraftWindow}
              onClick={handleConfirmSelection}
            >
              {t("picker.confirm")}
            </Button>
            <Button
              type="button"
              variant="primary"
              size="sm"
              disabled={!activeDraftWindow || isSubmitting}
              onClick={() => {
                if (activeDraftWindow) {
                  handleQuickStart(activeDraftWindow);
                }
              }}
            >
              <Play className="h-3 w-3" aria-hidden="true" />
              {t("picker.quickStart")}
            </Button>
          </div>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
