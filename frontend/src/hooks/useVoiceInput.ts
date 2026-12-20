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

interface UseVoiceInputOptions {
  locale: Locale;
  onTranscript: (text: string) => void;
  onFinalTranscript?: (text: string) => void;
}

export function useVoiceInput({
  locale,
  onTranscript,
  onFinalTranscript,
}: UseVoiceInputOptions) {
  const [supported] = useState<boolean>(() => getSpeechCtor() !== null);
  const [listening, setListening] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const recognitionRef = useRef<SpeechRecognitionLike | null>(null);
  const onTranscriptRef = useRef(onTranscript);
  const onFinalRef = useRef(onFinalTranscript);

  useEffect(() => {
    onTranscriptRef.current = onTranscript;
    onFinalRef.current = onFinalTranscript;
  }, [onTranscript, onFinalTranscript]);

  const stop = useCallback(() => {
    try {
      recognitionRef.current?.stop();
    } catch {
      // ignore stop errors on idle recognition
    }
    setListening(false);
  }, []);

  const toggle = useCallback(
    (overrideLang?: string) => {
      setError(null);
      if (listening) {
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

      const rec = new Ctor();
      rec.continuous = false;
      rec.interimResults = true;
      rec.lang = overrideLang || localeToSpeechLang(locale);

      let latestText = "";
      rec.onresult = (event) => {
        let combined = "";
        for (let i = 0; i < event.results.length; i += 1) {
          combined += event.results[i][0]?.transcript ?? "";
        }
        latestText = combined.trim();
        if (latestText) {
          onTranscriptRef.current(latestText);
        }
        const last = event.results[event.results.length - 1];
        if (last?.isFinal && latestText && onFinalRef.current) {
          onFinalRef.current(latestText);
        }
      };

      rec.onerror = (event) => {
        const code = event?.error || "unknown";
        if (code === "not-allowed" || code === "service-not-allowed") {
          setError("Microphone permission was blocked. Allow mic access in your browser.");
        } else if (code !== "aborted" && code !== "no-speech") {
          setError(`Speech recognition error (${code}).`);
        }
        setListening(false);
      };

      rec.onend = () => {
        setListening(false);
      };

      recognitionRef.current = rec;
      try {
        rec.start();
        setListening(true);
      } catch {
        setError("Could not start microphone listening.");
        setListening(false);
      }
    },
    [listening, locale, stop]
  );

  useEffect(() => {
    return () => {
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
