import type { ShortcutActionId } from "../../../lib/tauriDesktop";

export type ShortcutFieldKey =
  | "shortcut_ptt"
  | "shortcut_cancel"
  | "shortcut_mute"
  | "shortcut_pause"
  | "shortcut_overlay_toggle";

export interface ShortcutRowDefinition {
  readonly field: ShortcutFieldKey;
  readonly action: ShortcutActionId;
  readonly label: string;
  readonly description: string;
  readonly defaultValue: string;
}

export const SHORTCUT_VOICE_RESET_FIELDS = [
  "shortcut_ptt",
  "shortcut_cancel",
  "shortcut_mute",
  "shortcut_pause",
  "shortcut_overlay_toggle",
  "voice_trigger_mode",
  "voice_in_game_mode",
  "voice_input_device",
  "voice_stt_provider",
  "voice_stt_model",
  "voice_cue_enabled",
];

const MODIFIER_CODES = new Set([
  "ControlLeft",
  "ControlRight",
  "AltLeft",
  "AltRight",
  "ShiftLeft",
  "ShiftRight",
  "MetaLeft",
  "MetaRight",
]);

const SPECIAL_CODE_MAP: Record<string, string> = {
  Space: "Space",
  Backquote: "Backquote",
  Minus: "Minus",
  Equal: "Equal",
  BracketLeft: "BracketLeft",
  BracketRight: "BracketRight",
  Backslash: "Backslash",
  Semicolon: "Semicolon",
  Quote: "Quote",
  Comma: "Comma",
  Period: "Period",
  Slash: "Slash",
  Tab: "Tab",
  Pause: "Pause",
  Insert: "Insert",
  Delete: "Delete",
  Home: "Home",
  End: "End",
  PageUp: "PageUp",
  PageDown: "PageDown",
  ArrowUp: "ArrowUp",
  ArrowDown: "ArrowDown",
  ArrowLeft: "ArrowLeft",
  ArrowRight: "ArrowRight",
  CapsLock: "CapsLock",
  ScrollLock: "ScrollLock",
};

/**
 * Normalize a browser KeyboardEvent into a Tauri / global-hotkey shortcut string
 * (e.g. "F8", "Alt+Shift+X", "Ctrl+Space"). Returns null for standalone modifiers
 * or unsupported keys.
 */
export function formatKeyboardEventToShortcut(
  keyboardEvent: globalThis.KeyboardEvent,
): string | null {
  const code = keyboardEvent.code;
  if (!code || MODIFIER_CODES.has(code)) {
    return null;
  }

  let primaryKey: string | null = null;
  if (/^F([1-9]|1[0-9]|2[0-4])$/.test(code)) {
    primaryKey = code;
  } else if (/^Key[A-Z]$/.test(code)) {
    primaryKey = code.slice(3);
  } else if (/^Digit[0-9]$/.test(code)) {
    primaryKey = code.slice(5);
  } else if (/^Numpad[0-9]$/.test(code)) {
    primaryKey = code;
  } else if (code in SPECIAL_CODE_MAP) {
    primaryKey = SPECIAL_CODE_MAP[code];
  }

  if (!primaryKey) {
    return null;
  }

  const modifiers: string[] = [];
  if (keyboardEvent.ctrlKey) {
    modifiers.push("Ctrl");
  }
  if (keyboardEvent.altKey) {
    modifiers.push("Alt");
  }
  if (keyboardEvent.shiftKey) {
    modifiers.push("Shift");
  }
  if (keyboardEvent.metaKey) {
    modifiers.push("Super");
  }

  return modifiers.length > 0
    ? `${modifiers.join("+")}+${primaryKey}`
    : primaryKey;
}
