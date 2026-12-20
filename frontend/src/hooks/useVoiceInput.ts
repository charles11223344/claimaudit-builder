import { useCallback, useEffect, useRef, useState } from "react";
import type { Locale } from "../i18n";

export interface SpeechLanguageOption {
  code: string;
  shortLabel: string;
  label: string;
}

export const SPEECH_LANGUAGE_OPTIONS: readonly SpeechLanguageOption[] = [
  { code: "zh-CN", shortLabel: "中文", label: "中文 (普通话)" },
  { code: "en-US", shortLabel: "EN", label: "English (US)" },
  { code: "zh-TW", shortLabel: "繁中", label: "中文 (繁體)" },
  { code: "ja-JP", shortLabel: "日本語", label: "日本語" },
  { code: "ko-KR", shortLabel: "한국어", label: "한국어" },
  { code: "fr-FR", shortLabel: "FR", label: "Français" },
  { code: "es-ES", shortLabel: "ES", label: "Español" },
  { code: "de-DE", shortLabel: "DE", label: "Deutsch" },
  { code: "pt-BR", shortLabel: "PT", label: "Português" },
  { code: "it-IT", shortLabel: "IT", label: "Italiano" },
] as const;

const SPEECH_LANG_STORAGE_KEY = "claimaudit_speech_lang_v1";

interface SpeechRecognitionAlternativeLike {
  transcript: string;
}

interface SpeechRecognitionResultLike {
  isFinal: boolean;
  0: SpeechRecognitionAlternativeLike;
}

interface SpeechRecognitionEventLike {
  results: ArrayLike<SpeechRecognitionResultLike>;
}

interface SpeechRecognitionErrorEventLike {
  error?: string;
}

