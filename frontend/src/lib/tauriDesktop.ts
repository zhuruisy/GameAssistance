import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { getCurrentWindow, LogicalSize } from "@tauri-apps/api/window";
import type { VoiceTriggerMode } from "../types/events";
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

export type ShortcutActionId =
  | "push_to_talk"
  | "cancel"
  | "mute"
  | "toggle_pause"
  | "toggle_overlay_interactive";

export type ShortcutRegistrationState =
  | "registered"
  | "disabled"
  | "conflict"
  | "invalid";

export interface CapturableWindowInfo {
  readonly hwnd: number;
  readonly title: string;
  readonly process_name: string | null;
  readonly process_id: number;
  readonly width: number;
  readonly height: number;
  readonly is_minimized: boolean;
  readonly is_likely_utility: boolean;
}

export type WindowThumbnailStatus =
  | "ok"
  | "minimized"
  | "unavailable"
  | "blank_frame";

export interface WindowThumbnailResult {
  readonly hwnd: number;
  readonly status: WindowThumbnailStatus;
  readonly data_url: string | null;
  readonly width: number;
  readonly height: number;
}

export interface ShortcutSyncRequestPayload {
  readonly shortcut_ptt: string | null;
  readonly shortcut_cancel: string | null;
  readonly shortcut_mute: string | null;
  readonly shortcut_pause: string | null;
  readonly shortcut_overlay_toggle?: string | null;
  readonly voice_trigger_mode: VoiceTriggerMode;
}

export interface ShortcutRegistrationStatusPayload {
  readonly action: ShortcutActionId;
  readonly shortcut: string | null;
  readonly state: ShortcutRegistrationState;
  readonly detail: string | null;
}

export interface OverlaySyncRequestPayload {
  readonly active: boolean;
  readonly enabled: boolean;
  readonly target_hwnd: number | null;
  readonly target_title: string | null;
}

export interface OverlayWindowRectPayload {
  readonly left: number;
  readonly top: number;
  readonly width: number;
  readonly height: number;
}

export interface OverlayRuntimeSnapshotPayload {
  readonly active: boolean;
  readonly enabled: boolean;
  readonly resolved_target_hwnd: number | null;
  readonly overlay_visible: boolean;
  readonly interactive?: boolean;
  readonly target_rect: OverlayWindowRectPayload | null;
  readonly cursor_normalized: readonly [number, number] | null;
}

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

export function isOverlayWindowUrl(search?: string): boolean {
  const rawSearch = search ?? globalThis.location?.search ?? "";
  return new URLSearchParams(rawSearch).get("window") === "overlay";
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

export async function syncDesktopGlobalShortcuts(
  request: ShortcutSyncRequestPayload,
  targetWindow?: RuntimeWindowLike,
): Promise<ShortcutRegistrationStatusPayload[]> {
  if (!isTauriDesktopRuntime(targetWindow)) {
    return [];
  }
  return invoke<ShortcutRegistrationStatusPayload[]>("sync_global_shortcuts", {
    request,
  });
}

export async function fetchDesktopShortcutStatuses(
  targetWindow?: RuntimeWindowLike,
): Promise<ShortcutRegistrationStatusPayload[]> {
  if (!isTauriDesktopRuntime(targetWindow)) {
    return [];
  }
  return invoke<ShortcutRegistrationStatusPayload[]>(
    "get_global_shortcut_statuses",
  );
}

export async function setDesktopShortcutsSuspended(
  suspended: boolean,
  targetWindow?: RuntimeWindowLike,
): Promise<boolean> {
  if (!isTauriDesktopRuntime(targetWindow)) {
    return false;
  }
  await invoke<void>("set_global_shortcuts_suspended", { suspended });
  return true;
}

export async function listDesktopCapturableWindows(
  targetWindow?: RuntimeWindowLike,
): Promise<CapturableWindowInfo[]> {
  if (!isTauriDesktopRuntime(targetWindow)) {
    return [];
  }
  return invoke<CapturableWindowInfo[]>("list_capturable_windows");
}

export async function captureDesktopWindowThumbnail(
  hwnd: number,
  maxWidth = 360,
  targetWindow?: RuntimeWindowLike,
): Promise<WindowThumbnailResult> {
  if (!isTauriDesktopRuntime(targetWindow)) {
    return {
      hwnd,
      status: "unavailable",
      data_url: null,
      width: 0,
      height: 0,
    };
  }
  return invoke<WindowThumbnailResult>("capture_window_thumbnail", {
    hwnd,
    maxWidth,
  });
}

export async function syncDesktopOverlayTarget(
  request: OverlaySyncRequestPayload,
  targetWindow?: RuntimeWindowLike,
): Promise<OverlayRuntimeSnapshotPayload | null> {
  if (!isTauriDesktopRuntime(targetWindow)) {
    return null;
  }
  return invoke<OverlayRuntimeSnapshotPayload>("sync_overlay_target", {
    request,
  });
}

export async function fetchDesktopOverlayStatus(
  targetWindow?: RuntimeWindowLike,
): Promise<OverlayRuntimeSnapshotPayload | null> {
  if (!isTauriDesktopRuntime(targetWindow)) {
    return null;
  }
  return invoke<OverlayRuntimeSnapshotPayload>("get_overlay_status");
}

export async function setDesktopOverlayInteractive(
  interactive: boolean | null,
  targetWindow?: RuntimeWindowLike,
): Promise<OverlayRuntimeSnapshotPayload | null> {
  if (!isTauriDesktopRuntime(targetWindow)) {
    return null;
  }
  return invoke<OverlayRuntimeSnapshotPayload>("set_overlay_interactive", {
    interactive,
  });
}

export async function subscribeDesktopOverlayInteractive(
  listener: (snapshot: OverlayRuntimeSnapshotPayload) => void,
  targetWindow?: RuntimeWindowLike,
): Promise<() => void> {
  if (!isTauriDesktopRuntime(targetWindow)) {
    return () => {};
  }
  return listen<OverlayRuntimeSnapshotPayload>(
    "overlay-interactive-changed",
    (event) => {
      if (event.payload) {
        listener(event.payload);
      }
    },
  );
}
