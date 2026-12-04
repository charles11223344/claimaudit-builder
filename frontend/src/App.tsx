import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  Check,
  Download,
  EyeOff,
  FileJson,
  FileUp,
  Info,
  Loader2,
  RefreshCw,
  Scale,
  ShieldCheck,
  Sparkles,
  X,
} from "lucide-react";
import { ApiError, fetchHealth, fetchSamples, runAudit } from "./api";
import { ClaimCard } from "./components/ClaimCard";
import { EvidenceViewer } from "./components/EvidenceViewer";
import { OmissionCard } from "./components/OmissionCard";
import { SampleSelector } from "./components/SampleSelector";
import { ScoreHeader } from "./components/ScoreHeader";
import { UploadPanel } from "./components/UploadPanel";
import type {
  AuditedClaim,
  AuditResponse,
  HealthResponse,
  RunAuditParams,
  SamplePackMetadata,
  VerdictFilter,
  VerifiedOmission,
} from "./types";
import {
  downloadJsonReport,
  downloadMarkdownReport,
} from "./utils/exportReport";

const PROGRESS_STAGES = [
  "Extracting PDF text & structured tables",
  "Decomposing summary into atomic claims",
  "Verifying quotes & scanning omitted risks",
  "Computing numeric diffs & deterministic Trust Score",
];

function pickDefaultClaim(claims: AuditedClaim[]): AuditedClaim | null {
  if (claims.length === 0) return null;
  return (
    claims.find((c) => c.verdict === "CONTRADICTED" && c.citation_verified) ??
    claims.find((c) => c.citation_verified) ??
    claims[0]
  );
}

