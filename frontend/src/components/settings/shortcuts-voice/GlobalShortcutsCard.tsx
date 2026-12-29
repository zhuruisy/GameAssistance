import { Keyboard, Trash2 } from "lucide-react";
import { useI18n } from "../../../i18n";
import type {
  ShortcutActionId,
  ShortcutRegistrationStatusPayload,
} from "../../../lib/tauriDesktop";
import { Badge } from "../../ui/badge";
import { Button } from "../../ui/button";
import type {
  ShortcutFieldKey,
  ShortcutRowDefinition,
} from "./shortcutFormatting";

export interface GlobalShortcutsCardProps {
  isDesktopShell: boolean;
  shortcutRows: readonly ShortcutRowDefinition[];
  shortcutDrafts: Record<ShortcutFieldKey, string>;
  capturingField: ShortcutFieldKey | null;
  statusByAction: Map<ShortcutActionId, ShortcutRegistrationStatusPayload>;
  onStartCapture: (field: ShortcutFieldKey) => void;
  onStopCapture: () => void;
  onClearShortcut: (field: ShortcutFieldKey) => void;
}

export function GlobalShortcutsCard({
  isDesktopShell,
  shortcutRows,
  shortcutDrafts,
  capturingField,
  statusByAction,
  onStartCapture,
  onStopCapture,
  onClearShortcut,
}: GlobalShortcutsCardProps) {
  const { t } = useI18n();

  return (
    <div className="rounded-lg border border-border bg-card/65 p-4 space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 text-sm font-medium text-foreground">
          <Keyboard className="h-4 w-4 text-primary" aria-hidden="true" />
          {t("settings.shortcuts.cardTitle")}
        </div>
        {!isDesktopShell ? (
          <Badge variant="muted">
            {t("settings.shortcuts.desktopOnlyBadge")}
          </Badge>
        ) : null}
      </div>

      {!isDesktopShell ? (
        <p className="rounded-md border border-border/70 bg-sidebar/60 px-3 py-2 text-xs text-muted-foreground">
          {t("settings.shortcuts.browserNotice")}
        </p>
      ) : null}

      <div className="divide-y divide-border/60">
        {shortcutRows.map((row) => {
          const currentValue = shortcutDrafts[row.field];
          const isCapturingThis = capturingField === row.field;
          const liveStatus = statusByAction.get(row.action);

          return (
            <div
              key={row.field}
              className="flex flex-col gap-2 py-2.5 first:pt-0 last:pb-0 sm:flex-row sm:items-center sm:justify-between"
            >
              <div className="min-w-0 flex-1 space-y-0.5">
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="text-xs font-medium text-foreground">
                    {row.label}
                  </span>
                  {isDesktopShell && liveStatus ? (
                    liveStatus.state === "registered" ? (
                      <Badge variant="success">
                        {t("settings.shortcuts.statusRegistered")}
                      </Badge>
                    ) : liveStatus.state === "disabled" ? (
                      <Badge variant="muted">
                        {t("settings.shortcuts.statusDisabled")}
                      </Badge>
                    ) : (
                      <Badge
                        variant="warning"
                        title={
                          liveStatus.detail ??
                          t("settings.shortcuts.conflictFallback")
                        }
                      >
                        {liveStatus.state === "conflict"
                          ? t("settings.shortcuts.statusConflict")
                          : t("settings.shortcuts.statusInvalid")}
                      </Badge>
                    )
                  ) : null}
                </div>
                <p className="text-[11px] text-muted-foreground">
                  {row.description}
                </p>
                {isDesktopShell &&
                liveStatus &&
                (liveStatus.state === "conflict" ||
                  liveStatus.state === "invalid") &&
                liveStatus.detail ? (
                  <p className="text-[11px] text-warning">{liveStatus.detail}</p>
                ) : null}
              </div>

              <div className="flex shrink-0 items-center gap-1.5">
                <button
                  type="button"
                  aria-label={t("settings.shortcuts.recordAria", {
                    label: row.label,
                  })}
                  aria-pressed={isCapturingThis}
                  onClick={() =>
                    isCapturingThis ? onStopCapture() : onStartCapture(row.field)
                  }
                  className={
                    isCapturingThis
                      ? "min-w-32 rounded-md border border-primary bg-primary/15 px-3 py-1.5 font-mono text-xs font-medium text-primary cursor-pointer focus-visible:outline-2 focus-visible:outline-primary"
                      : "min-w-32 rounded-md border border-border bg-input px-3 py-1.5 font-mono text-xs text-foreground hover:border-primary/60 cursor-pointer focus-visible:outline-2 focus-visible:outline-primary"
                  }
                >
                  {isCapturingThis
                    ? t("settings.shortcuts.capturing")
                    : currentValue || t("settings.shortcuts.unbound")}
                </button>

                {currentValue ? (
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    aria-label={t("settings.shortcuts.clearAria", {
                      label: row.label,
                    })}
                    title={t("settings.shortcuts.clearTitle")}
                    onClick={() => onClearShortcut(row.field)}
                    className="h-8 w-8 text-muted-foreground hover:text-destructive"
                  >
                    <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                  </Button>
                ) : null}
              </div>
            </div>
          );
        })}
      </div>

      <p className="text-[11px] leading-relaxed text-muted-foreground/85">
        {t("settings.shortcuts.tip")}
      </p>
    </div>
  );
}
