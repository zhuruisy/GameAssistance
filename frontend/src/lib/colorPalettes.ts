export type ColorPaletteId =
  | "cyber_indigo"
  | "aurora_cyan"
  | "emerald_jade"
  | "amethyst_violet"
  | "rose_neon"
  | "amber_classic";

export interface ColorPaletteMeta {
  readonly id: ColorPaletteId;
  readonly nameKey:
    | "settings.general.palette.cyber_indigo.name"
    | "settings.general.palette.aurora_cyan.name"
    | "settings.general.palette.emerald_jade.name"
    | "settings.general.palette.amethyst_violet.name"
    | "settings.general.palette.rose_neon.name"
    | "settings.general.palette.amber_classic.name";
  readonly descKey:
    | "settings.general.palette.cyber_indigo.desc"
    | "settings.general.palette.aurora_cyan.desc"
    | "settings.general.palette.emerald_jade.desc"
    | "settings.general.palette.amethyst_violet.desc"
    | "settings.general.palette.rose_neon.desc"
    | "settings.general.palette.amber_classic.desc";
  readonly surfaceSwatch: string;
  readonly primarySwatch: string;
  readonly accentSwatch: string;
}

export const COLOR_PALETTE_STORAGE_KEY = "game_assistance.color_palette";
export const DEFAULT_COLOR_PALETTE: ColorPaletteId = "cyber_indigo";

export const COLOR_PALETTES: readonly ColorPaletteMeta[] = [
  {
    id: "cyber_indigo",
    nameKey: "settings.general.palette.cyber_indigo.name",
    descKey: "settings.general.palette.cyber_indigo.desc",
    surfaceSwatch: "oklch(0.165 0.024 274)",
    primarySwatch: "oklch(0.75 0.145 268)",
    accentSwatch: "oklch(0.78 0.125 215)",
  },
  {
    id: "aurora_cyan",
    nameKey: "settings.general.palette.aurora_cyan.name",
    descKey: "settings.general.palette.aurora_cyan.desc",
    surfaceSwatch: "oklch(0.16 0.024 225)",
    primarySwatch: "oklch(0.77 0.13 205)",
    accentSwatch: "oklch(0.78 0.13 172)",
  },
  {
    id: "emerald_jade",
    nameKey: "settings.general.palette.emerald_jade.name",
    descKey: "settings.general.palette.emerald_jade.desc",
    surfaceSwatch: "oklch(0.16 0.022 172)",
    primarySwatch: "oklch(0.76 0.15 158)",
    accentSwatch: "oklch(0.78 0.12 198)",
  },
  {
    id: "amethyst_violet",
    nameKey: "settings.general.palette.amethyst_violet.name",
    descKey: "settings.general.palette.amethyst_violet.desc",
    surfaceSwatch: "oklch(0.165 0.026 302)",
    primarySwatch: "oklch(0.76 0.155 298)",
    accentSwatch: "oklch(0.76 0.15 335)",
  },
  {
    id: "rose_neon",
    nameKey: "settings.general.palette.rose_neon.name",
    descKey: "settings.general.palette.rose_neon.desc",
    surfaceSwatch: "oklch(0.165 0.022 350)",
    primarySwatch: "oklch(0.75 0.165 10)",
    accentSwatch: "oklch(0.76 0.135 288)",
  },
  {
    id: "amber_classic",
    nameKey: "settings.general.palette.amber_classic.name",
    descKey: "settings.general.palette.amber_classic.desc",
    surfaceSwatch: "oklch(0.165 0.018 58)",
    primarySwatch: "oklch(0.78 0.145 72)",
    accentSwatch: "oklch(0.74 0.145 36)",
  },
];

const VALID_PALETTE_IDS = new Set<string>(
  COLOR_PALETTES.map((palette) => palette.id),
);

export function normalizeColorPalette(raw: unknown): ColorPaletteId {
  if (typeof raw === "string" && VALID_PALETTE_IDS.has(raw)) {
    return raw as ColorPaletteId;
  }
  return DEFAULT_COLOR_PALETTE;
}

export function loadSavedColorPalette(): ColorPaletteId {
  try {
    const raw = globalThis.localStorage?.getItem(COLOR_PALETTE_STORAGE_KEY);
    return normalizeColorPalette(raw);
  } catch {
    return DEFAULT_COLOR_PALETTE;
  }
}

export function applyColorPalette(
  paletteId: ColorPaletteId,
  options?: { persist?: boolean },
): ColorPaletteId {
  const normalized = normalizeColorPalette(paletteId);
  if (typeof document !== "undefined" && document.documentElement) {
    document.documentElement.dataset.palette = normalized;
  }
  if (options?.persist !== false) {
    try {
      globalThis.localStorage?.setItem(COLOR_PALETTE_STORAGE_KEY, normalized);
    } catch {
      // Ignore storage quota or private-mode restrictions.
    }
  }
  return normalized;
}
