import { useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  ArrowLeft,
  ArrowRight,
  ChevronLeft,
  ChevronRight,
  Download,
  FileJson,
  FileText,
  GitCompareArrows,
  Loader2,
  Mail,
  RefreshCw,
} from "lucide-react";
import { ApiError, downloadComparePdf, fetchComparePageImage } from "../api";
import { useI18n } from "../i18n";
import type { DocumentCompareResponse, DocumentDiffChange } from "../types";
import {
  downloadCompareJsonReport,
  downloadCompareMarkdownReport,
} from "../utils/exportReport";
import { EmailDraftModal } from "./EmailDraftModal";

interface CompareViewProps {
  data: DocumentCompareResponse;
  onBack: () => void;
  onOpenNewCompare: () => void;
}

type DiffFilter = "ALL" | "HIGH" | "numeric_change" | "added" | "removed";

function changeTypeBadge(change: DocumentDiffChange): { label: string; cls: string; bar: string } {
  switch (change.change_type) {
    case "numeric_change":
      return {
        label: "Numeric",
        cls: "bg-[#ff3b30]/11 text-[#c81e1e]",
        bar: "bg-[#ff3b30]",
      };
    case "added":
      return {
        label: "Added",
        cls: "bg-[#af52de]/12 text-[#7e22ce]",
        bar: "bg-[#af52de]",
      };
    case "removed":
      return {
        label: "Removed",
        cls: "bg-[#ff9500]/14 text-[#b45309]",
        bar: "bg-[#ff9500]",
      };
    default:
      return {
        label: "Modified",
        cls: "bg-[#0071e3]/11 text-[#0071e3]",
        bar: "bg-[#0071e3]",
      };
  }
}

