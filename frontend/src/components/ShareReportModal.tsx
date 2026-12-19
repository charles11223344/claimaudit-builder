import { useEffect, useState } from "react";
import {
  AlertCircle,
  Check,
  Copy,
  Download,
  ExternalLink,
  FileJson,
  FileText,
  Image as ImageIcon,
  Link2,
  Loader2,
  ShieldCheck,
  Trash2,
  X,
} from "lucide-react";
import { ApiError, createShareableReport, revokePublicReport } from "../api";
import { useI18n } from "../i18n";
import type { AuditResponse, ShareReportResponse } from "../types";
import {
  buildMarkdownReport,
  downloadJsonReport,
  downloadMarkdownReport,
} from "../utils/exportReport";

interface ShareReportModalProps {
  isOpen: boolean;
  audit: AuditResponse;
  correctedSummary?: string | null;
  exportingPdf?: boolean;
  onDownloadPdf: () => Promise<void>;
  onClose: () => void;
}

function storageKeyFor(auditId: string): string {
  return `claimaudit_share_v1_${auditId}`;
}

function loadSavedShare(auditId: string): ShareReportResponse | null {
  try {
    const raw = window.sessionStorage.getItem(storageKeyFor(auditId));
    if (!raw) return null;
    const parsed = JSON.parse(raw) as ShareReportResponse;
    if (parsed && parsed.share_id && parsed.share_url) {
      return parsed;
    }
  } catch {
    // ignore storage restrictions
  }
  return null;
}

