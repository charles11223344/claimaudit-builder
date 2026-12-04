import {
  AlertOctagon,
  CornerDownRight,
  EyeOff,
  ShieldCheck,
} from "lucide-react";
import type { OmissionCategory, VerifiedOmission } from "../types";

interface OmissionCardProps {
  omission: VerifiedOmission;
  isSelected: boolean;
  onSelect: (omission: VerifiedOmission) => void;
}

const CATEGORY_LABELS: Record<OmissionCategory, string> = {
  fee_penalty: "Fee / Penalty",
  termination_lockin: "Termination / Lock-In",
  legal_restriction: "Legal Restriction",
  financial_risk: "Financial Risk",
  methodology_limitation: "Study Limitation",
  material_term: "Material Term",
};

export function OmissionCard({
  omission,
  isSelected,
  onSelect,
}: OmissionCardProps) {
  const isHigh = omission.severity === "HIGH";

  return (
    <button
      type="button"
      onClick={() => onSelect(omission)}
      className={`group relative w-full text-left rounded-xl border transition-all overflow-hidden cursor-pointer ${
        isSelected
          ? "ring-2 ring-violet-500/80 border-violet-300 bg-violet-50/30 shadow-sm"
          : "border-slate-200/90 bg-white hover:border-violet-300/80 hover:shadow-[0_4px_14px_rgba(15,23,42,0.05)]"
      }`}
      aria-pressed={isSelected}
    >
      {/* Left vertical violet accent stripe */}
      <span
        className={`absolute inset-y-0 left-0 w-1 ${
          isHigh ? "bg-violet-600" : "bg-violet-400"
        }`}
        aria-hidden="true"
      />

      <div className="pl-4 pr-4 py-3.5 space-y-2.5">
        {/* Top Row: Omitted Risk Badge + Severity + Category + ID */}
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="inline-flex items-center gap-1 rounded-full border border-violet-200 bg-violet-50 px-2.5 py-0.5 text-[11px] font-semibold tracking-wide text-violet-800">
              <EyeOff className="h-3.5 w-3.5 shrink-0" />
              Omitted Clause
            </span>
            <span
              className={`inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 font-mono text-[10px] font-semibold uppercase tracking-wider ${
                isHigh
                  ? "bg-rose-100 text-rose-800"
                  : "bg-amber-100 text-amber-900"
              }`}
            >
              {isHigh && <AlertOctagon className="h-3 w-3 shrink-0" />}
              {omission.severity}
            </span>
            <span className="rounded-md bg-slate-100 px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-wider text-slate-500">
              {CATEGORY_LABELS[omission.category]}
            </span>
          </div>
          <span className="font-mono text-[11px] font-medium text-slate-400">
            {omission.id.toUpperCase()}
          </span>
        </div>

        {/* Title & Detail */}
        <div>
          <h3 className="text-[13.5px] font-semibold leading-snug text-slate-900">
            {omission.title}
          </h3>
          <p className="text-xs leading-relaxed text-slate-700 mt-1">
            {omission.omitted_detail}
          </p>
        </div>

        {/* Omitted Key Term Pill */}
        {omission.key_value && (
          <div className="rounded-lg border border-violet-200/90 bg-violet-50/70 px-3 py-2 text-xs">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="text-[10px] font-semibold uppercase tracking-wider text-violet-700">
                Missing From Summary
              </span>
              <span className="rounded bg-white border border-violet-200 px-1.5 py-0.5 font-mono text-[11px] font-semibold text-violet-950">
                {omission.key_value}
              </span>
            </div>
          </div>
        )}

        {/* Impact Rationale */}
        <p className="text-xs leading-relaxed text-slate-600">
          {omission.why_it_matters}
        </p>

        {/* Verification Shield Badges */}
        <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
          <span className="inline-flex items-center gap-1 rounded-md border border-emerald-200/90 bg-emerald-50/70 px-2 py-0.5 text-[11px] font-medium text-emerald-800">
            <ShieldCheck className="h-3.5 w-3.5 text-emerald-600 shrink-0" />
            Quote Verified on Page {omission.page_number}
            <span className="font-mono text-[10px] text-emerald-700/80 ml-0.5">
              ({Math.round(omission.match_confidence * 100)}%)
            </span>
          </span>
          {omission.reanchored_from_page !== null && (
            <span
              className="inline-flex items-center gap-1 rounded-md border border-indigo-200 bg-indigo-50 px-2 py-0.5 text-[11px] font-medium text-indigo-800"
              title={`Originally cited page ${omission.reanchored_from_page}; deterministically re-anchored to page ${omission.page_number}.`}
            >
              <CornerDownRight className="h-3 w-3 shrink-0" />
              Re-anchored p.{omission.reanchored_from_page} → p.{omission.page_number}
            </span>
          )}
        </div>
      </div>
    </button>
  );
}
