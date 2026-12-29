import { GripHorizontal, Lock, Pin, RotateCcw } from "lucide-react";
import { useI18n } from "../../i18n";
import type {
  CustomOverlayAnchor,
  OverlayAnchorPresetId,
} from "../overlayPlacement";

export const OVERLAY_TOOLBAR_PRESETS: readonly {
  readonly id: OverlayAnchorPresetId;
  readonly labelKey:
    | "overlay.preset.top_left"
    | "overlay.preset.top_center"
    | "overlay.preset.top_right"
    | "overlay.preset.bottom_left"
    | "overlay.preset.bottom_right";
}[] = [
  { id: "top_left", labelKey: "overlay.preset.top_left" },
  { id: "top_center", labelKey: "overlay.preset.top_center" },
  { id: "top_right", labelKey: "overlay.preset.top_right" },
  { id: "bottom_left", labelKey: "overlay.preset.bottom_left" },
  { id: "bottom_right", labelKey: "overlay.preset.bottom_right" },
];

export interface OverlayInteractiveToolbarProps {
  customAnchor: CustomOverlayAnchor | null;
  toggleShortcutLabel: string | null;
  onApplyPreset: (presetId: OverlayAnchorPresetId) => void;
  onResetAnchor: () => void;
  onLockInteractive?: () => void;
}

export function OverlayInteractiveToolbar({
  customAnchor,
  toggleShortcutLabel,
  onApplyPreset,
  onResetAnchor,
  onLockInteractive,
}: OverlayInteractiveToolbarProps) {
  const { t } = useI18n();

  return (
    <div
      data-testid="overlay-interactive-toolbar"
      className="flex flex-wrap items-center gap-1 rounded-xl border border-primary/60 bg-black/88 px-2 py-1 text-[11px] text-white shadow-xl backdrop-blur-md"
    >
      <span
        className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 font-medium text-primary"
        title={t("overlay.dragHint")}
      >
        <GripHorizontal className="h-3.5 w-3.5" aria-hidden="true" />
        <Pin className="h-3 w-3" aria-hidden="true" />
        <span>{t("overlay.pinned")}</span>
      </span>
      <div className="flex items-center gap-0.5 border-l border-white/15 pl-1">
        {OVERLAY_TOOLBAR_PRESETS.map((preset) => (
          <button
            key={preset.id}
            type="button"
            data-no-drag="true"
            onClick={() => onApplyPreset(preset.id)}
            className="rounded px-1.5 py-0.5 text-[10px] text-white/80 hover:bg-white/12 hover:text-white cursor-pointer"
          >
            {t(preset.labelKey)}
          </button>
        ))}
      </div>
      {customAnchor ? (
        <button
          type="button"
          data-no-drag="true"
          onClick={onResetAnchor}
          className="inline-flex items-center gap-1 rounded border-l border-white/15 pl-2 pr-1.5 py-0.5 text-white/80 hover:bg-white/10 hover:text-white cursor-pointer"
        >
          <RotateCcw className="h-3 w-3" aria-hidden="true" />
          <span>{t("overlay.resetPosition")}</span>
        </button>
      ) : null}
      <button
        type="button"
        data-no-drag="true"
        onClick={onLockInteractive}
        className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-emerald-300 hover:bg-emerald-500/20 cursor-pointer"
      >
        <Lock className="h-3 w-3" aria-hidden="true" />
        <span>
          {toggleShortcutLabel
            ? `${t("overlay.lock")} (${toggleShortcutLabel})`
            : t("overlay.lock")}
        </span>
      </button>
    </div>
  );
}
