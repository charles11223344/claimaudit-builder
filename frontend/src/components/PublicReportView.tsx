import { useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  AlertTriangle,
  ArrowRight,
  Check,
  CheckCircle2,
  Copy,
  Download,
  FileJson,
  FileSearch,
  HelpCircle,
  Image as ImageIcon,
  Loader2,
  ShieldCheck,
  Sparkles,
  X,
  XCircle,
} from "lucide-react";
import { ApiError, fetchPublicReport, resolveApiAssetUrl } from "../api";
import { useI18n } from "../i18n";
import type {
  AuditedClaim,
  PublicReportResponse,
  Verdict,
  VerdictFilter,
} from "../types";
import {
  buildMarkdownReport,
  downloadJsonReport,
  downloadMarkdownReport,
} from "../utils/exportReport";
import { LanguageSwitcher } from "./LanguageSwitcher";

interface PublicReportViewProps {
  shareId: string;
  onNavigateHome: () => void;
}

function getScorePalette(score: number): { stroke: string; track: string; text: string } {
  if (score >= 80) {
    return { stroke: "#34c759", track: "rgba(52,199,89,0.16)", text: "text-[#15803d]" };
  }
  if (score >= 50) {
    return { stroke: "#ff9500", track: "rgba(255,149,0,0.16)", text: "text-[#b45309]" };
  }
  return { stroke: "#ff3b30", track: "rgba(255,59,48,0.16)", text: "text-[#b91c1c]" };
}

function verdictPillStyle(verdict: Verdict): {
  bg: string;
  label: string;
  labelZh: string;
} {
  switch (verdict) {
    case "SUPPORTED":
      return {
        bg: "bg-[#34c759]/12 text-[#15803d]",
        label: "PASS · Supported",
        labelZh: "通过 · 已证实",
      };
    case "CONTRADICTED":
      return {
        bg: "bg-[#ff3b30]/12 text-[#b91c1c]",
        label: "FAIL · Contradicted",
        labelZh: "矛盾 · 与原文冲突",
      };
    case "PARTIAL":
      return {
        bg: "bg-[#ff9500]/14 text-[#b45309]",
        label: "PARTIAL",
        labelZh: "部分一致",
      };
    case "UNSUPPORTED":
      return {
        bg: "bg-black/[0.07] text-[#424245]",
        label: "No evidence found",
        labelZh: "原文未找到依据",
      };
    case "NEEDS_REVIEW":
      return {
        bg: "bg-[#ff9500]/14 text-[#b45309]",
        label: "Needs manual review",
        labelZh: "需人工复核",
      };
    case "OPINION":
      return {
        bg: "bg-[#0071e3]/10 text-[#0071e3]",
        label: "OPINION",
        labelZh: "主观观点",
      };
  }
}

