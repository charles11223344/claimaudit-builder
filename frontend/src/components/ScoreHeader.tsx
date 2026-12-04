import { useState } from "react";
import { AlertTriangle, HelpCircle, Sparkles } from "lucide-react";
import type { AuditResponse, VerdictFilter } from "../types";

interface ScoreHeaderProps {
  audit: AuditResponse;
  activeFilter: VerdictFilter;
  onFilterChange: (filter: VerdictFilter) => void;
  onOpenRewrite: () => void;
}

function getScoreColor(score: number): string {
  if (score >= 80) return "#10b981";
  if (score >= 50) return "#f59e0b";
  return "#ef4444";
}

export function ScoreHeader({
  audit,
  activeFilter,
  onFilterChange,
  onOpenRewrite,
}: ScoreHeaderProps) {
  const [showFormula, setShowFormula] = useState(false);
  const [showSummary, setShowSummary] = useState(false);

  const hasFixableIssues =
    audit.counts.contradicted > 0 ||
    audit.counts.partial > 0 ||
    audit.counts.unsupported > 0 ||
    (audit.omissions?.length ?? 0) > 0;

  const strokeColor = getScoreColor(audit.trust_score);
  const radius = 22;
  const circumference = 2 * Math.PI * radius;
  const offset = circumference - (audit.trust_score / 100) * circumference;

  const { counts } = audit;
  const omissionCount = audit.omissions?.length ?? 0;

  const filters: {
    key: VerdictFilter;
    label: string;
    count: number;
    dot?: string;
  }[] = [
    { key: "ALL", label: "All", count: audit.claims.length + omissionCount },
    ...(counts.contradicted > 0
      ? [{ key: "CONTRADICTED" as const, label: "Contradicted", count: counts.contradicted, dot: "bg-rose-500" }]
      : []),
    ...(omissionCount > 0
      ? [{ key: "OMISSIONS" as const, label: "Omitted", count: omissionCount, dot: "bg-violet-500" }]
      : []),
    ...(counts.unsupported > 0
      ? [{ key: "UNSUPPORTED" as const, label: "Unsupported", count: counts.unsupported, dot: "bg-slate-400" }]
      : []),
    ...(counts.partial > 0
      ? [{ key: "PARTIAL" as const, label: "Partial", count: counts.partial, dot: "bg-amber-500" }]
      : []),
    ...(counts.supported > 0
      ? [{ key: "SUPPORTED" as const, label: "Supported", count: counts.supported, dot: "bg-emerald-500" }]
      : []),
  ];

  return (
    <section className="rounded-xl border border-slate-200 bg-white">
      {audit.scanned_pdf_warning && (
        <div className="flex items-center gap-2 rounded-t-xl border-b border-amber-200 bg-amber-50 px-5 py-2.5 text-xs text-amber-900">
          <AlertTriangle className="h-4 w-4 text-amber-600 shrink-0" />
          <span>
            Low extractable text detected — scanned image-only PDFs are not supported.
          </span>
        </div>
      )}

      <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4 px-5 py-4">
        {/* Left: Compact Score Ring + Title */}
        <div className="flex items-center gap-4 min-w-0">
          <div className="relative h-14 w-14 shrink-0">
            <svg className="h-14 w-14 -rotate-90" viewBox="0 0 56 56" aria-hidden="true">
              <circle cx="28" cy="28" r={radius} fill="none" stroke="#e2e8f0" strokeWidth="5" />
              <circle
                cx="28"
                cy="28"
                r={radius}
                fill="none"
                stroke={strokeColor}
                strokeWidth="5"
                strokeLinecap="round"
                strokeDasharray={circumference}
                strokeDashoffset={offset}
                className="transition-all duration-500"
              />
            </svg>
            <div className="absolute inset-0 flex items-center justify-center font-mono text-base font-bold text-slate-900">
              {audit.trust_score}
            </div>
          </div>

          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <h1 className="text-base sm:text-lg font-semibold text-slate-900 truncate">
                {audit.document_title}
              </h1>
              <div
                className="relative shrink-0"
                onMouseEnter={() => setShowFormula(true)}
                onMouseLeave={() => setShowFormula(false)}
              >
                <button
                  type="button"
                  onClick={() => setShowFormula((v) => !v)}
                  className="text-slate-400 hover:text-slate-700 cursor-pointer"
                  aria-label="Trust score formula"
                >
                  <HelpCircle className="h-4 w-4" />
                </button>
                {showFormula && (
                  <div className="absolute left-0 top-full z-30 mt-2 w-72 rounded-xl border border-slate-200 bg-slate-900 p-3.5 text-xs text-slate-200 shadow-lg">
                    <div className="font-semibold text-white mb-1">Trust Score Formula</div>
                    <code className="block rounded bg-slate-800 px-2 py-1.5 font-mono text-[11px] text-amber-200">
                      ({audit.formula_note}) × 100
                    </code>
                    <p className="mt-2 font-mono text-[11px] text-slate-300">
                      ({counts.supported} + 0.5×{counts.partial} − 0.5×{counts.contradicted}) /{" "}
                      {counts.total_verifiable} = {audit.trust_score}/100
                    </p>
                    <p className="mt-1.5 text-[11px] text-slate-400">
                      Opinions ({counts.opinion}) are excluded. Omitted risks ({omissionCount}) are
                      listed separately.
                    </p>
                  </div>
                )}
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1 text-xs text-slate-500 mt-0.5">
              <span>Trust Score {audit.trust_score}/100</span>
              <span>·</span>
              <span>{audit.page_count} pages</span>
              {audit.ocr_used && (
                <>
                  <span>·</span>
                  <span className="text-emerald-700 font-medium">OCR extracted</span>
                </>
              )}
              {audit.summary_text && (
                <>
                  <span>·</span>
                  <button
                    type="button"
                    onClick={() => setShowSummary((v) => !v)}
                    className="text-slate-600 underline decoration-slate-300 underline-offset-2 hover:text-slate-900 cursor-pointer"
                  >
                    {showSummary ? "Hide summary" : "View summary"}
                  </button>
                </>
              )}
              {hasFixableIssues && (
                <>
                  <span>·</span>
                  <button
                    type="button"
                    onClick={onOpenRewrite}
                    className="inline-flex items-center gap-1 font-medium text-emerald-700 hover:text-emerald-900 cursor-pointer"
                  >
                    <Sparkles className="h-3 w-3" />
                    <span>Fix summary</span>
                  </button>
                </>
              )}
            </div>
          </div>
        </div>

        {/* Right: Clean Filter Tabs */}
        <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Filter results">
          {filters.map((f) => {
            const isActive = activeFilter === f.key;
            return (
              <button
                key={f.key}
                type="button"
                onClick={() => onFilterChange(f.key)}
                className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition-colors cursor-pointer ${
                  isActive
                    ? "border-slate-900 bg-slate-900 text-white"
                    : "border-slate-200 bg-white text-slate-600 hover:border-slate-300 hover:text-slate-900"
                }`}
              >
                {f.dot && (
                  <span
                    className={`h-2 w-2 rounded-full ${isActive ? "bg-white/80" : f.dot}`}
                  />
                )}
                <span>{f.label}</span>
                <span className={`font-mono text-[11px] ${isActive ? "text-slate-300" : "text-slate-400"}`}>
                  {f.count}
                </span>
              </button>
            );
          })}
        </div>
      </div>

      {showSummary && audit.summary_text && (
        <div className="border-t border-slate-100 bg-slate-50/70 px-5 py-3 text-xs leading-relaxed text-slate-600 rounded-b-xl">
          {audit.summary_text}
        </div>
      )}
    </section>
  );
}