export function CompareView({ data, onBack, onOpenNewCompare }: CompareViewProps) {
  const { t } = useI18n();
  const [filter, setFilter] = useState<DiffFilter>("ALL");
  const [selectedId, setSelectedId] = useState<string | null>(data.changes[0]?.id ?? null);
  const [side, setSide] = useState<"v1" | "v2">("v2");
  const [v1Page, setV1Page] = useState<number>(data.changes[0]?.v1_page ?? 1);
  const [v2Page, setV2Page] = useState<number>(data.changes[0]?.v2_page ?? 1);
  const [exportingPdf, setExportingPdf] = useState<boolean>(false);
  const [exportError, setExportError] = useState<string | null>(null);
  const [emailOpen, setEmailOpen] = useState<boolean>(false);

  const [imgUrl, setImgUrl] = useState<string | null>(null);
  const [loadingImg, setLoadingImg] = useState<boolean>(true);
  const [imgError, setImgError] = useState<string | null>(null);
  const [retryTick, setRetryTick] = useState<number>(0);

  const filteredChanges = useMemo(() => {
    if (filter === "ALL") return data.changes;
    if (filter === "HIGH") return data.changes.filter((c) => c.severity === "HIGH");
    return data.changes.filter((c) => c.change_type === filter);
  }, [data.changes, filter]);

  const selectedChange = useMemo(
    () => data.changes.find((c) => c.id === selectedId) ?? null,
    [data.changes, selectedId]
  );

  const activePage = side === "v1" ? v1Page : v2Page;
  const maxPages = side === "v1" ? data.v1_page_count : data.v2_page_count;

  const activeHighlightChangeId = useMemo(() => {
    if (!selectedChange) return null;
    if (side === "v1" && selectedChange.v1_verified && selectedChange.v1_page === v1Page) {
      return selectedChange.id;
    }
    if (side === "v2" && selectedChange.v2_verified && selectedChange.v2_page === v2Page) {
      return selectedChange.id;
    }
    return null;
  }, [selectedChange, side, v1Page, v2Page]);

  useEffect(() => {
    const controller = new AbortController();
    let created: string | null = null;
    setLoadingImg(true);
    setImgError(null);

    fetchComparePageImage(
      data.compare_id,
      side,
      activePage,
      activeHighlightChangeId,
      controller.signal
    )
      .then((payload) => {
        created = payload.objectUrl;
        setImgUrl((prev) => {
          if (prev) URL.revokeObjectURL(prev);
          return payload.objectUrl;
        });
        setLoadingImg(false);
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        setImgError(err instanceof ApiError ? err.detail : "Could not load page image.");
        setLoadingImg(false);
      });

    return () => {
      controller.abort();
      if (created) URL.revokeObjectURL(created);
    };
  }, [data.compare_id, side, activePage, activeHighlightChangeId, retryTick]);

  const handleSelectChange = (change: DocumentDiffChange) => {
    setSelectedId(change.id);
    if (change.v1_page) setV1Page(change.v1_page);
    if (change.v2_page) setV2Page(change.v2_page);
    if (change.change_type === "removed" && change.v1_verified) {
      setSide("v1");
    } else if (change.v2_verified) {
      setSide("v2");
    } else if (change.v1_verified) {
      setSide("v1");
    }
  };

  const handleExportPdf = async () => {
    setExportingPdf(true);
    setExportError(null);
    try {
      await downloadComparePdf(data.compare_id, data.v1_title, data.v2_title);
    } catch (err: unknown) {
      setExportError(
        err instanceof ApiError
          ? err.detail
          : t("Could not export PDF diff report.", "导出 PDF 差异报告失败。")
      );
    } finally {
      setExportingPdf(false);
    }
  };

  const pills: { key: DiffFilter; label: string; count: number; dot?: string }[] = [
    { key: "ALL", label: t("All", "全部"), count: data.changes.length },
    ...(data.high_risk_count > 0
      ? [{ key: "HIGH" as const, label: t("High risk", "高风险"), count: data.high_risk_count, dot: "bg-[#ff3b30]" }]
      : []),
    ...(data.numeric_change_count > 0
      ? [{ key: "numeric_change" as const, label: t("Numeric", "数字变更"), count: data.numeric_change_count, dot: "bg-[#ff3b30]" }]
      : []),
    ...(data.added_count > 0
      ? [{ key: "added" as const, label: t("Added", "新增"), count: data.added_count, dot: "bg-[#af52de]" }]
      : []),
    ...(data.removed_count > 0
      ? [{ key: "removed" as const, label: t("Removed", "删除"), count: data.removed_count, dot: "bg-[#ff9500]" }]
      : []),
  ];

  const localizeChangeLabel = (type: DocumentDiffChange["change_type"]): string => {
    switch (type) {
      case "numeric_change":
        return t("Numeric", "数字变更");
      case "added":
        return t("Added", "新增");
      case "removed":
        return t("Removed", "删除");
      default:
        return t("Modified", "修改");
    }
  };

  return (
    <div className="space-y-5 animate-apple-fade-up">
      {/* Header Summary Card */}
      <section className="apple-surface rounded-[22px] px-5 sm:px-6 py-4 sm:py-5 space-y-4">
        <div className="flex flex-col lg:flex-row lg:items-start justify-between gap-4">
          <div className="space-y-1.5 min-w-0">
            <div className="flex flex-wrap items-center gap-2 text-[12px] text-[#6e6e73]">
              <button
                type="button"
                onClick={onBack}
                className="inline-flex items-center gap-1 font-medium text-[#0071e3] hover:underline cursor-pointer"
              >
                <ArrowLeft className="h-3.5 w-3.5" />
                <span>{t("Home", "首页")}</span>
              </button>
              <span className="text-black/15">·</span>
              <span className="inline-flex items-center gap-1 font-medium text-[#1d1d1f]">
                <GitCompareArrows className="h-3.5 w-3.5 text-[#0071e3]" />
                {t("Version Diff", "版本差异对比")}
              </span>
              <span className="text-black/15">·</span>
              <button
                type="button"
                onClick={onOpenNewCompare}
                className="text-[#6e6e73] hover:text-[#1d1d1f] underline underline-offset-2 cursor-pointer"
              >
                {t("Compare other files", "对比其他文档")}
              </button>
            </div>

            <h1 className="text-[17px] sm:text-[19px] font-semibold tracking-[-0.025em] text-[#1d1d1f] flex flex-wrap items-center gap-x-2 gap-y-0.5">
              <span className="truncate max-w-[320px]">{data.v1_title}</span>
              <ArrowRight className="h-4 w-4 text-[#86868b] shrink-0" />
              <span className="truncate max-w-[340px]">{data.v2_title}</span>
            </h1>

            <p className="text-[13px] leading-relaxed text-[#424245] max-w-3xl">
              {data.summary}
            </p>
          </div>

          {/* Export & Negotiation Email Actions */}
          <div className="flex flex-wrap items-center gap-1.5 shrink-0">
            <div className="inline-flex items-center rounded-full border border-black/[0.08] bg-[#f5f5f7]/80 p-0.5 text-[11.5px] font-medium">
              <button
                type="button"
                disabled={exportingPdf}
                onClick={() => void handleExportPdf()}
                title={t("Download PDF diff report", "下载 PDF 差异报告")}
                className="inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-[#c81e1e] hover:bg-white transition-colors cursor-pointer disabled:opacity-50"
              >
                {exportingPdf ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <FileText className="h-3.5 w-3.5" />
                )}
                <span>.pdf</span>
              </button>
              <button
                type="button"
                onClick={() => downloadCompareMarkdownReport(data)}
                title={t("Download Markdown diff report", "下载 Markdown 差异报告")}
                className="inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-[#424245] hover:bg-white hover:text-[#1d1d1f] transition-colors cursor-pointer"
              >
                <Download className="h-3.5 w-3.5" />
                <span>.md</span>
              </button>
              <button
                type="button"
                onClick={() => downloadCompareJsonReport(data)}
                title={t("Download JSON diff data", "下载 JSON 差异数据")}
                className="inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-[#424245] hover:bg-white hover:text-[#1d1d1f] transition-colors cursor-pointer"
              >
                <FileJson className="h-3.5 w-3.5" />
                <span>.json</span>
              </button>
            </div>

            {data.changes.length > 0 && (
              <button
                type="button"
                onClick={() => setEmailOpen(true)}
                className="inline-flex items-center gap-1.5 rounded-full bg-[#0071e3]/10 px-3 py-1.5 text-[11.5px] font-medium text-[#0071e3] hover:bg-[#0071e3]/16 active:scale-[0.97] transition-all cursor-pointer"
              >
                <Mail className="h-3.5 w-3.5" />
                <span>{t("Draft email", "生成协商邮件")}</span>
              </button>
            )}
          </div>
        </div>

        {exportError && (
          <p className="text-[12px] text-[#c81e1e]">{exportError}</p>
        )}

        <div className="flex flex-wrap items-center gap-1.5 pt-1 border-t border-black/[0.05]">
            {pills.map((p) => {
              const active = filter === p.key;
              return (
                <button
                  key={p.key}
                  type="button"
                  onClick={() => setFilter(p.key)}
                  className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1.5 text-[12px] font-medium transition-all cursor-pointer active:scale-[0.97] ${
                    active
                      ? "bg-[#1d1d1f] text-white shadow-xs"
                      : "bg-[#f5f5f7] text-[#424245] hover:bg-black/[0.075]"
                  }`}
                >
                  {p.dot && (
                    <span className={`h-1.5 w-1.5 rounded-full ${active ? "bg-white/85" : p.dot}`} />
                  )}
                  <span>{p.label}</span>
                  <span
                    className={`font-mono text-[11px] tabular-nums ${
                      active ? "text-white/65" : "text-[#86868b]"
                    }`}
                  >
                    {p.count}
                  </span>
                </button>
              );
            })}
        </div>
      </section>

      {/* Split Workspace */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
        {/* Left: Material Changes List */}
        <div className="lg:col-span-5 space-y-2.5">
          {filteredChanges.length === 0 ? (
            <div className="apple-surface rounded-[20px] p-7 text-center text-[13px] text-[#6e6e73]">
              {t("No matching differences found.", "未找到匹配的差异项。")}
            </div>
          ) : (
            filteredChanges.map((change) => {
              const badge = changeTypeBadge(change);
              const isSelected = change.id === selectedId;
              return (
                <button
                  key={change.id}
                  type="button"
                  onClick={() => handleSelectChange(change)}
                  className={`relative w-full text-left rounded-[18px] bg-white pl-5 pr-4 py-3.5 transition-all cursor-pointer ${
                    isSelected
                      ? "ring-2 ring-[#1d1d1f] shadow-[0_6px_22px_-10px_rgba(0,0,0,0.22)]"
                      : "apple-surface hover:shadow-[0_4px_16px_-6px_rgba(0,0,0,0.1)]"
                  }`}
                >
                  <span
                    className={`absolute left-2 top-3 bottom-3 w-[3px] rounded-full ${badge.bar}`}
                  />
                  <div className="flex items-center justify-between gap-2 mb-1.5">
                    <div className="flex items-center gap-1.5">
                      <span className={`rounded-full px-2 py-0.5 text-[10.5px] font-semibold ${badge.cls}`}>
                        {localizeChangeLabel(change.change_type)}
                      </span>
                      {change.severity === "HIGH" && (
                        <span className="rounded-full bg-[#ff3b30]/10 px-2 py-0.5 text-[10px] font-semibold text-[#c81e1e]">
                          {t("HIGH", "高风险")}
                        </span>
                      )}
                    </div>
                    <span className="font-mono text-[11px] text-[#86868b] tabular-nums">
                      {change.v1_page ? `v1 p.${change.v1_page}` : "new"}
                      {" → "}
                      {change.v2_page ? `v2 p.${change.v2_page}` : "removed"}
                    </span>
                  </div>

                  <p className="text-[13.5px] font-semibold tracking-[-0.012em] text-[#1d1d1f]">
                    {change.title}
                  </p>

                  {(change.v1_value || change.v2_value) && (
                    <div className="mt-2 flex flex-wrap items-center gap-1.5 text-[11.5px] font-mono">
                      {change.v1_value && (
                        <span className="rounded-lg bg-[#ff3b30]/10 px-2 py-0.5 text-[#b91c1c] line-through decoration-[#ff3b30]/60">
                          {change.v1_value}
                        </span>
                      )}
                      {change.v1_value && change.v2_value && (
                        <ArrowRight className="h-3 w-3 text-[#86868b]" />
                      )}
                      {change.v2_value && (
                        <span className="rounded-lg bg-[#34c759]/14 px-2 py-0.5 text-[#14532d] font-medium">
                          {change.v2_value}
                        </span>
                      )}
                    </div>
                  )}

                  {change.impact && (
                    <p className="mt-2 text-[12px] leading-relaxed text-[#6e6e73]">
                      {change.impact}
                    </p>
                  )}
                </button>
              );
            })
          )}
        </div>

        {/* Right: Highlighted v1 / v2 Viewer */}
        <div className="lg:col-span-7">
          <div className="apple-surface flex flex-col rounded-[22px] overflow-hidden lg:sticky lg:top-[72px]">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-black/[0.06] bg-white/85 backdrop-blur-md px-4 py-2.5">
              {/* v1 / v2 Segmented Switcher */}
              <div className="inline-flex rounded-full bg-[#f5f5f7] p-0.5 text-[12px] font-medium">
                <button
                  type="button"
                  onClick={() => setSide("v1")}
                  className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1 transition-all cursor-pointer ${
                    side === "v1"
                      ? "bg-white text-[#1d1d1f] shadow-2xs"
                      : "text-[#6e6e73] hover:text-[#1d1d1f]"
                  }`}
                >
                  <span className="h-1.5 w-1.5 rounded-full bg-[#ff3b30]" />
                  <span>{t("Original (v1)", "原版 (v1)")}</span>
                </button>
                <button
                  type="button"
                  onClick={() => setSide("v2")}
                  className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1 transition-all cursor-pointer ${
                    side === "v2"
                      ? "bg-white text-[#1d1d1f] shadow-2xs"
                      : "text-[#6e6e73] hover:text-[#1d1d1f]"
                  }`}
                >
                  <span className="h-1.5 w-1.5 rounded-full bg-[#34c759]" />
                  <span>{t("Revised (v2)", "新版 (v2)")}</span>
                </button>
              </div>

              <div className="inline-flex items-center rounded-full bg-[#f5f5f7] p-0.5">
                <button
                  type="button"
                  disabled={activePage <= 1}
                  onClick={() =>
                    side === "v1"
                      ? setV1Page((p) => Math.max(1, p - 1))
                      : setV2Page((p) => Math.max(1, p - 1))
                  }
                  className="flex h-7 w-7 items-center justify-center rounded-full text-[#424245] hover:bg-white disabled:opacity-30 cursor-pointer"
                  aria-label="Previous page"
                >
                  <ChevronLeft className="h-4 w-4" />
                </button>
                <span className="px-2.5 font-mono text-[11.5px] font-medium text-[#1d1d1f] tabular-nums">
                  {activePage} / {maxPages}
                </span>
                <button
                  type="button"
                  disabled={activePage >= maxPages}
                  onClick={() =>
                    side === "v1"
                      ? setV1Page((p) => Math.min(maxPages, p + 1))
                      : setV2Page((p) => Math.min(maxPages, p + 1))
                  }
                  className="flex h-7 w-7 items-center justify-center rounded-full text-[#424245] hover:bg-white disabled:opacity-30 cursor-pointer"
                  aria-label="Next page"
                >
                  <ChevronRight className="h-4 w-4" />
                </button>
              </div>
            </div>

            <div className="relative bg-[#ebebf0]/80 p-4 sm:p-5 overflow-auto max-h-[70vh] min-h-[420px] flex justify-center items-start">
              {loadingImg && (
                <div className="w-full max-w-[680px] aspect-[8.5/11] rounded-xl bg-white p-6 flex flex-col gap-3 shadow-xs">
                  <div className="h-7 w-2/3 rounded-lg animate-shimmer" />
                  <div className="h-4 w-full rounded-lg animate-shimmer" />
                  <div className="h-40 w-full rounded-xl animate-shimmer mt-3" />
                </div>
              )}

              {!loadingImg && imgError && (
                <div className="my-12 max-w-sm rounded-[20px] bg-white p-6 text-center apple-surface">
                  <AlertCircle className="h-6 w-6 text-[#ff3b30] mx-auto mb-2" />
                  <p className="text-[12.5px] text-[#6e6e73]">{imgError}</p>
                  <button
                    type="button"
                    onClick={() => setRetryTick((n) => n + 1)}
                    className="mt-3.5 inline-flex items-center gap-1.5 rounded-full bg-[#1d1d1f] px-4 py-1.5 text-[12px] font-medium text-white cursor-pointer"
                  >
                    <RefreshCw className="h-3.5 w-3.5" />
                    Retry
                  </button>
                </div>
              )}

              {!loadingImg && !imgError && imgUrl && (
                <img
                  src={imgUrl}
                  alt={`${side === "v1" ? data.v1_title : data.v2_title} — Page ${activePage}`}
                  className="w-full max-w-[820px] rounded-lg bg-white shadow-[0_6px_28px_-8px_rgba(0,0,0,0.16)] ring-1 ring-black/[0.05]"
                />
              )}
            </div>

            {selectedChange && (selectedChange.v1_quote || selectedChange.v2_quote) && (
              <div className="border-t border-black/[0.06] bg-[#f5f5f7]/70 px-5 py-3.5 grid grid-cols-1 sm:grid-cols-2 gap-3 text-[12px]">
                <div className="rounded-xl bg-white border border-black/[0.05] p-3">
                  <div className="font-semibold text-[#c81e1e] mb-1">
                    {t("v1 Original", "v1 原版")} {selectedChange.v1_page ? `(p.${selectedChange.v1_page})` : ""}
                  </div>
                  <p className="text-[#424245] leading-relaxed">
                    {selectedChange.v1_quote || t("Not present in original version.", "原版本中无此条款。")}
                  </p>
                </div>
                <div className="rounded-xl bg-white border border-black/[0.05] p-3">
                  <div className="font-semibold text-[#15803d] mb-1">
                    {t("v2 Revised", "v2 新版")} {selectedChange.v2_page ? `(p.${selectedChange.v2_page})` : ""}
                  </div>
                  <p className="text-[#424245] leading-relaxed">
                    {selectedChange.v2_quote || t("Removed in revised version.", "新版本中已删除。")}
                  </p>
                </div>
              </div>
            )}
          </div>
        </div>
      </div>

      <EmailDraftModal
        isOpen={emailOpen}
        onClose={() => setEmailOpen(false)}
        compare={data}
      />
    </div>
  );
}
