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
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/35 p-4"
      role="dialog"
      aria-modal="true"
      aria-labelledby="corrected-summary-title"
    >
      <div className="fixed inset-0" onClick={onClose} />
      <div className="relative z-10 w-full max-w-2xl rounded-2xl border border-slate-200 bg-white shadow-xl overflow-hidden">
        <div className="flex items-center justify-between border-b border-slate-200 px-6 py-4">
          <div className="flex items-center gap-2">
            <Sparkles className="h-4 w-4 text-emerald-600" />
            <h2 id="corrected-summary-title" className="text-base font-semibold text-slate-900">
              Verified Corrected Summary
            </h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700 cursor-pointer"
            aria-label="Close"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="p-6 space-y-5 max-h-[75vh] overflow-y-auto">
          {isLoading && (
            <div className="flex items-center justify-center gap-2.5 py-12 text-xs text-slate-600">
              <Loader2 className="h-4 w-4 animate-spin text-slate-900" />
              <span>Rewriting summary strictly from verified source evidence…</span>
            </div>
          )}

          {!isLoading && error && (
            <div className="rounded-xl border border-rose-200 bg-rose-50 p-4 text-xs text-rose-800 space-y-3">
              <div className="flex items-start gap-2">
                <AlertCircle className="h-4 w-4 shrink-0 mt-0.5" />
                <span>{error}</span>
              </div>
              <button
                type="button"
                onClick={onRetry}
                className="rounded-lg bg-slate-900 px-3 py-1.5 font-medium text-white hover:bg-slate-800 cursor-pointer"
              >
                Retry
              </button>
            </div>
          )}

          {!isLoading && !error && data && (
            <>
              {/* Summary Metrics */}
              <div className="flex flex-wrap items-center gap-2 text-xs">
                {data.contradictions_fixed > 0 && (
                  <span className="rounded-md bg-emerald-50 border border-emerald-200 px-2 py-0.5 font-medium text-emerald-800">
                    {data.contradictions_fixed} fixed
                  </span>
                )}
                {data.unsupported_removed > 0 && (
                  <span className="rounded-md bg-rose-50 border border-rose-200 px-2 py-0.5 font-medium text-rose-800">
                    {data.unsupported_removed} unsupported removed
                  </span>
                )}
                {data.omissions_added > 0 && (
                  <span className="rounded-md bg-violet-50 border border-violet-200 px-2 py-0.5 font-medium text-violet-800">
                    {data.omissions_added} omitted risk{data.omissions_added === 1 ? "" : "s"} disclosed
                  </span>
                )}
              </div>

              {/* Clean Corrected Summary */}
              <div className="rounded-xl border border-slate-200 bg-[#fafaf8] p-4 space-y-3">
                <p className="text-sm leading-relaxed text-slate-900">
                  {data.corrected_summary}
                </p>
                <div className="flex justify-end">
                  <button
                    type="button"
                    onClick={() => void handleCopy()}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-slate-800 cursor-pointer"
                  >
                    {copied ? (
                      <>
                        <Check className="h-3.5 w-3.5 text-emerald-400" />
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
                <div className="space-y-2">
                  <div className="text-xs font-medium text-slate-500">
                    Changes applied
                  </div>
                  <ul className="space-y-1.5 text-xs text-slate-600 list-disc pl-4">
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
