/**
 * Stationary per-game manual anchor persistence for the Smart Overlay HUD.
 *
 * Dynamic auto-dodging (cursor avoidance & annotation avoidance) was removed
 * in Step 21e because moving cards mid-match caused visual flicker. By default
 * the HUD remains anchored at a fixed top-left offset (`left-4 top-4`) unless
 * the user unlocks interactive mode (`Alt+Shift+O`) and drags it elsewhere.
 */

export interface CustomOverlayAnchor {
  /** Normalized top-left anchor in [0.01, 0.88] relative to overlay bounds. */
  readonly leftFraction: number;
  readonly topFraction: number;
}

const CUSTOM_ANCHOR_STORAGE_PREFIX = "game_assistance.overlay_anchor.";

function getStorageKey(gameSlug: string | null): string {
  const normalized = (gameSlug ?? "default").trim().toLowerCase() || "default";
  return `${CUSTOM_ANCHOR_STORAGE_PREFIX}${normalized}`;
}

export function loadCustomOverlayAnchor(
  gameSlug: string | null,
): CustomOverlayAnchor | null {
  try {
    const raw = globalThis.localStorage?.getItem(getStorageKey(gameSlug));
    if (!raw) {
      return null;
    }
    const parsed = JSON.parse(raw) as Partial<CustomOverlayAnchor>;
    if (
      typeof parsed.leftFraction === "number" &&
      typeof parsed.topFraction === "number" &&
      Number.isFinite(parsed.leftFraction) &&
      Number.isFinite(parsed.topFraction)
    ) {
      return {
        leftFraction: Math.max(0.01, Math.min(0.88, parsed.leftFraction)),
        topFraction: Math.max(0.01, Math.min(0.88, parsed.topFraction)),
      };
    }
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
    const clamped: CustomOverlayAnchor = {
      leftFraction: Math.max(0.01, Math.min(0.88, anchor.leftFraction)),
      topFraction: Math.max(0.01, Math.min(0.88, anchor.topFraction)),
    };
    globalThis.localStorage?.setItem(
      getStorageKey(gameSlug),
      JSON.stringify(clamped),
    );
  } catch {
    // Ignore storage quota or access errors.
  }
}

export function clearCustomOverlayAnchor(gameSlug: string | null): void {
  try {
    globalThis.localStorage?.removeItem(getStorageKey(gameSlug));
  } catch {
    // Ignore storage errors.
  }
}
