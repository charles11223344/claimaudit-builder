import { useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ChevronUp,
  Eye,
  FileSearch,
  Quote,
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
      return "bg-violet-200/85 text-violet-950 rounded px-1 py-0.5 font-medium";
    case "CONTRADICTED":
      return "bg-rose-200/85 text-rose-950 rounded px-1 py-0.5 font-medium";
    case "SUPPORTED":
      return "bg-emerald-200/80 text-emerald-950 rounded px-1 py-0.5 font-medium";
    case "PARTIAL":
      return "bg-amber-200/90 text-amber-950 rounded px-1 py-0.5 font-medium";
    default:
      return "bg-slate-200 text-slate-900 rounded px-1 py-0.5";
  }
}

function renderHighlightedSnippet(
  snippet: string,
  quote: string | null,
  tone: HighlightTone
) {
  if (!quote || !quote.trim()) {
    return <span>{snippet}</span>;
  }

  const lowerSnippet = snippet.toLowerCase();
  const cleanQuote = quote.replace(/\s+/g, " ").trim();
  const lowerQuote = cleanQuote.toLowerCase();

  const exactIdx = lowerSnippet.indexOf(lowerQuote);
  if (exactIdx !== -1) {
    const before = snippet.slice(0, exactIdx);
    const matched = snippet.slice(exactIdx, exactIdx + cleanQuote.length);
    const after = snippet.slice(exactIdx + cleanQuote.length);
    return (
      <>
        {before}
        <mark className={getMarkClass(tone)}>{matched}</mark>
        {after}
      </>
    );
  }

  // Fallback: match the first 4+ significant words anchor if punctuation/spacing differed
  const words = cleanQuote.split(" ").filter((w) => w.length >= 2);
  if (words.length >= 3) {
    const prefix = words.slice(0, Math.min(5, words.length)).join(" ").toLowerCase();
    const startIdx = lowerSnippet.indexOf(prefix);
    if (startIdx !== -1) {
      const approxEnd = Math.min(snippet.length, startIdx + cleanQuote.length);
      return (
        <>
          {snippet.slice(0, startIdx)}
          <mark className={getMarkClass(tone)}>
            {snippet.slice(startIdx, approxEnd)}
          </mark>
          {snippet.slice(approxEnd)}
        </>
      );
    }
  }

  // Clean fallback: display quote highlighted separately above full snippet
  return (
    <div className="space-y-2">
      <div>
        <mark className={getMarkClass(tone)}>{cleanQuote}</mark>
      </div>
      <div className="text-slate-500 text-xs">{snippet}</div>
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
  const [highlightMethod, setHighlightMethod] = useState<string>("none");
  const [zoomIndex, setZoomIndex] = useState<number>(0);
  const [excerptOpen, setExcerptOpen] = useState<boolean>(true);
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

  const activeItemMatchesPage = activeOmissionMatchesPage || activeClaimMatchesPage;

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

    const highlightTarget: PageHighlightTarget | null =
      targetKind && targetId ? { kind: targetKind, id: targetId } : null;

    fetchPageImage(auditId, currentPage, highlightTarget, controller.signal)
      .then((payload) => {
        createdUrl = payload.objectUrl;
        setImageUrl((prev) => {
          if (prev) URL.revokeObjectURL(prev);
          return payload.objectUrl;
        });
        setHighlightApplied(payload.highlightApplied);
        setHighlightMethod(payload.highlightMethod);
        if (highlightTarget && !payload.highlightApplied) {
          setExcerptOpen(true);
        }
        setLoading(false);
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        const msg =
          err instanceof ApiError
            ? err.detail
            : "Could not render source PDF page image.";
        setError(msg);
        setLoading(false);
      });

    return () => {
      controller.abort();
      if (createdUrl) {
        URL.revokeObjectURL(createdUrl);
      }
    };
  }, [auditId, currentPage, targetKind, targetId, retryCounter]);

  const pageNumbers = useMemo(
    () => Array.from({ length: pageCount }, (_, i) => i + 1),
    [pageCount]
  );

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

  const activeLabelId = selectedOmission
    ? selectedOmission.id.toUpperCase()
    : selectedClaim?.id.toUpperCase() ?? "";

  const hasSnippet = Boolean(activeSnippet);

  return (
    <div className="flex flex-col rounded-2xl border border-slate-200/90 bg-white shadow-[0_1px_3px_rgba(15,23,42,0.04)] overflow-hidden lg:sticky lg:top-20">
      {/* Viewer Top Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 bg-[#fafaf8] px-4 py-3">
        <div className="flex items-center gap-2 min-w-0">
          <FileSearch className="h-4 w-4 text-slate-500 shrink-0" />
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <span className="text-xs font-semibold text-slate-900">
                Source Evidence Viewer
              </span>
              {activeItemMatchesPage && !loading && (
                <span
                  className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                    highlightApplied
                      ? activeBadgeTone === "OMISSION"
                        ? "bg-violet-100 text-violet-800"
                        : activeBadgeTone === "CONTRADICTED"
                          ? "bg-rose-100 text-rose-800"
                          : activeBadgeTone === "PARTIAL"
                            ? "bg-amber-100 text-amber-900"
                            : "bg-emerald-100 text-emerald-800"
                      : "bg-amber-100 text-amber-900"
                  }`}
                >
                  <Eye className="h-3 w-3" />
                  {highlightApplied
                    ? selectedOmission
                      ? `Omitted Clause (${activeLabelId})`
                      : `Highlighted (${activeLabelId})`
                    : "Snippet Fallback"}
                </span>
              )}
            </div>
            <p className="text-[11px] text-slate-500 truncate max-w-[260px] sm:max-w-xs">
              {documentTitle}
            </p>
          </div>
        </div>

        {/* Page Navigation & Zoom */}
        <div className="flex items-center gap-2">
          {activePageNumber !== null && activePageNumber !== currentPage && (
            <button
              type="button"
              onClick={() => onPageChange(activePageNumber)}
              className="rounded-lg bg-slate-900 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-slate-800 cursor-pointer"
            >
              Jump to p.{activePageNumber}
            </button>
          )}

          <div className="inline-flex items-center rounded-lg border border-slate-200 bg-white">
            <button
              type="button"
              disabled={currentPage <= 1}
              onClick={() => onPageChange(currentPage - 1)}
              className="p-1.5 text-slate-600 hover:bg-slate-50 hover:text-slate-900 disabled:opacity-35 cursor-pointer disabled:cursor-not-allowed"
              aria-label="Previous page"
            >
              <ChevronLeft className="h-4 w-4" />
            </button>
            <span className="px-2 font-mono text-xs font-medium text-slate-700 select-none">
              {currentPage} / {pageCount}
            </span>
            <button
              type="button"
              disabled={currentPage >= pageCount}
              onClick={() => onPageChange(currentPage + 1)}
              className="p-1.5 text-slate-600 hover:bg-slate-50 hover:text-slate-900 disabled:opacity-35 cursor-pointer disabled:cursor-not-allowed"
              aria-label="Next page"
            >
              <ChevronRight className="h-4 w-4" />
            </button>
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
            <span className="px-1.5 font-mono text-[11px] text-slate-600 select-none">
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
      </div>

      {/* Quick Page Pills for multi-page jumping */}
      {pageCount > 1 && pageCount <= 12 && (
        <div className="flex items-center gap-1 border-b border-slate-100 bg-white px-4 py-1.5 overflow-x-auto">
          <span className="text-[10px] font-semibold uppercase tracking-wider text-slate-400 mr-1">
            Pages:
          </span>
          {pageNumbers.map((num) => {
            const isCitedPage = activePageNumber === num;
            const isCurrent = currentPage === num;
            return (
              <button
                key={num}
                type="button"
                onClick={() => onPageChange(num)}
                className={`relative rounded-md px-2 py-0.5 font-mono text-[11px] font-medium transition-colors cursor-pointer ${
                  isCurrent
                    ? "bg-slate-900 text-white"
                    : isCitedPage
                      ? selectedOmission
                        ? "bg-violet-100 text-violet-900 hover:bg-violet-200"
                        : "bg-amber-100 text-amber-900 hover:bg-amber-200"
                      : "text-slate-600 hover:bg-slate-100"
                }`}
              >
                p.{num}
              </button>
            );
          })}
        </div>
      )}

      {/* Uncited / Unsupported Contextual Banner */}
      {!selectedOmission && selectedClaim && !selectedClaim.citation_verified && (
        <div className="border-b border-slate-200 bg-slate-50 px-4 py-2.5 text-xs text-slate-700 flex items-center justify-between gap-2">
          <span>
            <strong className="font-semibold text-slate-900">
              {selectedClaim.id.toUpperCase()} ({selectedClaim.verdict}):
            </strong>{" "}
            {selectedClaim.verdict === "OPINION"
              ? "Subjective claim — no PDF highlight applies."
              : "No verified source quote exists in the PDF for this claim. You can browse pages freely below."}
          </span>
        </div>
      )}

      {/* Rendered PDF Page PNG Canvas */}
      <div className="relative bg-slate-100/80 p-4 overflow-auto max-h-[62vh] min-h-[380px] flex justify-center items-start">
        {loading && (
          <div className="w-full max-w-[680px] aspect-[8.5/11] rounded-lg border border-slate-200 bg-white p-6 shadow-xs flex flex-col gap-3">
            <div className="h-8 w-2/3 rounded animate-shimmer" />
            <div className="h-4 w-full rounded animate-shimmer" />
            <div className="h-4 w-5/6 rounded animate-shimmer" />
            <div className="h-36 w-full rounded animate-shimmer mt-3" />
            <div className="h-4 w-full rounded animate-shimmer mt-2" />
            <div className="h-4 w-4/5 rounded animate-shimmer" />
          </div>
        )}

        {!loading && error && (
          <div className="my-12 max-w-md rounded-xl border border-rose-200 bg-white p-5 text-center shadow-xs">
            <AlertCircle className="h-7 w-7 text-rose-500 mx-auto mb-2" />
            <div className="text-sm font-semibold text-slate-900">
              Unable to Render Page {currentPage}
            </div>
            <p className="text-xs text-slate-600 mt-1 leading-relaxed">{error}</p>
            <button
              type="button"
              onClick={() => setRetryCounter((n) => n + 1)}
              className="mt-3 inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-semibold text-white hover:bg-slate-800 cursor-pointer"
            >
              <RefreshCw className="h-3.5 w-3.5" />
              Retry Render
            </button>
          </div>
        )}

        {!loading && !error && imageUrl && (
          <div
            style={{ width: `${zoomPct}%` }}
            className="transition-[width] duration-200 ease-out max-w-none flex justify-center"
          >
            <img
              src={imageUrl}
              alt={`${documentTitle} — Page ${currentPage}`}
              className="w-full max-w-[820px] rounded-md border border-slate-300/80 bg-white shadow-md"
            />
          </div>
        )}
      </div>

      {/* Collapsible Verbatim Source-Text Excerpt with <mark> Highlighting */}
      {hasSnippet && activeSnippet && (
        <div className="border-t border-slate-200 bg-white">
          <button
            type="button"
            onClick={() => setExcerptOpen((v) => !v)}
            className="flex w-full items-center justify-between px-4 py-2.5 text-left hover:bg-slate-50 transition-colors cursor-pointer"
          >
            <div className="flex items-center gap-2">
              <Quote className="h-3.5 w-3.5 text-slate-400" />
              <span className="text-xs font-semibold text-slate-800">
                Verbatim Source-Text Excerpt (Page {activePageNumber})
              </span>
              {activeItemMatchesPage && !highlightApplied && !loading && (
                <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-semibold text-amber-900">
                  Fallback View
                </span>
              )}
              {activeItemMatchesPage && highlightApplied && (
                <span className="hidden sm:inline font-mono text-[10px] text-slate-400">
                  via {highlightMethod}
                </span>
              )}
            </div>
            {excerptOpen ? (
              <ChevronUp className="h-4 w-4 text-slate-400" />
            ) : (
              <ChevronDown className="h-4 w-4 text-slate-400" />
            )}
          </button>

          {excerptOpen && (
            <div className="border-t border-slate-100 bg-[#fafaf8] px-4 py-3 text-xs leading-relaxed text-slate-700">
              {renderHighlightedSnippet(activeSnippet, activeQuote, activeBadgeTone)}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
