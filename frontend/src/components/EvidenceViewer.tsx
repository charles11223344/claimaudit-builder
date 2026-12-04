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
import type { AuditedClaim, Verdict, VerifiedOmission } from "../types";

interface EvidenceViewerProps {
  auditId: string;
  documentTitle: string;
  pageCount: number;
  selectedClaim: AuditedClaim | null;
  selectedOmission: VerifiedOmission | null;
  currentPage: number;
  onPageChange: (page: number) => void;
}

type HighlightTone = Verdict | "OMISSION";

function getMarkClass(tone: HighlightTone): string {
  switch (tone) {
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
  currentPage,
  onPageChange,
}: EvidenceViewerProps) {
  const [imageUrl, setImageUrl] = useState<string | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);
  const [highlightApplied, setHighlightApplied] = useState<boolean>(false);
  const [zoomIndex, setZoomIndex] = useState<number>(0);
  const [excerptOpen, setExcerptOpen] = useState<boolean>(false);
  const [retryCounter, setRetryCounter] = useState<number>(0);

  const activeOmissionMatchesPage = Boolean(
    selectedOmission &&
      selectedOmission.citation_verified &&
      selectedOmission.page_number === currentPage
  );
  const activeClaimMatchesPage = Boolean(
    !selectedOmission &&
      selectedClaim &&
      selectedClaim.citation_verified &&
      selectedClaim.page_number === currentPage
  );

  const targetKind: "claim" | "omission" | null = activeOmissionMatchesPage
    ? "omission"
    : activeClaimMatchesPage
      ? "claim"
      : null;
  const targetId: string | null = activeOmissionMatchesPage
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
        setLoading(false);
      });

    return () => {
      controller.abort();
      if (createdUrl) URL.revokeObjectURL(createdUrl);
    };
  }, [auditId, currentPage, targetKind, targetId, retryCounter]);

  const zoomPct = ZOOM_LEVELS[zoomIndex];

  const activePageNumber = selectedOmission
    ? selectedOmission.page_number
    : selectedClaim?.citation_verified
      ? selectedClaim.page_number
      : null;

  const activeBadgeTone: HighlightTone = selectedOmission
    ? "OMISSION"
    : selectedClaim?.verdict ?? "SUPPORTED";

  const activeSnippet = selectedOmission
    ? selectedOmission.source_snippet || selectedOmission.evidence_quote
    : selectedClaim
      ? selectedClaim.source_snippet || selectedClaim.evidence_quote
      : null;

  const activeQuote = selectedOmission
    ? selectedOmission.evidence_quote
    : selectedClaim?.evidence_quote ?? null;

  return (
    <div className="flex flex-col rounded-xl border border-slate-200 bg-white overflow-hidden lg:sticky lg:top-20">
      {/* Minimal Single-Row Toolbar */}
      <div className="flex items-center justify-between gap-2 border-b border-slate-200 px-4 py-2.5">
        <div className="flex items-center gap-2">
          <div className="inline-flex items-center rounded-lg border border-slate-200 bg-white">
            <button
              type="button"
              disabled={currentPage <= 1}
              onClick={() => onPageChange(currentPage - 1)}
              className="p-1.5 text-slate-600 hover:bg-slate-50 disabled:opacity-35 cursor-pointer disabled:cursor-not-allowed"
              aria-label="Previous page"
            >
              <ChevronLeft className="h-4 w-4" />
            </button>
            <span className="px-2.5 font-mono text-xs text-slate-700 select-none">
              Page {currentPage} / {pageCount}
            </span>
            <button
              type="button"
              disabled={currentPage >= pageCount}
              onClick={() => onPageChange(currentPage + 1)}
              className="p-1.5 text-slate-600 hover:bg-slate-50 disabled:opacity-35 cursor-pointer disabled:cursor-not-allowed"
              aria-label="Next page"
            >
              <ChevronRight className="h-4 w-4" />
            </button>
          </div>

          {activePageNumber !== null && activePageNumber !== currentPage && (
            <button
              type="button"
              onClick={() => onPageChange(activePageNumber)}
              className="rounded-lg bg-slate-900 px-2.5 py-1.5 text-xs font-medium text-white hover:bg-slate-800 cursor-pointer"
            >
              Jump to p.{activePageNumber}
            </button>
          )}
        </div>

        <div className="hidden sm:inline-flex items-center rounded-lg border border-slate-200 bg-white">
          <button
            type="button"
            disabled={zoomIndex <= 0}
            onClick={() => setZoomIndex((z) => Math.max(0, z - 1))}
            className="p-1.5 text-slate-600 hover:bg-slate-50 disabled:opacity-35 cursor-pointer disabled:cursor-not-allowed"
            aria-label="Zoom out"
          >
            <ZoomOut className="h-3.5 w-3.5" />
          </button>
          <span className="px-2 font-mono text-[11px] text-slate-500 select-none">
            {zoomPct}%
          </span>
          <button
            type="button"
            disabled={zoomIndex >= ZOOM_LEVELS.length - 1}
            onClick={() =>
              setZoomIndex((z) => Math.min(ZOOM_LEVELS.length - 1, z + 1))
            }
            className="p-1.5 text-slate-600 hover:bg-slate-50 disabled:opacity-35 cursor-pointer disabled:cursor-not-allowed"
            aria-label="Zoom in"
          >
            <ZoomIn className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>

      {/* Rendered PDF Page Canvas */}
      <div className="relative bg-slate-100/70 p-4 overflow-auto max-h-[70vh] min-h-[420px] flex justify-center items-start">
        {loading && (
          <div className="w-full max-w-[680px] aspect-[8.5/11] rounded-lg border border-slate-200 bg-white p-6 flex flex-col gap-3">
            <div className="h-7 w-2/3 rounded animate-shimmer" />
            <div className="h-4 w-full rounded animate-shimmer" />
            <div className="h-4 w-5/6 rounded animate-shimmer" />
            <div className="h-40 w-full rounded animate-shimmer mt-3" />
          </div>
        )}

        {!loading && error && (
          <div className="my-12 max-w-sm rounded-xl border border-rose-200 bg-white p-5 text-center">
            <AlertCircle className="h-6 w-6 text-rose-500 mx-auto mb-2" />
            <p className="text-xs text-slate-600">{error}</p>
            <button
              type="button"
              onClick={() => setRetryCounter((n) => n + 1)}
              className="mt-3 inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800 cursor-pointer"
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
              className="w-full max-w-[820px] rounded border border-slate-300/80 bg-white shadow-sm"
            />
          </div>
        )}
      </div>

      {/* Collapsible Source-Text Excerpt */}
      {activeSnippet && (
        <div className="border-t border-slate-200 bg-white">
          <button
            type="button"
            onClick={() => setExcerptOpen((v) => !v)}
            className="flex w-full items-center justify-between px-4 py-2.5 text-xs font-medium text-slate-600 hover:bg-slate-50 cursor-pointer"
          >
            <span>
              Source text (Page {activePageNumber})
              {!highlightApplied && !loading && (targetId ? " · fallback" : "")}
            </span>
            {excerptOpen ? (
              <ChevronUp className="h-4 w-4 text-slate-400" />
            ) : (
              <ChevronDown className="h-4 w-4 text-slate-400" />
            )}
          </button>

          {excerptOpen && (
            <div className="border-t border-slate-100 bg-slate-50/70 px-4 py-3 text-xs leading-relaxed text-slate-700">
              {renderHighlightedSnippet(activeSnippet, activeQuote, activeBadgeTone)}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
