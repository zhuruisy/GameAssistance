import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { enMessages } from "./en";
import {
  APP_LANGUAGE_STORAGE_KEY,
  DEFAULT_APP_LANGUAGE,
  type AppLanguage,
  type I18nContextValue,
  type TranslateFn,
  type TranslationKey,
  type TranslationParams,
} from "./types";
import { zhCNMessages } from "./zhCN";

export const TRANSLATION_DICTIONARIES: Record<
  AppLanguage,
  Record<TranslationKey, string>
> = {
  en: enMessages,
  "zh-CN": zhCNMessages,
};

export function isSupportedAppLanguage(value: unknown): value is AppLanguage {
  return value === "en" || value === "zh-CN";
}

export function loadSavedAppLanguage(): AppLanguage {
  try {
    const raw = globalThis.localStorage?.getItem(APP_LANGUAGE_STORAGE_KEY);
    if (isSupportedAppLanguage(raw)) {
      return raw;
    }
  } catch {
    // Ignore storage access errors in private/restricted environments.
  }
  return DEFAULT_APP_LANGUAGE;
}

export function saveAppLanguagePreference(language: AppLanguage): void {
  try {
    globalThis.localStorage?.setItem(APP_LANGUAGE_STORAGE_KEY, language);
  } catch {
    // Ignore storage quota or restricted-mode errors.
  }
}

export function interpolateMessage(
  template: string,
  params?: TranslationParams,
): string {
  if (!params) {
    return template;
  }
  return template.replace(/\{([a-zA-Z0-9_]+)\}/g, (match, token: string) => {
    if (Object.prototype.hasOwnProperty.call(params, token)) {
      return String(params[token]);
    }
    return match;
  });
}

export function translateMessage(
  language: AppLanguage,
  key: TranslationKey,
  params?: TranslationParams,
): string {
  const dictionary =
    TRANSLATION_DICTIONARIES[language] ?? TRANSLATION_DICTIONARIES.en;
  const template = dictionary[key] ?? enMessages[key] ?? key;
  return interpolateMessage(template, params);
}

export function createTranslator(language: AppLanguage): TranslateFn {
  return (key, params) => translateMessage(language, key, params);
}

const DEFAULT_CONTEXT_VALUE: I18nContextValue = {
  language: DEFAULT_APP_LANGUAGE,
  t: createTranslator(DEFAULT_APP_LANGUAGE),
  setLanguage: () => {},
};

const I18nContext = createContext<I18nContextValue>(DEFAULT_CONTEXT_VALUE);

export interface I18nProviderProps {
  initialLanguage?: AppLanguage;
  syncedLanguage?: AppLanguage | null;
  onLanguageChange?: (nextLanguage: AppLanguage) => void;
  children: ReactNode;
}

export function I18nProvider({
  initialLanguage,
  syncedLanguage = null,
  onLanguageChange,
  children,
}: I18nProviderProps) {
  const [language, setLanguageState] = useState<AppLanguage>(
    () => initialLanguage ?? loadSavedAppLanguage(),
  );

  // Sync with backend settings snapshot whenever settings load or broadcast via SSE.
  useEffect(() => {
    if (isSupportedAppLanguage(syncedLanguage)) {
      setLanguageState(syncedLanguage);
      saveAppLanguagePreference(syncedLanguage);
    }
  }, [syncedLanguage]);

  // Synchronize <html lang> and document title for assistive tech and browser tabs.
  useEffect(() => {
    if (typeof document !== "undefined") {
      document.documentElement.lang = language;
      document.title = translateMessage(language, "app.documentTitle");
    }
  }, [language]);

  const setLanguage = useCallback(
    (nextLanguage: AppLanguage) => {
      if (!isSupportedAppLanguage(nextLanguage)) {
        return;
      }
      setLanguageState(nextLanguage);
      saveAppLanguagePreference(nextLanguage);
      onLanguageChange?.(nextLanguage);
    },
    [onLanguageChange],
  );

  const value = useMemo<I18nContextValue>(
    () => ({
      language,
      t: createTranslator(language),
      setLanguage,
    }),
    [language, setLanguage],
  );

  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>;
}

export function useI18n(): I18nContextValue {
  return useContext(I18nContext);
}
