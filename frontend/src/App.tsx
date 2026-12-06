import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  Download,
  FileJson,
  FileUp,
  Loader2,
  RefreshCw,
  Share,
  ShieldCheck,
  Smartphone,
  X,
} from "lucide-react";
import {
  ApiError,
  fetchHealth,
  fetchSamples,
  requestCorrectedSummary,
  runAuditStream,
} from "./api";
import { ClaimCard } from "./components/ClaimCard";
import { CorrectedSummaryModal } from "./components/CorrectedSummaryModal";
import { EvidenceViewer } from "./components/EvidenceViewer";
import { OmissionCard } from "./components/OmissionCard";
import { SampleSelector } from "./components/SampleSelector";
import { ScoreHeader } from "./components/ScoreHeader";
import { UploadPanel, loadSavedByok } from "./components/UploadPanel";
import type {
  AuditedClaim,
  AuditResponse,
  ByokConfig,
  CorrectedSummaryResponse,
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

interface BeforeInstallPromptEvent extends Event {
  prompt: () => Promise<void>;
  userChoice: Promise<{ outcome: "accepted" | "dismissed"; platform: string }>;
}

function detectStandaloneMode(): boolean {
  if (typeof window === "undefined") return false;
  const nav = window.navigator as Navigator & { standalone?: boolean };
  return (
    window.matchMedia("(display-mode: standalone)").matches ||
    Boolean(nav.standalone)
  );
}

function detectIosDevice(): boolean {
  if (typeof window === "undefined") return false;
  const ua = window.navigator.userAgent || "";
  const isTouchMac =
    window.navigator.platform === "MacIntel" &&
    window.navigator.maxTouchPoints > 1;
  return /iPad|iPhone|iPod/.test(ua) || isTouchMac;
}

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
  const [auditProgress, setAuditProgress] = useState<number>(0);
  const [auditProgressMessage, setAuditProgressMessage] = useState<string>(
    "Starting audit…"
  );
  const [streamedClaims, setStreamedClaims] = useState<AuditedClaim[]>([]);
  const [auditError, setAuditError] = useState<string | null>(null);

  const [byok, setByok] = useState<ByokConfig | null>(() => loadSavedByok());
  const [byokPromptExpand, setByokPromptExpand] = useState<boolean>(false);
  const [rewriteOpen, setRewriteOpen] = useState<boolean>(false);
  const [rewriteLoading, setRewriteLoading] = useState<boolean>(false);
  const [rewriteError, setRewriteError] = useState<string | null>(null);
  const [rewriteData, setRewriteData] = useState<CorrectedSummaryResponse | null>(null);

  const [activeFilter, setActiveFilter] = useState<VerdictFilter>("ALL");
  const [selectedClaimId, setSelectedClaimId] = useState<string | null>(null);
  const [selectedOmissionId, setSelectedOmissionId] = useState<string | null>(null);
  const [currentPage, setCurrentPage] = useState<number>(1);

  const [uploadOpen, setUploadOpen] = useState<boolean>(false);
  const [limitationsOpen, setLimitationsOpen] = useState<boolean>(false);
  const [deferredInstallPrompt, setDeferredInstallPrompt] =
    useState<BeforeInstallPromptEvent | null>(null);
  const [isStandalone, setIsStandalone] = useState<boolean>(detectStandaloneMode);
  const [installGuideOpen, setInstallGuideOpen] = useState<boolean>(false);
  const isIosDevice = useMemo(() => detectIosDevice(), []);

  useEffect(() => {
    const handleBeforeInstallPrompt = (event: Event) => {
      event.preventDefault();
      setDeferredInstallPrompt(event as BeforeInstallPromptEvent);
    };
    const handleAppInstalled = () => {
      setDeferredInstallPrompt(null);
      setIsStandalone(true);
      setInstallGuideOpen(false);
    };
    window.addEventListener("beforeinstallprompt", handleBeforeInstallPrompt);
    window.addEventListener("appinstalled", handleAppInstalled);
    return () => {
      window.removeEventListener(
        "beforeinstallprompt",
        handleBeforeInstallPrompt
      );
      window.removeEventListener("appinstalled", handleAppInstalled);
    };
  }, []);

  const handleInstallClick = useCallback(async () => {
    if (deferredInstallPrompt) {
      await deferredInstallPrompt.prompt();
      const choice = await deferredInstallPrompt.userChoice;
      if (choice.outcome === "accepted") {
        setDeferredInstallPrompt(null);
      }
      return;
    }
    if (isIosDevice) {
      setInstallGuideOpen(true);
    }
  }, [deferredInstallPrompt, isIosDevice]);

  const showInstallTrigger =
    !isStandalone && (deferredInstallPrompt !== null || isIosDevice);

  const loadBootstrap = useCallback(async () => {
    setBootError(null);
    try {
      const [h, s] = await Promise.all([fetchHealth(), fetchSamples()]);
      setHealth(h);
      setSamples(s);
    } catch (err: unknown) {
      setBootError(
        err instanceof ApiError
          ? err.detail
          : "Cannot reach backend API. Ensure FastAPI is running."
      );
    }
  }, []);

  useEffect(() => {
    void loadBootstrap();
  }, [loadBootstrap]);

  const executeAudit = useCallback(
    async (
      params: RunAuditParams,
      closeDrawerOnSuccess = false,
      focusId?: string | null
    ) => {
      setIsAuditing(true);
      setAuditError(null);
      setAuditProgress(8);
      setAuditProgressMessage("Connecting to verification stream…");
      setStreamedClaims([]);
      setRewriteData(null);
      setRewriteError(null);
      setLoadingSampleId(params.sampleId ?? null);

      const effectiveByok = params.byok !== undefined ? params.byok : byok;
      if (params.byok !== undefined) {
        setByok(params.byok);
      }

      try {
        const result = await runAuditStream(
          { ...params, byok: effectiveByok },
          {
            onProgress: (percent, message) => {
              setAuditProgress(percent);
              setAuditProgressMessage(message);
            },
            onClaim: (claim) => {
              setStreamedClaims((prev) => [...prev, claim]);
            },
          }
        );
        setAudit(result);
        setActiveSampleId(
          params.file || (params.files && params.files.length > 0)
            ? null
            : params.sampleId ?? null
        );
        setActiveFilter("ALL");

        const focusedOmission = focusId
          ? result.omissions.find((o) => o.id === focusId) ?? null
          : null;
        const focusedClaim =
          !focusedOmission && focusId
            ? result.claims.find((c) => c.id === focusId) ?? null
            : null;

        if (focusedOmission) {
          setSelectedClaimId(null);
          setSelectedOmissionId(focusedOmission.id);
          setCurrentPage(focusedOmission.page_number);
        } else if (focusedClaim) {
          setSelectedOmissionId(null);
          setSelectedClaimId(focusedClaim.id);
          setCurrentPage(focusedClaim.page_number ?? 1);
        } else {
          const initialClaim = pickDefaultClaim(result.claims);
          setSelectedClaimId(initialClaim?.id ?? null);
          setSelectedOmissionId(null);
          setCurrentPage(initialClaim?.page_number ?? 1);
        }

        if (closeDrawerOnSuccess) {
          setUploadOpen(false);
        }
        setByokPromptExpand(false);
        void fetchHealth()
          .then(setHealth)
          .catch(() => {
            // Keep existing health state if refresh fails transiently
          });
      } catch (err: unknown) {
        if (err instanceof ApiError && err.status === 429) {
          setAuditError(err.detail);
          setByokPromptExpand(true);
          setUploadOpen(true);
          void fetchHealth()
            .then(setHealth)
            .catch(() => {});
        } else {
          setAuditError(
            err instanceof ApiError
              ? err.detail
              : "Unexpected error while running the audit."
          );
        }
      } finally {
        setIsAuditing(false);
        setLoadingSampleId(null);
        setStreamedClaims([]);
      }
    },
    [byok]
  );

  // Support shareable deep links such as /?demo=student_lease&focus=o1
  useEffect(() => {
    if (samples.length === 0 || audit || isAuditing) return;
    const params = new URLSearchParams(window.location.search);
    const demoId = params.get("demo");
    if (!demoId) return;
    const match = samples.find((s) => s.sample_id === demoId);
    if (!match) return;
    const focusId = params.get("focus");
    window.history.replaceState({}, "", window.location.pathname);
    void executeAudit(
      { sampleId: match.sample_id, autoGenerateSummary: false },
      false,
      focusId
    );
  }, [samples, audit, isAuditing, executeAudit]);

  const handleOpenRewrite = useCallback(async () => {
    if (!audit) return;
    setRewriteOpen(true);
    if (rewriteData && rewriteData.audit_id === audit.audit_id) {
      return;
    }
    setRewriteLoading(true);
    setRewriteError(null);
    try {
      const res = await requestCorrectedSummary(audit.audit_id, byok);
      setRewriteData(res);
    } catch (err: unknown) {
      setRewriteError(
        err instanceof ApiError
          ? err.detail
          : "Could not generate corrected summary."
      );
    } finally {
      setRewriteLoading(false);
    }
  }, [audit, byok, rewriteData]);

  const handleOneClickSample = useCallback(
    (sample: SamplePackMetadata) => {
      void executeAudit({
        sampleId: sample.sample_id,
        autoGenerateSummary: false,
      });
    },
    [executeAudit]
  );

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
      {/* Clean Single-Row Header */}
      <header className="sticky top-0 z-30 border-b border-slate-200 bg-white/95 backdrop-blur-sm pwa-safe-top">
        <div className="mx-auto flex max-w-[1400px] items-center justify-between gap-4 px-4 sm:px-6 h-14">
          <button
            type="button"
            onClick={() => {
              setAudit(null);
              setActiveSampleId(null);
              setAuditError(null);
            }}
            className="inline-flex items-center gap-2 text-left cursor-pointer"
          >
            <div className="flex h-7 w-7 items-center justify-center rounded-lg bg-slate-900 text-white">
              <ShieldCheck className="h-4 w-4 text-emerald-400" />
            </div>
            <span className="text-base font-semibold tracking-tight text-slate-900">
              ClaimAudit
            </span>
          </button>

          {/* Show sample switcher in header only when an audit is active */}
          {audit && samples.length > 0 && (
            <div className="hidden lg:block">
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

          <div className="flex items-center gap-2">
            {audit && (
              <div className="hidden sm:flex items-center gap-1">
                <button
                  type="button"
                  onClick={() => downloadMarkdownReport(audit)}
                  className="inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-xs font-medium text-slate-600 hover:bg-slate-100 hover:text-slate-900 cursor-pointer"
                  title="Export Markdown report"
                >
                  <Download className="h-3.5 w-3.5" />
                  <span>.md</span>
                </button>
                <button
                  type="button"
                  onClick={() => downloadJsonReport(audit)}
                  className="inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-xs font-medium text-slate-600 hover:bg-slate-100 hover:text-slate-900 cursor-pointer"
                  title="Export JSON report"
                >
                  <FileJson className="h-3.5 w-3.5" />
                  <span>.json</span>
                </button>
              </div>
            )}

            <button
              type="button"
              disabled={isAuditing}
              onClick={() => {
                setAuditError(null);
                setUploadOpen(true);
              }}
              className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-slate-800 cursor-pointer disabled:opacity-50"
            >
              <FileUp className="h-3.5 w-3.5" />
              <span>Upload PDF</span>
            </button>
          </div>
        </div>
      </header>

      {/* Main Content */}
      <main className="mx-auto w-full max-w-[1400px] flex-1 px-4 sm:px-6 py-6 space-y-5">
        {bootError && (
          <div
            role="alert"
            className="flex items-center justify-between gap-3 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs text-rose-800"
          >
            <div className="flex items-center gap-2">
              <AlertCircle className="h-4 w-4 shrink-0" />
              <span>{bootError}</span>
            </div>
            <button
              type="button"
              onClick={() => void loadBootstrap()}
              className="inline-flex items-center gap-1 font-semibold underline cursor-pointer"
            >
              <RefreshCw className="h-3 w-3" />
              Retry
            </button>
          </div>
        )}

        {auditError && !uploadOpen && (
          <div
            role="alert"
            className="flex items-center justify-between gap-3 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs text-rose-800"
          >
            <div className="flex items-center gap-2">
              <AlertCircle className="h-4 w-4 shrink-0" />
              <span>{auditError}</span>
            </div>
            <button
              type="button"
              onClick={() => setAuditError(null)}
              className="p-1 hover:bg-rose-100 rounded cursor-pointer"
              aria-label="Dismiss"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        )}

        {isAuditing && (
          <div
            role="status"
            aria-live="polite"
            className="rounded-xl border border-slate-200 bg-white px-4 py-3.5 space-y-2.5"
          >
            <div className="flex items-center justify-between gap-3 text-xs">
              <div className="flex items-center gap-2 font-medium text-slate-700">
                <Loader2 className="h-3.5 w-3.5 animate-spin text-slate-900 shrink-0" />
                <span>{auditProgressMessage}</span>
              </div>
              <span className="font-mono text-[11px] font-medium text-slate-500">
                {auditProgress}%
              </span>
            </div>
            <div
              className="h-1.5 w-full overflow-hidden rounded-full bg-slate-100"
              role="progressbar"
              aria-valuenow={auditProgress}
              aria-valuemin={0}
              aria-valuemax={100}
            >
              <div
                className="h-full rounded-full bg-slate-900 transition-all duration-300 ease-out"
                style={{ width: `${auditProgress}%` }}
              />
            </div>
            {streamedClaims.length > 0 && (
              <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
                {streamedClaims.slice(-5).map((c) => (
                  <span
                    key={c.id}
                    className="inline-flex items-center gap-1 rounded-md bg-slate-50 border border-slate-200 px-2 py-0.5 text-[11px] text-slate-600"
                  >
                    <span
                      className={`h-1.5 w-1.5 rounded-full ${
                        c.verdict === "CONTRADICTED"
                          ? "bg-rose-500"
                          : c.verdict === "SUPPORTED"
                            ? "bg-emerald-500"
                            : c.verdict === "PARTIAL"
                              ? "bg-amber-500"
                              : "bg-slate-400"
                      }`}
                    />
                    <span className="font-mono">{c.id.toUpperCase()}</span>
                  </span>
                ))}
              </div>
            )}
          </div>
        )}

        {!audit ? (
          /* Minimalist Landing View */
          <div className="mx-auto max-w-4xl py-10 sm:py-16 space-y-12">
            <section className="text-center space-y-4">
              <h1 className="font-serif text-3xl sm:text-5xl font-semibold tracking-tight text-slate-900">
                Verify AI summaries against source PDFs.
              </h1>
              <p className="mx-auto max-w-xl text-sm sm:text-base leading-relaxed text-slate-500">
                Check every claim, spot numeric mismatches, catch omitted contract penalties,
                and inspect the exact highlighted page.
              </p>
              <div className="pt-2">
                <button
                  type="button"
                  disabled={isAuditing}
                  onClick={() => {
                    setAuditError(null);
                    setUploadOpen(true);
                  }}
                  className="inline-flex items-center gap-2 rounded-xl bg-slate-900 px-5 py-3 text-sm font-semibold text-white hover:bg-slate-800 transition-colors cursor-pointer disabled:opacity-50"
                >
                  <FileUp className="h-4 w-4" />
                  Upload PDF or Photo
                </button>
              </div>
            </section>

            <section className="space-y-3">
              <div className="text-xs font-medium uppercase tracking-wider text-slate-400">
                Or try a sample
              </div>
              <SampleSelector
                samples={samples}
                activeSampleId={activeSampleId}
                loadingSampleId={loadingSampleId}
                disabled={isAuditing}
                variant="cards"
                onSelectSample={handleOneClickSample}
              />
            </section>
          </div>
        ) : (
          /* Clean Split-Screen Audit View */
          <div className="space-y-4">
            <ScoreHeader
              audit={audit}
              activeFilter={activeFilter}
              onFilterChange={handleFilterChange}
              onOpenRewrite={() => void handleOpenRewrite()}
            />

            <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
              {/* Left: Claims & Omissions List (45%) */}
              <div className="lg:col-span-5 space-y-6">
                {activeFilter !== "OMISSIONS" && (
                  <div className="space-y-2.5">
                    {filteredClaims.length === 0 ? (
                      <div className="rounded-xl border border-slate-200 bg-white p-6 text-center text-xs text-slate-500">
                        No matching claims.{" "}
                        <button
                          type="button"
                          onClick={() => handleFilterChange("ALL")}
                          className="font-semibold text-slate-900 underline cursor-pointer"
                        >
                          Show all
                        </button>
                      </div>
                    ) : (
                      filteredClaims.map((claim) => (
                        <ClaimCard
                          key={claim.id}
                          claim={claim}
                          isSelected={
                            selectedOmissionId === null && claim.id === selectedClaimId
                          }
                          onSelect={handleSelectClaim}
                        />
                      ))
                    )}
                  </div>
                )}

                {visibleOmissions.length > 0 && (
                  <div className="space-y-2.5">
                    <div className="flex items-center justify-between px-1">
                      <span className="text-xs font-semibold uppercase tracking-wider text-violet-700">
                        Omitted from summary ({visibleOmissions.length})
                      </span>
                    </div>
                    {visibleOmissions.map((omission) => (
                      <OmissionCard
                        key={omission.id}
                        omission={omission}
                        isSelected={omission.id === selectedOmissionId}
                        onSelect={handleSelectOmission}
                      />
                    ))}
                  </div>
                )}
              </div>

              {/* Right: Source PDF Viewer (55%) */}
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

      {/* Minimal 1-Line Footer */}
      <footer className="mt-auto border-t border-slate-200/70 bg-white pwa-safe-bottom">
        <div className="mx-auto flex max-w-[1400px] items-center justify-between gap-2 px-4 sm:px-6 py-3 text-xs text-slate-400">
          <span>
            {health?.ocr_available ? "PDFs & camera photos (OCR enabled)" : "PDFs & camera photos (Vision OCR)"}
            {health
              ? ` · ${byok?.apiKey ? `Live BYOK (${byok.model || health.model})` : health.mock_llm ? "Demo mode" : health.model}`
              : ""}
            {health?.quota?.enabled && !byok?.apiKey
              ? ` · ${health.quota.remaining_today}/${health.quota.per_visitor_limit} free left today`
              : ""}
          </span>
          <div className="flex items-center gap-3 shrink-0">
            {showInstallTrigger && (
              <button
                type="button"
                onClick={() => void handleInstallClick()}
                className="inline-flex items-center gap-1 text-slate-600 hover:text-slate-900 underline underline-offset-2 cursor-pointer"
              >
                <Smartphone className="h-3.5 w-3.5" />
                <span>Install app</span>
              </button>
            )}
            <button
              type="button"
              onClick={() => setLimitationsOpen(true)}
              className="text-slate-500 hover:text-slate-900 underline underline-offset-2 cursor-pointer"
            >
              Limitations
            </button>
          </div>
        </div>
      </footer>

      <UploadPanel
        isOpen={uploadOpen}
        onClose={() => {
          setUploadOpen(false);
          setByokPromptExpand(false);
        }}
        onSubmit={(params) => executeAudit(params, true)}
        samples={samples}
        initialByok={byok}
        quota={health?.quota}
        autoExpandByok={byokPromptExpand}
        isLoading={isAuditing}
        maxFileMb={health?.limits.max_file_mb ?? 10}
        maxPages={health?.limits.max_pages ?? 30}
        errorMessage={auditError}
      />

      <CorrectedSummaryModal
        isOpen={rewriteOpen}
        isLoading={rewriteLoading}
        error={rewriteError}
        data={rewriteData}
        onClose={() => setRewriteOpen(false)}
        onRetry={() => {
          setRewriteData(null);
          void handleOpenRewrite();
        }}
      />

      {installGuideOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/35 p-4"
          role="dialog"
          aria-modal="true"
          aria-labelledby="install-guide-modal-title"
        >
          <div className="fixed inset-0" onClick={() => setInstallGuideOpen(false)} />
          <div className="relative z-10 w-full max-w-sm rounded-2xl border border-slate-200 bg-white p-6 shadow-xl space-y-4">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <div className="flex h-7 w-7 items-center justify-center rounded-lg bg-slate-900 text-white">
                  <ShieldCheck className="h-4 w-4 text-emerald-400" />
                </div>
                <h2
                  id="install-guide-modal-title"
                  className="text-base font-semibold text-slate-900"
                >
                  Install ClaimAudit
                </h2>
              </div>
              <button
                type="button"
                onClick={() => setInstallGuideOpen(false)}
                className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 cursor-pointer"
                aria-label="Close"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <p className="text-xs leading-relaxed text-slate-500">
              Add ClaimAudit to your iPhone or iPad Home Screen for a full-screen app experience:
            </p>
            <ol className="space-y-2.5 text-xs leading-relaxed text-slate-700 list-decimal pl-4">
              <li>
                Tap the{" "}
                <span className="inline-flex items-center gap-1 font-semibold text-slate-900">
                  <Share className="h-3.5 w-3.5 inline" />
                  Share
                </span>{" "}
                button in Safari&apos;s toolbar.
              </li>
              <li>
                Scroll down and tap{" "}
                <span className="font-semibold text-slate-900">
                  Add to Home Screen
                </span>
                , then tap <span className="font-semibold text-slate-900">Add</span>.
              </li>
            </ol>
          </div>
        </div>
      )}

      {limitationsOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/35 p-4"
          role="dialog"
          aria-modal="true"
          aria-labelledby="limitations-modal-title"
        >
          <div className="fixed inset-0" onClick={() => setLimitationsOpen(false)} />
          <div className="relative z-10 w-full max-w-md rounded-2xl border border-slate-200 bg-white p-6 shadow-xl space-y-4">
            <div className="flex items-center justify-between">
              <h2 id="limitations-modal-title" className="text-base font-semibold text-slate-900">
                Limitations
              </h2>
              <button
                type="button"
                onClick={() => setLimitationsOpen(false)}
                className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 cursor-pointer"
                aria-label="Close"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <ul className="space-y-2 text-xs leading-relaxed text-slate-600 list-disc pl-4">
              <li>Embedded text and vector tables are parsed natively; scanned PDFs fall back to Tesseract OCR when available (included in Docker).</li>
              <li>Multi-page cross-table arithmetic should still receive human review.</li>
              <li>Quotes, omissions, and Trust Scores are verified deterministically in Python; semantic nuance depends on the configured LLM.</li>
              <li>Stateless limits: 10 MB, 30 pages, 25 claims, 60-minute in-memory cache; BYOK keys are sent via header only and never stored.</li>
            </ul>
          </div>
        </div>
      )}
    </div>
  );
}
