import { useState } from "react";
import {
  AlertTriangle,
  ChevronDown,
  ChevronUp,
  Info,
  Sparkles,
} from "lucide-react";
import type { AuditResponse, VerdictFilter } from "../types";

interface ScoreHeaderProps {
  audit: AuditResponse;
  activeFilter: VerdictFilter;
  onFilterChange: (filter: VerdictFilter) => void;
}

function getScoreTone(score: number) {
  if (score >= 80) {
    return {
      stroke: "#059669",
      text: "text-emerald-700",
      bg: "bg-emerald-50 border-emerald-200/80",
      label: "High Fidelity",
    };
  }
  if (score >= 50) {
    return {
      stroke: "#d97706",
      text: "text-amber-700",
      bg: "bg-amber-50 border-amber-200/80",
      label: "Needs Review",
    };
  }
  return {
    stroke: "#dc2626",
    text: "text-rose-700",
    bg: "bg-rose-50 border-rose-200/80",
    label: "High Risk",
  };
}

export function ScoreHeader({
  audit,
  activeFilter,
  onFilterChange,
}: ScoreHeaderProps) {
  const [showFormula, setShowFormula] = useState(false);
  const [showSummary, setShowSummary] = useState(false);

  const tone = getScoreTone(audit.trust_score);
  const radius = 32;
  const circumference = 2 * Math.PI * radius;
  const offset = circumference - (audit.trust_score / 100) * circumference;

  const { counts } = audit;
  const numerator = (
    counts.supported * 1.0 +
    counts.partial * 0.5 -
    counts.contradicted * 0.5
  ).toFixed(1);

  const filters: {
    key: VerdictFilter;
    label: string;
    count: number;
    activeClass: string;
    idleClass: string;
  }[] = [
    {
      key: "ALL",
      label: "All",
      count: audit.claims.length,
      activeClass: "bg-slate-900 text-white border-slate-900",
      idleClass: "bg-white text-slate-700 border-slate-200 hover:border-slate-300",
    },
    {
      key: "CONTRADICTED",
      label: "Contradicted",
      count: counts.contradicted,
      activeClass: "bg-rose-600 text-white border-rose-600",
      idleClass:
        "bg-rose-50/70 text-rose-800 border-rose-200/90 hover:bg-rose-100/70",
    },
    {
      key: "UNSUPPORTED",
      label: "Unsupported",
      count: counts.unsupported,
      activeClass: "bg-slate-700 text-white border-slate-700",
      idleClass:
        "bg-slate-100/90 text-slate-700 border-slate-200 hover:bg-slate-200/70",
    },
    {
      key: "PARTIAL",
      label: "Partial",
      count: counts.partial,
      activeClass: "bg-amber-600 text-white border-amber-600",
      idleClass:
        "bg-amber-50/80 text-amber-900 border-amber-200/90 hover:bg-amber-100/70",
    },
    {
      key: "SUPPORTED",
      label: "Supported",
      count: counts.supported,
      activeClass: "bg-emerald-600 text-white border-emerald-600",
      idleClass:
        "bg-emerald-50/80 text-emerald-800 border-emerald-200/90 hover:bg-emerald-100/70",
    },
  ];

  if (counts.opinion > 0) {
    filters.push({
      key: "OPINION",
      label: "Opinion",
      count: counts.opinion,
      activeClass: "bg-stone-600 text-white border-stone-600",
      idleClass:
        "bg-stone-100 text-stone-700 border-stone-200 hover:bg-stone-200/70",
    });
  }

  if (audit.omissions && audit.omissions.length > 0) {
    filters.push({
      key: "OMISSIONS",
      label: "Omitted Risks",
      count: audit.omissions.length,
      activeClass: "bg-violet-600 text-white border-violet-600",
      idleClass:
        "bg-violet-50/90 text-violet-800 border-violet-200/90 hover:bg-violet-100/80",
    });
  }

  return (
    <section className="rounded-2xl border border-slate-200/90 bg-white shadow-[0_1px_3px_rgba(15,23,42,0.04)]">
      {audit.scanned_pdf_warning && (
        <div className="flex items-start gap-2.5 rounded-t-2xl border-b border-amber-200 bg-amber-50 px-5 py-3 text-xs text-amber-950">
          <AlertTriangle className="h-4 w-4 text-amber-600 shrink-0 mt-0.5" />
          <p>
            <span className="font-semibold">Low Extractable Text Detected:</span>{" "}
            This PDF appears to be scanned or image-only. ClaimAudit MVP requires
            digital text layers; OCR-only PDFs are not supported yet.
          </p>
        </div>
      )}

      <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-5 px-5 py-4">
        {/* Left: Trust Score Gauge + Formula Popover */}
        <div className="flex items-center gap-4">
          <div className="relative h-20 w-20 shrink-0">
            <svg className="h-20 w-20 -rotate-90" viewBox="0 0 80 80" aria-hidden="true">
              <circle
                cx="40"
                cy="40"
                r={radius}
                fill="none"
                stroke="#e2e8f0"
                strokeWidth="7"
              />
              <circle
                cx="40"
                cy="40"
                r={radius}
                fill="none"
                stroke={tone.stroke}
                strokeWidth="7"
                strokeLinecap="round"
                strokeDasharray={circumference}
                strokeDashoffset={offset}
                className="transition-all duration-700 ease-out"
              />
            </svg>
            <div className="absolute inset-0 flex flex-col items-center justify-center">
              <span className="font-mono text-2xl font-bold leading-none text-slate-900">
                {audit.trust_score}
              </span>
              <span className="text-[10px] font-medium text-slate-400 mt-0.5">
                / 100
              </span>
            </div>
          </div>

          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                Deterministic Trust Score
              </span>
              <span
                className={`rounded-full border px-2 py-0.5 text-[11px] font-semibold ${tone.bg} ${tone.text}`}
              >
                {tone.label}
              </span>

              {/* Formula Tooltip Trigger */}
              <div
                className="relative"
                onMouseEnter={() => setShowFormula(true)}
                onMouseLeave={() => setShowFormula(false)}
              >
                <button
                  type="button"
                  onClick={() => setShowFormula((v) => !v)}
                  className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[11px] font-medium text-slate-500 hover:bg-slate-100 hover:text-slate-800 cursor-pointer"
                  aria-label="Inspect Trust Score formula"
                >
                  <Info className="h-3.5 w-3.5" />
                  <span>Formula</span>
                </button>

                {showFormula && (
                  <div className="absolute left-0 top-full z-30 mt-2 w-80 rounded-xl border border-slate-200 bg-slate-900 p-4 text-xs text-slate-100 shadow-xl">
                    <div className="font-semibold text-white mb-1.5">
                      Deterministic Python Trust Score
                    </div>
                    <code className="block rounded-lg bg-slate-800 px-2.5 py-2 font-mono text-[11px] text-amber-200 leading-relaxed">
                      clamp(0..100, round(({audit.formula_note}) × 100))
                    </code>
                    <div className="mt-2.5 space-y-1 font-mono text-[11px] text-slate-300">
                      <div>
                        = round((({counts.supported}×1 + {counts.partial}×0.5 −{" "}
                        {counts.contradicted}×0.5) / {counts.total_verifiable}) × 100)
                      </div>
                      <div>
                        = round(({numerator} / {counts.total_verifiable}) × 100) ={" "}
                        <span className="font-bold text-white">{audit.trust_score}</span>
                      </div>
                    </div>
                    <p className="mt-2.5 border-t border-slate-700 pt-2 text-[11px] text-slate-400">
                      Verifiable denominator: <strong className="text-slate-200">{counts.total_verifiable}</strong>{" "}
                      ({counts.supported} supported, {counts.partial} partial,{" "}
                      {counts.contradicted} contradicted, {counts.unsupported} unsupported).
                      {counts.opinion > 0 && (
                        <> {counts.opinion} opinion claim(s) excluded.</>
                      )}
                      {audit.omissions.length > 0 && (
                        <> {audit.omissions.length} omitted risk clause(s) flagged separately.</>
                      )}
                    </p>
                  </div>
                )}
              </div>
            </div>

            <h1 className="font-serif text-xl sm:text-2xl font-semibold text-slate-900 truncate mt-1">
              {audit.document_title}
            </h1>

            <div className="flex flex-wrap items-center gap-x-3 gap-y-1 mt-1 text-xs text-slate-500">
              <span className="font-mono">{audit.page_count} pages</span>
              <span>·</span>
              <span className="font-mono">{counts.total_verifiable} verifiable claims</span>
              {audit.omissions.length > 0 && (
                <>
                  <span>·</span>
                  <span className="font-mono font-medium text-violet-700">
                    {audit.omissions.length} omitted risk{audit.omissions.length === 1 ? "" : "s"}
                  </span>
                </>
              )}
              {audit.model_used && (
                <>
                  <span>·</span>
                  <span className="font-mono text-slate-600">{audit.model_used}</span>
                </>
              )}
              {audit.generated_summary && (
                <span className="inline-flex items-center gap-1 rounded-full bg-indigo-50 border border-indigo-200 px-2 py-0.5 text-[11px] font-medium text-indigo-700">
                  <Sparkles className="h-3 w-3" />
                  AI Self-Audited Summary
                </span>
              )}
            </div>
          </div>
        </div>

        {/* Right: Filter Pills & Summary Toggle */}
        <div className="flex flex-col items-start lg:items-end gap-2.5">
          <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Filter claims by verdict">
            {filters.map((f) => {
              const isActive = activeFilter === f.key;
              return (
                <button
                  key={f.key}
                  type="button"
                  onClick={() => onFilterChange(f.key)}
                  className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-semibold transition-all cursor-pointer ${
                    isActive ? f.activeClass : f.idleClass
                  }`}
                >
                  <span>{f.label}</span>
                  <span
                    className={`font-mono text-[11px] px-1.5 py-0.2 rounded-full ${
                      isActive ? "bg-white/20 text-white" : "bg-black/5"
                    }`}
                  >
                    {f.count}
                  </span>
                </button>
              );
            })}
          </div>

          {audit.summary_text && (
            <button
              type="button"
              onClick={() => setShowSummary((v) => !v)}
              className="inline-flex items-center gap-1 text-xs font-medium text-slate-500 hover:text-slate-900 cursor-pointer"
            >
              {showSummary ? (
                <>
                  <ChevronUp className="h-3.5 w-3.5" />
                  Hide Audited Summary
                </>
              ) : (
                <>
                  <ChevronDown className="h-3.5 w-3.5" />
                  View Audited Summary
                </>
              )}
            </button>
          )}
        </div>
      </div>

      {/* Collapsible Audited Summary Preview */}
      {showSummary && audit.summary_text && (
        <div className="border-t border-slate-100 bg-[#fafaf8] px-5 py-3.5 rounded-b-2xl">
          <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-400 mb-1">
            {audit.generated_summary
              ? "Auto-Generated Summary Audited Against Source PDF"
              : "Submitted Summary Audited Against Source PDF"}
          </div>
          <p className="text-xs sm:text-sm leading-relaxed text-slate-700">
            {audit.summary_text}
          </p>
        </div>
      )}
    </section>
  );
}
