import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  CornerDownRight,
  HelpCircle,
  MessageSquareQuote,
  ShieldAlert,
  ShieldCheck,
  ShieldOff,
  XCircle,
} from "lucide-react";
import type { AuditedClaim, Verdict } from "../types";

interface ClaimCardProps {
  claim: AuditedClaim;
  isSelected: boolean;
  onSelect: (claim: AuditedClaim) => void;
}

const VERDICT_CONFIG: Record<
  Verdict,
  {
    label: string;
    icon: typeof CheckCircle2;
    badgeClass: string;
    accentBar: string;
    selectedRing: string;
  }
> = {
  CONTRADICTED: {
    label: "Contradicted",
    icon: XCircle,
    badgeClass: "bg-rose-50 text-rose-800 border-rose-200/90",
    accentBar: "bg-rose-500",
    selectedRing: "ring-2 ring-rose-500/80 border-rose-300 bg-rose-50/20",
  },
  SUPPORTED: {
    label: "Supported",
    icon: CheckCircle2,
    badgeClass: "bg-emerald-50 text-emerald-800 border-emerald-200/90",
    accentBar: "bg-emerald-500",
    selectedRing: "ring-2 ring-emerald-600/80 border-emerald-300 bg-emerald-50/20",
  },
  PARTIAL: {
    label: "Partial",
    icon: AlertTriangle,
    badgeClass: "bg-amber-50 text-amber-900 border-amber-200/90",
    accentBar: "bg-amber-500",
    selectedRing: "ring-2 ring-amber-500/80 border-amber-300 bg-amber-50/25",
  },
  UNSUPPORTED: {
    label: "Unsupported",
    icon: HelpCircle,
    badgeClass: "bg-slate-100 text-slate-700 border-slate-200",
    accentBar: "bg-slate-400",
    selectedRing: "ring-2 ring-slate-600/70 border-slate-300 bg-slate-50/60",
  },
  OPINION: {
    label: "Opinion",
    icon: MessageSquareQuote,
    badgeClass: "bg-stone-100 text-stone-700 border-stone-200",
    accentBar: "bg-stone-300",
    selectedRing: "ring-2 ring-stone-500/60 border-stone-300 bg-stone-50/70",
  },
};

