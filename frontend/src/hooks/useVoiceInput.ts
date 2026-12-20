import { useCallback, useEffect, useRef, useState } from "react";
import type { Locale } from "../i18n";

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
  const recognitionRef = useRef<SpeechRecognitionLike | null>(null);
  const listeningRef = useRef<boolean>(false);
  const onTranscriptRef = useRef(onTranscript);

  useEffect(() => {
    onTranscriptRef.current = onTranscript;
  }, [onTranscript]);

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
      rec.lang = normalized.overrideLang || localeToSpeechLang(locale);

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
    [locale, stop]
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
    error,
    clearError: () => setError(null),
    toggle,
    stop,
  };
}
