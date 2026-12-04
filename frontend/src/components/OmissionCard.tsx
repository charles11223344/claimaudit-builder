import { Check } from "lucide-react";
import type { VerifiedOmission } from "../types";

interface OmissionCardProps {
  omission: VerifiedOmission;
  isSelected: boolean;
  onSelect: (omission: VerifiedOmission) => void;
}

export function OmissionCard({
  omission,
  isSelected,
  onSelect,
}: OmissionCardProps) {
  return (
    <button
      type="button"
      onClick={() => onSelect(omission)}
      className={`relative w-full text-left rounded-xl border transition-all overflow-hidden cursor-pointer ${
        isSelected
          ? "border-violet-300 bg-violet-50/40 ring-1 ring-violet-300"
          : "border-slate-200 bg-white hover:border-violet-300"
      }`}
      aria-pressed={isSelected}
    >
      <span className="absolute inset-y-0 left-0 w-1 bg-violet-500" aria-hidden="true" />

      <div className="pl-4 pr-4 py-3.5 space-y-2">
        {/* Top Row: Omitted + Verified Page */}
        <div className="flex items-center justify-between gap-2 text-xs">
          <span className="inline-flex items-center gap-1.5 font-semibold text-violet-700">
            <span className="h-2 w-2 rounded-full bg-violet-500" />
            Omitted
            {omission.severity === "HIGH" && (
              <span className="ml-0.5 text-[11px] font-medium text-rose-600">
                · High risk
              </span>
            )}
          </span>

          <span
            className="inline-flex items-center gap-1 font-mono text-[11px] text-slate-500"
            title={
              omission.reanchored_from_page !== null
                ? `Verified on Page ${omission.page_number} (re-anchored from Page ${omission.reanchored_from_page})`
                : `Verified on Page ${omission.page_number}`
            }
          >
            <Check className="h-3 w-3 text-emerald-600" />
            {omission.reanchored_from_page !== null
              ? `p.${omission.reanchored_from_page} → p.${omission.page_number}`
              : `Page ${omission.page_number}`}
          </span>
        </div>

        {/* Title */}
        <p className="text-sm font-medium leading-snug text-slate-900">
          {omission.title}
        </p>

        {/* Key Omitted Figure */}
        {omission.key_value && (
          <div className="inline-flex items-center rounded-lg bg-violet-50 px-2.5 py-1 font-mono text-xs font-medium text-violet-900">
            {omission.key_value}
          </div>
        )}

        {/* Why it matters */}
        <p className="text-xs leading-relaxed text-slate-500">
          {omission.why_it_matters}
        </p>
      </div>
    </button>
  );
}
