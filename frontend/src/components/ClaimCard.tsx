import type { ReactNode } from "react";
import { ArrowRight, Check, Loader2, Sparkles } from "lucide-react";
import { useI18n } from "../i18n";
import type {
  AuditedClaim,
  FeedbackRecordState,
  FeedbackSubmission,
  Verdict,
} from "../types";
import { FeedbackBar } from "./FeedbackBar";

export interface SingleFixAction {
  label: string;
  loading?: boolean;
  onTrigger: () => void;
}

interface ClaimCardProps {
  claim: AuditedClaim;
  isSelected: boolean;
  onSelect: (claim: AuditedClaim) => void;
  feedback?: FeedbackRecordState;
  onFeedback?: (submission: FeedbackSubmission) => Promise<void>;
  singleFixAction?: SingleFixAction;
  justFlippedFrom?: Verdict | null;
  mobileInlineEvidence?: ReactNode;
}

const VERDICT_META: Record<
  Verdict,
  {
    label: string;
    labelZh: string;
    dot: string;
    pillBg: string;
    pillText: string;
    bar: string;
    selectedClass: string;
  }
> = {
  CONTRADICTED: {
    label: "Contradicted",
    labelZh: "与原文矛盾",
    dot: "bg-[#ff3b30]",
    pillBg: "bg-[#ff3b30]/10",
    pillText: "text-[#c81e1e]",
    bar: "bg-[#ff3b30]",
    selectedClass:
      "bg-white border-[#ff3b30]/40 ring-2 ring-[#ff3b30]/15 shadow-[0_8px_24px_-12px_rgba(255,59,48,0.22)]",
  },
  SUPPORTED: {
    label: "Supported",
    labelZh: "原文已证实",
    dot: "bg-[#34c759]",
    pillBg: "bg-[#34c759]/12",
    pillText: "text-[#15803d]",
    bar: "bg-[#34c759]",
    selectedClass:
      "bg-white border-[#34c759]/45 ring-2 ring-[#34c759]/15 shadow-[0_8px_24px_-12px_rgba(52,199,89,0.22)]",
  },
  PARTIAL: {
    label: "Partial",
    labelZh: "部分一致",
    dot: "bg-[#ff9500]",
    pillBg: "bg-[#ff9500]/12",
    pillText: "text-[#b45309]",
    bar: "bg-[#ff9500]",
    selectedClass:
      "bg-white border-[#ff9500]/45 ring-2 ring-[#ff9500]/16 shadow-[0_8px_24px_-12px_rgba(255,149,0,0.22)]",
  },
  UNSUPPORTED: {
    label: "No evidence found",
    labelZh: "原文未找到依据",
    dot: "bg-[#8e8e93]",
    pillBg: "bg-black/[0.055]",
    pillText: "text-[#424245]",
    bar: "bg-[#aeaeb2]",
    selectedClass:
      "bg-white border-black/20 ring-2 ring-black/[0.06] shadow-[0_8px_24px_-14px_rgba(0,0,0,0.16)]",
  },
  NEEDS_REVIEW: {
    label: "Needs manual review",
    labelZh: "需人工复核",
    dot: "bg-[#ff9500]",
    pillBg: "bg-[#ff9500]/12",
    pillText: "text-[#b45309]",
    bar: "bg-[#ff9500]",
    selectedClass:
      "bg-white border-[#ff9500]/45 ring-2 ring-[#ff9500]/16 shadow-[0_8px_24px_-12px_rgba(255,149,0,0.22)]",
  },
  OPINION: {
    label: "Opinion",
    labelZh: "主观观点",
    dot: "bg-[#c7c7cc]",
    pillBg: "bg-black/[0.04]",
    pillText: "text-[#6e6e73]",
    bar: "bg-[#d1d1d6]",
    selectedClass:
      "bg-white border-black/18 ring-2 ring-black/[0.05] shadow-[0_8px_24px_-14px_rgba(0,0,0,0.14)]",
  },
};

