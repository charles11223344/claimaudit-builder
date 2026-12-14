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
      ? [{ key: "CONTRADICTED" as const, label: t("Contradicted", "矛盾"), count: counts.contradicted, dot: "bg-[#ff3b30]" }]
      : []),
    ...(omissionCount > 0
      ? [{ key: "OMISSIONS" as const, label: t("Omitted", "漏项"), count: omissionCount, dot: "bg-[#af52de]" }]
      : []),
    ...(counts.unsupported > 0
      ? [{ key: "UNSUPPORTED" as const, label: t("Unsupported", "无依据"), count: counts.unsupported, dot: "bg-[#8e8e93]" }]
      : []),
    ...(needsReviewCount > 0
      ? [{ key: "NEEDS_REVIEW" as const, label: t("Needs review", "待复核"), count: needsReviewCount, dot: "bg-[#ff9500]" }]
      : []),
    ...(counts.partial > 0
      ? [{ key: "PARTIAL" as const, label: t("Partial", "部分一致"), count: counts.partial, dot: "bg-[#ff9500]" }]
      : []),
    ...(counts.supported > 0
      ? [{ key: "SUPPORTED" as const, label: t("Supported", "已证实"), count: counts.supported, dot: "bg-[#34c759]" }]
      : []),
  ];

  return (
    <section className="apple-surface rounded-[22px]">
      {audit.scanned_pdf_warning && (
        <div className="flex items-center gap-2 rounded-t-[22px] border-b border-[#ff9500]/20 bg-[#ff9500]/[0.08] px-5 py-2.5 text-[12px] text-[#92400e]">
          <AlertTriangle className="h-4 w-4 text-[#d97706] shrink-0" />
          <span>
            {t(
              "Low extractable text detected — try a sharper, well-lit photo or a higher-resolution scan.",
              "检测到的可提取文字较少——建议重拍更清晰、光线充足的照片或上传更高分辨率的扫描件。"
            )}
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
                    <div className="font-semibold text-white mb-1.5">
                      {t("Trust Score Formula", "可信度评分公式")}
                    </div>
                    <code className="block rounded-xl bg-white/10 px-2.5 py-2 font-mono text-[11px] text-[#ffd60a]">
                      ({audit.formula_note}) × 100
                    </code>
                    <p className="mt-2 font-mono text-[11px] text-white/80 tabular-nums">
                      ({counts.supported} + 0.5×{counts.partial} − 0.5×{counts.contradicted}) /{" "}
                      {counts.total_verifiable} = {audit.trust_score}/100
                    </p>
                    <p className="mt-1.5 text-[11px] text-white/55">
                      {t(
                        `Opinions (${counts.opinion}) and citation-review items (${needsReviewCount}) are excluded. Omitted risks (${omissionCount}) are listed separately.`,
                        `主观观点（${counts.opinion}）和待复核引用（${needsReviewCount}）不计入分母，遗漏风险（${omissionCount}）单独列出。`
                      )}
                    </p>
                  </div>
                )}
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1.5 text-[12.5px] text-[#6e6e73] mt-1">
              <span className="tabular-nums">
                {t(`Trust Score ${audit.trust_score}/100`, `可信度 ${audit.trust_score}/100`)}
              </span>
              <span className="text-black/15">·</span>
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
              {audit.inference && (
                <>
                  <span className="text-black/15">·</span>
                  <span
                    className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium tabular-nums ${
                      audit.inference.mode === "live"
                        ? audit.inference.fallback_used
                          ? "bg-[#ff9500]/14 text-[#92400e]"
                          : "bg-[#0071e3]/10 text-[#005bb5]"
                        : "bg-black/[0.055] text-[#6e6e73]"
                    }`}
                    title={
                      audit.inference.mode === "live"
                        ? `Live inference via ${audit.inference.provider} (${audit.inference.model}) · ${Math.round(audit.inference.latency_ms)} ms · ${audit.inference.llm_calls} LLM call(s)${audit.inference.fallback_used ? ` · fallback used (${audit.inference.fallback_reason || "primary failed"})` : ""}`
                        : "Synthetic / deterministic mock mode — no live LLM call was executed"
                    }
                  >
                    <span>
                      {audit.inference.mode === "live"
                        ? `Live · ${audit.inference.provider}`
                        : "Mock demo"}
                    </span>
                    {audit.inference.fallback_used && <span>(fallback)</span>}
                    {audit.inference.latency_ms > 0 && (
                      <span className="opacity-75">
                        · {Math.round(audit.inference.latency_ms)}ms
                      </span>
                    )}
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
              {hasFixableIssues && (
                <>
                  <button
                    type="button"
                    onClick={onOpenRewrite}
                    className="ml-0.5 inline-flex items-center gap-1 rounded-full bg-[#0071e3]/10 px-2.5 py-0.5 text-[11.5px] font-medium text-[#0071e3] hover:bg-[#0071e3]/16 active:scale-[0.97] transition-all cursor-pointer"
                  >
                    <Sparkles className="h-3 w-3" />
                    <span>{t("Fix summary", "修正摘要")}</span>
                  </button>
                  {onOpenEmail && (
                    <button
                      type="button"
                      onClick={onOpenEmail}
                      className="inline-flex items-center gap-1 rounded-full bg-black/[0.055] px-2.5 py-0.5 text-[11.5px] font-medium text-[#1d1d1f] hover:bg-black/[0.1] active:scale-[0.97] transition-all cursor-pointer"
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
                  className="inline-flex items-center gap-1 rounded-full bg-[#1d1d1f] px-2.5 py-0.5 text-[11.5px] font-medium text-white hover:bg-[#2c2c2e] active:scale-[0.97] transition-all cursor-pointer"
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
                className="inline-flex items-center gap-1 rounded-full bg-black/[0.055] px-2.5 py-0.5 text-[11.5px] font-medium text-[#1d1d1f] hover:bg-black/[0.1] active:scale-[0.97] transition-all cursor-pointer"
              >
                <ImageDown className="h-3 w-3 text-[#6e6e73]" />
                <span>{t("Share card", "战报图")}</span>
              </button>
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
