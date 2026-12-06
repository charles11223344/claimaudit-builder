import { useState } from "react";
import { AlertCircle, Check, Copy, Loader2, Sparkles, X } from "lucide-react";
import type { CorrectedSummaryResponse } from "../types";

interface CorrectedSummaryModalProps {
  isOpen: boolean;
  isLoading: boolean;
  error: string | null;
  data: CorrectedSummaryResponse | null;
  onClose: () => void;
  onRetry: () => void;
}

export function CorrectedSummaryModal({
  isOpen,
  isLoading,
  error,
  data,
  onClose,
  onRetry,
}: CorrectedSummaryModalProps) {
  const [copied, setCopied] = useState(false);

  if (!isOpen) return null;

  const handleCopy = async () => {
    if (!data) return;
    try {
      await navigator.clipboard.writeText(data.corrected_summary);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      // ignore clipboard restrictions
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center apple-backdrop p-4"
      role="dialog"
      aria-modal="true"
      aria-labelledby="corrected-summary-title"
    >
      <div className="fixed inset-0" onClick={onClose} />
      <div className="relative z-10 w-full max-w-2xl rounded-[26px] bg-white apple-sheet-shadow overflow-hidden animate-apple-scale-in">
        <div className="flex items-center justify-between border-b border-black/[0.06] px-6 py-4">
          <div className="flex items-center gap-2.5">
            <span className="flex h-7 w-7 items-center justify-center rounded-full bg-[#34c759]/14 text-[#15803d]">
              <Sparkles className="h-3.5 w-3.5" />
            </span>
            <h2
              id="corrected-summary-title"
              className="text-[16px] font-semibold tracking-[-0.02em] text-[#1d1d1f]"
            >
              Verified Summary
            </h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="flex h-7 w-7 items-center justify-center rounded-full bg-black/[0.05] text-[#6e6e73] hover:bg-black/[0.09] hover:text-[#1d1d1f] transition-colors cursor-pointer"
            aria-label="Close"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>

        <div className="p-6 space-y-5 max-h-[75vh] overflow-y-auto">
          {isLoading && (
            <div className="flex items-center justify-center gap-2.5 py-12 text-[13px] text-[#6e6e73]">
              <Loader2 className="h-4 w-4 animate-spin text-[#1d1d1f]" />
              <span>Rewriting strictly from verified source evidence…</span>
            </div>
          )}

          {!isLoading && error && (
            <div className="rounded-2xl bg-[#ff3b30]/[0.07] border border-[#ff3b30]/15 p-4 text-[13px] text-[#b91c1c] space-y-3">
              <div className="flex items-start gap-2">
                <AlertCircle className="h-4 w-4 shrink-0 mt-0.5" />
                <span>{error}</span>
              </div>
              <button
                type="button"
                onClick={onRetry}
                className="rounded-full bg-[#1d1d1f] px-4 py-1.5 text-xs font-medium text-white hover:bg-[#2c2c2e] active:scale-[0.98] transition-all cursor-pointer"
              >
                Try again
              </button>
            </div>
          )}

          {!isLoading && !error && data && (
            <>
              {/* Metric Pills */}
              <div className="flex flex-wrap items-center gap-2 text-[12px]">
                {data.contradictions_fixed > 0 && (
                  <span className="rounded-full bg-[#34c759]/12 px-3 py-1 font-medium text-[#15803d] tabular-nums">
                    {data.contradictions_fixed} fixed
                  </span>
                )}
                {data.unsupported_removed > 0 && (
                  <span className="rounded-full bg-[#ff3b30]/10 px-3 py-1 font-medium text-[#c81e1e] tabular-nums">
                    {data.unsupported_removed} unsupported removed
                  </span>
                )}
                {data.omissions_added > 0 && (
                  <span className="rounded-full bg-[#af52de]/12 px-3 py-1 font-medium text-[#7e22ce] tabular-nums">
                    {data.omissions_added} omitted risk{data.omissions_added === 1 ? "" : "s"} added
                  </span>
                )}
              </div>

              {/* Clean Corrected Brief */}
              <div className="rounded-[20px] bg-[#f5f5f7] border border-black/[0.04] p-5 space-y-4">
                <p className="text-[14.5px] leading-[1.62] tracking-[-0.006em] text-[#1d1d1f]">
                  {data.corrected_summary}
                </p>
                <div className="flex justify-end">
                  <button
                    type="button"
                    onClick={() => void handleCopy()}
                    className="inline-flex items-center gap-1.5 rounded-full bg-[#1d1d1f] px-4 py-2 text-[12.5px] font-medium text-white hover:bg-[#2c2c2e] active:scale-[0.975] transition-all cursor-pointer shadow-xs"
                  >
                    {copied ? (
                      <>
                        <Check className="h-3.5 w-3.5 text-[#34c759]" />
                        <span>Copied</span>
                      </>
                    ) : (
                      <>
                        <Copy className="h-3.5 w-3.5" />
                        <span>Copy verified brief</span>
                      </>
                    )}
                  </button>
                </div>
              </div>

              {/* Changes Applied */}
              {data.changes_applied.length > 0 && (
                <div className="space-y-2.5">
                  <div className="text-[12px] font-semibold tracking-[-0.01em] text-[#6e6e73]">
                    Changes applied
                  </div>
                  <ul className="space-y-1.5 text-[12.5px] leading-relaxed text-[#424245] list-disc pl-4">
                    {data.changes_applied.map((item, idx) => (
                      <li key={idx}>{item}</li>
                    ))}
                  </ul>
                </div>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
}