export function ClaimCard({
  claim,
  isSelected,
  onSelect,
  feedback,
  onFeedback,
  singleFixAction,
  justFlippedFrom = null,
  mobileInlineEvidence,
}: ClaimCardProps) {
  const { t } = useI18n();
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
    <div
      role="button"
      tabIndex={0}
      onClick={() => onSelect(claim)}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          onSelect(claim);
        }
      }}
      className={`group relative w-full text-left rounded-[18px] border transition-all duration-200 cursor-pointer focus:outline-none focus-visible:ring-2 focus-visible:ring-[#0071e3]/40 ${
        isSelected
          ? meta.selectedClass
          : "bg-white border-black/[0.055] shadow-[0_1px_2px_rgba(0,0,0,0.025)] hover:border-black/[0.12] hover:shadow-[0_6px_18px_-12px_rgba(0,0,0,0.14)]"
      }`}
      aria-pressed={isSelected}
    >
      {/* Floating Apple-style inset vertical indicator pill */}
      <span
        className={`absolute top-3.5 bottom-3.5 left-1.5 w-[3px] rounded-full transition-opacity ${meta.bar} ${
          isSelected ? "opacity-100" : "opacity-65"
        }`}
        aria-hidden="true"
      />

      <div className="pl-5 pr-4 py-4 space-y-2.5">
        {/* Top Row: Verdict Pill + Verified Page Citation */}
        <div className="flex flex-wrap items-center justify-between gap-2 text-[11.5px]">
          <div className="inline-flex flex-wrap items-center gap-1.5">
            <span
              className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 font-medium ${meta.pillBg} ${meta.pillText}`}
            >
              <span className={`h-1.5 w-1.5 rounded-full ${meta.dot}`} />
              {t(meta.label, meta.labelZh)}
            </span>
            {justFlippedFrom === "CONTRADICTED" && claim.verdict === "SUPPORTED" && (
              <span className="inline-flex items-center gap-1 rounded-full bg-[#34c759]/18 px-2.5 py-0.5 text-[11px] font-semibold text-[#15803d]">
                <Check className="h-3 w-3" strokeWidth={2.5} />
                {t("Contradicted → Supported", "由矛盾变为已证实")}
              </span>
            )}
          </div>

          {claim.citation_verified && claim.page_number !== null ? (
            <span
              className="inline-flex items-center gap-1 font-mono text-[11px] text-[#6e6e73] tabular-nums"
              title={
                claim.reanchored_from_page !== null
                  ? t(
                      `Quote verified on Page ${claim.page_number} (re-anchored from Page ${claim.reanchored_from_page})`,
                      `引文已在第 ${claim.page_number} 页核实（已从第 ${claim.reanchored_from_page} 页自动重锚）`
                    )
                  : t(`Quote verified on Page ${claim.page_number}`, `引文已在第 ${claim.page_number} 页核实`)
              }
            >
              <Check className="h-3 w-3 text-[#34c759]" strokeWidth={2.5} />
              {claim.reanchored_from_page !== null
                ? `p.${claim.reanchored_from_page} → p.${claim.page_number}`
                : t(`Page ${claim.page_number}`, `第 ${claim.page_number} 页`)}
            </span>
          ) : claim.unverified_citation ? (
            <span className="text-[11px] font-medium text-[#b45309]">
              {t("Citation unverified · Needs review", "引用未核实 · 待复核")}
            </span>
          ) : (
            <span className="text-[11px] text-[#86868b]">
              {claim.verdict === "OPINION"
                ? t("Not scored", "不计分")
                : t("No source match", "原文无匹配")}
            </span>
          )}
        </div>

        {/* Claim Statement */}
        <p className="text-[14px] font-medium leading-[1.45] tracking-[-0.01em] text-[#1d1d1f]">
          {claim.claim_text}
        </p>

        {/* Inline Diff Capsule */}
        {showNumericDiff && (
          <div className="inline-flex flex-wrap items-center gap-1.5 rounded-full bg-[#f5f5f7] border border-black/[0.04] px-3 py-1 font-mono text-[11.5px] tabular-nums">
            <span className="text-[#c81e1e] line-through decoration-[#ff3b30]/60">
              {claim.claimed_value}
            </span>
            <ArrowRight className="h-3 w-3 text-[#86868b]" />
            <span className="font-semibold text-[#15803d]">
              {claim.source_value}
            </span>
          </div>
        )}

        {/* Concise Rationale */}
        <p className="text-[12.5px] leading-[1.5] text-[#6e6e73]">
          {claim.explanation}
        </p>

        {claim.verdict === "UNSUPPORTED" && (
          <p className="text-[11.5px] leading-snug text-[#86868b]">
            {t(
              "Not found in this document — this means no supporting quote was located, not necessarily that it is false.",
              "原文中未检索到支撑句——这表示文档里找不到依据，并不一定代表该说法为假。"
            )}
          </p>
        )}

        {claim.verdict === "NEEDS_REVIEW" && (
          <p className="text-[11.5px] leading-snug text-[#92400e]">
            {t(
              "Extraction or citation anchoring was uncertain — check this passage directly on the source page.",
              "扫描或引用锚定存在不确定性——建议直接对照原文页人工复核。"
            )}
          </p>
        )}

        {singleFixAction && (
          <div className="pt-0.5">
            <button
              type="button"
              disabled={singleFixAction.loading}
              onClick={(e) => {
                e.stopPropagation();
                singleFixAction.onTrigger();
              }}
              className="inline-flex items-center gap-1.5 rounded-full bg-[#0071e3] px-3.5 py-1.5 text-[12px] font-medium text-white shadow-[0_2px_8px_-2px_rgba(0,113,227,0.45)] hover:bg-[#0077ed] active:scale-[0.98] transition-all cursor-pointer disabled:opacity-55"
            >
              {singleFixAction.loading ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Sparkles className="h-3.5 w-3.5" />
              )}
              <span>{singleFixAction.label}</span>
            </button>
          </div>
        )}

        {onFeedback && (
          <FeedbackBar
            itemId={claim.id}
            itemType="claim"
            currentVerdict={claim.verdict}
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
