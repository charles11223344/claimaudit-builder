import { useState } from "react";
import { AlertTriangle, HelpCircle, ImageDown, Link2, Mail, MessageSquareText, Sparkles } from "lucide-react";
import { useI18n } from "../i18n";
import type { AuditResponse, VerdictFilter } from "../types";
import { downloadAuditShareCard } from "../utils/shareCard";

interface ScoreHeaderProps {
  audit: AuditResponse;
  isSampleDemo?: boolean;
  activeTab: "audit" | "ask";
  onTabChange: (tab: "audit" | "ask") => void;
  askCount?: number;
  activeFilter: VerdictFilter;
  onFilterChange: (filter: VerdictFilter) => void;
  onOpenRewrite: () => void;
  onOpenEmail?: () => void;
  onOpenShareReport?: () => void;
}

const LENS_LABELS: Record<string, [string, string]> = {
  legal: ["Legal & Lease", "合同 / 租约"],
  financial: ["Financial", "财报 / 金融"],
  research: ["Research", "学术 / 论文"],
};

function getScorePalette(score: number): { stroke: string; track: string } {
  if (score >= 80) return { stroke: "#34c759", track: "rgba(52,199,89,0.16)" };
  if (score >= 50) return { stroke: "#ff9500", track: "rgba(255,149,0,0.16)" };
  return { stroke: "#ff3b30", track: "rgba(255,59,48,0.16)" };
}

