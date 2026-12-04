import { ArrowRight, Check } from "lucide-react";
import type { AuditedClaim, Verdict } from "../types";

interface ClaimCardProps {
  claim: AuditedClaim;
  isSelected: boolean;
  onSelect: (claim: AuditedClaim) => void;
}

const VERDICT_META: Record<
  Verdict,
  {
    label: string;
    dot: string;
    text: string;
    bar: string;
    selectedBorder: string;
  }
> = {
  CONTRADICTED: {
    label: "Contradicted",
    dot: "bg-rose-500",
    text: "text-rose-700",
    bar: "bg-rose-500",
    selectedBorder: "border-rose-300 bg-rose-50/30 ring-1 ring-rose-300",
  },
  SUPPORTED: {
    label: "Supported",
    dot: "bg-emerald-500",
    text: "text-emerald-700",
    bar: "bg-emerald-500",
    selectedBorder: "border-emerald-300 bg-emerald-50/25 ring-1 ring-emerald-300",
  },
  PARTIAL: {
    label: "Partial",
    dot: "bg-amber-500",
    text: "text-amber-700",
    bar: "bg-amber-500",
    selectedBorder: "border-amber-300 bg-amber-50/30 ring-1 ring-amber-300",
  },
  UNSUPPORTED: {
    label: "Unsupported",
    dot: "bg-slate-400",
    text: "text-slate-600",
    bar: "bg-slate-300",
    selectedBorder: "border-slate-400 bg-slate-50 ring-1 ring-slate-300",
  },
  OPINION: {
    label: "Opinion",
    dot: "bg-stone-300",
    text: "text-stone-500",
    bar: "bg-stone-300",
    selectedBorder: "border-stone-400 bg-stone-50 ring-1 ring-stone-300",
  },
};

export function ClaimCard({ claim, isSelected, onSelect }: ClaimCardProps) {
  const meta = VERDICT_META[claim.verdict];

  const valuesDiffer =
    Boolean(claim.claimed_value && claim.source_value) &&
    claim.claimed_value!.trim().toLowerCase() !==
      claim.source_value!.trim().toLowerCase();

  const showNumericDiff =
    claim.verdict !== "SUPPORTED" &&
    Boolean(claim.claimed_value && claim.source_value) &&
    (claim.verdict === "CONTRADICTED" || claim.verdict === "PARTIAL" || valuesDiffer);

  return (
    <button
      type="button"
      onClick={() => onSelect(claim)}
      className={`relative w-full text-left rounded-xl border transition-all overflow-hidden cursor-pointer ${
        isSelected
          ? meta.selectedBorder
          : "border-slate-200 bg-white hover:border-slate-300"
      }`}
      aria-pressed={isSelected}
    >
      <span className={`absolute inset-y-0 left-0 w-1 ${meta.bar}`} aria-hidden="true" />

      <div className="pl-4 pr-4 py-3.5 space-y-2">
        {/* Top Row: Clean Verdict + Page Citation */}
        <div className="flex items-center justify-between gap-2 text-xs">
          <span className={`inline-flex items-center gap-1.5 font-semibold ${meta.text}`}>
            <span className={`h-2 w-2 rounded-full ${meta.dot}`} />
            {meta.label}
          </span>

          {claim.citation_verified && claim.page_number !== null ? (
            <span
              className="inline-flex items-center gap-1 font-mono text-[11px] text-slate-500"
              title={
                claim.reanchored_from_page !== null
                  ? `Quote verified on Page ${claim.page_number} (re-anchored from Page ${claim.reanchored_from_page})`
                  : `Quote verified on Page ${claim.page_number}`
              }
            >
              <Check className="h-3 w-3 text-emerald-600" />
              {claim.reanchored_from_page !== null
                ? `p.${claim.reanchored_from_page} → p.${claim.page_number}`
                : `Page ${claim.page_number}`}
            </span>
          ) : claim.unverified_citation ? (
            <span className="text-[11px] font-medium text-amber-700">
              Unverified citation
            </span>
          ) : (
            <span className="text-[11px] text-slate-400">
              {claim.verdict === "OPINION" ? "Not scored" : "No source match"}
            </span>
          )}
        </div>

        {/* Claim Statement */}
        <p className="text-sm font-medium leading-snug text-slate-900">
          {claim.claim_text}
        </p>

        {/* Inline Diff — ONLY when there is an actual discrepancy */}
        {showNumericDiff && (
          <div className="inline-flex flex-wrap items-center gap-1.5 rounded-lg bg-rose-50 px-2.5 py-1 font-mono text-xs">
            <span className="text-rose-700 line-through decoration-rose-400">
              {claim.claimed_value}
            </span>
            <ArrowRight className="h-3 w-3 text-slate-400" />
            <span className="font-semibold text-emerald-800">
              {claim.source_value}
            </span>
          </div>
        )}

        {/* Concise 1-sentence rationale */}
        <p className="text-xs leading-relaxed text-slate-500">
          {claim.explanation}
        </p>
      </div>
    </button>
  );
}
