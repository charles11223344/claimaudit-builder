import { useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  ArrowRight,
  Check,
  CheckCircle2,
  Copy,
  Loader2,
  RotateCcw,
  Sparkles,
  X,
} from "lucide-react";
import { useI18n } from "../i18n";
import type { AuditResponse, CorrectedSummaryResponse } from "../types";
import { computeWordDiff } from "../utils/wordDiff";

interface CorrectedSummaryModalProps {
  isOpen: boolean;
  isLoading: boolean;
  error: string | null;
  data: CorrectedSummaryResponse | null;
  originalSummary?: string | null;
  originalScore?: number;
  onClose: () => void;
  onRetry: () => void;
  onReaudit?: (correctedSummary: string) => Promise<AuditResponse | null>;
  onApplyReaudit?: (nextAudit: AuditResponse) => void;
}

export function CorrectedSummaryModal({
  isOpen,
  isLoading,
  error,
  data,
  originalSummary = null,
  originalScore,
  onClose,
  onRetry,
  onReaudit,
  onApplyReaudit,
}: CorrectedSummaryModalProps) {
  const { t } = useI18n();
  const [copied, setCopied] = useState(false);
  const [viewMode, setViewMode] = useState<"clean" | "diff">("diff");
  const [reauditing, setReauditing] = useState(false);
  const [reauditError, setReauditError] = useState<string | null>(null);
  const [reauditResult, setReauditResult] = useState<AuditResponse | null>(null);

  const hasDiff = Boolean(originalSummary && originalSummary.trim() && data?.corrected_summary);

  useEffect(() => {
    setReauditResult(null);
    setReauditError(null);
    setReauditing(false);
    setCopied(false);
    setViewMode(originalSummary && originalSummary.trim() ? "diff" : "clean");
  }, [data?.audit_id, originalSummary]);

  const diffTokens = useMemo(() => {
    if (!data?.corrected_summary || !originalSummary?.trim()) return [];
    return computeWordDiff(originalSummary, data.corrected_summary);
  }, [originalSummary, data?.corrected_summary]);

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

  const handleReauditClick = async () => {
    if (!data || !onReaudit || reauditing) return;
    setReauditing(true);
    setReauditError(null);
    try {
      const next = await onReaudit(data.corrected_summary);
      if (next) {
        setReauditResult(next);
      }
    } catch (err: unknown) {
      setReauditError(
        err instanceof Error ? err.message : "Could not re-audit the rewritten summary."
      );
    } finally {
      setReauditing(false);
    }
  };

  const scoreDelta =
    reauditResult !== null && typeof originalScore === "number"
      ? reauditResult.trust_score - originalScore
      : null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center apple-backdrop p-4"
      role="dialog"
      aria-modal="true"
      aria-labelledby="corrected-summary-title"
    >
      <div className="fixed inset-0" onClick={onClose} />
      <div className="relative z-10 w-full max-w-2xl rounded-[26px] bg-white apple-sheet-shadow overflow-hidden animate-apple-scale-in">
        <div className="flex items-center justify-between gap-3 border-b border-black/[0.06] px-6 py-4">
          <div className="flex items-center gap-2.5 min-w-0">
            <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-[#34c759]/14 text-[#15803d]">
              <Sparkles className="h-3.5 w-3.5" />
            </span>
            <h2
              id="corrected-summary-title"
              className="text-[16px] font-semibold tracking-[-0.02em] text-[#1d1d1f] truncate"
            >
              {t("Verified Summary", "已核验修正摘要")}
            </h2>
          </div>

          <div className="flex items-center gap-2.5 shrink-0">
            {!isLoading && !error && hasDiff && (
              <div
                className="inline-flex rounded-full bg-black/[0.05] p-0.5 text-[11.5px] font-medium"
                role="group"
                aria-label="Summary view mode"
              >
                <button
                  type="button"
                  onClick={() => setViewMode("clean")}
                  className={`rounded-full px-3 py-1 transition-all cursor-pointer ${
                    viewMode === "clean"
                      ? "bg-white text-[#1d1d1f] shadow-[0_1px_2px_rgba(0,0,0,0.08)]"
                      : "text-[#6e6e73] hover:text-[#1d1d1f]"
                  }`}
                >
                  {t("Clean", "纯净版")}
                </button>
                <button
                  type="button"
                  onClick={() => setViewMode("diff")}
                  className={`rounded-full px-3 py-1 transition-all cursor-pointer ${
                    viewMode === "diff"
                      ? "bg-white text-[#1d1d1f] shadow-[0_1px_2px_rgba(0,0,0,0.08)]"
                      : "text-[#6e6e73] hover:text-[#1d1d1f]"
                  }`}
                >
                  {t("Diff", "逐词对比")}
                </button>
              </div>
            )}

            <button
              type="button"
              onClick={onClose}
              className="flex h-7 w-7 items-center justify-center rounded-full bg-black/[0.05] text-[#6e6e73] hover:bg-black/[0.09] hover:text-[#1d1d1f] transition-colors cursor-pointer"
              aria-label="Close"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>

        <div className="p-6 space-y-5 max-h-[78vh] overflow-y-auto">
          {isLoading && (
            <div className="flex items-center justify-center gap-2.5 py-12 text-[13px] text-[#6e6e73]">
              <Loader2 className="h-4 w-4 animate-spin text-[#1d1d1f]" />
              <span>
                {t(
                  "Rewriting strictly from verified source evidence…",
                  "正在严格基于已核实原文改写摘要…"
                )}
              </span>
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
                {hasDiff && viewMode === "diff" && (
                  <span className="ml-auto hidden sm:inline-flex items-center gap-2 text-[11px] text-[#86868b]">
                    <span className="inline-flex items-center gap-1">
                      <span className="h-2 w-2 rounded-full bg-[#ff3b30]/60" />
                      Removed
                    </span>
                    <span className="inline-flex items-center gap-1">
                      <span className="h-2 w-2 rounded-full bg-[#34c759]/75" />
                      Added / Fixed
                    </span>
                  </span>
                )}
              </div>

              {/* Re-Audit Closed-Loop Score Result */}
              {reauditResult && (
                <div className="flex flex-wrap items-center justify-between gap-3 rounded-[18px] border border-[#34c759]/30 bg-[#34c759]/[0.08] px-4 py-3 animate-apple-fade-up">
                  <div className="flex items-center gap-2.5">
                    <CheckCircle2 className="h-4.5 w-4.5 text-[#15803d] shrink-0" />
                    <div className="text-[13px]">
                      <span className="font-semibold text-[#1d1d1f]">Re-audit verified: </span>
                      <span className="inline-flex items-center gap-1.5 font-mono font-semibold tabular-nums">
                        {typeof originalScore === "number" && (
                          <>
                            <span className="text-[#6e6e73]">{originalScore}</span>
                            <ArrowRight className="h-3.5 w-3.5 text-[#15803d]" />
                          </>
                        )}
                        <span className="text-[#15803d]">{reauditResult.trust_score}/100</span>
                      </span>
                      {scoreDelta !== null && scoreDelta > 0 && (
                        <span className="ml-2 rounded-full bg-[#34c759]/18 px-2 py-0.5 text-[11px] font-semibold text-[#15803d] tabular-nums">
                          +{scoreDelta} pts
                        </span>
                      )}
                      <div className="text-[11.5px] text-[#424245] mt-0.5">
                        {reauditResult.counts.supported} supported ·{" "}
                        {reauditResult.counts.contradicted} contradicted ·{" "}
                        {reauditResult.omissions.length} omitted
                      </div>
                    </div>
                  </div>
                  {onApplyReaudit && (
                    <button
                      type="button"
                      onClick={() => {
                        onApplyReaudit(reauditResult);
                        onClose();
                      }}
                      className="rounded-full bg-[#15803d] px-3.5 py-1.5 text-[12px] font-medium text-white hover:bg-[#166534] active:scale-[0.975] transition-all cursor-pointer"
                    >
                      Open verified audit
                    </button>
                  )}
                </div>
              )}

              {reauditError && (
                <div className="flex items-start gap-2 rounded-2xl bg-[#ff3b30]/[0.07] border border-[#ff3b30]/15 px-4 py-2.5 text-[12.5px] text-[#b91c1c]">
                  <AlertCircle className="h-4 w-4 shrink-0 mt-0.5" />
                  <span>{reauditError}</span>
                </div>
              )}

              {/* Clean or Word-Level Diff Corrected Brief */}
              <div className="rounded-[20px] bg-[#f5f5f7] border border-black/[0.04] p-5 space-y-4">
                {viewMode === "diff" && hasDiff ? (
                  <p className="text-[14.2px] leading-[1.72] tracking-[-0.006em] text-[#1d1d1f]">
                    {diffTokens.map((tok, idx) => {
                      const spacer = idx > 0 ? " " : "";
                      if (tok.kind === "del") {
                        return (
                          <span key={idx}>
                            {spacer}
                            <del className="rounded bg-[#ff3b30]/12 px-1 py-0.5 text-[#b91c1c] line-through decoration-[#ff3b30]/65">
                              {tok.text}
                            </del>
                          </span>
                        );
                      }
                      if (tok.kind === "ins") {
                        return (
                          <span key={idx}>
                            {spacer}
                            <ins className="rounded bg-[#34c759]/16 px-1 py-0.5 text-[#14532d] no-underline font-medium">
                              {tok.text}
                            </ins>
                          </span>
                        );
                      }
                      return (
                        <span key={idx}>
                          {spacer}
                          {tok.text}
                        </span>
                      );
                    })}
                  </p>
                ) : (
                  <p className="text-[14.5px] leading-[1.64] tracking-[-0.006em] text-[#1d1d1f]">
                    {data.corrected_summary}
                  </p>
                )}

                <div className="flex flex-wrap items-center justify-end gap-2 pt-1">
                  {onReaudit && (
                    <button
                      type="button"
                      disabled={reauditing}
                      onClick={() => void handleReauditClick()}
                      className="inline-flex items-center gap-1.5 rounded-full border border-black/10 bg-white px-4 py-2 text-[12.5px] font-medium text-[#1d1d1f] hover:bg-black/[0.03] active:scale-[0.975] transition-all cursor-pointer disabled:opacity-50 shadow-2xs"
                    >
                      {reauditing ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin text-[#0071e3]" />
                      ) : (
                        <RotateCcw className="h-3.5 w-3.5 text-[#0071e3]" />
                      )}
                      <span>
                        {reauditing
                          ? t("Re-auditing…", "复审中…")
                          : reauditResult
                            ? t("Re-audit again", "再次复审")
                            : t("Re-audit brief", "一键复审")}
                      </span>
                    </button>
                  )}

                  <button
                    type="button"
                    onClick={() => void handleCopy()}
                    className="inline-flex items-center gap-1.5 rounded-full bg-[#1d1d1f] px-4 py-2 text-[12.5px] font-medium text-white hover:bg-[#2c2c2e] active:scale-[0.975] transition-all cursor-pointer shadow-xs"
                  >
                    {copied ? (
                      <>
                        <Check className="h-3.5 w-3.5 text-[#34c759]" />
                        <span>{t("Copied", "已复制")}</span>
                      </>
                    ) : (
                      <>
                        <Copy className="h-3.5 w-3.5" />
                        <span>{t("Copy verified brief", "复制修正摘要")}</span>
                      </>
                    )}
                  </button>
                </div>
              </div>

              {/* Changes Applied */}
              {data.changes_applied.length > 0 && (
                <div className="space-y-2.5">
                  <div className="text-[12px] font-semibold tracking-[-0.01em] text-[#6e6e73]">
                    {t("Changes applied", "已应用的修改")}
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