export function ShareReportModal({
  isOpen,
  audit,
  correctedSummary = null,
  exportingPdf = false,
  onDownloadPdf,
  onClose,
}: ShareReportModalProps) {
  const { t } = useI18n();
  const [ttlDays, setTtlDays] = useState<7 | 30>(7);
  const [includeEvidenceImages, setIncludeEvidenceImages] = useState<boolean>(true);
  const [creating, setCreating] = useState(false);
  const [revoking, setRevoking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [shareData, setShareData] = useState<ShareReportResponse | null>(() =>
    loadSavedShare(audit.audit_id)
  );
  const [copiedUrl, setCopiedUrl] = useState(false);
  const [copiedMd, setCopiedMd] = useState(false);

  useEffect(() => {
    setShareData(loadSavedShare(audit.audit_id));
    setError(null);
    setCopiedUrl(false);
    setCopiedMd(false);
  }, [audit.audit_id, isOpen]);

  if (!isOpen) return null;

  const handleCreateLink = async () => {
    setCreating(true);
    setError(null);
    try {
      const created = await createShareableReport(audit.audit_id, {
        ttl_days: ttlDays,
        include_evidence_images: includeEvidenceImages,
        corrected_summary: correctedSummary,
      });
      setShareData(created);
      try {
        window.sessionStorage.setItem(storageKeyFor(audit.audit_id), JSON.stringify(created));
      } catch {
        // ignore
      }
    } catch (err) {
      const msg =
        err instanceof ApiError
          ? err.detail
          : err instanceof Error
            ? err.message
            : "Failed to publish shareable report.";
      setError(msg);
    } finally {
      setCreating(false);
    }
  };

  const handleRevoke = async () => {
    if (!shareData) return;
    setRevoking(true);
    setError(null);
    try {
      await revokePublicReport(shareData.share_id, shareData.revoke_token);
      setShareData(null);
      try {
        window.sessionStorage.removeItem(storageKeyFor(audit.audit_id));
      } catch {
        // ignore
      }
    } catch (err) {
      const msg =
        err instanceof ApiError
          ? err.detail
          : err instanceof Error
            ? err.message
            : "Failed to revoke report link.";
      setError(msg);
    } finally {
      setRevoking(false);
    }
  };

  const handleCopyUrl = async () => {
    if (!shareData) return;
    try {
      await navigator.clipboard.writeText(shareData.share_url);
      setCopiedUrl(true);
      window.setTimeout(() => setCopiedUrl(false), 2000);
    } catch {
      // ignore
    }
  };

  const handleCopyMarkdown = async () => {
    const md = buildMarkdownReport(audit, {
      correctedSummary,
      shareUrl: shareData?.share_url ?? null,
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
    <div
      className="fixed inset-0 z-50 flex items-center justify-center apple-backdrop p-4"
      role="dialog"
      aria-modal="true"
      aria-labelledby="share-report-title"
    >
      <div
        className="fixed inset-0"
        onClick={() => {
          if (!creating && !revoking) onClose();
        }}
      />
      <div className="relative z-10 w-full max-w-[540px] rounded-[24px] bg-white apple-sheet-shadow overflow-hidden animate-apple-scale-in">
        {/* Header */}
        <div className="flex items-center justify-between border-b border-black/[0.06] px-6 py-4">
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="flex h-8 w-8 items-center justify-center rounded-xl bg-[#0071e3]/10 text-[#0071e3] shrink-0">
              <Link2 className="h-4 w-4" />
            </div>
            <div className="min-w-0">
              <h2
                id="share-report-title"
                className="text-[15.5px] font-semibold tracking-[-0.02em] text-[#1d1d1f] truncate"
              >
                {t("Share & Export Audit Report", "分享与导出核验报告")}
              </h2>
              <p className="text-[11.5px] text-[#6e6e73] truncate">
                {audit.document_title} · Trust {audit.trust_score}/100
              </p>
            </div>
          </div>
          <button
            type="button"
            disabled={creating || revoking}
            onClick={onClose}
            className="flex h-7 w-7 items-center justify-center rounded-full bg-black/[0.05] text-[#6e6e73] hover:bg-black/[0.09] hover:text-[#1d1d1f] transition-colors cursor-pointer disabled:opacity-40"
            aria-label="Close"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>

        <div className="p-6 space-y-5 max-h-[82vh] overflow-y-auto">
          {/* Privacy Assurance Banner */}
          <div className="flex items-start gap-2.5 rounded-2xl border border-[#34c759]/20 bg-[#34c759]/[0.06] px-3.5 py-3 text-[12px] leading-relaxed text-[#14532d]">
            <ShieldCheck className="h-4 w-4 text-[#15803d] shrink-0 mt-0.5" />
            <div className="space-y-1">
              <div className="font-semibold text-[#14532d]">
                {t("Before you create a link", "生成链接前须知")}
              </div>
              <p>
                {t(
                  `Private until you click Generate. Anyone with the link can view the verdicts, summary, verbatim quotes, and${includeEvidenceImages ? " highlighted evidence page excerpts" : " page numbers"} — never the full original PDF. Unlisted (noindex), auto-expires in ${ttlDays} days, and can be revoked permanently at any time.`,
                  `默认不公开，仅在点击生成后生效。任何拿到链接的人都可以查看判定结论、摘要、核验引文${includeEvidenceImages ? "及证据页高亮截图" : "与页码"}——绝不包含完整原始 PDF。链接禁止搜索引擎收录（noindex），${ttlDays} 天后自动失效，且随时可一键永久撤销。`
                )}
              </p>
            </div>
          </div>

          {error && (
            <div className="flex items-start gap-2 rounded-2xl border border-[#ff3b30]/20 bg-[#ff3b30]/[0.06] px-3.5 py-2.5 text-[12px] text-[#b91c1c]">
              <AlertCircle className="h-4 w-4 shrink-0 mt-0.5" />
              <span>{error}</span>
            </div>
          )}

          {/* Shareable Link Section */}
          {!shareData ? (
            <div className="space-y-3.5 rounded-2xl border border-black/[0.08] bg-[#f5f5f7]/60 p-4">
              <div className="text-[13px] font-semibold text-[#1d1d1f]">
                {t("Create Read-Only Public Report Link", "一键生成只读公开报告链接")}
              </div>

              <label className="flex items-start gap-2.5 cursor-pointer select-none">
                <input
                  type="checkbox"
                  checked={includeEvidenceImages}
                  onChange={(e) => setIncludeEvidenceImages(e.target.checked)}
                  className="mt-0.5 h-4 w-4 rounded accent-[#0071e3] cursor-pointer"
                />
                <span className="text-[12.5px] leading-snug text-[#424245]">
                  <span className="font-medium text-[#1d1d1f] inline-flex items-center gap-1">
                    <ImageIcon className="h-3.5 w-3.5 text-[#0071e3]" />
                    {t(
                      "Include highlighted evidence screenshots",
                      "附带逐条证据页荧光高亮截图"
                    )}
                  </span>
                  <span className="block text-[11.5px] text-[#6e6e73] mt-0.5">
                    {t(
                      "Uncheck to share only Pass/Fail verdicts, page anchors, and short verbatim quotes.",
                      "取消勾选则仅分享逐条 Pass/Fail 结论、页码锚点与简短引文（更保护隐私）。"
                    )}
                  </span>
                </span>
              </label>

              <div className="flex items-center justify-between gap-3 pt-1">
                <span className="text-[12px] font-medium text-[#424245]">
                  {t("Link expires after", "链接有效期")}
                </span>
                <div className="inline-flex rounded-full bg-black/[0.06] p-0.5 text-[11.5px] font-medium">
                  {([7, 30] as const).map((days) => (
                    <button
                      key={days}
                      type="button"
                      onClick={() => setTtlDays(days)}
                      className={`rounded-full px-3 py-1 transition-all cursor-pointer ${
                        ttlDays === days
                          ? "bg-white text-[#1d1d1f] shadow-2xs"
                          : "text-[#6e6e73] hover:text-[#1d1d1f]"
                      }`}
                    >
                      {t(`${days} days`, `${days} 天`)}
                    </button>
                  ))}
                </div>
              </div>

              <button
                type="button"
                disabled={creating}
                onClick={() => void handleCreateLink()}
                className="flex w-full items-center justify-center gap-2 rounded-full bg-[#1d1d1f] px-5 py-2.5 text-[13px] font-medium text-white hover:bg-[#2c2c2e] active:scale-[0.985] transition-all cursor-pointer disabled:opacity-50"
              >
                {creating ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : (
                  <Link2 className="h-4 w-4" />
                )}
                <span>
                  {creating
                    ? t("Publishing read-only report…", "正在生成只读报告链接…")
                    : t("Generate shareable link", "生成只读核验报告链接")}
                </span>
              </button>
            </div>
          ) : (
            <div className="space-y-3 rounded-2xl border border-[#0071e3]/25 bg-[#0071e3]/[0.04] p-4">
              <div className="flex items-center justify-between gap-2">
                <span className="inline-flex items-center gap-1.5 text-[12.5px] font-semibold text-[#0071e3]">
                  <Check className="h-4 w-4" />
                  {t("Read-only report link ready", "只读核验报告已生成")}
                </span>
                <span className="text-[11px] text-[#6e6e73]">
                  {t("Expires", "有效期至")} {shareData.expires_at.slice(0, 10)}
                </span>
              </div>

              <div className="flex items-center gap-2">
                <input
                  type="text"
                  readOnly
                  value={shareData.share_url}
                  onFocus={(e) => e.currentTarget.select()}
                  className="min-w-0 flex-1 rounded-xl border border-black/10 bg-white px-3 py-2 font-mono text-[12px] text-[#1d1d1f] focus:outline-none"
                />
                <button
                  type="button"
                  onClick={() => void handleCopyUrl()}
                  className="inline-flex shrink-0 items-center gap-1.5 rounded-xl bg-[#1d1d1f] px-3.5 py-2 text-[12px] font-medium text-white hover:bg-[#2c2c2e] cursor-pointer"
                >
                  {copiedUrl ? (
                    <>
                      <Check className="h-3.5 w-3.5 text-[#34c759]" />
                      <span>{t("Copied", "已复制")}</span>
                    </>
                  ) : (
                    <>
                      <Copy className="h-3.5 w-3.5" />
                      <span>{t("Copy", "复制")}</span>
                    </>
                  )}
                </button>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 pt-0.5 text-[11.5px]">
                <a
                  href={shareData.share_path}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1 font-medium text-[#0071e3] hover:underline underline-offset-2"
                >
                  <span>{t("Open read-only report", "在新标签页预览报告")}</span>
                  <ExternalLink className="h-3 w-3" />
                </a>

                <button
                  type="button"
                  disabled={revoking}
                  onClick={() => void handleRevoke()}
                  className="inline-flex items-center gap-1 font-medium text-[#b91c1c] hover:underline underline-offset-2 cursor-pointer disabled:opacity-50"
                >
                  {revoking ? (
                    <Loader2 className="h-3 w-3 animate-spin" />
                  ) : (
                    <Trash2 className="h-3 w-3" />
                  )}
                  <span>{t("Revoke link", "撤销此链接")}</span>
                </button>
              </div>

              <p className="text-[11px] text-[#6e6e73]">
                {shareData.include_evidence_images
                  ? t(
                      `Includes ${shareData.evidence_image_count} highlighted evidence screenshot(s) + full Pass/Fail table & page anchors.`,
                      `包含 ${shareData.evidence_image_count} 张高亮证据截图、逐条 Pass/Fail 结论与页码锚点。`
                    )
                  : t(
                      "Text-only mode: includes Pass/Fail verdicts, verbatim quotes, and page anchors (no page images).",
                      "纯文本证据模式：仅含 Pass/Fail 结论、逐字引文与页码锚点（不含页面截图）。"
                    )}
              </p>
            </div>
          )}

          {/* Portable File Exports (Markdown / Annotated PDF / JSON) */}
          <div className="space-y-2.5 pt-1 border-t border-black/[0.06]">
            <div className="text-[12px] font-semibold uppercase tracking-[0.04em] text-[#86868b]">
              {t("Or export portable proof files", "或导出可带走的纠错批注文件")}
            </div>
            <div className="grid grid-cols-2 gap-2">
              <button
                type="button"
                disabled={exportingPdf}
                onClick={() => void onDownloadPdf()}
                className="flex items-center justify-center gap-1.5 rounded-xl border border-black/[0.09] bg-white px-3 py-2.5 text-[12.5px] font-medium text-[#1d1d1f] hover:bg-[#f5f5f7] transition-colors cursor-pointer disabled:opacity-50"
              >
                {exportingPdf ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin text-[#0071e3]" />
                ) : (
                  <FileText className="h-3.5 w-3.5 text-[#ff3b30]" />
                )}
                <span>{t("Annotated PDF", "批注版 PDF")}</span>
              </button>

              <button
                type="button"
                onClick={() => void handleCopyMarkdown()}
                className="flex items-center justify-center gap-1.5 rounded-xl border border-black/[0.09] bg-white px-3 py-2.5 text-[12.5px] font-medium text-[#1d1d1f] hover:bg-[#f5f5f7] transition-colors cursor-pointer"
              >
                {copiedMd ? (
                  <>
                    <Check className="h-3.5 w-3.5 text-[#15803d]" />
                    <span>{t("Markdown copied", "已复制 MD")}</span>
                  </>
                ) : (
                  <>
                    <Copy className="h-3.5 w-3.5 text-[#6e6e73]" />
                    <span>{t("Copy Markdown", "复制 Markdown")}</span>
                  </>
                )}
              </button>

              <button
                type="button"
                onClick={() =>
                  downloadMarkdownReport(audit, {
                    correctedSummary,
                    shareUrl: shareData?.share_url ?? null,
                  })
                }
                className="flex items-center justify-center gap-1.5 rounded-xl border border-black/[0.09] bg-white px-3 py-2 text-[12px] font-medium text-[#424245] hover:bg-[#f5f5f7] transition-colors cursor-pointer"
              >
                <Download className="h-3.5 w-3.5" />
                <span>{t("Download .md", "下载 .md 报告")}</span>
              </button>

              <button
                type="button"
                onClick={() => downloadJsonReport(audit)}
                className="flex items-center justify-center gap-1.5 rounded-xl border border-black/[0.09] bg-white px-3 py-2 text-[12px] font-medium text-[#424245] hover:bg-[#f5f5f7] transition-colors cursor-pointer"
              >
                <FileJson className="h-3.5 w-3.5" />
                <span>{t("Download .json", "下载 .json 数据")}</span>
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
