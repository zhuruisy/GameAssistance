import type { CSSProperties } from "react";

/**
 * Stationary per-game manual anchor persistence for the Smart Overlay HUD.
 *
 * Dynamic auto-dodging (cursor avoidance & annotation avoidance) was removed
 * in Step 21e because moving cards mid-match caused visual flicker. By default
 * the HUD remains anchored at a fixed top-left offset (`16px, 16px`) unless
 * the user unlocks interactive mode (`Alt+Shift+O`) and drags it elsewhere or
 * selects a preset corner in Settings.
 */

export type OverlayAnchorPresetId =
  | "top_left"
  | "top_center"
  | "top_right"
  | "bottom_left"
  | "bottom_right";

export interface CustomOverlayAnchor {
  /**
   * Normalized edge coordinate in [0.01, 0.99] relative to overlay bounds.
   * When `alignX === "right"`, `leftFraction` tracks the element's right edge
   * so wide cards expand inward instead of overflowing past the right border.
   * When `alignY === "bottom"`, `topFraction` tracks the element's bottom edge
   * so tall cards expand upward instead of overflowing past the bottom border.
   */
  readonly leftFraction: number;
  readonly topFraction: number;
  readonly alignX?: "left" | "right";
  readonly alignY?: "top" | "bottom";
}

export const CUSTOM_ANCHOR_STORAGE_PREFIX = "game_assistance.overlay_anchor.";

export function getOverlayAnchorStorageKey(gameSlug: string | null): string {
  const normalized = (gameSlug ?? "default").trim().toLowerCase() || "default";
  return `${CUSTOM_ANCHOR_STORAGE_PREFIX}${normalized}`;
}

function clampFraction(value: number): number {
  return Math.max(0.01, Math.min(0.99, value));
}

function normalizeAnchor(
  raw: Partial<CustomOverlayAnchor>,
): CustomOverlayAnchor | null {
  if (
    typeof raw.leftFraction !== "number" ||
    typeof raw.topFraction !== "number" ||
    !Number.isFinite(raw.leftFraction) ||
    !Number.isFinite(raw.topFraction)
  ) {
    return null;
  }
  const normalized: CustomOverlayAnchor = {
    leftFraction: clampFraction(raw.leftFraction),
    topFraction: clampFraction(raw.topFraction),
  };
  if (raw.alignX === "left" || raw.alignX === "right") {
    return raw.alignY === "top" || raw.alignY === "bottom"
      ? { ...normalized, alignX: raw.alignX, alignY: raw.alignY }
      : { ...normalized, alignX: raw.alignX };
  }
  if (raw.alignY === "top" || raw.alignY === "bottom") {
    return { ...normalized, alignY: raw.alignY };
  }
  return normalized;
}

export function loadCustomOverlayAnchor(
  gameSlug: string | null,
): CustomOverlayAnchor | null {
  try {
    const raw = globalThis.localStorage?.getItem(
      getOverlayAnchorStorageKey(gameSlug),
    );
    if (!raw) {
      return null;
    }
    return normalizeAnchor(JSON.parse(raw) as Partial<CustomOverlayAnchor>);
  } catch {
    // Ignore storage read errors.
  }
  return null;
}

export function saveCustomOverlayAnchor(
  gameSlug: string | null,
  anchor: CustomOverlayAnchor,
): void {
  try {
    const normalized = normalizeAnchor(anchor);
    if (!normalized) {
      return;
    }
    globalThis.localStorage?.setItem(
      getOverlayAnchorStorageKey(gameSlug),
      JSON.stringify(normalized),
    );
  } catch {
    // Ignore storage quota or access errors.
  }
}

export function clearCustomOverlayAnchor(gameSlug: string | null): void {
  try {
    globalThis.localStorage?.removeItem(getOverlayAnchorStorageKey(gameSlug));
  } catch {
    // Ignore storage errors.
  }
}

export const OVERLAY_ANCHOR_PRESETS: Record<
  OverlayAnchorPresetId,
  CustomOverlayAnchor | null
> = {
  top_left: null,
  top_center: {
    leftFraction: 0.39,
    topFraction: 0.02,
    alignX: "left",
    alignY: "top",
  },
  top_right: {
    leftFraction: 0.985,
    topFraction: 0.02,
    alignX: "right",
    alignY: "top",
  },
  bottom_left: {
    leftFraction: 0.015,
    topFraction: 0.96,
    alignX: "left",
    alignY: "bottom",
  },
  bottom_right: {
    leftFraction: 0.985,
    topFraction: 0.96,
    alignX: "right",
    alignY: "bottom",
  },
};

export function getOverlayAnchorForPreset(
  preset: OverlayAnchorPresetId,
): CustomOverlayAnchor | null {
  return OVERLAY_ANCHOR_PRESETS[preset] ?? null;
}

export function detectOverlayAnchorPreset(
  anchor: CustomOverlayAnchor | null,
): OverlayAnchorPresetId | "custom" {
  if (!anchor) {
    return "top_left";
  }
  for (const [presetId, presetAnchor] of Object.entries(
    OVERLAY_ANCHOR_PRESETS,
  ) as [OverlayAnchorPresetId, CustomOverlayAnchor | null][]) {
    if (!presetAnchor) {
      continue;
    }
    const alignXMatches =
      (anchor.alignX ?? "left") === (presetAnchor.alignX ?? "left");
    const alignYMatches =
      (anchor.alignY ?? "top") === (presetAnchor.alignY ?? "top");
    const leftClose = Math.abs(anchor.leftFraction - presetAnchor.leftFraction) <= 0.02;
    const topClose = Math.abs(anchor.topFraction - presetAnchor.topFraction) <= 0.02;
    if (alignXMatches && alignYMatches && leftClose && topClose) {
      return presetId;
    }
  }
  return "custom";
}

export function applyOverlayAnchorPreset(
  gameSlug: string | null,
  preset: OverlayAnchorPresetId,
): CustomOverlayAnchor | null {
  const target = getOverlayAnchorForPreset(preset);
  if (!target) {
    clearCustomOverlayAnchor(gameSlug);
    return null;
  }
  saveCustomOverlayAnchor(gameSlug, target);
  return target;
}

export function resolveOverlayAnchorStyle(
  anchor: CustomOverlayAnchor | null,
  opacity: number | undefined,
): { style: CSSProperties; alignRight: boolean; alignBottom: boolean } {
  if (!anchor) {
    return {
      style: {
        left: "16px",
        top: "16px",
        opacity,
      },
      alignRight: false,
      alignBottom: false,
    };
  }

  const alignRight = anchor.alignX === "right";
  const alignBottom = anchor.alignY === "bottom";
  const style: CSSProperties = { opacity };

  if (alignRight) {
    style.right = `${Math.round((1 - anchor.leftFraction) * 1000) / 10}%`;
  } else {
    style.left = `${Math.round(anchor.leftFraction * 1000) / 10}%`;
  }

  if (alignBottom) {
    style.bottom = `${Math.round((1 - anchor.topFraction) * 1000) / 10}%`;
  } else {
    style.top = `${Math.round(anchor.topFraction * 1000) / 10}%`;
  }

  return { style, alignRight, alignBottom };
}
