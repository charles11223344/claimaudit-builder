import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { translateExtraLocale } from "./translations";

export type Locale = "en" | "zh" | "fr" | "es";

export interface LocaleOption {
  code: Locale;
  shortLabel: string;
  nativeLabel: string;
  htmlLang: string;
}

export const SUPPORTED_LOCALES: readonly LocaleOption[] = [
  { code: "en", shortLabel: "EN", nativeLabel: "English", htmlLang: "en" },
  { code: "zh", shortLabel: "中文", nativeLabel: "中文", htmlLang: "zh-CN" },
  { code: "fr", shortLabel: "FR", nativeLabel: "Français", htmlLang: "fr" },
  { code: "es", shortLabel: "ES", nativeLabel: "Español", htmlLang: "es" },
] as const;

const LOCALE_STORAGE_KEY = "claimaudit_locale_v1";

function isLocale(value: string | null): value is Locale {
  return value === "en" || value === "zh" || value === "fr" || value === "es";
}

function loadInitialLocale(): Locale {
  try {
    const saved = window.localStorage.getItem(LOCALE_STORAGE_KEY);
    if (isLocale(saved)) return saved;
  } catch {
    // ignore private-mode storage errors
  }
  // English is always the default locale for first-time visitors
  return "en";
}

interface I18nContextValue {
  locale: Locale;
  isZh: boolean;
  setLocale: (next: Locale) => void;
  toggleLocale: () => void;
  t: (en: string, zh: string, fr?: string, es?: string) => string;
}

const I18nContext = createContext<I18nContextValue>({
  locale: "en",
  isZh: false,
  setLocale: () => {},
  toggleLocale: () => {},
  t: (en) => en,
});

export function I18nProvider({ children }: { children: ReactNode }) {
  const [locale, setLocaleState] = useState<Locale>(loadInitialLocale);

  const setLocale = useCallback((next: Locale) => {
    setLocaleState(next);
    try {
      window.localStorage.setItem(LOCALE_STORAGE_KEY, next);
    } catch {
      // ignore
    }
  }, []);

  const toggleLocale = useCallback(() => {
    const order: Locale[] = ["en", "zh", "fr", "es"];
    const next = order[(order.indexOf(locale) + 1) % order.length];
    setLocale(next);
  }, [locale, setLocale]);

  useEffect(() => {
    const meta = SUPPORTED_LOCALES.find((item) => item.code === locale);
    document.documentElement.lang = meta?.htmlLang ?? "en";
  }, [locale]);

  const t = useCallback(
    (en: string, zh: string, fr?: string, es?: string) => {
      if (locale === "en") return en;
      if (locale === "zh") return zh;
      if (locale === "fr") return fr ?? translateExtraLocale(en, "fr");
      return es ?? translateExtraLocale(en, "es");
    },
    [locale]
  );

  const value = useMemo<I18nContextValue>(
    () => ({ locale, isZh: locale === "zh", setLocale, toggleLocale, t }),
    [locale, setLocale, toggleLocale, t]
  );

  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>;
}

export function useI18n(): I18nContextValue {
  return useContext(I18nContext);
}
