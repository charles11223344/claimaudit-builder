import { useState } from "react";
import { AlertTriangle, HelpCircle, MessageSquareText, Sparkles } from "lucide-react";
import type { AuditResponse, VerdictFilter } from "../types";

interface ScoreHeaderProps {
  audit: AuditResponse;
  activeTab: "audit" | "ask";
  onTabChange: (tab: "audit" | "ask") => void;
  askCount?: number;
  activeFilter: VerdictFilter;
  onFilterChange: (filter: VerdictFilter) => void;
  onOpenRewrite: () => void;
}

const LENS_LABELS: Record<string, string> = {
  legal: "Legal & Lease",
  financial: "Financial",
  research: "Research",
};

function getScorePalette(score: number): { stroke: string; track: string } {
  if (score >= 80) return { stroke: "#34c759", track: "rgba(52,199,89,0.16)" };
  if (score >= 50) return { stroke: "#ff9500", track: "rgba(255,149,0,0.16)" };
  return { stroke: "#ff3b30", track: "rgba(255,59,48,0.16)" };
}

export function ScoreHeader({
  audit,
  activeTab,
  onTabChange,
  askCount = 0,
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

  const palette = getScorePalette(audit.trust_score);
  const radius = 23;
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
      ? [{ key: "CONTRADICTED" as const, label: "Contradicted", count: counts.contradicted, dot: "bg-[#ff3b30]" }]
      : []),
    ...(omissionCount > 0
      ? [{ key: "OMISSIONS" as const, label: "Omitted", count: omissionCount, dot: "bg-[#af52de]" }]
      : []),
    ...(counts.unsupported > 0
      ? [{ key: "UNSUPPORTED" as const, label: "Unsupported", count: counts.unsupported, dot: "bg-[#8e8e93]" }]
      : []),
    ...(counts.partial > 0
      ? [{ key: "PARTIAL" as const, label: "Partial", count: counts.partial, dot: "bg-[#ff9500]" }]
      : []),
    ...(counts.supported > 0
      ? [{ key: "SUPPORTED" as const, label: "Supported", count: counts.supported, dot: "bg-[#34c759]" }]
      : []),
  ];

  return (
    <section className="apple-surface rounded-[22px]">
      {audit.scanned_pdf_warning && (
        <div className="flex items-center gap-2 rounded-t-[22px] border-b border-[#ff9500]/20 bg-[#ff9500]/[0.08] px-5 py-2.5 text-[12px] text-[#92400e]">
          <AlertTriangle className="h-4 w-4 text-[#d97706] shrink-0" />
          <span>
            Low extractable text detected — try a sharper, well-lit photo or a higher-resolution scan.
          </span>
        </div>
      )}

      <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4 px-5 sm:px-6 py-4 sm:py-5">
        {/* Left: Apple Health-style Trust Score Ring + Document Meta */}
        <div className="flex items-center gap-4 min-w-0">
          <div className="relative h-[58px] w-[58px] shrink-0">
            <svg className="h-[58px] w-[58px] -rotate-90" viewBox="0 0 58 58" aria-hidden="true">
              <circle
                cx="29"
                cy="29"
                r={radius}
                fill="none"
                stroke={palette.track}
                strokeWidth="5.5"
              />
              <circle
                cx="29"
                cy="29"
                r={radius}
                fill="none"
                stroke={palette.stroke}
                strokeWidth="5.5"
                strokeLinecap="round"
                strokeDasharray={circumference}
                strokeDashoffset={offset}
                className="transition-all duration-700"
              />
            </svg>
            <div className="absolute inset-0 flex items-center justify-center text-[16px] font-semibold tracking-[-0.03em] text-[#1d1d1f] tabular-nums">
              {audit.trust_score}
            </div>
          </div>

          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <h1 className="text-[17px] sm:text-[19px] font-semibold tracking-[-0.025em] text-[#1d1d1f] truncate">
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
                  className="text-[#86868b] hover:text-[#1d1d1f] transition-colors cursor-pointer"
                  aria-label="Trust score formula"
                >
                  <HelpCircle className="h-4 w-4" />
                </button>
                {showFormula && (
                  <div className="absolute left-0 top-full z-30 mt-2 w-72 rounded-2xl bg-[#1d1d1f]/95 backdrop-blur-xl p-4 text-[12px] text-white/85 shadow-[0_18px_40px_-12px_rgba(0,0,0,0.35)] border border-white/10 animate-apple-scale-in">
                    <div className="font-semibold text-white mb-1.5">Trust Score Formula</div>
                    <code className="block rounded-xl bg-white/10 px-2.5 py-2 font-mono text-[11px] text-[#ffd60a]">
                      ({audit.formula_note}) × 100
                    </code>
                    <p className="mt-2 font-mono text-[11px] text-white/80 tabular-nums">
                      ({counts.supported} + 0.5×{counts.partial} − 0.5×{counts.contradicted}) /{" "}
                      {counts.total_verifiable} = {audit.trust_score}/100
                    </p>
                    <p className="mt-1.5 text-[11px] text-white/55">
                      Opinions ({counts.opinion}) are excluded. Omitted risks ({omissionCount}) are
                      listed separately.
                    </p>
                  </div>
                )}
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1.5 text-[12.5px] text-[#6e6e73] mt-1">
              <span className="tabular-nums">Trust Score {audit.trust_score}/100</span>
              <span className="text-black/15">·</span>
              <span className="tabular-nums">
                {audit.page_count} {audit.page_count === 1 ? "page" : "pages"}
              </span>
              {(audit.vision_ocr_used || audit.ocr_used) && (
                <>
                  <span className="text-black/15">·</span>
                  <span className="rounded-full bg-[#34c759]/12 px-2 py-0.5 text-[11px] font-medium text-[#15803d]">
                    {audit.vision_ocr_used ? "Vision OCR" : "OCR"}
                  </span>
                </>
              )}
              {audit.lens && LENS_LABELS[audit.lens] && (
                <>
                  <span className="text-black/15">·</span>
                  <span className="rounded-full bg-black/[0.055] px-2 py-0.5 text-[11px] font-medium text-[#424245]">
                    {LENS_LABELS[audit.lens]}
                  </span>
                </>
              )}
              {audit.summary_text && (
                <>
                  <span className="text-black/15">·</span>
                  <button
                    type="button"
                    onClick={() => setShowSummary((v) => !v)}
                    className="text-[#0071e3] hover:underline underline-offset-2 cursor-pointer"
                  >
                    {showSummary ? "Hide summary" : "View summary"}
                  </button>
                </>
              )}
              {hasFixableIssues && (
                <button
                  type="button"
                  onClick={onOpenRewrite}
                  className="ml-0.5 inline-flex items-center gap-1 rounded-full bg-[#0071e3]/10 px-2.5 py-0.5 text-[11.5px] font-medium text-[#0071e3] hover:bg-[#0071e3]/16 active:scale-[0.97] transition-all cursor-pointer"
                >
                  <Sparkles className="h-3 w-3" />
                  <span>Fix summary</span>
                </button>
              )}
            </div>
          </div>
        </div>

        {/* Right: Sleek Apple Pill Filter Bar + Ask & Verify Switch */}
        <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Filter results">
          {activeTab === "audit" &&
            filters.map((f) => {
              const isActive = activeFilter === f.key;
              return (
                <button
                  key={f.key}
                  type="button"
                  onClick={() => onFilterChange(f.key)}
                  className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1.5 text-[12px] font-medium tracking-[-0.01em] transition-all duration-200 cursor-pointer active:scale-[0.97] ${
                    isActive
                      ? "bg-[#1d1d1f] text-white shadow-[0_1px_3px_rgba(0,0,0,0.16)]"
                      : "bg-[#f5f5f7] text-[#424245] hover:bg-black/[0.075] hover:text-[#1d1d1f]"
                  }`}
                >
                  {f.dot && (
                    <span
                      className={`h-1.5 w-1.5 rounded-full ${isActive ? "bg-white/85" : f.dot}`}
                    />
                  )}
                  <span>{f.label}</span>
                  <span
                    className={`font-mono text-[11px] tabular-nums ${
                      isActive ? "text-white/65" : "text-[#86868b]"
                    }`}
                  >
                    {f.count}
                  </span>
                </button>
              );
            })}

          <button
            type="button"
            onClick={() => onTabChange(activeTab === "ask" ? "audit" : "ask")}
            className={`inline-flex items-center gap-1.5 rounded-full px-3.5 py-1.5 text-[12px] font-medium tracking-[-0.01em] transition-all duration-200 cursor-pointer active:scale-[0.97] ${
              activeTab === "ask"
                ? "bg-[#0071e3] text-white shadow-[0_1px_3px_rgba(0,113,227,0.3)]"
                : "bg-[#0071e3]/10 text-[#0071e3] hover:bg-[#0071e3]/16"
            }`}
          >
            <MessageSquareText className="h-3.5 w-3.5" />
            <span>{activeTab === "ask" ? "Back to Audit" : "Ask PDF"}</span>
            {activeTab !== "ask" && askCount > 0 && (
              <span className="font-mono text-[11px] opacity-80 tabular-nums">{askCount}</span>
            )}
          </button>
        </div>
      </div>

      {showSummary && audit.summary_text && (
        <div className="border-t border-black/[0.05] bg-[#f5f5f7]/65 px-6 py-3.5 text-[13px] leading-relaxed text-[#424245] rounded-b-[22px]">
          {audit.summary_text}
        </div>
      )}
    </section>
  );
}
