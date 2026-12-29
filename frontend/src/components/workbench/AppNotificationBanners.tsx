import { AlertTriangle, KeyRound, X } from "lucide-react";
import { AnimatePresence, m } from "motion/react";
import { useI18n } from "../../i18n";
import type { SessionErrorNotice } from "../../lib/sessionReducer";
import type { BackendStatusSnapshot } from "../../lib/tauriDesktop";
import type { ConnectionState } from "../../types/events";
import { AnimatedEventIcon } from "../ui/AnimatedEventIcon";
import { Button } from "../ui/button";

export interface AppNotificationBannersProps {
  isDesktopShell: boolean;
  connectionState: ConnectionState;
  backendStatus: BackendStatusSnapshot | null;
  shouldShowMissingKeyBanner: boolean;
  lastError: SessionErrorNotice | null;
  onConfigureApiKeys: () => void;
  onDismissError: () => void;
}

export function AppNotificationBanners({
  isDesktopShell,
  connectionState,
  backendStatus,
  shouldShowMissingKeyBanner,
  lastError,
  onConfigureApiKeys,
  onDismissError,
}: AppNotificationBannersProps) {
  const { t } = useI18n();

  return (
    <>
      <AnimatePresence>
        {isDesktopShell &&
        connectionState !== "connected" &&
        backendStatus?.mode === "starting" ? (
          <m.div
            key="desktop-backend-starting"
            initial={{ opacity: 0, y: -6 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -6 }}
            transition={{ duration: 0.15 }}
            role="status"
            className="flex shrink-0 items-center gap-2 border-b border-border bg-muted/40 px-3 py-2 text-xs text-muted-foreground"
          >
            <AnimatedEventIcon
              variant="connecting"
              size={15}
              className="text-primary"
            />
            <span className="min-w-0 truncate">
              {backendStatus.detail ?? t("app.backendStartingFallback")}
            </span>
          </m.div>
        ) : null}

        {isDesktopShell &&
        connectionState !== "connected" &&
        backendStatus?.mode === "failed" ? (
          <m.div
            key="desktop-backend-failed"
            initial={{ opacity: 0, y: -6 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -6 }}
            transition={{ duration: 0.15 }}
            role="alert"
            className="flex shrink-0 items-start gap-2 border-b border-destructive/40 bg-destructive/12 px-3 py-2 text-xs text-destructive"
          >
            <AlertTriangle
              className="mt-0.5 h-3.5 w-3.5 shrink-0"
              aria-hidden="true"
            />
            <div className="min-w-0 break-words">
              <span className="font-mono font-medium">
                [backend_supervisor]
              </span>{" "}
              <span>
                {backendStatus.detail ?? t("app.backendFailedFallback")}
              </span>
            </div>
          </m.div>
        ) : null}
      </AnimatePresence>

      <AnimatePresence>
        {shouldShowMissingKeyBanner ? (
          <m.div
            key="missing-api-key-onboarding"
            initial={{ opacity: 0, y: -6 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -6 }}
            transition={{ duration: 0.15 }}
            role="status"
            className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-primary/35 bg-primary/10 px-3 py-2 text-xs text-foreground"
          >
            <div className="flex min-w-0 items-center gap-2">
              <KeyRound
                className="h-3.5 w-3.5 shrink-0 text-primary"
                aria-hidden="true"
              />
              <span className="min-w-0">{t("app.missingKeyBanner")}</span>
            </div>
            <Button
              type="button"
              variant="primary"
              size="sm"
              onClick={onConfigureApiKeys}
              className="h-7 shrink-0 px-2.5"
            >
              {t("app.configureApiKeys")}
            </Button>
          </m.div>
        ) : null}
      </AnimatePresence>

      <AnimatePresence>
        {lastError ? (
          <m.div
            key={lastError.eventId ?? lastError.message}
            initial={{ opacity: 0, y: -6 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -6 }}
            transition={{ duration: 0.15 }}
            role="alert"
            className="flex shrink-0 items-start justify-between gap-2 border-b border-destructive/40 bg-destructive/12 px-3 py-2 text-xs text-destructive"
          >
            <div className="flex min-w-0 items-start gap-2">
              <AlertTriangle
                className="mt-0.5 h-3.5 w-3.5 shrink-0"
                aria-hidden="true"
              />
              <div className="min-w-0 break-words">
                <span className="font-mono font-medium">
                  [{lastError.stage}]
                </span>{" "}
                <span>{lastError.message}</span>
              </div>
            </div>
            <button
              type="button"
              aria-label={t("app.dismissError")}
              onClick={onDismissError}
              className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded hover:bg-destructive/20 focus-visible:outline-2 focus-visible:outline-primary cursor-pointer"
            >
              <X className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          </m.div>
        ) : null}
      </AnimatePresence>
    </>
  );
}