export function ClaimCard({ claim, isSelected, onSelect }: ClaimCardProps) {
  const cfg = VERDICT_CONFIG[claim.verdict];
  const VerdictIcon = cfg.icon;

  const hasNumericComparison =
    Boolean(claim.claimed_value) || Boolean(claim.source_value);
  const valuesDiffer =
    Boolean(claim.claimed_value && claim.source_value) &&
    claim.claimed_value!.trim().toLowerCase() !==
      claim.source_value!.trim().toLowerCase();
  const isDiscrepancy =
    claim.verdict !== "SUPPORTED" &&
    (claim.verdict === "CONTRADICTED" ||
      claim.verdict === "PARTIAL" ||
      (Boolean(claim.numeric_diff?.discrepancy_detected) && valuesDiffer));

  return (
    <button
      type="button"
      onClick={() => onSelect(claim)}
      className={`group relative w-full text-left rounded-xl border transition-all overflow-hidden cursor-pointer ${
        isSelected
          ? `${cfg.selectedRing} shadow-sm`
          : "border-slate-200/90 bg-white hover:border-slate-300 hover:shadow-[0_4px_14px_rgba(15,23,42,0.05)]"
      }`}
      aria-pressed={isSelected}
    >
      {/* Left vertical verdict accent stripe */}
      <span
        className={`absolute inset-y-0 left-0 w-1 ${cfg.accentBar}`}
        aria-hidden="true"
      />

      <div className="pl-4 pr-4 py-3.5 space-y-2.5">
        {/* Top Row: Verdict Badge + Type + ID */}
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-1.5">
            <span
              className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-[11px] font-semibold tracking-wide ${cfg.badgeClass}`}
            >
              <VerdictIcon className="h-3.5 w-3.5 shrink-0" />
              {cfg.label}
            </span>
            <span className="rounded-md bg-slate-100 px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-wider text-slate-500">
              {claim.claim_type}
            </span>
          </div>
          <span className="font-mono text-[11px] font-medium text-slate-400">
            {claim.id.toUpperCase()}
          </span>
        </div>

        {/* Claim Statement */}
        <p className="text-[13.5px] font-medium leading-relaxed text-slate-900">
          {claim.claim_text}
        </p>

        {/* Transparent Claimed vs. Source Numeric Diff Pill */}
        {hasNumericComparison && (
          <div
            className={`rounded-lg border px-3 py-2 text-xs ${
              isDiscrepancy && claim.source_value
                ? "border-rose-200/90 bg-rose-50/70"
                : claim.verdict === "SUPPORTED"
                  ? "border-emerald-200/80 bg-emerald-50/50"
                  : "border-slate-200 bg-slate-50/80"
            }`}
          >
            {claim.claimed_value && claim.source_value && isDiscrepancy ? (
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-[10px] font-semibold uppercase tracking-wider text-rose-700">
                  Claimed
                </span>
                <span className="rounded bg-rose-100/90 px-1.5 py-0.5 font-mono text-[11px] font-semibold text-rose-900 line-through decoration-rose-500/70">
                  {claim.claimed_value}
                </span>
                <ArrowRight className="h-3.5 w-3.5 text-slate-400 shrink-0" />
                <span className="text-[10px] font-semibold uppercase tracking-wider text-emerald-800">
                  Source
                </span>
                <span className="rounded bg-emerald-100 px-1.5 py-0.5 font-mono text-[11px] font-semibold text-emerald-950">
                  {claim.source_value}
                </span>
              </div>
            ) : claim.claimed_value && claim.source_value ? (
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-[10px] font-semibold uppercase tracking-wider text-emerald-800">
                  Verified Figure
                </span>
                <span className="rounded bg-white/90 border border-emerald-200/80 px-1.5 py-0.5 font-mono text-[11px] font-medium text-emerald-950">
                  {claim.source_value}
                </span>
              </div>
            ) : (
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-[10px] font-semibold uppercase tracking-wider text-slate-500">
                  Claimed Value
                </span>
                <span className="rounded bg-white border border-slate-200 px-1.5 py-0.5 font-mono text-[11px] font-medium text-slate-800">
                  {claim.claimed_value}
                </span>
                <span className="text-[11px] text-slate-500">
                  (not found in source)
                </span>
              </div>
            )}
          </div>
        )}

        {/* Rationale */}
        <p className="text-xs leading-relaxed text-slate-600">
          {claim.explanation}
        </p>

        {/* Bottom Verification Shield Badges */}
        <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
          {claim.citation_verified && claim.page_number !== null ? (
            <>
              <span className="inline-flex items-center gap-1 rounded-md border border-emerald-200/90 bg-emerald-50/70 px-2 py-0.5 text-[11px] font-medium text-emerald-800">
                <ShieldCheck className="h-3.5 w-3.5 text-emerald-600 shrink-0" />
                Quote Verified on Page {claim.page_number}
                <span className="font-mono text-[10px] text-emerald-700/80 ml-0.5">
                  ({Math.round(claim.match_confidence * 100)}%)
                </span>
              </span>
              {claim.reanchored_from_page !== null && (
                <span
                  className="inline-flex items-center gap-1 rounded-md border border-indigo-200 bg-indigo-50 px-2 py-0.5 text-[11px] font-medium text-indigo-800"
                  title={`LLM originally cited page ${claim.reanchored_from_page}; deterministic verifier re-anchored this quote to page ${claim.page_number}.`}
                >
                  <CornerDownRight className="h-3 w-3 shrink-0" />
                  Re-anchored p.{claim.reanchored_from_page} → p.{claim.page_number}
                </span>
              )}
            </>
          ) : claim.unverified_citation ? (
            <span className="inline-flex items-center gap-1 rounded-md border border-amber-300 bg-amber-50 px-2 py-0.5 text-[11px] font-semibold text-amber-900">
              <ShieldAlert className="h-3.5 w-3.5 text-amber-600 shrink-0" />
              Unverified Citation · Downgraded
            </span>
          ) : claim.verdict === "OPINION" ? (
            <span className="inline-flex items-center gap-1 rounded-md border border-stone-200 bg-stone-50 px-2 py-0.5 text-[11px] font-medium text-stone-600">
              Excluded from Trust Score denominator
            </span>
          ) : (
            <span className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-slate-50 px-2 py-0.5 text-[11px] font-medium text-slate-600">
              <ShieldOff className="h-3.5 w-3.5 text-slate-400 shrink-0" />
              No Supporting Source Citation
            </span>
          )}
        </div>
      </div>
    </button>
  );
}
