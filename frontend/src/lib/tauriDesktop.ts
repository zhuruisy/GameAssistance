import { invoke } from "@tauri-apps/api/core";
import { getCurrentWindow, LogicalSize } from "@tauri-apps/api/window";
import { isTauriRuntimeWindow, type RuntimeWindowLike } from "./apiClient";

export type BackendLifecycleMode =
  | "starting"
  | "reused"
  | "managed"
  | "failed";

export interface BackendStatusSnapshot {
  readonly mode: BackendLifecycleMode;
  readonly base_url: string;
  readonly managed_by_tauri: boolean;
  readonly detail: string | null;
}

export type DesktopWindowLayoutMode = "standard" | "compact";

export const DESKTOP_LAYOUT_MODE_STORAGE_KEY =
  "game_assistance.desktop_layout_mode";

export const DESKTOP_WINDOW_LAYOUT_SIZES: Record<
  DesktopWindowLayoutMode,
  { readonly width: number; readonly height: number }
> = {
  standard: { width: 1080, height: 720 },
  compact: { width: 420, height: 780 },
};

export function isTauriDesktopRuntime(
  targetWindow?: RuntimeWindowLike,
): boolean {
  return isTauriRuntimeWindow(targetWindow);
}

export function loadSavedDesktopLayoutMode(): DesktopWindowLayoutMode {
  try {
    const raw = globalThis.localStorage?.getItem(DESKTOP_LAYOUT_MODE_STORAGE_KEY);
    if (raw === "compact" || raw === "standard") {
      return raw;
    }
  } catch {
    // Ignore storage access restrictions.
  }
  return "standard";
}

export function saveDesktopLayoutMode(mode: DesktopWindowLayoutMode): void {
  try {
    globalThis.localStorage?.setItem(DESKTOP_LAYOUT_MODE_STORAGE_KEY, mode);
  } catch {
    // Ignore storage quota or private-mode errors.
  }
}

export async function readWindowAlwaysOnTop(
  targetWindow?: RuntimeWindowLike,
): Promise<boolean> {
  if (!isTauriDesktopRuntime(targetWindow)) {
    return false;
  }
  return getCurrentWindow().isAlwaysOnTop();
}

export async function setWindowAlwaysOnTop(
  alwaysOnTop: boolean,
  targetWindow?: RuntimeWindowLike,
): Promise<boolean> {
  if (!isTauriDesktopRuntime(targetWindow)) {
    return false;
  }
  await getCurrentWindow().setAlwaysOnTop(alwaysOnTop);
  return alwaysOnTop;
}

export async function applyDesktopWindowLayoutMode(
  mode: DesktopWindowLayoutMode,
  targetWindow?: RuntimeWindowLike,
): Promise<boolean> {
  saveDesktopLayoutMode(mode);
  if (!isTauriDesktopRuntime(targetWindow)) {
    return false;
  }
  const dimensions = DESKTOP_WINDOW_LAYOUT_SIZES[mode];
  await getCurrentWindow().setSize(
    new LogicalSize(dimensions.width, dimensions.height),
  );
  return true;
}

export async function fetchDesktopBackendStatus(
  targetWindow?: RuntimeWindowLike,
): Promise<BackendStatusSnapshot | null> {
  if (!isTauriDesktopRuntime(targetWindow)) {
    return null;
  }
  return invoke<BackendStatusSnapshot>("get_backend_status");
}
