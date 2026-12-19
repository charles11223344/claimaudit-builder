import { useEffect, useState } from "react";
import {
  AlertCircle,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ChevronUp,
  RefreshCw,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import { ApiError, fetchPageImage, type PageHighlightTarget } from "../api";
import { useI18n } from "../i18n";
import type { AskCitation, AuditedClaim, Verdict, VerifiedOmission } from "../types";

interface EvidenceViewerProps {
  auditId: string;
  documentTitle: string;
  pageCount: number;
  selectedClaim: AuditedClaim | null;
  selectedOmission: VerifiedOmission | null;
  selectedCitation?: AskCitation | null;
  currentPage: number;
  onPageChange: (page: number) => void;
  compact?: boolean;
}

type HighlightTone = Verdict | "OMISSION" | "ASK";

function getMarkClass(tone: HighlightTone): string {
  switch (tone) {
    case "ASK":
      return "bg-[#0071e3]/18 text-[#003b7a] rounded px-1";
    case "OMISSION":
      return "bg-violet-200/80 text-violet-950 rounded px-1";
    case "CONTRADICTED":
      return "bg-rose-200/80 text-rose-950 rounded px-1";
    case "SUPPORTED":
      return "bg-emerald-200/80 text-emerald-950 rounded px-1";
    case "PARTIAL":
      return "bg-amber-200/80 text-amber-950 rounded px-1";
    default:
      return "bg-slate-200 text-slate-900 rounded px-1";
  }
}

function renderHighlightedSnippet(
  snippet: string,
  quote: string | null,
  tone: HighlightTone
) {
  if (!quote || !quote.trim()) return <span>{snippet}</span>;

  const lowerSnippet = snippet.toLowerCase();
  const cleanQuote = quote.replace(/\s+/g, " ").trim();
  const exactIdx = lowerSnippet.indexOf(cleanQuote.toLowerCase());
  if (exactIdx !== -1) {
    return (
      <>
        {snippet.slice(0, exactIdx)}
        <mark className={getMarkClass(tone)}>
          {snippet.slice(exactIdx, exactIdx + cleanQuote.length)}
        </mark>
        {snippet.slice(exactIdx + cleanQuote.length)}
      </>
    );
  }

  return (
    <div className="space-y-1.5">
      <div>
        <mark className={getMarkClass(tone)}>{cleanQuote}</mark>
      </div>
      <div className="text-slate-500">{snippet}</div>
    </div>
  );
}

const ZOOM_LEVELS = [100, 125, 150] as const;

export function EvidenceViewer({
  auditId,
  documentTitle,
  pageCount,
  selectedClaim,
  selectedOmission,
  selectedCitation = null,
  currentPage,
  onPageChange,
  compact = false,
}: EvidenceViewerProps) {
  const { t } = useI18n();
  const [imageUrl, setImageUrl] = useState<string | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);
  const [highlightApplied, setHighlightApplied] = useState<boolean>(false);
  const [zoomIndex, setZoomIndex] = useState<number>(0);
  const [excerptOpen, setExcerptOpen] = useState<boolean>(compact);
  const [retryCounter, setRetryCounter] = useState<number>(0);

  const activeCitationMatchesPage = Boolean(
    selectedCitation && selectedCitation.page_number === currentPage
  );
  const activeOmissionMatchesPage = Boolean(
    !selectedCitation &&
      selectedOmission &&
      selectedOmission.citation_verified &&
      selectedOmission.page_number === currentPage
  );
  const activeClaimMatchesPage = Boolean(
    !selectedCitation &&
      !selectedOmission &&
      selectedClaim &&
      selectedClaim.citation_verified &&
      selectedClaim.page_number === currentPage
  );

  const targetKind: "claim" | "omission" | "citation" | null = activeCitationMatchesPage
    ? "citation"
    : activeOmissionMatchesPage
      ? "omission"
      : activeClaimMatchesPage
        ? "claim"
        : null;
  const targetId: string | null = activeCitationMatchesPage
    ? selectedCitation?.id ?? null
    : activeOmissionMatchesPage
      ? selectedOmission?.id ?? null
      : activeClaimMatchesPage
        ? selectedClaim?.id ?? null
        : null;

  useEffect(() => {
    const controller = new AbortController();
    let createdUrl: string | null = null;

    setLoading(true);
    setError(null);

    const target: PageHighlightTarget | null =
      targetKind && targetId ? { kind: targetKind, id: targetId } : null;

    fetchPageImage(auditId, currentPage, target, controller.signal)
      .then((payload) => {
        createdUrl = payload.objectUrl;
        setImageUrl((prev) => {
          if (prev) URL.revokeObjectURL(prev);
          return payload.objectUrl;
        });
        setHighlightApplied(payload.highlightApplied);
        if (target && !payload.highlightApplied) {
          setExcerptOpen(true);
        }
        setLoading(false);
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        setError(
          err instanceof ApiError ? err.detail : "Could not load PDF page."
        );
        if (err instanceof ApiError && err.status === 404) {
          setExcerptOpen(true);
        }
        setLoading(false);
      });

    return () => {
      controller.abort();
      if (createdUrl) URL.revokeObjectURL(createdUrl);
    };
  }, [auditId, currentPage, targetKind, targetId, retryCounter]);

  const zoomPct = ZOOM_LEVELS[zoomIndex];

  const activePageNumber = selectedCitation
    ? selectedCitation.page_number
    : selectedOmission
      ? selectedOmission.page_number
      : selectedClaim?.citation_verified
        ? selectedClaim.page_number
        : null;

  const activeBadgeTone: HighlightTone = selectedCitation
    ? "ASK"
    : selectedOmission
      ? "OMISSION"
      : selectedClaim?.verdict ?? "SUPPORTED";

  const activeSnippet = selectedCitation
    ? selectedCitation.source_snippet || selectedCitation.evidence_quote
    : selectedOmission
      ? selectedOmission.source_snippet || selectedOmission.evidence_quote
      : selectedClaim
        ? selectedClaim.source_snippet || selectedClaim.evidence_quote
        : null;

  const activeQuote = selectedCitation
    ? selectedCitation.evidence_quote
    : selectedOmission
      ? selectedOmission.evidence_quote
      : selectedClaim?.evidence_quote ?? null;

  return (
    <div
      className={
        compact
          ? "flex flex-col rounded-[16px] border border-black/[0.08] bg-white overflow-hidden"
          : "apple-surface flex flex-col rounded-[22px] overflow-hidden lg:sticky lg:top-[72px]"
      }
    >
      {/* macOS Preview-style Single-Row Toolbar */}
      <div className="flex items-center justify-between gap-2 border-b border-black/[0.06] bg-white/85 backdrop-blur-md px-4 py-2.5">
        <div className="flex items-center gap-2">
          <div className="inline-flex items-center rounded-full bg-[#f5f5f7] p-0.5">
            <button
              type="button"
              disabled={currentPage <= 1}
              onClick={() => onPageChange(currentPage - 1)}
              className="flex h-7 w-7 items-center justify-center rounded-full text-[#424245] hover:bg-white hover:shadow-2xs disabled:opacity-30 transition-all cursor-pointer disabled:cursor-not-allowed"
              aria-label="Previous page"
            >
              <ChevronLeft className="h-4 w-4" />
            </button>
            <span className="px-2.5 font-mono text-[11.5px] font-medium text-[#1d1d1f] tabular-nums select-none">
              {currentPage} / {pageCount}
            </span>
            <button
              type="button"
              disabled={currentPage >= pageCount}
              onClick={() => onPageChange(currentPage + 1)}
              className="flex h-7 w-7 items-center justify-center rounded-full text-[#424245] hover:bg-white hover:shadow-2xs disabled:opacity-30 transition-all cursor-pointer disabled:cursor-not-allowed"
              aria-label="Next page"
            >
              <ChevronRight className="h-4 w-4" />
            </button>
          </div>

          {activePageNumber !== null && activePageNumber !== currentPage && (
            <button
              type="button"
              onClick={() => onPageChange(activePageNumber)}
              className="rounded-full bg-[#0071e3] px-3 py-1 text-[11.5px] font-medium text-white hover:bg-[#0077ed] active:scale-[0.97] transition-all cursor-pointer"
            >
              Jump to p.{activePageNumber}
            </button>
          )}
        </div>

        <div className="hidden sm:inline-flex items-center rounded-full bg-[#f5f5f7] p-0.5">
          <button
            type="button"
            disabled={zoomIndex <= 0}
            onClick={() => setZoomIndex((z) => Math.max(0, z - 1))}
            className="flex h-7 w-7 items-center justify-center rounded-full text-[#424245] hover:bg-white hover:shadow-2xs disabled:opacity-30 transition-all cursor-pointer disabled:cursor-not-allowed"
            aria-label="Zoom out"
          >
            <ZoomOut className="h-3.5 w-3.5" />
          </button>
          <span className="px-2 font-mono text-[11px] font-medium text-[#6e6e73] tabular-nums select-none">
            {zoomPct}%
          </span>
          <button
            type="button"
            disabled={zoomIndex >= ZOOM_LEVELS.length - 1}
            onClick={() =>
              setZoomIndex((z) => Math.min(ZOOM_LEVELS.length - 1, z + 1))
            }
            className="flex h-7 w-7 items-center justify-center rounded-full text-[#424245] hover:bg-white hover:shadow-2xs disabled:opacity-30 transition-all cursor-pointer disabled:cursor-not-allowed"
            aria-label="Zoom in"
          >
            <ZoomIn className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>

      {/* Rendered PDF Page Canvas */}
      <div
        className={`relative bg-[#ebebf0]/80 overflow-auto flex justify-center items-start ${
          compact
            ? "p-3 max-h-[48vh] min-h-[240px]"
            : "p-4 sm:p-5 max-h-[72vh] min-h-[420px]"
        }`}
      >
        {loading && (
          <div className="w-full max-w-[680px] aspect-[8.5/11] rounded-xl bg-white p-6 flex flex-col gap-3 shadow-[0_4px_20px_rgba(0,0,0,0.06)]">
            <div className="h-7 w-2/3 rounded-lg animate-shimmer" />
            <div className="h-4 w-full rounded-lg animate-shimmer" />
            <div className="h-4 w-5/6 rounded-lg animate-shimmer" />
            <div className="h-40 w-full rounded-xl animate-shimmer mt-3" />
          </div>
        )}

        {!loading && error && (
          <div className="my-12 max-w-sm rounded-[20px] bg-white p-6 text-center apple-surface">
            <AlertCircle className="h-6 w-6 text-[#ff3b30] mx-auto mb-2" />
            <p className="text-[12.5px] text-[#6e6e73]">{error}</p>
            <button
              type="button"
              onClick={() => setRetryCounter((n) => n + 1)}
              className="mt-3.5 inline-flex items-center gap-1.5 rounded-full bg-[#1d1d1f] px-4 py-1.5 text-[12px] font-medium text-white hover:bg-[#2c2c2e] active:scale-[0.97] transition-all cursor-pointer"
            >
              <RefreshCw className="h-3.5 w-3.5" />
              Retry
            </button>
          </div>
        )}

        {!loading && !error && imageUrl && (
          <div
            style={{ width: `${zoomPct}%` }}
            className="transition-[width] duration-200 max-w-none flex justify-center"
          >
            <img
              src={imageUrl}
              alt={`${documentTitle} — Page ${currentPage}`}
              className="w-full max-w-[820px] rounded-lg bg-white shadow-[0_6px_28px_-8px_rgba(0,0,0,0.16),0_1px_3px_rgba(0,0,0,0.06)] ring-1 ring-black/[0.05]"
            />
          </div>
        )}
      </div>

      {/* Collapsible Source-Text Excerpt */}
      {activeSnippet && (
        <div className="border-t border-black/[0.06] bg-white">
          <button
            type="button"
            onClick={() => setExcerptOpen((v) => !v)}
            className="flex w-full items-center justify-between px-5 py-3 text-[12px] font-medium text-[#6e6e73] hover:bg-[#f5f5f7]/60 hover:text-[#1d1d1f] transition-colors cursor-pointer"
          >
            <span>
              {t(`Source text (Page ${activePageNumber})`, `原文摘录（第 ${activePageNumber} 页）`)}
              {!highlightApplied && !loading && (targetId ? t(" · text match", " · 文本匹配") : "")}
            </span>
            {excerptOpen ? (
              <ChevronUp className="h-4 w-4 text-[#86868b]" />
            ) : (
              <ChevronDown className="h-4 w-4 text-[#86868b]" />
            )}
          </button>

          {excerptOpen && (
            <div className="border-t border-black/[0.045] bg-[#f5f5f7]/65 px-5 py-3.5 text-[12.5px] leading-relaxed text-[#1d1d1f]">
              {renderHighlightedSnippet(activeSnippet, activeQuote, activeBadgeTone)}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
