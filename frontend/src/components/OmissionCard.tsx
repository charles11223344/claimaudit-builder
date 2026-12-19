import type { ReactNode } from "react";
import { Check } from "lucide-react";
import { useI18n } from "../i18n";
import type {
  FeedbackRecordState,
  FeedbackSubmission,
  VerifiedOmission,
} from "../types";
import { FeedbackBar } from "./FeedbackBar";

interface OmissionCardProps {
  omission: VerifiedOmission;
  isSelected: boolean;
  onSelect: (omission: VerifiedOmission) => void;
  feedback?: FeedbackRecordState;
  onFeedback?: (submission: FeedbackSubmission) => Promise<void>;
  mobileInlineEvidence?: ReactNode;
}

export function OmissionCard({
  omission,
  isSelected,
  onSelect,
  feedback,
  onFeedback,
  mobileInlineEvidence,
}: OmissionCardProps) {
  const { t } = useI18n();
  return (
    <div
      role="button"
      tabIndex={0}
      onClick={() => onSelect(omission)}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          onSelect(omission);
        }
      }}
      className={`group relative w-full text-left rounded-[18px] border transition-all duration-200 cursor-pointer focus:outline-none focus-visible:ring-2 focus-visible:ring-[#af52de]/40 ${
        isSelected
          ? "bg-white border-[#af52de]/45 ring-2 ring-[#af52de]/16 shadow-[0_8px_24px_-12px_rgba(175,82,222,0.24)]"
          : "bg-white border-black/[0.055] shadow-[0_1px_2px_rgba(0,0,0,0.025)] hover:border-[#af52de]/35 hover:shadow-[0_6px_18px_-12px_rgba(175,82,222,0.16)]"
      }`}
      aria-pressed={isSelected}
    >
      <span
        className={`absolute top-3.5 bottom-3.5 left-1.5 w-[3px] rounded-full bg-[#af52de] transition-opacity ${
          isSelected ? "opacity-100" : "opacity-65"
        }`}
        aria-hidden="true"
      />

      <div className="pl-5 pr-4 py-4 space-y-2.5">
        {/* Top Row: Omitted Pill + Verified Page */}
        <div className="flex flex-wrap items-center justify-between gap-2 text-[11.5px]">
          <div className="inline-flex flex-wrap items-center gap-1.5">
            <span className="inline-flex items-center gap-1.5 rounded-full bg-[#af52de]/12 px-2.5 py-0.5 font-medium text-[#7e22ce]">
              <span className="h-1.5 w-1.5 rounded-full bg-[#af52de]" />
              {t("In the source, missing from summary", "原文有写，摘要遗漏")}
            </span>
            {omission.severity === "HIGH" && (
              <span className="text-[11px] font-medium text-[#c81e1e]">
                {t("High risk", "高风险")}
              </span>
            )}
          </div>

          <span
            className="inline-flex items-center gap-1 font-mono text-[11px] text-[#6e6e73] tabular-nums"
            title={
              omission.reanchored_from_page !== null
                ? t(
                    `Verified on Page ${omission.page_number} (re-anchored from Page ${omission.reanchored_from_page})`,
                    `已在第 ${omission.page_number} 页核实（从第 ${omission.reanchored_from_page} 页重锚）`
                  )
                : t(`Verified on Page ${omission.page_number}`, `已在第 ${omission.page_number} 页核实`)
            }
          >
            <Check className="h-3 w-3 text-[#34c759]" strokeWidth={2.5} />
            {omission.reanchored_from_page !== null
              ? `p.${omission.reanchored_from_page} → p.${omission.page_number}`
              : t(`Page ${omission.page_number}`, `第 ${omission.page_number} 页`)}
          </span>
        </div>

        {/* Title */}
        <p className="text-[14px] font-medium leading-[1.45] tracking-[-0.01em] text-[#1d1d1f]">
          {omission.title}
        </p>

        {/* Key Omitted Figure */}
        {omission.key_value && (
          <div className="inline-flex items-center rounded-full bg-[#af52de]/[0.09] px-3 py-1 font-mono text-[11.5px] font-medium text-[#6b21a8] tabular-nums">
            {omission.key_value}
          </div>
        )}

        {/* Why it matters */}
        <p className="text-[12.5px] leading-[1.5] text-[#6e6e73]">
          {omission.why_it_matters}
        </p>

        {onFeedback && (
          <FeedbackBar
            itemId={omission.id}
            itemType="omission"
            value={feedback}
            onSubmit={onFeedback}
          />
        )}

        {isSelected && mobileInlineEvidence && (
          <div
            className="lg:hidden pt-3 mt-2 border-t border-black/[0.07]"
            onClick={(e) => e.stopPropagation()}
          >
            {mobileInlineEvidence}
          </div>
        )}
      </div>
    </div>
  );
}