export function PublicReportView({ shareId, onNavigateHome }: PublicReportViewProps) {
  const { t } = useI18n();
  const [report, setReport] = useState<PublicReportResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState<VerdictFilter>("ALL");
  const [expandedImages, setExpandedImages] = useState<Record<string, boolean>>({});
  const [lightboxUrl, setLightboxUrl] = useState<string | null>(null);
  const [copiedMd, setCopiedMd] = useState(false);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(null);
    fetchPublicReport(shareId)
      .then((data) => {
        if (!active) return;
        setReport(data);
        // Auto-expand evidence screenshots for contradicted claims & high-severity omissions
        const initial: Record<string, boolean> = {};
        for (const c of data.audit.claims) {
          if (c.verdict === "CONTRADICTED" && c.highlight_image_url) {
            initial[`claim_${c.id}`] = true;
          }
        }
        for (const o of data.audit.omissions) {
          if (o.severity === "HIGH" && o.highlight_image_url) {
            initial[`omission_${o.id}`] = true;
          }
        }
        setExpandedImages(initial);
      })
      .catch((err) => {
        if (!active) return;
        const msg =
          err instanceof ApiError
            ? err.detail
            : err instanceof Error
              ? err.message
              : "Could not load this shared audit report.";
        setError(msg);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [shareId]);

  const filteredClaims = useMemo<AuditedClaim[]>(() => {
    if (!report) return [];
    if (filter === "OMISSIONS") return [];
    if (filter === "ALL") return report.audit.claims;
    return report.audit.claims.filter((c) => c.verdict === filter);
  }, [report, filter]);

  const showOmissions = useMemo(() => {
    if (!report || report.audit.omissions.length === 0) return false;
    return filter === "ALL" || filter === "OMISSIONS";
  }, [report, filter]);

  const handleCopyMarkdown = async () => {
    if (!report) return;
    const md = buildMarkdownReport(report.audit, {
      correctedSummary: report.corrected_summary,
      shareUrl: window.location.href,
    });
    try {
      await navigator.clipboard.writeText(md);
      setCopiedMd(true);
      window.setTimeout(() => setCopiedMd(false), 2000);
    } catch {
      // ignore
    }
  };

  return (
    <div className="min-h-screen flex flex-col bg-[#f5f5f7] text-[#1d1d1f]">
      {/* Sticky Header */}
      <header className="sticky top-0 z-30 border-b border-black/[0.06] apple-glass pwa-safe-top">
        <div className="mx-auto flex max-w-[1040px] items-center justify-between gap-3 px-4 sm:px-6 h-[54px]">
          <button
            type="button"
            onClick={onNavigateHome}
            className="inline-flex items-center gap-2.5 cursor-pointer group"
          >
            <div className="flex h-7 w-7 items-center justify-center rounded-[8px] bg-gradient-to-b from-[#2c2c2e] to-[#141416] text-white shadow-xs">
              <ShieldCheck className="h-[15px] w-[15px] text-[#34c759]" strokeWidth={2.2} />
            </div>
            <span className="text-[15.5px] font-semibold tracking-[-0.024em] text-[#1d1d1f]">
              ClaimAudit
            </span>
            <span className="hidden sm:inline-flex rounded-full bg-black/[0.06] px-2.5 py-0.5 text-[11px] font-medium text-[#6e6e73]">
              {t("Read-Only Report", "只读核验报告")}
            </span>
          </button>

          <div className="flex items-center gap-2">
            {report && (
              <div className="hidden md:flex items-center gap-1 rounded-full bg-black/[0.045] p-0.5">
                <button
                  type="button"
                  onClick={() => void handleCopyMarkdown()}
                  className="inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-[11.5px] font-medium text-[#424245] hover:bg-white hover:text-[#1d1d1f] cursor-pointer"
                >
                  {copiedMd ? (
                    <Check className="h-3 w-3 text-[#15803d]" />
                  ) : (
                    <Copy className="h-3 w-3" />
                  )}
                  <span>{copiedMd ? t("Copied", "已复制") : "Copy MD"}</span>
                </button>
                <button
                  type="button"
                  onClick={() =>
                    downloadMarkdownReport(report.audit, {
                      correctedSummary: report.corrected_summary,
                      shareUrl: window.location.href,
                    })
                  }
                  className="inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-[11.5px] font-medium text-[#424245] hover:bg-white hover:text-[#1d1d1f] cursor-pointer"
                >
                  <Download className="h-3 w-3" />
                  <span>.md</span>
                </button>
                <button
                  type="button"
                  onClick={() => downloadJsonReport(report.audit)}
                  className="inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-[11.5px] font-medium text-[#424245] hover:bg-white hover:text-[#1d1d1f] cursor-pointer"
                >
                  <FileJson className="h-3 w-3" />
                  <span>.json</span>
                </button>
              </div>
            )}
            <LanguageSwitcher />
            <button
              type="button"
              onClick={onNavigateHome}
              className="inline-flex items-center gap-1.5 rounded-full bg-[#1d1d1f] px-3.5 py-1.5 text-[12px] font-medium text-white hover:bg-[#2c2c2e] transition-colors cursor-pointer"
            >
              <span>{t("Audit your doc", "核验我的文档")}</span>
              <ArrowRight className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto w-full max-w-[1040px] flex-1 px-4 sm:px-6 py-7 space-y-6">
        {loading ? (
          <div className="apple-surface rounded-[24px] p-12 flex flex-col items-center justify-center gap-3 text-[#6e6e73]">
            <Loader2 className="h-6 w-6 animate-spin text-[#0071e3]" />
            <p className="text-[13.5px]">
              {t("Loading verified audit report…", "正在加载只读核验报告…")}
            </p>
          </div>
        ) : error || !report ? (
          <div className="apple-surface rounded-[24px] p-10 text-center space-y-4 max-w-lg mx-auto my-8">
            <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl bg-[#ff3b30]/10 text-[#b91c1c]">
              <AlertCircle className="h-6 w-6" />
            </div>
            <h1 className="text-[18px] font-semibold text-[#1d1d1f]">
              {t("Report unavailable", "无法访问此核验报告")}
            </h1>
            <p className="text-[13.5px] leading-relaxed text-[#6e6e73]">
              {error ??
                t(
                  "This shared report may have expired or been revoked by its author.",
                  "该分享链接可能已过期，或已被创建者撤销。"
                )}
            </p>
            <button
              type="button"
              onClick={onNavigateHome}
              className="inline-flex items-center gap-2 rounded-full bg-[#1d1d1f] px-6 py-2.5 text-[13px] font-medium text-white hover:bg-[#2c2c2e] cursor-pointer"
            >
              <span>{t("Run a new ClaimAudit", "新建一次文档核验")}</span>
              <ArrowRight className="h-4 w-4" />
            </button>
          </div>
        ) : (
          <>
            {/* Top Proof Card */}
            {(() => {
              const { audit } = report;
              const palette = getScorePalette(audit.trust_score);
              const radius = 28;
              const circumference = 2 * Math.PI * radius;
              const offset = circumference - (audit.trust_score / 100) * circumference;
              const counts = audit.counts;
              const omissionCount = audit.omissions.length;

              const filters: { key: VerdictFilter; label: string; count: number }[] = [
                { key: "ALL", label: t("All", "全部"), count: audit.claims.length + omissionCount },
                ...(counts.contradicted > 0
                  ? [{ key: "CONTRADICTED" as const, label: t("Contradicted", "矛盾"), count: counts.contradicted }]
                  : []),
                ...(omissionCount > 0
                  ? [{ key: "OMISSIONS" as const, label: t("Omitted", "漏项"), count: omissionCount }]
                  : []),
                ...(counts.partial > 0
                  ? [{ key: "PARTIAL" as const, label: t("Partial", "部分一致"), count: counts.partial }]
                  : []),
                ...(counts.unsupported > 0
                  ? [{ key: "UNSUPPORTED" as const, label: t("Unsupported", "无依据"), count: counts.unsupported }]
                  : []),
                ...((counts.needs_review ?? 0) > 0
                  ? [{ key: "NEEDS_REVIEW" as const, label: t("Needs review", "待复核"), count: counts.needs_review }]
                  : []),
                ...(counts.supported > 0
                  ? [{ key: "SUPPORTED" as const, label: t("Supported", "已证实"), count: counts.supported }]
                  : []),
              ];

              return (
                <>
                  <section className="apple-surface rounded-[24px] p-6 space-y-5">
                    <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-5">
                      <div className="flex items-center gap-4 min-w-0">
                        <div className="relative h-[70px] w-[70px] shrink-0">
                          <svg className="h-[70px] w-[70px] -rotate-90" viewBox="0 0 70 70" aria-hidden="true">
                            <circle
                              cx="35"
                              cy="35"
                              r={radius}
                              fill="none"
                              stroke={palette.track}
                              strokeWidth="6.5"
                            />
                            <circle
                              cx="35"
                              cy="35"
                              r={radius}
                              fill="none"
                              stroke={palette.stroke}
                              strokeWidth="6.5"
                              strokeLinecap="round"
                              strokeDasharray={circumference}
                              strokeDashoffset={offset}
                            />
                          </svg>
                          <div className="absolute inset-0 flex flex-col items-center justify-center">
                            <span className="text-[19px] font-semibold tracking-[-0.03em] text-[#1d1d1f] tabular-nums leading-none">
                              {audit.trust_score}
                            </span>
                            <span className="text-[9px] font-medium text-[#86868b] mt-0.5">/100</span>
                          </div>
                        </div>

                        <div className="min-w-0 space-y-1">
                          <div className="inline-flex items-center gap-1.5 rounded-full bg-[#34c759]/12 px-2.5 py-0.5 text-[11px] font-semibold text-[#15803d]">
                            <ShieldCheck className="h-3.5 w-3.5" />
                            <span>{t("Verified Read-Only Audit Report", "ClaimAudit 确定性核验报告")}</span>
                          </div>
                          <h1 className="text-[20px] sm:text-[23px] font-semibold tracking-[-0.03em] text-[#1d1d1f] break-words">
                            {audit.document_title}
                          </h1>
                          <p className="text-[12px] text-[#6e6e73] flex flex-wrap items-center gap-x-2 gap-y-1">
                            <span>{t(`${audit.page_count} pages`, `共 ${audit.page_count} 页`)}</span>
                            <span>·</span>
                            <span>
                              {t("Verified", "核验日期")} {report.created_at.slice(0, 10)}
                            </span>
                            <span>·</span>
                            <span>
                              {t("Expires", "链接有效期至")} {report.expires_at.slice(0, 10)}
                            </span>
                          </p>
                        </div>
                      </div>

                      {/* Quick Verdict Counters */}
                      <div className="grid grid-cols-3 gap-2 shrink-0">
                        <div className="rounded-2xl bg-[#34c759]/[0.08] px-3.5 py-2.5 text-center">
                          <div className="text-[18px] font-semibold text-[#15803d] tabular-nums">
                            {counts.supported}
                          </div>
                          <div className="text-[10.5px] font-medium text-[#15803d]/80">
                            {t("Passed", "已证实")}
                          </div>
                        </div>
                        <div className="rounded-2xl bg-[#ff3b30]/[0.08] px-3.5 py-2.5 text-center">
                          <div className="text-[18px] font-semibold text-[#b91c1c] tabular-nums">
                            {counts.contradicted}
                          </div>
                          <div className="text-[10.5px] font-medium text-[#b91c1c]/80">
                            {t("Failed", "矛盾")}
                          </div>
                        </div>
                        <div className="rounded-2xl bg-[#af52de]/[0.09] px-3.5 py-2.5 text-center">
                          <div className="text-[18px] font-semibold text-[#7e22ce] tabular-nums">
                            {omissionCount}
                          </div>
                          <div className="text-[10.5px] font-medium text-[#7e22ce]/80">
                            {t("Omitted", "漏项")}
                          </div>
                        </div>
                      </div>
                    </div>

                    {/* Audited Summary */}
                    {audit.summary_text && (
                      <div className="rounded-2xl border border-black/[0.06] bg-[#f5f5f7]/70 p-4 space-y-1.5">
                        <div className="text-[11px] font-semibold uppercase tracking-[0.05em] text-[#86868b]">
                          {t("Audited Summary", "被核验的摘要")}
                        </div>
                        <p className="text-[13.5px] leading-relaxed text-[#1d1d1f]">
                          {audit.summary_text}
                        </p>
                      </div>
                    )}

                    {/* Evidence-Backed Corrected Summary (when included) */}
                    {report.corrected_summary && (
                      <div className="rounded-2xl border border-[#34c759]/25 bg-[#34c759]/[0.06] p-4 space-y-1.5">
                        <div className="inline-flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-[0.05em] text-[#15803d]">
                          <Sparkles className="h-3.5 w-3.5" />
                          <span>{t("Evidence-Backed Corrected Summary", "基于原文纠错后的摘要")}</span>
                        </div>
                        <p className="text-[13.5px] leading-relaxed text-[#14532d]">
                          {report.corrected_summary}
                        </p>
                      </div>
                    )}

                    {/* Filter Pills + Mobile Export Buttons */}
                    <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
                      <div className="flex flex-wrap items-center gap-1.5">
                        {filters.map((item) => (
                          <button
                            key={item.key}
                            type="button"
                            onClick={() => setFilter(item.key)}
                            className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-[12px] font-medium transition-all cursor-pointer ${
                              filter === item.key
                                ? "bg-[#1d1d1f] text-white"
                                : "bg-black/[0.05] text-[#424245] hover:bg-black/[0.09]"
                            }`}
                          >
                            <span>{item.label}</span>
                            <span className="font-mono text-[11px] opacity-75 tabular-nums">
                              {item.count}
                            </span>
                          </button>
                        ))}
                      </div>

                      <div className="flex md:hidden items-center gap-1.5">
                        <button
                          type="button"
                          onClick={() => void handleCopyMarkdown()}
                          className="inline-flex items-center gap-1 rounded-full bg-black/[0.06] px-3 py-1 text-[11.5px] font-medium text-[#1d1d1f] cursor-pointer"
                        >
                          {copiedMd ? <Check className="h-3 w-3 text-[#15803d]" /> : <Copy className="h-3 w-3" />}
                          <span>{copiedMd ? t("Copied", "已复制") : "MD"}</span>
                        </button>
                        <button
                          type="button"
                          onClick={() =>
                            downloadMarkdownReport(audit, {
                              correctedSummary: report.corrected_summary,
                              shareUrl: window.location.href,
                            })
                          }
                          className="inline-flex items-center gap-1 rounded-full bg-black/[0.06] px-3 py-1 text-[11.5px] font-medium text-[#1d1d1f] cursor-pointer"
                        >
                          <Download className="h-3 w-3" />
                          <span>.md</span>
                        </button>
                      </div>
                    </div>
                  </section>

                  {/* Claims List */}
                  {filteredClaims.length > 0 && (
                    <section className="space-y-3">
                      <h2 className="px-1 text-[12.5px] font-semibold uppercase tracking-[0.05em] text-[#86868b]">
                        {t("Claim-by-Claim Verification", "逐条事实核验证据")} ({filteredClaims.length})
                      </h2>
                      {filteredClaims.map((claim) => {
                        const pill = verdictPillStyle(claim.verdict);
                        const evKey = `claim_${claim.id}`;
                        const imgUrl = resolveApiAssetUrl(claim.highlight_image_url);
                        const isImgOpen = Boolean(expandedImages[evKey]);

                        return (
                          <article
                            key={claim.id}
                            className="apple-surface rounded-[20px] p-5 space-y-3"
                          >
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <div className="flex flex-wrap items-center gap-2">
                                <span
                                  className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${pill.bg}`}
                                >
                                  {claim.verdict === "SUPPORTED" ? (
                                    <CheckCircle2 className="h-3 w-3" />
                                  ) : claim.verdict === "CONTRADICTED" ? (
                                    <XCircle className="h-3 w-3" />
                                  ) : claim.verdict === "PARTIAL" || claim.verdict === "NEEDS_REVIEW" ? (
                                    <AlertTriangle className="h-3 w-3" />
                                  ) : (
                                    <HelpCircle className="h-3 w-3" />
                                  )}
                                  <span>{t(pill.label, pill.labelZh)}</span>
                                </span>
                                <span className="font-mono text-[11px] text-[#86868b] uppercase">
                                  {claim.id}
                                </span>
                                {claim.page_number !== null && (
                                  <span className="inline-flex items-center gap-1 rounded-full bg-[#0071e3]/10 px-2.5 py-0.5 font-mono text-[11px] font-medium text-[#0071e3]">
                                    <FileSearch className="h-3 w-3" />
                                    {t(`Page ${claim.page_number}`, `第 ${claim.page_number} 页`)}
                                    {claim.citation_verified
                                      ? ` · ${Math.round(claim.match_confidence * 100)}%`
                                      : ""}
                                  </span>
                                )}
                              </div>

                              {imgUrl && (
                                <button
                                  type="button"
                                  onClick={() =>
                                    setExpandedImages((prev) => ({
                                      ...prev,
                                      [evKey]: !prev[evKey],
                                    }))
                                  }
                                  className="inline-flex items-center gap-1 rounded-full bg-black/[0.05] px-2.5 py-1 text-[11.5px] font-medium text-[#1d1d1f] hover:bg-black/[0.09] cursor-pointer"
                                >
                                  <ImageIcon className="h-3.5 w-3.5 text-[#0071e3]" />
                                  <span>
                                    {isImgOpen
                                      ? t("Hide page screenshot", "收起证据截图")
                                      : t("View page screenshot", "查看高亮证据图")}
                                  </span>
                                </button>
                              )}
                            </div>

                            <p className="text-[14.5px] font-medium leading-snug text-[#1d1d1f]">
                              {claim.claim_text}
                            </p>

                            {(claim.claimed_value || claim.source_value) && (
                              <div className="flex flex-wrap items-center gap-2 text-[12px] font-mono">
                                <span className="rounded-lg bg-black/[0.05] px-2.5 py-1 text-[#424245]">
                                  {t("Claimed:", "摘要声称：")} {claim.claimed_value ?? "—"}
                                </span>
                                <span className="text-[#86868b]">→</span>
                                <span
                                  className={`rounded-lg px-2.5 py-1 ${
                                    claim.verdict === "CONTRADICTED"
                                      ? "bg-[#ff3b30]/10 text-[#b91c1c] font-semibold"
                                      : "bg-[#34c759]/10 text-[#15803d]"
                                  }`}
                                >
                                  {t("Source:", "原文数值：")} {claim.source_value ?? "—"}
                                </span>
                              </div>
                            )}

                            <p className="text-[13px] leading-relaxed text-[#424245]">
                              {claim.explanation}
                            </p>

                            {claim.evidence_quote && (
                              <blockquote className="rounded-xl border-l-[3px] border-[#0071e3] bg-[#f5f5f7]/80 px-3.5 py-2.5 text-[12.5px] leading-relaxed text-[#1d1d1f]">
                                “{claim.evidence_quote}”
                              </blockquote>
                            )}

                            {imgUrl && isImgOpen && (
                              <div className="pt-1">
                                <button
                                  type="button"
                                  onClick={() => setLightboxUrl(imgUrl)}
                                  className="block w-full overflow-hidden rounded-2xl border border-black/10 bg-white hover:border-[#0071e3]/50 transition-colors cursor-zoom-in"
                                >
                                  <img
                                    src={imgUrl}
                                    alt={`Evidence page ${claim.page_number ?? ""} for ${claim.id}`}
                                    loading="lazy"
                                    className="w-full max-h-[540px] object-contain bg-[#fafafa]"
                                  />
                                </button>
                              </div>
                            )}
                          </article>
                        );
                      })}
                    </section>
                  )}

                  {/* Omissions Section */}
                  {showOmissions && (
                    <section className="space-y-3">
                      <h2 className="px-1 text-[12.5px] font-semibold uppercase tracking-[0.05em] text-[#7e22ce]">
                        {t("Material Omissions Caught", "原文存在但摘要遗漏的重要条款")} ({audit.omissions.length})
                      </h2>
                      {audit.omissions.map((omission) => {
                        const evKey = `omission_${omission.id}`;
                        const imgUrl = resolveApiAssetUrl(omission.highlight_image_url);
                        const isImgOpen = Boolean(expandedImages[evKey]);

                        return (
                          <article
                            key={omission.id}
                            className="apple-surface rounded-[20px] border border-[#af52de]/20 p-5 space-y-3"
                          >
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <div className="flex flex-wrap items-center gap-2">
                                <span
                                  className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${
                                    omission.severity === "HIGH"
                                      ? "bg-[#af52de]/15 text-[#7e22ce]"
                                      : "bg-black/[0.06] text-[#424245]"
                                  }`}
                                >
                                  OMITTED · {omission.severity}
                                </span>
                                <span className="inline-flex items-center gap-1 rounded-full bg-[#0071e3]/10 px-2.5 py-0.5 font-mono text-[11px] font-medium text-[#0071e3]">
                                  {t(`Page ${omission.page_number}`, `第 ${omission.page_number} 页`)}
                                </span>
                                {omission.key_value && (
                                  <span className="rounded-lg bg-[#af52de]/10 px-2 py-0.5 font-mono text-[11.5px] font-medium text-[#7e22ce]">
                                    {omission.key_value}
                                  </span>
                                )}
                              </div>

                              {imgUrl && (
                                <button
                                  type="button"
                                  onClick={() =>
                                    setExpandedImages((prev) => ({
                                      ...prev,
                                      [evKey]: !prev[evKey],
                                    }))
                                  }
                                  className="inline-flex items-center gap-1 rounded-full bg-black/[0.05] px-2.5 py-1 text-[11.5px] font-medium text-[#1d1d1f] hover:bg-black/[0.09] cursor-pointer"
                                >
                                  <ImageIcon className="h-3.5 w-3.5 text-[#7e22ce]" />
                                  <span>
                                    {isImgOpen
                                      ? t("Hide screenshot", "收起截图")
                                      : t("View screenshot", "查看高亮证据图")}
                                  </span>
                                </button>
                              )}
                            </div>

                            <h3 className="text-[15px] font-semibold text-[#1d1d1f]">
                              {omission.title}
                            </h3>
                            <p className="text-[13px] leading-relaxed text-[#424245]">
                              {omission.why_it_matters}
                            </p>
                            <blockquote className="rounded-xl border-l-[3px] border-[#af52de] bg-[#af52de]/[0.04] px-3.5 py-2.5 text-[12.5px] leading-relaxed text-[#1d1d1f]">
                              “{omission.evidence_quote}”
                            </blockquote>

                            {imgUrl && isImgOpen && (
                              <button
                                type="button"
                                onClick={() => setLightboxUrl(imgUrl)}
                                className="block w-full overflow-hidden rounded-2xl border border-black/10 bg-white hover:border-[#af52de]/50 transition-colors cursor-zoom-in"
                              >
                                <img
                                  src={imgUrl}
                                  alt={`Omission page ${omission.page_number}`}
                                  loading="lazy"
                                  className="w-full max-h-[540px] object-contain bg-[#fafafa]"
                                />
                              </button>
                            )}
                          </article>
                        );
                      })}
                    </section>
                  )}

                  {/* Viral Footer CTA */}
                  <section className="rounded-[24px] bg-[#1d1d1f] p-6 sm:p-8 text-white flex flex-col sm:flex-row items-start sm:items-center justify-between gap-5">
                    <div className="space-y-1.5">
                      <div className="inline-flex items-center gap-1.5 text-[11.5px] font-semibold text-[#34c759]">
                        <ShieldCheck className="h-4 w-4" />
                        <span>ClaimAudit</span>
                      </div>
                      <h2 className="text-[18px] sm:text-[20px] font-semibold tracking-[-0.02em]">
                        {t(
                          "Verify your own AI summary, arXiv paper, SEC filing, or contract.",
                          "对照原文核验你的 AI 摘要、arXiv 论文、SEC 财报或合同。"
                        )}
                      </h2>
                      <p className="text-[13px] text-white/70">
                        {t(
                          "Paste a public link or upload a PDF — zero sign-in, deterministic quote verification.",
                          "直接贴链接或上传 PDF，免登录即可逐条验证数字与原文引文。"
                        )}
                      </p>
                    </div>
                    <button
                      type="button"
                      onClick={onNavigateHome}
                      className="inline-flex shrink-0 items-center gap-2 rounded-full bg-white px-6 py-3 text-[13.5px] font-semibold text-[#1d1d1f] hover:bg-white/90 active:scale-[0.98] transition-all cursor-pointer"
                    >
                      <span>{t("Audit a document free", "免费核验我的文档")}</span>
                      <ArrowRight className="h-4 w-4" />
                    </button>
                  </section>
                </>
              );
            })()}
          </>
        )}
      </main>

      {/* Lightbox for full-size evidence screenshot */}
      {lightboxUrl && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-4"
          onClick={() => setLightboxUrl(null)}
        >
          <button
            type="button"
            onClick={() => setLightboxUrl(null)}
            className="fixed top-4 right-4 flex h-9 w-9 items-center justify-center rounded-full bg-white/15 text-white hover:bg-white/25 cursor-pointer"
            aria-label="Close preview"
          >
            <X className="h-5 w-5" />
          </button>
          <img
            src={lightboxUrl}
            alt="Full-size highlighted evidence page"
            className="max-h-[92vh] max-w-[94vw] rounded-xl bg-white object-contain shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          />
        </div>
      )}
    </div>
  );
}