interface SpeechRecognitionLike {
  continuous: boolean;
  interimResults: boolean;
  lang: string;
  onresult: ((event: SpeechRecognitionEventLike) => void) | null;
  onerror: ((event: SpeechRecognitionErrorEventLike) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
  abort: () => void;
}

type SpeechRecognitionCtor = new () => SpeechRecognitionLike;

function getSpeechCtor(): SpeechRecognitionCtor | null {
  if (typeof window === "undefined") return null;
  const win = window as unknown as {
    SpeechRecognition?: SpeechRecognitionCtor;
    webkitSpeechRecognition?: SpeechRecognitionCtor;
  };
  return win.SpeechRecognition ?? win.webkitSpeechRecognition ?? null;
}

export function localeToSpeechLang(locale: Locale): string {
  if (locale === "zh") return "zh-CN";
  if (locale === "fr") return "fr-FR";
  if (locale === "es") return "es-ES";
  return "en-US";
}

function matchSupportedSpeechLang(raw: string | null | undefined): string | null {
  if (!raw) return null;
  const norm = raw.trim().toLowerCase();
  if (!norm) return null;
  const exact = SPEECH_LANGUAGE_OPTIONS.find((opt) => opt.code.toLowerCase() === norm);
  if (exact) return exact.code;
  const base = norm.split(/[-_]/)[0];
  if (base === "zh") {
    return norm.includes("hant") || norm.includes("tw") || norm.includes("hk") ? "zh-TW" : "zh-CN";
  }
  const byBase = SPEECH_LANGUAGE_OPTIONS.find((opt) => opt.code.toLowerCase().startsWith(`${base}-`));
  return byBase ? byBase.code : null;
}

export function resolveInitialSpeechLang(locale: Locale): string {
  if (typeof window !== "undefined") {
    try {
      const saved = matchSupportedSpeechLang(window.localStorage.getItem(SPEECH_LANG_STORAGE_KEY));
      if (saved) return saved;
    } catch {
      // ignore storage access issues
    }
    if (locale === "en") {
      const browserLang =
        matchSupportedSpeechLang(window.navigator?.languages?.[0]) ??
        matchSupportedSpeechLang(window.navigator?.language);
      if (browserLang) return browserLang;
    }
  }
  return localeToSpeechLang(locale);
}

function joinSegments(prefix: string, sessionParts: string[]): string {
  const parts: string[] = [];
  const trimmedPrefix = prefix.trim();
  if (trimmedPrefix) parts.push(trimmedPrefix);
  for (const raw of sessionParts) {
    const clean = raw.trim();
    if (clean) parts.push(clean);
  }
  return parts.join(" ");
}

interface UseVoiceInputOptions {
  locale: Locale;
  onTranscript: (text: string) => void;
}

interface ToggleVoiceOptions {
  initialText?: string;
  overrideLang?: string;
}

export function useVoiceInput({ locale, onTranscript }: UseVoiceInputOptions) {
  const [supported] = useState<boolean>(() => getSpeechCtor() !== null);
  const [listening, setListening] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [speechLang, setSpeechLangState] = useState<string>(() => resolveInitialSpeechLang(locale));
  const recognitionRef = useRef<SpeechRecognitionLike | null>(null);
  const listeningRef = useRef<boolean>(false);
  const onTranscriptRef = useRef(onTranscript);
  const prevLocaleRef = useRef<Locale>(locale);
  const userPinnedSpeechLangRef = useRef<boolean>(false);

  useEffect(() => {
    onTranscriptRef.current = onTranscript;
  }, [onTranscript]);

  // Sync speech recognition language when user switches the top-right UI locale,
  // unless they explicitly picked an independent speech language for the mic.
  useEffect(() => {
    if (prevLocaleRef.current !== locale) {
      prevLocaleRef.current = locale;
      if (!userPinnedSpeechLangRef.current) {
        setSpeechLangState(localeToSpeechLang(locale));
      }
    }
  }, [locale]);

  const setSpeechLang = useCallback((nextCode: string) => {
    const matched = matchSupportedSpeechLang(nextCode) || nextCode;
    userPinnedSpeechLangRef.current = true;
    setSpeechLangState(matched);
    try {
      window.localStorage.setItem(SPEECH_LANG_STORAGE_KEY, matched);
    } catch {
      // ignore storage access issues
    }
  }, []);

  const stop = useCallback(() => {
    listeningRef.current = false;
    setListening(false);
    try {
      recognitionRef.current?.stop();
    } catch {
      // ignore stop errors on idle recognition
    }
  }, []);

  const toggle = useCallback(
    (options?: ToggleVoiceOptions | string) => {
      setError(null);
      if (listeningRef.current) {
        stop();
        return;
      }

      const Ctor = getSpeechCtor();
      if (!Ctor) {
        setError("Voice input requires Chrome, Edge, or Safari.");
        return;
      }

      try {
        recognitionRef.current?.abort();
      } catch {
        // ignore abort errors
      }

      const normalized =
        typeof options === "string"
          ? { overrideLang: options, initialText: "" }
          : (options ?? {});
      const basePrefix = (normalized.initialText ?? "").trim();

      const rec = new Ctor();
      // Keep listening across pauses so users can finish multi-clause claims before searching.
      rec.continuous = true;
      rec.interimResults = true;
      rec.lang = normalized.overrideLang || speechLang || localeToSpeechLang(locale);

      rec.onresult = (event) => {
        const parts: string[] = [];
        for (let i = 0; i < event.results.length; i += 1) {
          parts.push(event.results[i][0]?.transcript ?? "");
        }
        const combined = joinSegments(basePrefix, parts);
        if (combined) {
          onTranscriptRef.current(combined);
        }
      };

      rec.onerror = (event) => {
        const code = event?.error || "unknown";
        if (code === "not-allowed" || code === "service-not-allowed") {
          setError("Microphone permission was blocked. Allow mic access in your browser.");
        } else if (code === "language-not-supported") {
          setError("Selected speech language is not supported by this browser.");
        } else if (code !== "aborted" && code !== "no-speech") {
          setError(`Speech recognition error (${code}).`);
        }
        listeningRef.current = false;
        setListening(false);
      };

      rec.onend = () => {
        listeningRef.current = false;
        setListening(false);
      };

      recognitionRef.current = rec;
      try {
        listeningRef.current = true;
        setListening(true);
        rec.start();
      } catch {
        listeningRef.current = false;
        setListening(false);
        setError("Could not start microphone listening.");
      }
    },
    [locale, speechLang, stop]
  );

  useEffect(() => {
    return () => {
      listeningRef.current = false;
      try {
        recognitionRef.current?.abort();
      } catch {
        // ignore unmount cleanup errors
      }
    };
  }, []);

  return {
    supported,
    listening,
    speechLang,
    setSpeechLang,
    error,
    clearError: () => setError(null),
    toggle,
    stop,
  };
}