export default function App() {
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [samples, setSamples] = useState<SamplePackMetadata[]>([]);
  const [bootError, setBootError] = useState<string | null>(null);

  const [audit, setAudit] = useState<AuditResponse | null>(null);
  const [activeSampleId, setActiveSampleId] = useState<string | null>(null);
  const [loadingSampleId, setLoadingSampleId] = useState<string | null>(null);
  const [isAuditing, setIsAuditing] = useState<boolean>(false);
  const [progressStage, setProgressStage] = useState<number>(0);
  const [auditError, setAuditError] = useState<string | null>(null);

  const [activeFilter, setActiveFilter] = useState<VerdictFilter>("ALL");
  const [selectedClaimId, setSelectedClaimId] = useState<string | null>(null);
  const [selectedOmissionId, setSelectedOmissionId] = useState<string | null>(null);
  const [currentPage, setCurrentPage] = useState<number>(1);

  const [uploadOpen, setUploadOpen] = useState<boolean>(false);
  const [uploadInitialSample, setUploadInitialSample] =
    useState<SamplePackMetadata | null>(null);
  const [limitationsOpen, setLimitationsOpen] = useState<boolean>(false);

  const loadBootstrap = useCallback(async () => {
    setBootError(null);
    try {
      const [h, s] = await Promise.all([fetchHealth(), fetchSamples()]);
      setHealth(h);
      setSamples(s);
    } catch (err: unknown) {
      const msg =
        err instanceof ApiError
          ? err.detail
          : "Cannot reach ClaimAudit backend API. Ensure FastAPI is running on port 8000.";
      setBootError(msg);
    }
  }, []);

  useEffect(() => {
    void loadBootstrap();
  }, [loadBootstrap]);

  // Animate staged progress steps while an audit request is in flight
  useEffect(() => {
    if (!isAuditing) {
      setProgressStage(0);
      return;
    }
    setProgressStage(0);
    const timers = [
      window.setTimeout(() => setProgressStage(1), 650),
      window.setTimeout(() => setProgressStage(2), 1600),
      window.setTimeout(() => setProgressStage(3), 2900),
    ];
    return () => timers.forEach((id) => window.clearTimeout(id));
  }, [isAuditing]);

  const executeAudit = useCallback(
    async (params: RunAuditParams, closeDrawerOnSuccess = false) => {
      setIsAuditing(true);
      setAuditError(null);
      setLoadingSampleId(params.sampleId ?? null);

      try {
        const result = await runAudit(params);
        setAudit(result);
        setActiveSampleId(params.file ? null : params.sampleId ?? null);
        setActiveFilter("ALL");

        const initialClaim = pickDefaultClaim(result.claims);
        setSelectedClaimId(initialClaim?.id ?? null);
        setSelectedOmissionId(null);
        setCurrentPage(initialClaim?.page_number ?? 1);

        if (closeDrawerOnSuccess) {
          setUploadOpen(false);
        }
      } catch (err: unknown) {
        const msg =
          err instanceof ApiError
            ? err.detail
            : "Unexpected network error while running the audit.";
        setAuditError(msg);
      } finally {
        setIsAuditing(false);
        setLoadingSampleId(null);
      }
    },
    []
  );

  const handleOneClickSample = useCallback(
    (sample: SamplePackMetadata) => {
      void executeAudit({
        sampleId: sample.sample_id,
        autoGenerateSummary: false,
      });
    },
    [executeAudit]
  );

  const handleCustomizeSample = useCallback((sample: SamplePackMetadata) => {
    setAuditError(null);
    setUploadInitialSample(sample);
    setUploadOpen(true);
  }, []);

  const handleOpenUpload = useCallback(() => {
    setAuditError(null);
    setUploadInitialSample(null);
    setUploadOpen(true);
  }, []);

  const filteredClaims = useMemo(() => {
    if (!audit || activeFilter === "OMISSIONS") return [];
    if (activeFilter === "ALL") return audit.claims;
    return audit.claims.filter((c) => c.verdict === activeFilter);
  }, [audit, activeFilter]);

  const visibleOmissions = useMemo(() => {
    if (!audit || !audit.omissions) return [];
    if (activeFilter === "ALL" || activeFilter === "OMISSIONS") {
      return audit.omissions;
    }
    return [];
  }, [audit, activeFilter]);

  const selectedClaim = useMemo(() => {
    if (!audit || !selectedClaimId) return null;
    return audit.claims.find((c) => c.id === selectedClaimId) ?? null;
  }, [audit, selectedClaimId]);

  const selectedOmission = useMemo(() => {
    if (!audit || !selectedOmissionId) return null;
    return audit.omissions.find((o) => o.id === selectedOmissionId) ?? null;
  }, [audit, selectedOmissionId]);

  const handleSelectClaim = useCallback((claim: AuditedClaim) => {
    setSelectedOmissionId(null);
    setSelectedClaimId(claim.id);
    if (claim.citation_verified && claim.page_number !== null) {
      setCurrentPage(claim.page_number);
    }
  }, []);

  const handleSelectOmission = useCallback((omission: VerifiedOmission) => {
    setSelectedClaimId(null);
    setSelectedOmissionId(omission.id);
    setCurrentPage(omission.page_number);
  }, []);

  const handleFilterChange = useCallback(
    (nextFilter: VerdictFilter) => {
      setActiveFilter(nextFilter);
      if (!audit) return;

      if (nextFilter === "OMISSIONS") {
        if (audit.omissions.length > 0) {
          const first = audit.omissions[0];
          setSelectedClaimId(null);
          setSelectedOmissionId(first.id);
          setCurrentPage(first.page_number);
        }
        return;
      }

      const matching =
        nextFilter === "ALL"
          ? audit.claims
          : audit.claims.filter((c) => c.verdict === nextFilter);
      if (
        matching.length > 0 &&
        (selectedOmissionId !== null || !matching.some((c) => c.id === selectedClaimId))
      ) {
        const nextClaim = matching[0];
        setSelectedOmissionId(null);
        setSelectedClaimId(nextClaim.id);
        if (nextClaim.citation_verified && nextClaim.page_number !== null) {
          setCurrentPage(nextClaim.page_number);
        }
      }
    },
    [audit, selectedClaimId, selectedOmissionId]
  );

  return (
    <div className="min-h-screen flex flex-col bg-[#fafaf8] text-slate-900">
      {/* Top Sticky Editorial Header */}
      <header className="sticky top-0 z-30 border-b border-slate-200/90 bg-white/95 backdrop-blur-md">
        <div className="mx-auto flex max-w-[1440px] flex-wrap items-center justify-between gap-3 px-4 sm:px-6 py-3">
          {/* Brand */}
          <button
            type="button"
            onClick={() => {
              setAudit(null);
              setActiveSampleId(null);
              setAuditError(null);
            }}
            className="flex items-center gap-2.5 text-left cursor-pointer group"
          >
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-slate-900 text-white shadow-xs group-hover:bg-slate-800 transition-colors">
              <ShieldCheck className="h-5 w-5 text-emerald-400" />
            </div>
            <div>
              <div className="flex items-center gap-2">
                <span className="font-serif text-lg font-semibold tracking-tight text-slate-900 leading-none">
                  ClaimAudit
                </span>
                {health && (
                  <span
                    className={`hidden sm:inline-flex items-center rounded-md border px-1.5 py-0.5 font-mono text-[10px] font-medium ${
                      health.mock_llm
                        ? "border-amber-200 bg-amber-50 text-amber-800"
                        : "border-slate-200 bg-slate-50 text-slate-600"
                    }`}
                    title={
                      health.mock_llm
                        ? "Running in deterministic MOCK_LLM mode (real verifier & PDF highlighter active)"
                        : `Active LLM: ${health.model}`
                    }
                  >
                    {health.mock_llm ? "DEMO MOCK" : health.model}
                  </span>
                )}
              </div>
              <p className="text-[11px] text-slate-500 leading-tight mt-0.5">
                Verifiable PDF Claim Auditor
              </p>
            </div>
          </button>

          {/* Prominent 1-Click Sample Bar */}
          {samples.length > 0 && (
            <div className="order-3 lg:order-2 w-full lg:w-auto pt-1 lg:pt-0 border-t lg:border-t-0 border-slate-100">
              <SampleSelector
                samples={samples}
                activeSampleId={activeSampleId}
                loadingSampleId={loadingSampleId}
                disabled={isAuditing}
                variant="bar"
                onSelectSample={handleOneClickSample}
              />
            </div>
          )}

          {/* Right Actions: Upload & Export */}
          <div className="order-2 lg:order-3 flex items-center gap-2">
            {audit && (
              <div className="hidden sm:flex items-center gap-1.5">
                <button
                  type="button"
                  onClick={() => downloadMarkdownReport(audit)}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:border-slate-300 hover:bg-slate-50 cursor-pointer"
                  title="Download Markdown Audit Report (.md)"
                >
                  <Download className="h-3.5 w-3.5" />
                  <span>.md</span>
                </button>
                <button
                  type="button"
                  onClick={() => downloadJsonReport(audit)}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:border-slate-300 hover:bg-slate-50 cursor-pointer"
                  title="Download Raw Audit JSON (.json)"
                >
                  <FileJson className="h-3.5 w-3.5" />
                  <span>.json</span>
                </button>
              </div>
            )}

            <button
              type="button"
              disabled={isAuditing}
              onClick={handleOpenUpload}
              className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-3.5 py-2 text-xs font-semibold text-white hover:bg-slate-800 transition-colors cursor-pointer disabled:opacity-50"
            >
              <FileUp className="h-3.5 w-3.5" />
              <span>Upload PDF</span>
            </button>
          </div>
        </div>
      </header>

      {/* Main Content */}
      <main className="mx-auto w-full max-w-[1440px] flex-1 px-4 sm:px-6 py-6 space-y-5">
        {/* Bootstrap / Connection Error Banner */}
        {bootError && (
          <div
            role="alert"
            className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs text-rose-900"
          >
            <div className="flex items-center gap-2.5">
              <AlertCircle className="h-4 w-4 text-rose-600 shrink-0" />
              <span>{bootError}</span>
            </div>
            <button
              type="button"
              onClick={() => void loadBootstrap()}
              className="inline-flex items-center gap-1 rounded-md bg-rose-700 px-2.5 py-1 text-xs font-semibold text-white hover:bg-rose-800 cursor-pointer"
            >
              <RefreshCw className="h-3 w-3" />
              Retry
            </button>
          </div>
        )}

        {/* Recoverable Audit Error Banner (outside drawer) */}
        {auditError && !uploadOpen && (
          <div
            role="alert"
            className="flex items-start justify-between gap-3 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs text-rose-900"
          >
            <div className="flex items-start gap-2.5">
              <AlertCircle className="h-4 w-4 text-rose-600 shrink-0 mt-0.5" />
              <div>
                <div className="font-semibold">Verification Failed</div>
                <p className="mt-0.5 leading-relaxed">{auditError}</p>
              </div>
            </div>
            <button
              type="button"
              onClick={() => setAuditError(null)}
              className="rounded p-1 text-rose-600 hover:bg-rose-100 cursor-pointer"
              aria-label="Dismiss error"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        )}

        {/* Live Staged Progress Indicator */}
        {isAuditing && (
          <div
            role="status"
            aria-live="polite"
            className="rounded-2xl border border-slate-200 bg-white px-5 py-4 shadow-xs"
          >
            <div className="flex items-center gap-3 mb-3">
              <Loader2 className="h-4 w-4 animate-spin text-slate-900 shrink-0" />
              <span className="text-sm font-semibold text-slate-900">
                Running Verifiable Audit Pipeline…
              </span>
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2.5">
              {PROGRESS_STAGES.map((stage, idx) => {
                const isDone = idx < progressStage;
                const isCurrent = idx === progressStage;
                return (
                  <div
                    key={stage}
                    className={`flex items-center gap-2 rounded-lg border px-3 py-2 text-xs transition-colors ${
                      isDone
                        ? "border-emerald-200 bg-emerald-50/70 text-emerald-900"
                        : isCurrent
                          ? "border-slate-900 bg-slate-900 text-white font-medium"
                          : "border-slate-100 bg-slate-50 text-slate-400"
                    }`}
                  >
                    {isDone ? (
                      <Check className="h-3.5 w-3.5 text-emerald-600 shrink-0" />
                    ) : isCurrent ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin shrink-0" />
                    ) : (
                      <span className="h-2 w-2 rounded-full bg-slate-300 shrink-0" />
                    )}
                    <span className="truncate">{stage}</span>
                  </div>
                );
              })}
            </div>
          </div>
        )}

        {/* Landing State */}
        {!audit ? (
          <div className="space-y-8 py-4 sm:py-8">
            <section className="mx-auto max-w-3xl text-center space-y-4">
              <div className="inline-flex items-center gap-1.5 rounded-full border border-slate-200 bg-white px-3 py-1 text-xs font-medium text-slate-600 shadow-2xs">
                <Scale className="h-3.5 w-3.5 text-emerald-600" />
                <span>Zero-Login · Deterministic Quote Verification · PyMuPDF Evidence Highlights</span>
              </div>

              <h1 className="font-serif text-3xl sm:text-5xl font-semibold tracking-tight text-slate-900 leading-[1.12]">
                Catch AI hallucinations before they reach your boardroom.
              </h1>

              <p className="mx-auto max-w-2xl text-sm sm:text-base leading-relaxed text-slate-600">
                ClaimAudit decomposes an AI summary into atomic claims, verifies every cited
                quote programmatically against the source PDF, exposes numeric contradictions
                side-by-side, and highlights the exact evidence on the rendered page.
              </p>

              <div className="flex flex-wrap items-center justify-center gap-3 pt-2">
                <button
                  type="button"
                  disabled={isAuditing}
                  onClick={handleOpenUpload}
                  className="inline-flex items-center gap-2 rounded-xl bg-slate-900 px-5 py-3 text-sm font-semibold text-white shadow-xs hover:bg-slate-800 transition-colors cursor-pointer disabled:opacity-50"
                >
                  <FileUp className="h-4 w-4" />
                  Upload PDF &amp; Audit Summary
                </button>
                {samples.length > 0 && (
                  <button
                    type="button"
                    disabled={isAuditing}
                    onClick={() => handleCustomizeSample(samples[0])}
                    className="inline-flex items-center gap-2 rounded-xl border border-slate-200 bg-white px-5 py-3 text-sm font-semibold text-slate-800 hover:border-slate-300 hover:bg-slate-50 transition-colors cursor-pointer disabled:opacity-50"
                  >
                    <Sparkles className="h-4 w-4 text-amber-600" />
                    Try Self-Audit Mode
                  </button>
                )}
              </div>
            </section>

            {/* 3 Prominent One-Click Synthetic Sample Packs */}
            <section className="space-y-3">
              <div className="flex flex-wrap items-end justify-between gap-2">
                <div>
                  <h2 className="font-serif text-xl font-semibold text-slate-900">
                    Instant 1-Click Sample Audits
                  </h2>
                  <p className="text-xs text-slate-500 mt-0.5">
                    100% synthetic documents with embedded tables and realistic AI summary errors — no upload required.
                  </p>
                </div>
                <span className="font-mono text-[11px] text-slate-400">
                  3 preloaded packs
                </span>
              </div>

              <SampleSelector
                samples={samples}
                activeSampleId={activeSampleId}
                loadingSampleId={loadingSampleId}
                disabled={isAuditing}
                variant="cards"
                onSelectSample={handleOneClickSample}
                onCustomizeSample={handleCustomizeSample}
              />
            </section>

            {/* How Deterministic Verification Works Strip */}
            <section className="grid grid-cols-1 md:grid-cols-3 gap-4 border-t border-slate-200/80 pt-6">
              <div className="rounded-xl border border-slate-200/70 bg-white/80 p-4">
                <div className="font-mono text-[11px] font-semibold text-emerald-700 mb-1">
                  01 · VERIFIED CITATIONS &amp; RE-ANCHORING
                </div>
                <p className="text-xs leading-relaxed text-slate-600">
                  Every cited quote must pass deterministic Python matching (&ge;85% RapidFuzz
                  + numeric integrity). Wrong pages are automatically re-anchored; unverified
                  quotes are downgraded to <code className="font-mono">UNSUPPORTED</code>.
                </p>
              </div>
              <div className="rounded-xl border border-slate-200/70 bg-white/80 p-4">
                <div className="font-mono text-[11px] font-semibold text-rose-700 mb-1">
                  02 · 1-SECOND NUMERIC DIFF
                </div>
                <p className="text-xs leading-relaxed text-slate-600">
                  Percentages, currencies, sample sizes, p-values, and notice periods are
                  extracted into explicit <strong>Claimed vs. Source</strong> pills alongside a
                  formula-based Trust Score computed in Python.
                </p>
              </div>
              <div className="rounded-xl border border-slate-200/70 bg-white/80 p-4">
                <div className="font-mono text-[11px] font-semibold text-violet-700 mb-1">
                  03 · REVERSE OMISSION CHECK
                </div>
                <p className="text-xs leading-relaxed text-slate-600">
                  Scans the source PDF in reverse to catch material penalties, buyout clauses,
                  debt, or study limitations completely left out of the summary—verified and
                  highlighted in violet on the exact page.
                </p>
              </div>
            </section>
          </div>
        ) : (
          /* Active Audit Split-Screen Experience */
          <div className="space-y-5">
            <ScoreHeader
              audit={audit}
              activeFilter={activeFilter}
              onFilterChange={handleFilterChange}
            />

            {/* Mobile Export Bar */}
            <div className="flex sm:hidden items-center justify-end gap-2">
              <button
                type="button"
                onClick={() => downloadMarkdownReport(audit)}
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 cursor-pointer"
              >
                <Download className="h-3.5 w-3.5" />
                Export .md
              </button>
              <button
                type="button"
                onClick={() => downloadJsonReport(audit)}
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 cursor-pointer"
              >
                <FileJson className="h-3.5 w-3.5" />
                Export .json
              </button>
            </div>

            {/* Main Split Pane: 45% Claims List / 55% Evidence Viewer */}
            <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
              {/* Left Column (45% -> 5 of 12 cols) */}
              <div className="lg:col-span-5 space-y-5">
                {activeFilter !== "OMISSIONS" && (
                  <div className="space-y-3">
                    <div className="flex items-center justify-between px-0.5">
                      <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                        Audited Claims ({filteredClaims.length} of {audit.claims.length})
                      </h2>
                      {activeFilter !== "ALL" && (
                        <button
                          type="button"
                          onClick={() => handleFilterChange("ALL")}
                          className="text-xs font-medium text-slate-600 underline hover:text-slate-900 cursor-pointer"
                        >
                          Show all
                        </button>
                      )}
                    </div>

                    {filteredClaims.length === 0 ? (
                      <div className="rounded-xl border border-slate-200 bg-white p-8 text-center">
                        <p className="text-sm font-medium text-slate-700">
                          No claims match the <span className="font-mono">{activeFilter}</span> filter.
                        </p>
                        <button
                          type="button"
                          onClick={() => handleFilterChange("ALL")}
                          className="mt-2.5 text-xs font-semibold text-slate-900 underline cursor-pointer"
                        >
                          Reset filter
                        </button>
                      </div>
                    ) : (
                      <div className="space-y-2.5">
                        {filteredClaims.map((claim) => (
                          <ClaimCard
                            key={claim.id}
                            claim={claim}
                            isSelected={
                              selectedOmissionId === null && claim.id === selectedClaimId
                            }
                            onSelect={handleSelectClaim}
                          />
                        ))}
                      </div>
                    )}
                  </div>
                )}

                {visibleOmissions.length > 0 && (
                  <div className="space-y-3">
                    <div className="flex items-center justify-between px-0.5">
                      <div className="flex items-center gap-1.5">
                        <EyeOff className="h-3.5 w-3.5 text-violet-600" />
                        <h2 className="text-xs font-semibold uppercase tracking-wider text-violet-800">
                          Material Omissions ({visibleOmissions.length})
                        </h2>
                      </div>
                      <span className="text-[11px] text-slate-500">
                        In PDF · Missing from summary
                      </span>
                    </div>

                    <div className="space-y-2.5">
                      {visibleOmissions.map((omission) => (
                        <OmissionCard
                          key={omission.id}
                          omission={omission}
                          isSelected={omission.id === selectedOmissionId}
                          onSelect={handleSelectOmission}
                        />
                      ))}
                    </div>
                  </div>
                )}

                {activeFilter === "OMISSIONS" && visibleOmissions.length === 0 && (
                  <div className="rounded-xl border border-slate-200 bg-white p-8 text-center">
                    <p className="text-sm font-medium text-slate-700">
                      No omitted risk clauses detected for this audit.
                    </p>
                    <button
                      type="button"
                      onClick={() => handleFilterChange("ALL")}
                      className="mt-2.5 text-xs font-semibold text-slate-900 underline cursor-pointer"
                    >
                      Show all claims
                    </button>
                  </div>
                )}
              </div>

              {/* Right Column (55% -> 7 of 12 cols) */}
              <div className="lg:col-span-7">
                <EvidenceViewer
                  auditId={audit.audit_id}
                  documentTitle={audit.document_title}
                  pageCount={audit.page_count}
                  selectedClaim={selectedClaim}
                  selectedOmission={selectedOmission}
                  currentPage={currentPage}
                  onPageChange={setCurrentPage}
                />
              </div>
            </div>
          </div>
        )}
      </main>

      {/* Limitations Footer */}
      <footer className="mt-auto border-t border-slate-200/80 bg-white">
        <div className="mx-auto flex max-w-[1440px] flex-wrap items-center justify-between gap-2 px-4 sm:px-6 py-3 text-xs text-slate-500">
          <div className="flex items-center gap-2">
            <Info className="h-3.5 w-3.5 text-slate-400 shrink-0" />
            <span>
              MVP Scope: Digital-text PDFs only (scanned/OCR-only PDFs unsupported). Complex
              cross-table inference may require human review.
            </span>
          </div>
          <button
            type="button"
            onClick={() => setLimitationsOpen(true)}
            className="font-medium text-slate-700 underline decoration-slate-300 underline-offset-2 hover:text-slate-900 cursor-pointer"
          >
            Limitations &amp; Methodology
          </button>
        </div>
      </footer>

      {/* Upload & Self-Audit Drawer */}
      <UploadPanel
        isOpen={uploadOpen}
        onClose={() => setUploadOpen(false)}
        onSubmit={(params) => executeAudit(params, true)}
        samples={samples}
        initialSample={uploadInitialSample}
        isLoading={isAuditing}
        maxFileMb={health?.limits.max_file_mb ?? 10}
        maxPages={health?.limits.max_pages ?? 30}
        errorMessage={auditError}
      />

      {/* Limitations Modal */}
      {limitationsOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 backdrop-blur-[2px] p-4"
          role="dialog"
          aria-modal="true"
          aria-labelledby="limitations-modal-title"
        >
          <div
            className="fixed inset-0"
            onClick={() => setLimitationsOpen(false)}
          />
          <div className="relative z-10 w-full max-w-lg rounded-2xl border border-slate-200 bg-white p-6 shadow-2xl space-y-4">
            <div className="flex items-start justify-between gap-3">
              <div>
                <h2
                  id="limitations-modal-title"
                  className="font-serif text-xl font-semibold text-slate-900"
                >
                  Limitations &amp; Verification Scope
                </h2>
                <p className="text-xs text-slate-500 mt-0.5">
                  What ClaimAudit guarantees deterministically — and where human review remains essential.
                </p>
              </div>
              <button
                type="button"
                onClick={() => setLimitationsOpen(false)}
                className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700 cursor-pointer"
                aria-label="Close limitations modal"
              >
                <X className="h-5 w-5" />
              </button>
            </div>

            <ul className="space-y-2.5 text-xs leading-relaxed text-slate-700">
              <li className="rounded-lg bg-[#fafaf8] border border-slate-200/80 p-3">
                <strong className="text-slate-900">1. No OCR for Scanned PDFs:</strong>{" "}
                ClaimAudit extracts embedded text and vector tables via PyMuPDF. Image-only
                scanned PDFs trigger a low-text warning rather than silently returning false scores.
              </li>
              <li className="rounded-lg bg-[#fafaf8] border border-slate-200/80 p-3">
                <strong className="text-slate-900">2. Multi-Page Cross-Table Arithmetic:</strong>{" "}
                Single-page numeric and tabular comparisons are high-precision, but derived
                calculations aggregating values across distant footnotes or appendices should
                still receive human review.
              </li>
              <li className="rounded-lg bg-[#fafaf8] border border-slate-200/80 p-3">
                <strong className="text-slate-900">3. Deterministic Quote Proof vs. Semantic Verdict:</strong>{" "}
                Our Python verifier guarantees every verified citation actually exists on the
                displayed page (&ge;85% normalized match + numeric integrity). However, nuanced
                semantic interpretation still relies on the configured LLM.
              </li>
              <li className="rounded-lg bg-[#fafaf8] border border-slate-200/80 p-3">
                <strong className="text-slate-900">4. Upload Limits &amp; Cache:</strong>{" "}
                Uploads are capped at 10 MB, 30 pages, and 25 atomic claims, held ephemerally in
                an in-memory LRU cache (max 20 audits, 60-min TTL) with zero database storage.
              </li>
            </ul>

            <div className="flex justify-end pt-1">
              <button
                type="button"
                onClick={() => setLimitationsOpen(false)}
                className="rounded-lg bg-slate-900 px-4 py-2 text-xs font-semibold text-white hover:bg-slate-800 cursor-pointer"
              >
                Got it
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
