import { invoke } from "@tauri-apps/api/core";
import { getCurrentWindow } from "@tauri-apps/api/window";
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

export function isTauriDesktopRuntime(
  targetWindow?: RuntimeWindowLike,
): boolean {
  return isTauriRuntimeWindow(targetWindow);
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

export async function fetchDesktopBackendStatus(
  targetWindow?: RuntimeWindowLike,
): Promise<BackendStatusSnapshot | null> {
  if (!isTauriDesktopRuntime(targetWindow)) {
    return null;
  }
  return invoke<BackendStatusSnapshot>("get_backend_status");
}
