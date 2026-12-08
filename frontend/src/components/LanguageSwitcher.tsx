import { useEffect, useRef, useState } from "react";
import { Check, ChevronDown, Globe } from "lucide-react";
import { SUPPORTED_LOCALES, useI18n, type Locale } from "../i18n";

export function LanguageSwitcher() {
  const { locale, setLocale, t } = useI18n();
  const [open, setOpen] = useState(false);
  const containerRef = useRef<HTMLDivElement | null>(null);

  const active =
    SUPPORTED_LOCALES.find((opt) => opt.code === locale) ?? SUPPORTED_LOCALES[0];

  useEffect(() => {
    if (!open) return;

    const handlePointerDown = (event: MouseEvent) => {
      if (
        containerRef.current &&
        !containerRef.current.contains(event.target as Node)
      ) {
        setOpen(false);
      }
    };

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setOpen(false);
      }
    };

    document.addEventListener("mousedown", handlePointerDown);
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("mousedown", handlePointerDown);
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, [open]);

  const handleSelect = (code: Locale) => {
    setLocale(code);
    setOpen(false);
  };

  return (
    <div ref={containerRef} className="relative">
      <button
        type="button"
        onClick={() => setOpen((prev) => !prev)}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-label={t("Switch interface language", "切换界面语言")}
        title={t("Switch interface language", "切换界面语言")}
        className="inline-flex items-center gap-1 rounded-full border border-black/[0.08] bg-white/80 px-2.5 py-1.5 text-[11.5px] font-medium text-[#424245] hover:bg-white hover:text-[#1d1d1f] active:scale-[0.97] transition-all cursor-pointer"
      >
        <Globe className="h-3 w-3 text-[#6e6e73]" aria-hidden="true" />
        <span>{active.shortLabel}</span>
        <ChevronDown
          className={`h-3 w-3 text-[#86868b] transition-transform duration-150 ${
            open ? "rotate-180" : ""
          }`}
          aria-hidden="true"
        />
      </button>

      {open && (
        <div
          role="listbox"
          aria-label={t("Language", "语言")}
          className="absolute right-0 mt-1.5 w-36 rounded-[16px] border border-black/[0.08] bg-white/95 backdrop-blur-xl p-1 shadow-[0_12px_32px_-8px_rgba(0,0,0,0.16),0_2px_6px_rgba(0,0,0,0.06)] z-50 animate-apple-scale-in"
        >
          {SUPPORTED_LOCALES.map((opt) => {
            const selected = opt.code === locale;
            return (
              <button
                key={opt.code}
                type="button"
                role="option"
                aria-selected={selected}
                onClick={() => handleSelect(opt.code)}
                className={`flex w-full items-center justify-between gap-2 rounded-[11px] px-2.5 py-1.5 text-left text-[12.5px] transition-colors cursor-pointer ${
                  selected
                    ? "bg-black/[0.055] font-semibold text-[#1d1d1f]"
                    : "text-[#424245] hover:bg-black/[0.04] hover:text-[#1d1d1f]"
                }`}
              >
                <span>{opt.nativeLabel}</span>
                {selected ? (
                  <Check
                    className="h-3.5 w-3.5 text-[#0071e3] shrink-0"
                    strokeWidth={2.4}
                    aria-hidden="true"
                  />
                ) : (
                  <span className="text-[10px] font-mono uppercase text-[#aeaeb2]">
                    {opt.code}
                  </span>
                )}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}
