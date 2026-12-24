import type { AppLanguage } from "../types/events";
import type { enMessages } from "./en";

export type { AppLanguage };

export const DEFAULT_APP_LANGUAGE: AppLanguage = "en";
export const APP_LANGUAGE_STORAGE_KEY = "game_assistance.app_language";

export type TranslationDictionary = typeof enMessages;
export type TranslationKey = keyof TranslationDictionary;
export type TranslationParams = Record<string, string | number>;
export type TranslateFn = (
  key: TranslationKey,
  params?: TranslationParams,
) => string;

export interface I18nContextValue {
  readonly language: AppLanguage;
  readonly t: TranslateFn;
  readonly setLanguage: (nextLanguage: AppLanguage) => void;
}