export function ScoreHeader({
  audit,
  isSampleDemo = false,
  activeTab,
  onTabChange,
  askCount = 0,
  activeFilter,
  onFilterChange,
  onOpenRewrite,
  onOpenEmail,
  onOpenShareReport,
}: ScoreHeaderProps) {
  const { t } = useI18n();
  const [showFormula, setShowFormula] = useState(false);
  const [showSummary, setShowSummary] = useState(false);

  const needsReviewCount = audit.counts.needs_review ?? 0;
  const hasFixableIssues =
    audit.counts.contradicted > 0 ||
    audit.counts.partial > 0 ||
    audit.counts.unsupported > 0 ||
    needsReviewCount > 0 ||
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
    { key: "ALL", label: t("All", "全部"), count: audit.claims.length + omissionCount },
    ...(counts.contradicted > 0
      ? [{ key: "CONTRADICTED" as const, label: t("Contradicted", "与原文矛盾"), count: counts.contradicted, dot: "bg-[#ff3b30]" }]
      : []),
    ...(omissionCount > 0
      ? [{ key: "OMISSIONS" as const, label: t("Missing from summary", "摘要遗漏"), count: omissionCount, dot: "bg-[#af52de]" }]
      : []),
    ...(counts.unsupported > 0
      ? [{ key: "UNSUPPORTED" as const, label: t("No evidence found", "原文未找到依据"), count: counts.unsupported, dot: "bg-[#8e8e93]" }]
      : []),
    ...(needsReviewCount > 0
      ? [{ key: "NEEDS_REVIEW" as const, label: t("Needs manual review", "需人工复核"), count: needsReviewCount, dot: "bg-[#ff9500]" }]
      : []),
    ...(counts.partial > 0
      ? [{ key: "PARTIAL" as const, label: t("Partial", "部分一致"), count: counts.partial, dot: "bg-[#ff9500]" }]
      : []),
    ...(counts.supported > 0
      ? [{ key: "SUPPORTED" as const, label: t("Supported", "原文已证实"), count: counts.supported, dot: "bg-[#34c759]" }]
      : []),
  ];

  const showExtractionReviewNote = Boolean(
    audit.scanned_pdf_warning || audit.ocr_used || audit.vision_ocr_used || needsReviewCount > 0
  );

  return (
    <section className="apple-surface rounded-[22px]">
      {showExtractionReviewNote && (
        <div className="flex items-start gap-2 rounded-t-[22px] border-b border-[#ff9500]/20 bg-[#ff9500]/[0.08] px-5 py-2.5 text-[12px] leading-relaxed text-[#92400e]">
          <AlertTriangle className="h-4 w-4 text-[#d97706] shrink-0 mt-0.5" />
          <span>
            {audit.scanned_pdf_warning
              ? t(
                  "Low extractable text detected — scanned or table text may be incomplete. Items marked 'Needs manual review' should be checked directly against the page rather than relying on the overall score.",
                  "检测到可提取文字较少——扫描件或复杂表格可能存在提取偏差。标为「需人工复核」的条目请直接对照原文页检查，不要只看总分。"
                )
              : needsReviewCount > 0
                ? t(
                    `${needsReviewCount} ${needsReviewCount === 1 ? "item needs" : "items need"} manual review because citation anchoring or table extraction was uncertain — inspect directly against the source page.`,
                    `有 ${needsReviewCount} 条因引用锚定或表格提取存在不确定性，需要直接对照原文页人工复核。`
                  )
                : t(
                    "OCR was used to extract text from this scan or photo — double-check critical figures directly on the highlighted page.",
                    "本文档经过 OCR 文字识别——关键数字请直接对照右侧高亮原页复核。"
                  )}
          </span>
        </div>
      )}

      {/* Issues-First Headline Strip (Shown BEFORE Trust Score) */}
      <div className="border-b border-black/[0.05] px-5 sm:px-6 pt-4 pb-3.5 space-y-3">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div className="min-w-0 space-y-1">
            <h1 className="text-[17px] sm:text-[19px] font-semibold tracking-[-0.025em] text-[#1d1d1f] truncate">
              {audit.document_title}
            </h1>
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[12px] text-[#6e6e73]">
              <span className="tabular-nums">
                {audit.source_page_range && audit.original_page_count
                  ? t(
                      `${audit.page_count}p (selected ${audit.source_page_range} of ${audit.original_page_count})`,
                      `${audit.page_count} 页（已选第 ${audit.source_page_range} / ${audit.original_page_count} 页）`
                    )
                  : t(
                      `${audit.page_count} ${audit.page_count === 1 ? "page" : "pages"}`,
                      `${audit.page_count} 页`
                    )}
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
                    {t(LENS_LABELS[audit.lens][0], LENS_LABELS[audit.lens][1])}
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
                    {showSummary
                      ? t("Hide summary", "收起摘要")
                      : t("View summary", "查看摘要")}
                  </button>
                </>
              )}
            </div>
          </div>

          {/* Secondary Trust Score Badge + Formula Tooltip */}
          <div className="flex items-center gap-2.5 shrink-0 rounded-2xl border border-black/[0.06] bg-[#f5f5f7]/75 px-3 py-1.5">
            <div className="relative h-[40px] w-[40px] shrink-0">
              <svg className="h-[40px] w-[40px] -rotate-90" viewBox="0 0 58 58" aria-hidden="true">
                <circle
                  cx="29"
                  cy="29"
                  r={radius}
                  fill="none"
                  stroke={palette.track}
                  strokeWidth="6"
                />
                <circle
                  cx="29"
                  cy="29"
                  r={radius}
                  fill="none"
                  stroke={palette.stroke}
                  strokeWidth="6"
                  strokeLinecap="round"
                  strokeDasharray={circumference}
                  strokeDashoffset={offset}
                  className="transition-all duration-700"
                />
              </svg>
              <div className="absolute inset-0 flex items-center justify-center text-[13px] font-semibold tracking-[-0.03em] text-[#1d1d1f] tabular-nums">
                {audit.trust_score}
              </div>
            </div>
            <div className="text-left">
              <div className="flex items-center gap-1 text-[12px] font-semibold text-[#1d1d1f] tabular-nums">
                <span>{t(`Trust Score ${audit.trust_score}/100`, `可信指数 ${audit.trust_score}/100`)}</span>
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
                    <HelpCircle className="h-3.5 w-3.5" />
                  </button>
                  {showFormula && (
                    <div className="absolute right-0 top-full z-30 mt-2 w-76 rounded-2xl bg-[#1d1d1f]/95 backdrop-blur-xl p-4 text-[12px] text-white/85 shadow-[0_18px_40px_-12px_rgba(0,0,0,0.35)] border border-white/10 animate-apple-scale-in">
                      <div className="font-semibold text-white mb-1">
                        {t("Trust Score Formula", "可信指数计算公式")}
                      </div>
                      <p className="text-[11px] text-white/70 mb-2">
                        {t(
                          "Weighted summary index — not an accuracy percentage or probability that the text is true.",
                          "加权核验指数——并非准确率或内容为真的概率，请以具体核验项为准。"
                        )}
                      </p>
                      <code className="block rounded-xl bg-white/10 px-2.5 py-2 font-mono text-[11px] text-[#ffd60a]">
                        ({audit.formula_note}) × 100
                      </code>
                      <p className="mt-2 font-mono text-[11px] text-white/80 tabular-nums">
                        ({counts.supported} + 0.5×{counts.partial} − 0.5×{counts.contradicted}) /{" "}
                        {counts.total_verifiable} = {audit.trust_score}/100
                      </p>
                      <p className="mt-1.5 text-[11px] text-white/55">
                        {t(
                          `Opinions (${counts.opinion}) and manual-review items (${needsReviewCount}) are excluded. Omitted risks (${omissionCount}) are listed separately.`,
                          `主观观点（${counts.opinion}）和需人工复核项（${needsReviewCount}）不计入分母，遗漏条款（${omissionCount}）单独列出。`
                        )}
                      </p>
                    </div>
                  )}
                </div>
              </div>
              <div className="text-[10.5px] text-[#6e6e73]">
                {t("Weighted index · not a probability", "加权指数 · 非准确率或概率")}
              </div>
            </div>
          </div>
        </div>

        {/* Clickable Primary Issue Chips (Click any issue chip to jump straight to source) */}
        <div className="flex flex-wrap items-center gap-2">
          {counts.contradicted > 0 && (
            <button
              type="button"
              onClick={() => onFilterChange("CONTRADICTED")}
              className={`inline-flex items-center gap-2 rounded-2xl border px-3.5 py-2 text-[13px] font-semibold transition-all cursor-pointer active:scale-[0.98] ${
                activeFilter === "CONTRADICTED"
                  ? "border-[#ff3b30] bg-[#ff3b30] text-white shadow-[0_4px_14px_-4px_rgba(255,59,48,0.5)]"
                  : "border-[#ff3b30]/25 bg-[#ff3b30]/[0.08] text-[#b91c1c] hover:bg-[#ff3b30]/[0.14]"
              }`}
            >
              <span className="font-mono text-[15px] tabular-nums">{counts.contradicted}</span>
              <span>
                {t(
                  counts.contradicted === 1 ? "Contradicted by source" : "Contradicted by source",
                  "处与原文矛盾"
                )}
              </span>
            </button>
          )}
          {omissionCount > 0 && (
            <button
              type="button"
              onClick={() => onFilterChange("OMISSIONS")}
              className={`inline-flex items-center gap-2 rounded-2xl border px-3.5 py-2 text-[13px] font-semibold transition-all cursor-pointer active:scale-[0.98] ${
                activeFilter === "OMISSIONS"
                  ? "border-[#af52de] bg-[#af52de] text-white shadow-[0_4px_14px_-4px_rgba(175,82,222,0.5)]"
                  : "border-[#af52de]/25 bg-[#af52de]/[0.08] text-[#7e22ce] hover:bg-[#af52de]/[0.14]"
              }`}
            >
              <span className="font-mono text-[15px] tabular-nums">{omissionCount}</span>
              <span>{t("Missing from summary", "处原文有写但摘要遗漏")}</span>
            </button>
          )}
          {counts.unsupported > 0 && (
            <button
              type="button"
              onClick={() => onFilterChange("UNSUPPORTED")}
              className={`inline-flex items-center gap-2 rounded-2xl border px-3.5 py-2 text-[13px] font-semibold transition-all cursor-pointer active:scale-[0.98] ${
                activeFilter === "UNSUPPORTED"
                  ? "border-[#1d1d1f] bg-[#1d1d1f] text-white"
                  : "border-black/12 bg-black/[0.045] text-[#3a3a3c] hover:bg-black/[0.08]"
              }`}
            >
              <span className="font-mono text-[15px] tabular-nums">{counts.unsupported}</span>
              <span>{t("No evidence found", "处原文未找到依据")}</span>
            </button>
          )}
          {needsReviewCount > 0 && (
            <button
              type="button"
              onClick={() => onFilterChange("NEEDS_REVIEW")}
              className={`inline-flex items-center gap-2 rounded-2xl border px-3.5 py-2 text-[13px] font-semibold transition-all cursor-pointer active:scale-[0.98] ${
                activeFilter === "NEEDS_REVIEW"
                  ? "border-[#ff9500] bg-[#ff9500] text-white"
                  : "border-[#ff9500]/30 bg-[#ff9500]/[0.09] text-[#92400e] hover:bg-[#ff9500]/[0.16]"
              }`}
            >
              <span className="font-mono text-[15px] tabular-nums">{needsReviewCount}</span>
              <span>{t("Needs manual review", "处需人工复核")}</span>
            </button>
          )}
          {!hasFixableIssues && (
            <div className="inline-flex items-center gap-2 rounded-2xl border border-[#34c759]/25 bg-[#34c759]/[0.08] px-3.5 py-2 text-[13px] font-semibold text-[#15803d]">
              <span>{t("All checked claims match the source", "所有已核验陈述均与原文一致")}</span>
            </div>
          )}
          <span className="text-[11.5px] text-[#86868b] ml-0.5 hidden sm:inline">
            {t("Click any item to jump straight to the source page", "点击任意问题直接定位原文高亮页")}
          </span>
        </div>
      </div>

      {/* Action Row & Filter Bar */}
      <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-3 px-5 sm:px-6 py-3">
        <div className="flex flex-wrap items-center gap-2 text-[12px]">
          {hasFixableIssues && (
            <>
              <button
                type="button"
                onClick={onOpenRewrite}
                className="inline-flex items-center gap-1 rounded-full bg-[#0071e3]/10 px-2.5 py-1 text-[11.5px] font-medium text-[#0071e3] hover:bg-[#0071e3]/16 active:scale-[0.97] transition-all cursor-pointer"
              >
                <Sparkles className="h-3 w-3" />
                <span>{t("Fix summary", "修正摘要")}</span>
              </button>
              {onOpenEmail && (
                <button
                  type="button"
                  onClick={onOpenEmail}
                  className="inline-flex items-center gap-1 rounded-full bg-black/[0.055] px-2.5 py-1 text-[11.5px] font-medium text-[#1d1d1f] hover:bg-black/[0.1] active:scale-[0.97] transition-all cursor-pointer"
                >
                  <Mail className="h-3 w-3 text-[#6e6e73]" />
                  <span>{t("Draft email", "生成邮件")}</span>
                </button>
              )}
            </>
          )}
          {onOpenShareReport && (
            <button
              type="button"
              onClick={onOpenShareReport}
              title={t(
                "Generate a read-only shareable report link or export annotated Markdown/PDF",
                "一键生成只读公开核验报告链接，或导出带纠错批注的 Markdown/PDF"
              )}
              className="inline-flex items-center gap-1 rounded-full bg-[#1d1d1f] px-2.5 py-1 text-[11.5px] font-medium text-white hover:bg-[#2c2c2e] active:scale-[0.97] transition-all cursor-pointer"
            >
              <Link2 className="h-3 w-3" />
              <span>{t("Share report", "公开报告链接")}</span>
            </button>
          )}
          <button
            type="button"
            onClick={() => downloadAuditShareCard(audit)}
            title={t(
              "Download 1200×630 shareable verification card PNG (no raw body text)",
              "下载 1200×630 高清核验战报图 PNG（不含敏感正文）"
            )}
            className="inline-flex items-center gap-1 rounded-full bg-black/[0.055] px-2.5 py-1 text-[11.5px] font-medium text-[#1d1d1f] hover:bg-black/[0.1] active:scale-[0.97] transition-all cursor-pointer"
          >
            <ImageDown className="h-3 w-3 text-[#6e6e73]" />
            <span>{t("Share card", "战报图")}</span>
          </button>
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
            <span>
              {activeTab === "ask"
                ? t("Back to Audit", "返回核对")
                : t("Ask PDF", "追问原文")}
            </span>
            {activeTab !== "ask" && askCount > 0 && (
              <span className="font-mono text-[11px] opacity-80 tabular-nums">{askCount}</span>
            )}
          </button>
        </div>
      </div>

      {isSampleDemo && (
        <div
          role="note"
          className={`flex items-center gap-2 border-t border-black/[0.05] bg-[#0071e3]/[0.045] px-6 py-2.5 text-[12px] leading-relaxed text-[#424245] ${
            showSummary && audit.summary_text ? "" : "rounded-b-[22px]"
          }`}
        >
          <span
            className="h-1.5 w-1.5 shrink-0 rounded-full bg-[#0071e3]"
            aria-hidden="true"
          />
          <span>
            {t(
              "Sample demo · Synthetic source document with an intentionally flawed summary so you can see how ClaimAudit flags contradictions and omissions.",
              "示例演示 · 内置合成原文搭配故意植入错误与遗漏的摘要，用于展示 ClaimAudit 如何标出矛盾与漏项。",
              "Démo exemple · Document source synthétique associé à un résumé volontairement erroné pour montrer comment ClaimAudit signale contradictions et omissions.",
              "Demo de ejemplo · Documento fuente sintético acompañado de un resumen con errores intencionados para mostrar cómo ClaimAudit señala contradicciones y omisiones."
            )}
          </span>
        </div>
      )}

      {showSummary && audit.summary_text && (
        <div className="border-t border-black/[0.05] bg-[#f5f5f7]/65 px-6 py-3.5 text-[13px] leading-relaxed text-[#424245] rounded-b-[22px]">
          {audit.summary_text}
        </div>
      )}
    </section>
  );
}
