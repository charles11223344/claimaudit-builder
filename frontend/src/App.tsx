import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  Clock,
  Download,
  FileJson,
  FileText,
  FileUp,
  Globe,
  Link2,
  Loader2,
  RefreshCw,
  Share,
  ShieldCheck,
  Smartphone,
  Trash2,
  Users,
  X,
} from "lucide-react";
import {
  ApiError,
  clearStoredAccessCode,
  downloadAnnotatedPdf,
  fetchHealth,
  fetchSamples,
  getStoredAccessCode,
  reauditSummary,
  registerShipmasOptIn,
  requestCorrectedSummary,
  runAuditStream,
  runDocumentCompare,
  runSummaryBattle,
  setStoredAccessCode,
  submitAuditFeedback,
  trackVisitOnce,
} from "./api";
import { AskDocumentPanel } from "./components/AskDocumentPanel";
import { BattleView } from "./components/BattleView";
import { BenchmarkView } from "./components/BenchmarkView";
import { ClaimCard } from "./components/ClaimCard";
import { CompareView } from "./components/CompareView";
import { CorrectedSummaryModal } from "./components/CorrectedSummaryModal";
import { EmailDraftModal } from "./components/EmailDraftModal";
import { EvidenceViewer } from "./components/EvidenceViewer";
import { JudgeDemoView } from "./components/JudgeDemoView";
import { LanguageSwitcher } from "./components/LanguageSwitcher";
import { OmissionCard } from "./components/OmissionCard";
import { PublicReportView } from "./components/PublicReportView";
import { SampleSelector } from "./components/SampleSelector";
import { ScoreHeader } from "./components/ScoreHeader";
import { ShareReportModal } from "./components/ShareReportModal";
import {
  UploadPanel,
  loadSavedByok,
  type UploadSourceMode,
} from "./components/UploadPanel";
import { useI18n } from "./i18n";
import type {
  AskCitation,
  AskDocumentResponse,
  AuditedClaim,
  AuditResponse,
  ByokConfig,
  CorrectedSummaryResponse,
  DocumentCompareResponse,
  FeedbackRecordState,
  FeedbackSubmission,
  HealthResponse,
  VisitorStatsResponse,
  RunAuditParams,
  RunBattleParams,
  RunCompareParams,
  SamplePackMetadata,
  SummaryBattleResponse,
  VerdictFilter,
  VerifiedOmission,
} from "./types";
import {
  clearAuditHistory,
  formatRelativeTime,
  loadAuditHistory,
  removeAuditFromHistory,
  saveAuditToHistory,
  type SavedAuditRecord,
} from "./utils/auditHistory";
import {
  downloadJsonReport,
  downloadMarkdownReport,
} from "./utils/exportReport";
import {
  detectDocumentUrlSource,
  isValidDocumentUrlInput,
} from "./utils/urlSource";

interface BeforeInstallPromptEvent extends Event {
  prompt: () => Promise<void>;
  userChoice: Promise<{ outcome: "accepted" | "dismissed"; platform: string }>;
}

const SHIPMAS_JOINED_STORAGE_KEY = "claimaudit_shipmas_joined_v1";

function hasJoinedShipmas(): boolean {
  try {
    return window.localStorage.getItem(SHIPMAS_JOINED_STORAGE_KEY) === "true";
  } catch {
    return false;
  }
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

function extractPublicReportShareId(pathname: string): string | null {
  const match = pathname.match(/^\/r\/([A-Za-z0-9_-]{8,32})\/?$/);
  return match ? match[1] : null;
}

function getCurrentPathname(): string {
  if (typeof window === "undefined") return "/";
  return window.location.pathname || "/";
}

export default function App() {
  const [pathname, setPathname] = useState<string>(() => getCurrentPathname());

  useEffect(() => {
    const onPopState = () => setPathname(getCurrentPathname());
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, []);

  const navigateTo = useCallback((targetPath: string) => {
    window.history.pushState({}, "", targetPath);
    setPathname(targetPath);
    window.scrollTo({ top: 0, behavior: "smooth" });
  }, []);

  const publicShareId = extractPublicReportShareId(pathname);
  if (publicShareId) {
    return (
      <PublicReportView
        shareId={publicShareId}
        onNavigateHome={() => navigateTo("/")}
      />
    );
  }

  if (/^\/demo\/?$/.test(pathname)) {
    return <JudgeDemoView onNavigate={navigateTo} />;
  }

  if (/^\/benchmark\/?$/.test(pathname)) {
    return <BenchmarkView onNavigate={navigateTo} />;
  }

  return <ClaimAuditWorkspace onNavigate={navigateTo} />;
}

function ClaimAuditWorkspace({ onNavigate }: { onNavigate: (path: string) => void }) {
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [samples, setSamples] = useState<SamplePackMetadata[]>([]);
  const [bootError, setBootError] = useState<string | null>(null);
  const [isBootstrapping, setIsBootstrapping] = useState<boolean>(true);
  const [showWakeupHint, setShowWakeupHint] = useState<boolean>(false);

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
  const [homepageInputMode, setHomepageInputMode] = useState<"url" | "text">("url");
  const [homepageSourceUrl, setHomepageSourceUrl] = useState<string>("");
  const [homepageUrlSummary, setHomepageUrlSummary] = useState<string>("");
  const [homepageUrlPageRange, setHomepageUrlPageRange] = useState<string>("");
  const [homepageSourceText, setHomepageSourceText] = useState<string>("");

  const { t } = useI18n();
  const [byok, setByok] = useState<ByokConfig | null>(() => loadSavedByok());
  const [byokPromptExpand, setByokPromptExpand] = useState<boolean>(false);
  const [rewriteOpen, setRewriteOpen] = useState<boolean>(false);
  const [rewriteLoading, setRewriteLoading] = useState<boolean>(false);
  const [rewriteError, setRewriteError] = useState<string | null>(null);
  const [rewriteData, setRewriteData] = useState<CorrectedSummaryResponse | null>(null);
  const [emailOpen, setEmailOpen] = useState<boolean>(false);
  const [shareModalOpen, setShareModalOpen] = useState<boolean>(false);

  const [activeFilter, setActiveFilter] = useState<VerdictFilter>("ALL");
  const [activeWorkspaceTab, setActiveWorkspaceTab] = useState<"audit" | "ask">("audit");
  const [selectedClaimId, setSelectedClaimId] = useState<string | null>(null);
  const [selectedOmissionId, setSelectedOmissionId] = useState<string | null>(null);
  const [selectedCitation, setSelectedCitation] = useState<AskCitation | null>(null);
  const [askHistory, setAskHistory] = useState<AskDocumentResponse[]>([]);
  const [currentPage, setCurrentPage] = useState<number>(1);
  const [exportingPdf, setExportingPdf] = useState<boolean>(false);
  const [feedbackMap, setFeedbackMap] = useState<Record<string, FeedbackRecordState>>({});

  const [compareResult, setCompareResult] = useState<DocumentCompareResponse | null>(null);
  const [battleResult, setBattleResult] = useState<SummaryBattleResponse | null>(null);
  const [visitStats, setVisitStats] = useState<VisitorStatsResponse | null>(null);
  const [recentHistory, setRecentHistory] = useState<SavedAuditRecord[]>(() => loadAuditHistory());
  const [shipmasJoined, setShipmasJoined] = useState<boolean>(hasJoinedShipmas);
  const [shipmasJoining, setShipmasJoining] = useState<boolean>(false);
  const [shipmasError, setShipmasError] = useState<string | null>(null);

  const [uploadOpen, setUploadOpen] = useState<boolean>(false);
  const [uploadInitialTab, setUploadInitialTab] = useState<UploadSourceMode>("upload");
  const [limitationsOpen, setLimitationsOpen] = useState<boolean>(false);
  const [deferredInstallPrompt, setDeferredInstallPrompt] =
    useState<BeforeInstallPromptEvent | null>(null);
  const [isStandalone, setIsStandalone] = useState<boolean>(detectStandaloneMode);
  const [installGuideOpen, setInstallGuideOpen] = useState<boolean>(false);
  const [passNotice, setPassNotice] = useState<{ kind: "ok" | "err"; text: string } | null>(null);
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

  const handleSubmitFeedback = useCallback(
    async (submission: FeedbackSubmission) => {
      if (!audit) return;
      await submitAuditFeedback(audit.audit_id, submission);
      const key = `${audit.audit_id}:${submission.itemType}:${submission.itemId}`;
      setFeedbackMap((prev) => ({
        ...prev,
        [key]: {
          vote: submission.vote,
          reason: submission.reason,
          expectedVerdict: submission.expectedVerdict,
        },
      }));
    },
    [audit]
  );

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

  const handleShipmasOptIn = async () => {
    if (shipmasJoined || shipmasJoining) return;
    setShipmasJoining(true);
    setShipmasError(null);
    try {
      await registerShipmasOptIn();
      try {
        window.localStorage.setItem(SHIPMAS_JOINED_STORAGE_KEY, "true");
      } catch {
        // Keep the successful opt-in for this page session if storage is unavailable.
      }
      setShipmasJoined(true);
    } catch (err: unknown) {
      setShipmasError(
        err instanceof ApiError
          ? err.detail
          : t(
              "Could not register with MerryShipmas. Please try again later.",
              "无法加入 MerryShipmas，请稍后重试。"
            )
      );
    } finally {
      setShipmasJoining(false);
    }
  };

  const showInstallTrigger =
    !isStandalone && (deferredInstallPrompt !== null || isIosDevice);

  const loadBootstrap = useCallback(async () => {
    setBootError(null);
    setIsBootstrapping(true);
    setShowWakeupHint(false);
    const wakeupHintTimer = window.setTimeout(
      () => setShowWakeupHint(true),
      2500
    );

    // Support one-click magic links like https://claimaudit-builder.me/?code=alice88
    let urlCode: string | null = null;
    try {
      const url = new URL(window.location.href);
      const rawCode = url.searchParams.get("code");
      if (rawCode && rawCode.trim()) {
        urlCode = rawCode.trim();
        setStoredAccessCode(urlCode);
        // Strip ?code= from address bar immediately so it isn't leaked in screenshots/shares
        url.searchParams.delete("code");
        const cleanSearch = url.searchParams.toString();
        window.history.replaceState(
          {},
          "",
          `${url.pathname}${cleanSearch ? `?${cleanSearch}` : ""}${url.hash}`
        );
      }
    } catch {
      // ignore URL parsing errors
    }

    try {
      const [h, s] = await Promise.all([fetchHealth(), fetchSamples()]);
      setHealth(h);
      setSamples(s);

      if (h.offline_privacy_mode) {
        setVisitStats(null);
      } else {
        void trackVisitOnce()
          .then(setVisitStats)
          .catch(() => {
            // Non-critical footer metric; ignore transient network errors
          });
      }

      if (urlCode) {
        if (h.quota?.owner_unlocked) {
          setPassNotice({ kind: "ok", text: "Unlimited access pass unlocked on this device." });
          window.setTimeout(() => setPassNotice(null), 5000);
        } else {
          clearStoredAccessCode();
          setPassNotice({ kind: "err", text: "Access link is invalid or has expired." });
          window.setTimeout(() => setPassNotice(null), 6000);
        }
      } else if (getStoredAccessCode() && h.quota && !h.quota.owner_unlocked) {
        // Silently clean up a previously saved code that was revoked on the server
        clearStoredAccessCode();
      }
    } catch (err: unknown) {
      setBootError(
        err instanceof ApiError
          ? err.detail
          : "Unable to reach the server. If the server is waking up after inactivity, wait 30–60 seconds and retry."
      );
    } finally {
      window.clearTimeout(wakeupHintTimer);
      setIsBootstrapping(false);
      setShowWakeupHint(false);
    }
  }, []);

  const handleUnlockAccessCode = useCallback(async (code: string): Promise<boolean> => {
    try {
      const h = await fetchHealth(code);
      if (h.quota?.owner_unlocked) {
        setStoredAccessCode(code);
        setHealth(h);
        setAuditError(null);
        setPassNotice({ kind: "ok", text: "Unlimited access pass unlocked on this device." });
        window.setTimeout(() => setPassNotice(null), 5000);
        return true;
      }
      return false;
    } catch {
      return false;
    }
  }, []);

  const handleClearAccessCode = useCallback(async () => {
    clearStoredAccessCode();
    try {
      const h = await fetchHealth("");
      setHealth(h);
    } catch {
      // ignore refresh errors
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
        setCompareResult(null);
        setBattleResult(null);
        setAudit(result);
        setRecentHistory(saveAuditToHistory(result));
        setActiveWorkspaceTab("audit");
        setSelectedCitation(null);
        setAskHistory([]);
        setActiveSampleId(
          params.file || (params.files && params.files.length > 0) || params.sourceUrl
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

  const executeCompare = useCallback(
    async (params: RunCompareParams) => {
      setIsAuditing(true);
      setAuditError(null);
      setAuditProgress(28);
      setAuditProgressMessage(
        params.sampleCompare
          ? "Comparing Cedar Grove 2026 lease vs. 2027 renewal…"
          : "Comparing v1 and v2 documents & verifying quotes…"
      );
      const effectiveByok = params.byok !== undefined ? params.byok : byok;
      if (params.byok !== undefined) setByok(params.byok);

      try {
        const res = await runDocumentCompare({ ...params, byok: effectiveByok });
        setAuditProgress(100);
        setAudit(null);
        setActiveSampleId(null);
        setBattleResult(null);
        setCompareResult(res);
        setUploadOpen(false);
        setByokPromptExpand(false);
        void fetchHealth().then(setHealth).catch(() => {});
      } catch (err: unknown) {
        if (err instanceof ApiError && err.status === 429) {
          setAuditError(err.detail);
          setByokPromptExpand(true);
          setUploadOpen(true);
          void fetchHealth().then(setHealth).catch(() => {});
        } else {
          setAuditError(
            err instanceof ApiError
              ? err.detail
              : "Unexpected error while comparing documents."
          );
        }
      } finally {
        setIsAuditing(false);
      }
    },
    [byok]
  );

  const executeBattle = useCallback(
    async (params: RunBattleParams) => {
      setIsAuditing(true);
      setAuditError(null);
      setAuditProgress(18);
      setAuditProgressMessage(
        params.sampleBattle
          ? "Running demo AI summary battle…"
          : "Scoring both summaries deterministically…"
      );
      try {
        const res = await runSummaryBattle({
          ...params,
          byok: params.byok !== undefined ? params.byok : byok,
        });
        setAuditProgress(100);
        setAudit(null);
        setActiveSampleId(null);
        setCompareResult(null);
        setBattleResult(res);
        setUploadOpen(false);
        setByokPromptExpand(false);
        void fetchHealth().then(setHealth).catch(() => {});
      } catch (err: unknown) {
        if (err instanceof ApiError && err.status === 429) {
          setAuditError(err.detail);
          setByokPromptExpand(true);
          setUploadOpen(true);
          void fetchHealth().then(setHealth).catch(() => {});
        } else {
          setAuditError(
            err instanceof ApiError
              ? err.detail
              : "Unexpected error while running summary battle."
          );
        }
      } finally {
        setIsAuditing(false);
      }
    },
    [byok]
  );

  const handleDownloadAnnotatedPdf = useCallback(async () => {
    if (!audit || exportingPdf) return;
    setExportingPdf(true);
    setAuditError(null);
    try {
      await downloadAnnotatedPdf(audit.audit_id, audit.document_title);
    } catch (err: unknown) {
      setAuditError(
        err instanceof ApiError
          ? err.detail
          : "Could not export annotated PDF. Try re-running the audit if the 60-minute cache expired."
      );
    } finally {
      setExportingPdf(false);
    }
  }, [audit, exportingPdf]);

  const handleReauditSummary = useCallback(
    async (correctedSummary: string): Promise<AuditResponse | null> => {
      if (!audit) return null;
      return reauditSummary(audit.audit_id, correctedSummary, audit.lens, byok);
    },
    [audit, byok]
  );

  const handleApplyReaudit = useCallback((nextAudit: AuditResponse) => {
    setAudit(nextAudit);
    setRecentHistory(saveAuditToHistory(nextAudit));
    setRewriteData(null);
    setActiveFilter("ALL");
    setActiveWorkspaceTab("audit");
    setSelectedCitation(null);
    setAskHistory([]);
    const initialClaim = pickDefaultClaim(nextAudit.claims);
    setSelectedClaimId(initialClaim?.id ?? null);
    setSelectedOmissionId(null);
    setCurrentPage(initialClaim?.page_number ?? 1);
  }, []);

  const handleOpenHistoryItem = useCallback((item: SavedAuditRecord) => {
    setCompareResult(null);
    setBattleResult(null);
    setAuditError(null);
    setAudit(item.audit);
    setActiveSampleId(null);
    setActiveFilter("ALL");
    setActiveWorkspaceTab("audit");
    setSelectedCitation(null);
    setAskHistory([]);
    setRewriteData(null);
    const initialClaim = pickDefaultClaim(item.audit.claims);
    setSelectedClaimId(initialClaim?.id ?? null);
    setSelectedOmissionId(null);
    setCurrentPage(initialClaim?.page_number ?? 1);
  }, []);

  const handleSelectClaim = useCallback((claim: AuditedClaim) => {
    setSelectedCitation(null);
    setSelectedOmissionId(null);
    setSelectedClaimId(claim.id);
    if (claim.citation_verified && claim.page_number !== null) {
      setCurrentPage(claim.page_number);
    }
  }, []);

  const handleSelectOmission = useCallback((omission: VerifiedOmission) => {
    setSelectedCitation(null);
    setSelectedClaimId(null);
    setSelectedOmissionId(omission.id);
    setCurrentPage(omission.page_number);
  }, []);

  const handleSelectCitation = useCallback((citation: AskCitation) => {
    setSelectedClaimId(null);
    setSelectedOmissionId(null);
    setSelectedCitation(citation);
    setCurrentPage(citation.page_number);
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
    <div
      className={`min-h-screen flex flex-col bg-[#f5f5f7] text-[#1d1d1f] ${
        !audit && !compareResult ? "apple-hero-glow" : ""
      }`}
    >
      {/* Frosted Translucent Apple Navigation Bar */}
      <header className="sticky top-0 z-30 border-b border-black/[0.06] apple-glass pwa-safe-top">
        <div className="mx-auto flex max-w-[1360px] items-center justify-between gap-4 px-4 sm:px-8 h-[52px]">
          <button
            type="button"
            onClick={() => {
              setAudit(null);
              setCompareResult(null);
              setBattleResult(null);
              setActiveSampleId(null);
              setAuditError(null);
            }}
            className="inline-flex items-center gap-2.5 text-left cursor-pointer group"
          >
            <div className="flex h-7 w-7 items-center justify-center rounded-[8px] bg-gradient-to-b from-[#2c2c2e] to-[#141416] text-white shadow-[0_1px_2px_rgba(0,0,0,0.22),inset_0_1px_0_rgba(255,255,255,0.14)] transition-transform duration-200 group-active:scale-95">
              <ShieldCheck className="h-[15px] w-[15px] text-[#34c759]" strokeWidth={2.2} />
            </div>
            <span className="text-[15.5px] font-semibold tracking-[-0.024em] text-[#1d1d1f]">
              ClaimAudit
            </span>
          </button>

          {/* Show iOS segmented sample switcher in header only when an audit is active */}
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
              <div className="hidden sm:flex items-center gap-1 rounded-full bg-black/[0.045] p-0.5">
                <button
                  type="button"
                  disabled={exportingPdf}
                  onClick={() => void handleDownloadAnnotatedPdf()}
                  className="inline-flex items-center gap-1 rounded-full bg-white/85 px-2.5 py-1 text-[11.5px] font-medium text-[#1d1d1f] shadow-2xs hover:bg-white transition-all cursor-pointer disabled:opacity-50"
                  title="Download original PDF with native highlights, comments & cover page"
                >
                  {exportingPdf ? (
                    <Loader2 className="h-3 w-3 animate-spin text-[#0071e3]" />
                  ) : (
                    <FileText className="h-3 w-3 text-[#ff3b30]" />
                  )}
                  <span>.pdf</span>
                </button>
                <button
                  type="button"
                  onClick={() =>
                    downloadMarkdownReport(audit, {
                      correctedSummary: rewriteData?.corrected_summary ?? null,
                    })
                  }
                  className="inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-[11.5px] font-medium text-[#424245] hover:bg-white hover:text-[#1d1d1f] hover:shadow-2xs transition-all cursor-pointer"
                  title="Export Markdown report with Pass/Fail annotations"
                >
                  <Download className="h-3 w-3" />
                  <span>.md</span>
                </button>
                <button
                  type="button"
                  onClick={() => downloadJsonReport(audit)}
                  className="inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-[11.5px] font-medium text-[#424245] hover:bg-white hover:text-[#1d1d1f] hover:shadow-2xs transition-all cursor-pointer"
                  title="Export JSON report"
                >
                  <FileJson className="h-3 w-3" />
                  <span>.json</span>
                </button>
                <button
                  type="button"
                  onClick={() => setShareModalOpen(true)}
                  className="inline-flex items-center gap-1 rounded-full bg-[#1d1d1f] px-2.5 py-1 text-[11.5px] font-medium text-white hover:bg-[#2c2c2e] transition-all cursor-pointer"
                  title="Create shareable read-only report link"
                >
                  <Link2 className="h-3 w-3" />
                  <span>{t("Share", "分享")}</span>
                </button>
              </div>
            )}

            <LanguageSwitcher />

            <button
              type="button"
              disabled={isAuditing}
              onClick={() => {
                setAuditError(null);
                setUploadInitialTab("upload");
                setUploadOpen(true);
              }}
              className="inline-flex items-center gap-1.5 rounded-full bg-[#1d1d1f] px-4 py-1.5 text-[12.5px] font-medium tracking-[-0.01em] text-white shadow-[0_1px_2px_rgba(0,0,0,0.14)] hover:bg-[#2c2c2e] active:scale-[0.97] transition-all cursor-pointer disabled:opacity-45"
            >
              <FileUp className="h-3.5 w-3.5" />
              <span>{t("Upload", "上传")}</span>
            </button>
          </div>
        </div>
      </header>

      {/* Main Content */}
      <main className="mx-auto w-full max-w-[1360px] flex-1 px-4 sm:px-8 py-6 sm:py-8 space-y-5">
        {passNotice && (
          <div
            role="status"
            className={`flex items-center justify-between gap-3 rounded-2xl border px-4 py-2.5 text-[12.5px] shadow-xs animate-apple-fade-up ${
              passNotice.kind === "ok"
                ? "border-[#34c759]/25 bg-white/95 text-[#15803d]"
                : "border-[#ff9500]/30 bg-white/95 text-[#92400e]"
            }`}
          >
            <span className="font-medium">{passNotice.text}</span>
            <button
              type="button"
              onClick={() => setPassNotice(null)}
              className="flex h-6 w-6 items-center justify-center rounded-full hover:bg-black/[0.06] text-[#6e6e73] cursor-pointer"
              aria-label="Dismiss"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        )}

        {isBootstrapping && showWakeupHint && (
          <div
            role="status"
            aria-live="polite"
            className="flex items-center gap-3 rounded-2xl border border-[#0071e3]/15 bg-white/90 px-4 py-3 text-[12.5px] text-[#424245] shadow-xs"
          >
            <Loader2 className="h-4 w-4 shrink-0 animate-spin text-[#0071e3]" />
            <span>
              {t(
                "The free demo server may be waking up. After inactivity, the first response can take 30–60 seconds; keep this page open.",
                "免费演示服务器可能正在唤醒。闲置后首次响应可能需要 30–60 秒，请保持页面打开。",
                "Le serveur de démonstration gratuit est peut-être en cours de réveil. Après une période d'inactivité, la première réponse peut prendre 30 à 60 secondes ; gardez cette page ouverte.",
                "El servidor de demostración gratuito puede estar despertando. Tras un periodo de inactividad, la primera respuesta puede tardar entre 30 y 60 segundos; mantén esta página abierta."
              )}
            </span>
          </div>
        )}

        {bootError && (
          <div
            role="alert"
            className="flex items-center justify-between gap-3 rounded-2xl border border-[#ff3b30]/18 bg-white/90 px-4 py-3 text-[12.5px] text-[#b91c1c] shadow-xs animate-apple-fade-up"
          >
            <div className="flex min-w-0 flex-1 items-start gap-2.5">
              <AlertCircle className="h-4 w-4 text-[#ff3b30] shrink-0" />
              <div className="min-w-0 break-words">
                <p>{bootError}</p>
                <p className="mt-1 text-[11.5px] text-[#6e6e73]">
                  {t(
                    "If this is the first request after inactivity, wait up to 60 seconds and retry.",
                    "如果这是服务闲置后的首次请求，请等待最多 60 秒后重试。",
                    "S'il s'agit de la première requête après une période d'inactivité, patientez jusqu'à 60 secondes puis réessayez.",
                    "Si es la primera solicitud tras un periodo de inactividad, espera hasta 60 segundos y vuelve a intentarlo."
                  )}
                </p>
              </div>
            </div>
            <button
              type="button"
              onClick={() => void loadBootstrap()}
              className="inline-flex items-center gap-1.5 rounded-full bg-[#ff3b30]/10 px-3 py-1 text-[12px] font-medium text-[#b91c1c] hover:bg-[#ff3b30]/16 transition-colors cursor-pointer shrink-0"
            >
              <RefreshCw className="h-3 w-3" />
              {t("Retry", "重试", "Réessayer", "Reintentar")}
            </button>
          </div>
        )}

        {auditError && !uploadOpen && (
          <div
            role="alert"
            className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-[#ff3b30]/18 bg-white/90 px-4 py-3 text-[12.5px] text-[#b91c1c] shadow-xs animate-apple-fade-up"
          >
            <div className="flex min-w-0 flex-1 items-center gap-2.5">
              <AlertCircle className="h-4 w-4 text-[#ff3b30] shrink-0" />
              <span className="break-words">{auditError}</span>
            </div>
            <div className="flex items-center gap-2 shrink-0">
              {/PDF has \d+ pages/i.test(auditError) &&
                homepageSourceUrl.trim() &&
                isValidDocumentUrlInput(homepageSourceUrl) && (
                  <button
                    type="button"
                    disabled={isAuditing}
                    onClick={() => {
                      const range = `1-${health?.limits.max_pages ?? 30}`;
                      setHomepageUrlPageRange(range);
                      const detected = detectDocumentUrlSource(homepageSourceUrl);
                      const trimmedSum = homepageUrlSummary.trim();
                      void executeAudit({
                        sourceUrl: homepageSourceUrl.trim(),
                        pageRange: range,
                        summaryText: trimmedSum || undefined,
                        autoGenerateSummary: !trimmedSum,
                        lens: detected?.suggestedLens ?? "general",
                      });
                    }}
                    className="inline-flex items-center gap-1 rounded-full bg-[#1d1d1f] px-3 py-1 text-[11.5px] font-medium text-white hover:bg-[#2c2c2e] cursor-pointer"
                  >
                    {t(
                      `Audit pages 1–${health?.limits.max_pages ?? 30}`,
                      `仅核验第 1–${health?.limits.max_pages ?? 30} 页`
                    )}
                  </button>
                )}
              <button
                type="button"
                onClick={() => setAuditError(null)}
                className="flex h-6 w-6 items-center justify-center rounded-full hover:bg-black/[0.06] text-[#6e6e73] cursor-pointer"
                aria-label="Dismiss"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>
        )}

        {isAuditing && (
          <div
            role="status"
            aria-live="polite"
            className="apple-surface rounded-[20px] px-5 py-4 space-y-3 animate-apple-fade-up"
          >
            <div className="flex items-center justify-between gap-3 text-[13px]">
              <div className="flex items-center gap-2.5 font-medium text-[#1d1d1f]">
                <Loader2 className="h-4 w-4 animate-spin text-[#0071e3] shrink-0" />
                <span>{auditProgressMessage}</span>
              </div>
              <span className="font-mono text-[12px] font-medium text-[#6e6e73] tabular-nums">
                {auditProgress}%
              </span>
            </div>
            <div
              className="h-1.5 w-full overflow-hidden rounded-full bg-black/[0.06]"
              role="progressbar"
              aria-valuenow={auditProgress}
              aria-valuemin={0}
              aria-valuemax={100}
            >
              <div
                className="h-full rounded-full bg-gradient-to-r from-[#1d1d1f] to-[#0071e3] transition-all duration-300 ease-out"
                style={{ width: `${auditProgress}%` }}
              />
            </div>
            {loadingSampleId && auditProgress <= 12 && (
              <p className="text-[11.5px] leading-relaxed text-[#6e6e73]">
                {t(
                  "Preparing the built-in sample PDF. If the server just woke up after inactivity, the first request may take a moment; keep this page open.",
                  "正在准备内置示例 PDF。如果服务刚从休眠中唤醒，首次请求可能需要稍等片刻，请保持页面打开。",
                  "Préparation du PDF d'exemple. Si le serveur vient de se réveiller après une période d'inactivité, la première requête peut prendre un instant ; gardez cette page ouverte.",
                  "Preparando el PDF de ejemplo. Si el servidor acaba de despertar tras un periodo de inactividad, la primera solicitud puede tardar un momento; mantén esta página abierta."
                )}
              </p>
            )}
            {streamedClaims.length > 0 && (
              <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
                {streamedClaims.slice(-5).map((c) => (
                  <span
                    key={c.id}
                    className="inline-flex items-center gap-1.5 rounded-full bg-[#f5f5f7] px-2.5 py-0.5 text-[11px] font-medium text-[#424245]"
                  >
                    <span
                      className={`h-1.5 w-1.5 rounded-full ${
                        c.verdict === "CONTRADICTED"
                          ? "bg-[#ff3b30]"
                          : c.verdict === "SUPPORTED"
                            ? "bg-[#34c759]"
                            : c.verdict === "PARTIAL"
                              ? "bg-[#ff9500]"
                              : "bg-[#8e8e93]"
                      }`}
                    />
                    <span className="font-mono tabular-nums">{c.id.toUpperCase()}</span>
                  </span>
                ))}
              </div>
            )}
          </div>
        )}

        {battleResult ? (
          <BattleView
            data={battleResult}
            onBack={() => setBattleResult(null)}
            onOpenNewBattle={() => {
              setAuditError(null);
              setUploadInitialTab("battle");
              setUploadOpen(true);
            }}
            onInspectAudit={(selectedAudit) => {
              setBattleResult(null);
              setCompareResult(null);
              setAudit(selectedAudit);
              setActiveFilter("ALL");
              setActiveWorkspaceTab("audit");
              setSelectedCitation(null);
              setAskHistory([]);
              const initialClaim = pickDefaultClaim(selectedAudit.claims);
              setSelectedClaimId(initialClaim?.id ?? null);
              setSelectedOmissionId(null);
              setCurrentPage(initialClaim?.page_number ?? 1);
            }}
          />
        ) : compareResult ? (
          <CompareView
            data={compareResult}
            onBack={() => setCompareResult(null)}
            onOpenNewCompare={() => {
              setAuditError(null);
              setUploadInitialTab("compare");
              setUploadOpen(true);
            }}
          />
        ) : !audit ? (
          /* Pure Apple-Style Minimalist Landing View */
          <div className="mx-auto max-w-[960px] pt-12 pb-10 sm:pt-20 sm:pb-16 space-y-14 sm:space-y-18 animate-apple-fade-up">
            <section className="text-center space-y-5">
              <div className="inline-flex items-center gap-2 rounded-full border border-black/[0.06] bg-white/80 px-3.5 py-1 text-[12px] font-medium text-[#6e6e73] shadow-[0_1px_2px_rgba(0,0,0,0.03)]">
                <span className="h-1.5 w-1.5 rounded-full bg-[#34c759]" />
                <span>
                  {t(
                    "PDF · Word · Photo · Web URL · Paste text",
                    "PDF · Word · 拍照 OCR · 网页链接 · 纯文本粘贴"
                  )}
                </span>
              </div>

              <h1 className="mx-auto max-w-3xl text-[38px] sm:text-[58px] font-semibold tracking-[-0.04em] leading-[1.06] text-[#1d1d1f]">
                {t("Verify AI summaries", "对照原文逐条核验")}
                <br />
                <span className="bg-gradient-to-b from-[#1d1d1f] to-[#6e6e73] bg-clip-text text-transparent">
                  {t("against source PDFs.", "不再轻信 AI 总结。")}
                </span>
              </h1>

              <p className="mx-auto max-w-[560px] text-[15.5px] sm:text-[18px] leading-[1.52] tracking-[-0.012em] text-[#6e6e73]">
                {t(
                  "Check every claim, spot altered numbers, catch hidden contract penalties, and export an annotated PDF.",
                  "精准揪出被篡改的数字与隐藏违约条款，一键生成协商邮件，并导出带原生荧光笔批注的 PDF。"
                )}
              </p>

              <p className="mx-auto max-w-[640px] text-[12.5px] sm:text-[13.5px] leading-relaxed text-[#86868b]">
                {t(
                  "Audits factual claims in AI summaries — numbers, quotes, dates, policy & contract terms (earnings reports, papers, leases; not insurance claims).",
                  "核验 AI 摘要与文档中的事实陈述——数字、引文、日期与合同条款（适用于财报、论文、租约与政策文档，非保险理赔审核）。",
                  "Vérifie les affirmations factuelles des résumés IA — chiffres, citations, dates et clauses contractuelles (rapports financiers, études, baux ; pas les sinistres d'assurance).",
                  "Audita afirmaciones factuales en resúmenes de IA — cifras, citas, fechas y cláusulas contractuales (informes, estudios, contratos; no reclamaciones de seguros)."
                )}
              </p>

              <div className="pt-3 flex w-full flex-col items-center gap-4">
                <button
                  type="button"
                  disabled={isAuditing}
                  onClick={() => {
                    setAuditError(null);
                    setUploadInitialTab("upload");
                    setUploadOpen(true);
                  }}
                  className="inline-flex items-center gap-2 rounded-full bg-[#1d1d1f] px-8 py-3.5 text-[14.5px] font-medium tracking-[-0.01em] text-white shadow-[0_2px_6px_rgba(0,0,0,0.14),0_10px_24px_-10px_rgba(0,0,0,0.3)] hover:bg-[#2c2c2e] hover:-translate-y-[1px] active:translate-y-0 active:scale-[0.98] transition-all cursor-pointer disabled:opacity-45"
                >
                  <FileUp className="h-4 w-4" />
                  <span>{t("Upload Document", "上传文档")}</span>
                </button>

                <div className="w-full max-w-160 rounded-[22px] border border-black/8 bg-white/75 p-4 text-left shadow-[0_8px_28px_-20px_rgba(0,0,0,0.22)] sm:p-5 space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="inline-flex rounded-full bg-black/[0.055] p-0.5 text-[12px] font-medium">
                      <button
                        type="button"
                        onClick={() => setHomepageInputMode("url")}
                        className={`inline-flex items-center gap-1.5 rounded-full px-3.5 py-1 transition-all cursor-pointer ${
                          homepageInputMode === "url"
                            ? "bg-white text-[#1d1d1f] shadow-[0_1px_2px_rgba(0,0,0,0.09)]"
                            : "text-[#6e6e73] hover:text-[#1d1d1f]"
                        }`}
                      >
                        <Globe className="h-3.5 w-3.5" />
                        <span>
                          {t("Paste link (arXiv · SEC · PDF)", "贴链接（arXiv · SEC · PDF）")}
                        </span>
                      </button>
                      <button
                        type="button"
                        onClick={() => setHomepageInputMode("text")}
                        className={`inline-flex items-center gap-1.5 rounded-full px-3.5 py-1 transition-all cursor-pointer ${
                          homepageInputMode === "text"
                            ? "bg-white text-[#1d1d1f] shadow-[0_1px_2px_rgba(0,0,0,0.09)]"
                            : "text-[#6e6e73] hover:text-[#1d1d1f]"
                        }`}
                      >
                        <FileText className="h-3.5 w-3.5" />
                        <span>{t("Paste text", "粘贴原文")}</span>
                      </button>
                    </div>
                    {homepageInputMode === "url" &&
                      (() => {
                        const detected = detectDocumentUrlSource(homepageSourceUrl);
                        if (!detected) return null;
                        return (
                          <span
                            className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${detected.badgeColor}`}
                          >
                            {t(detected.label, detected.labelZh)}
                          </span>
                        );
                      })()}
                  </div>

                  {homepageInputMode === "url" ? (
                    <div className="space-y-2.5">
                      {health?.url_fetch_enabled === false && (
                        <div className="rounded-xl border border-[#34c759]/30 bg-[#34c759]/[0.08] px-3 py-2 text-[11.5px] text-[#14532d]">
                          {t(
                            "Offline privacy mode is active — outbound URL fetching is disabled.",
                            "当前处于本地断网隐私模式，已禁用外网链接抓取。"
                          )}
                        </div>
                      )}
                      <div className="relative">
                        <Globe className="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 h-4 w-4 text-[#86868b]" />
                        <input
                          id="homepage-source-url"
                          type="text"
                          inputMode="url"
                          value={homepageSourceUrl}
                          onChange={(event) => setHomepageSourceUrl(event.target.value)}
                          disabled={isAuditing || health?.url_fetch_enabled === false}
                          placeholder={t(
                            "https://arxiv.org/abs/1409.4842 · sec.gov/ix?doc=... · any public .pdf",
                            "贴入 arXiv 论文、SEC 财报（sec.gov/ix?doc=...）或任意公开 PDF 链接…"
                          )}
                          className="w-full rounded-[15px] border border-black/10 bg-[#f5f5f7]/60 pl-10 pr-3.5 py-3 text-[13px] text-[#1d1d1f] placeholder:text-[#86868b] focus:border-[#0071e3] focus:bg-white focus:outline-none focus:ring-3 focus:ring-[#0071e3]/15 disabled:opacity-60"
                        />
                      </div>

                      <div className="grid grid-cols-1 sm:grid-cols-12 gap-2">
                        <input
                          type="text"
                          value={homepageUrlSummary}
                          onChange={(event) => setHomepageUrlSummary(event.target.value)}
                          disabled={isAuditing || health?.url_fetch_enabled === false}
                          placeholder={t(
                            "Optional: paste an AI summary to check (leave blank to auto-summarize & verify)",
                            "可选：贴入要核验的 AI 摘要（留空则自动生成摘要并核验）"
                          )}
                          className="sm:col-span-9 rounded-[12px] border border-black/[0.08] bg-[#f5f5f7]/55 px-3 py-2 text-[12px] text-[#1d1d1f] placeholder:text-[#86868b] focus:border-[#0071e3] focus:bg-white focus:outline-none disabled:opacity-60"
                        />
                        <input
                          type="text"
                          value={homepageUrlPageRange}
                          onChange={(event) => setHomepageUrlPageRange(event.target.value)}
                          disabled={isAuditing || health?.url_fetch_enabled === false}
                          placeholder={t(
                            `Pages (e.g. 1-${health?.limits.max_pages ?? 30})`,
                            `页码（如 1-${health?.limits.max_pages ?? 30}）`
                          )}
                          className="sm:col-span-3 rounded-[12px] border border-black/[0.08] bg-[#f5f5f7]/55 px-3 py-2 font-mono text-[11.5px] text-[#1d1d1f] placeholder:text-[#86868b] focus:border-[#0071e3] focus:bg-white focus:outline-none disabled:opacity-60"
                        />
                      </div>

                      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between pt-0.5">
                        <span className="text-[11.5px] text-[#86868b]">
                          {(() => {
                            const detected = detectDocumentUrlSource(homepageSourceUrl);
                            if (detected?.hint) {
                              return t(detected.hint, detected.hintZh ?? detected.hint);
                            }
                            return t(
                              "Works with arXiv (/abs or /pdf), SEC EDGAR (/ix?doc=...), OpenReview, GitHub PDFs, and public URLs.",
                              "支持 arXiv 论文、SEC EDGAR 财报、OpenReview、GitHub PDF 及公开网页直跑。"
                            );
                          })()}
                        </span>
                        <button
                          type="button"
                          disabled={
                            isAuditing ||
                            health?.url_fetch_enabled === false ||
                            !isValidDocumentUrlInput(homepageSourceUrl)
                          }
                          onClick={() => {
                            const cleanedUrl = homepageSourceUrl.trim();
                            if (!isValidDocumentUrlInput(cleanedUrl)) {
                              setAuditError(
                                t(
                                  "Enter a valid public link (arXiv, SEC EDGAR, PDF, or webpage).",
                                  "请输入有效的公开链接（arXiv、SEC 财报、PDF 或网页）。"
                                )
                              );
                              return;
                            }
                            const detected = detectDocumentUrlSource(cleanedUrl);
                            const trimmedSum = homepageUrlSummary.trim();
                            void executeAudit({
                              sourceUrl: cleanedUrl,
                              pageRange: homepageUrlPageRange.trim() || null,
                              summaryText: trimmedSum || undefined,
                              autoGenerateSummary: !trimmedSum,
                              lens: detected?.suggestedLens ?? "general",
                            });
                          }}
                          className="inline-flex shrink-0 items-center justify-center gap-2 rounded-full bg-[#1d1d1f] px-5 py-2.5 text-[12.5px] font-medium text-white transition-colors hover:bg-[#2c2c2e] cursor-pointer disabled:cursor-not-allowed disabled:opacity-40"
                        >
                          {isAuditing ? (
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                          ) : (
                            <Globe className="h-3.5 w-3.5" />
                          )}
                          <span>{t("Audit link", "一键核验链接")}</span>
                        </button>
                      </div>
                    </div>
                  ) : (
                    <div>
                      <textarea
                        id="homepage-source-text"
                        rows={5}
                        value={homepageSourceText}
                        onChange={(event) => setHomepageSourceText(event.target.value)}
                        maxLength={200000}
                        disabled={isAuditing}
                        placeholder={t(
                          "Paste the article, report, email, or contract text you want to verify…",
                          "把想要核验的文章、报告、邮件或合同原文粘贴到这里…"
                        )}
                        className="w-full resize-y rounded-[15px] border border-black/10 bg-[#f5f5f7]/60 px-3.5 py-3 text-[13px] leading-relaxed text-[#1d1d1f] placeholder:text-[#86868b] focus:border-[#0071e3] focus:bg-white focus:outline-none focus:ring-3 focus:ring-[#0071e3]/15 disabled:opacity-60"
                      />
                      <div className="mt-2 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                        <span className="text-[11.5px] text-[#86868b]">
                          {t(
                            "Paste 20–200,000 characters. ClaimAudit will generate a summary to audit against this source.",
                            "粘贴 20–200,000 个字符。ClaimAudit 会根据原文生成摘要并进行核验。"
                          )}
                          <span className="ml-2 font-mono tabular-nums">
                            {homepageSourceText.length.toLocaleString()} / 200,000
                          </span>
                        </span>
                        <button
                          type="button"
                          disabled={
                            isAuditing || homepageSourceText.trim().length < 20
                          }
                          onClick={() => {
                            const sourceText = homepageSourceText.trim();
                            if (sourceText.length < 20 || sourceText.length > 200000) {
                              setAuditError(
                                t(
                                  "Please paste between 20 and 200,000 characters of source text.",
                                  "请粘贴 20 到 200,000 个字符的原文内容。"
                                )
                              );
                              return;
                            }
                            void executeAudit({
                              sourceText,
                              autoGenerateSummary: true,
                            });
                          }}
                          className="inline-flex shrink-0 items-center justify-center gap-2 rounded-full bg-[#1d1d1f] px-5 py-2.5 text-[12.5px] font-medium text-white transition-colors hover:bg-[#2c2c2e] cursor-pointer disabled:cursor-not-allowed disabled:opacity-40"
                        >
                          {isAuditing ? (
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                          ) : (
                            <FileText className="h-3.5 w-3.5" />
                          )}
                          <span>{t("Audit pasted text", "核验粘贴的原文")}</span>
                        </button>
                      </div>
                    </div>
                  )}
                </div>

                <p className="flex flex-wrap items-center justify-center gap-x-2 gap-y-1 text-[13px] tracking-[-0.006em] text-[#86868b]">
                  <button
                    type="button"
                    disabled={isAuditing}
                    onClick={() => {
                      setAuditError(null);
                      setUploadInitialTab("compare");
                      setUploadOpen(true);
                    }}
                    className="text-[#6e6e73] hover:text-[#1d1d1f] focus-visible:text-[#1d1d1f] underline-offset-4 hover:underline focus-visible:underline focus-visible:outline-none transition-colors cursor-pointer disabled:opacity-45"
                  >
                    {t("Compare v1 vs v2", "对比两版合同")}
                  </button>
                  <span className="text-[#aeaeb2]" aria-hidden="true">
                    ·
                  </span>
                  <button
                    type="button"
                    disabled={isAuditing}
                    onClick={() => {
                      setAuditError(null);
                      setUploadInitialTab("battle");
                      setUploadOpen(true);
                    }}
                    className="text-[#6e6e73] hover:text-[#1d1d1f] focus-visible:text-[#1d1d1f] underline-offset-4 hover:underline focus-visible:underline focus-visible:outline-none transition-colors cursor-pointer disabled:opacity-45"
                  >
                    {t("Compare two AI summaries", "对比两个 AI 总结")}
                  </button>
                </p>
              </div>
            </section>

            <section className="space-y-4">
              <div className="flex items-center justify-between px-1">
                <span className="text-[12px] font-semibold tracking-[-0.005em] text-[#86868b]">
                  {t("Try a sample document", "一键体验内置示例")}
                </span>
                <span className="text-[12px] text-[#86868b] hidden sm:inline">
                  {t(
                    "Free demo · Zero sign-in",
                    "免费示例 · 免登录",
                    "Démo gratuite · Sans inscription",
                    "Demo gratis · Sin iniciar sesión"
                  )}
                </span>
              </div>
              <p
                role="note"
                className="rounded-xl border border-[#0071e3]/10 bg-white/70 px-3.5 py-2.5 text-[12px] leading-relaxed text-[#6e6e73]"
              >
                {t(
                  "These synthetic demos intentionally include mistakes or omissions in their summaries so you can see ClaimAudit check them against the source.",
                  "这些合成示例的摘要故意加入了错误或遗漏，方便你查看 ClaimAudit 如何对照原文核验。",
                  "Ces exemples synthétiques contiennent volontairement des erreurs ou omissions dans leurs résumés afin de montrer comment ClaimAudit les vérifie par rapport à la source.",
                  "Estos ejemplos sintéticos incluyen errores u omisiones deliberados en sus resúmenes para mostrar cómo ClaimAudit los verifica con la fuente."
                )}
              </p>
              <SampleSelector
                samples={samples}
                activeSampleId={activeSampleId}
                loadingSampleId={loadingSampleId}
                disabled={isAuditing}
                variant="cards"
                onSelectSample={handleOneClickSample}
              />
            </section>

            {/* Quiet local browser history — only shown when recent audits exist */}
            {recentHistory.length > 0 && (
              <section className="space-y-3">
                <div className="flex items-center justify-between px-1">
                  <span className="inline-flex items-center gap-1.5 text-[12px] font-semibold tracking-[-0.005em] text-[#86868b]">
                    <Clock className="h-3.5 w-3.5" />
                    <span>{t("Recent on this device", "本机最近记录")}</span>
                  </span>
                  <button
                    type="button"
                    onClick={() => {
                      clearAuditHistory();
                      setRecentHistory([]);
                    }}
                    className="text-[11.5px] text-[#86868b] hover:text-[#1d1d1f] transition-colors cursor-pointer"
                  >
                    {t("Clear", "清空")}
                  </button>
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2.5">
                  {recentHistory.slice(0, 6).map((entry) => {
                    const score = entry.audit.trust_score;
                    const scoreCls =
                      score >= 80
                        ? "bg-[#34c759]/14 text-[#15803d]"
                        : score >= 50
                          ? "bg-[#ff9500]/14 text-[#b45309]"
                          : "bg-[#ff3b30]/12 text-[#c81e1e]";
                    return (
                      <div
                        key={entry.audit.audit_id}
                        className="group apple-surface rounded-[16px] px-3.5 py-2.5 flex items-center justify-between gap-2 hover:shadow-[0_4px_14px_-6px_rgba(0,0,0,0.12)] transition-all"
                      >
                        <button
                          type="button"
                          onClick={() => handleOpenHistoryItem(entry)}
                          className="min-w-0 flex-1 text-left flex items-center gap-2.5 cursor-pointer"
                        >
                          <span
                            className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-full font-mono text-[11.5px] font-semibold tabular-nums ${scoreCls}`}
                          >
                            {score}
                          </span>
                          <span className="min-w-0">
                            <span className="block truncate text-[12.5px] font-medium text-[#1d1d1f]">
                              {entry.audit.document_title}
                            </span>
                            <span className="block text-[11px] text-[#86868b] tabular-nums">
                              {entry.audit.page_count}p · {entry.audit.claims.length} claims ·{" "}
                              {formatRelativeTime(entry.savedAt)}
                            </span>
                          </span>
                        </button>
                        <button
                          type="button"
                          onClick={() =>
                            setRecentHistory(removeAuditFromHistory(entry.audit.audit_id))
                          }
                          className="opacity-0 group-hover:opacity-100 flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-[#86868b] hover:bg-black/[0.06] hover:text-[#1d1d1f] transition-all cursor-pointer"
                          aria-label="Remove from history"
                        >
                          <Trash2 className="h-3 w-3" />
                        </button>
                      </div>
                    );
                  })}
                </div>
              </section>
            )}
          </div>
        ) : (
          /* Clean Split-Screen Audit View */
          <div className="space-y-5 animate-apple-fade-up">
            <ScoreHeader
              audit={audit}
              isSampleDemo={activeSampleId !== null}
              activeTab={activeWorkspaceTab}
              onTabChange={(tab) => {
                setActiveWorkspaceTab(tab);
                if (tab === "audit") {
                  setSelectedCitation(null);
                }
              }}
              askCount={askHistory.length}
              activeFilter={activeFilter}
              onFilterChange={handleFilterChange}
              onOpenRewrite={() => void handleOpenRewrite()}
              onOpenEmail={() => setEmailOpen(true)}
              onOpenShareReport={() => setShareModalOpen(true)}
            />

            <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
              {/* Left: Claims/Omissions List OR Ask & Verify Panel (45%) */}
              <div className="lg:col-span-5 space-y-6">
                {activeWorkspaceTab === "ask" ? (
                  <AskDocumentPanel
                    audit={audit}
                    byok={byok}
                    selectedCitationId={selectedCitation?.id ?? null}
                    onSelectCitation={handleSelectCitation}
                    history={askHistory}
                    onAddAnswer={(item) => setAskHistory((prev) => [item, ...prev])}
                  />
                ) : (
                  <>
                    {activeFilter !== "OMISSIONS" && (
                      <div className="space-y-2.5">
                        {filteredClaims.length === 0 ? (
                          <div className="apple-surface rounded-[20px] p-7 text-center text-[13px] text-[#6e6e73]">
                            {t("No matching claims.", "没有匹配的陈述。")}{" "}
                            <button
                              type="button"
                              onClick={() => handleFilterChange("ALL")}
                              className="font-medium text-[#0071e3] hover:underline cursor-pointer"
                            >
                              {t("Show all", "查看全部")}
                            </button>
                          </div>
                        ) : (
                          filteredClaims.map((claim) => (
                            <ClaimCard
                              key={claim.id}
                              claim={claim}
                              isSelected={
                                selectedCitation === null &&
                                selectedOmissionId === null &&
                                claim.id === selectedClaimId
                              }
                              onSelect={handleSelectClaim}
                              feedback={feedbackMap[`${audit.audit_id}:claim:${claim.id}`]}
                              onFeedback={handleSubmitFeedback}
                            />
                          ))
                        )}
                      </div>
                    )}

                    {visibleOmissions.length > 0 && (
                      <div className="space-y-2.5">
                        <div className="flex items-center justify-between px-1.5">
                          <span className="text-[12px] font-semibold tracking-[-0.01em] text-[#7e22ce]">
                            {t(
                              `Omitted from summary (${visibleOmissions.length})`,
                              `摘要遗漏的重要条款（${visibleOmissions.length}）`
                            )}
                          </span>
                        </div>
                        {visibleOmissions.map((omission) => (
                          <OmissionCard
                            key={omission.id}
                            omission={omission}
                            isSelected={
                              selectedCitation === null && omission.id === selectedOmissionId
                            }
                            onSelect={handleSelectOmission}
                            feedback={feedbackMap[`${audit.audit_id}:omission:${omission.id}`]}
                            onFeedback={handleSubmitFeedback}
                          />
                        ))}
                      </div>
                    )}
                  </>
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
                  selectedCitation={selectedCitation}
                  currentPage={currentPage}
                  onPageChange={setCurrentPage}
                />
              </div>
            </div>
          </div>
        )}
      </main>

      {/* Whisper-Quiet Apple Footer */}
      <footer className="mt-auto border-t border-black/[0.06] bg-white/55 backdrop-blur-md pwa-safe-bottom">
        <div className="mx-auto flex max-w-[1360px] flex-wrap items-center justify-between gap-x-4 gap-y-2 px-4 sm:px-8 py-3.5 text-[12px] text-[#86868b]">
          <span className="min-w-0 truncate inline-flex items-center gap-2">
            {health?.offline_privacy_mode && (
              <span className="inline-flex items-center gap-1 rounded-full bg-[#34c759]/14 px-2 py-0.5 text-[10.5px] font-semibold text-[#15803d] shrink-0">
                <span className="h-1.5 w-1.5 rounded-full bg-[#34c759]" />
                {t("100% Local Private", "100% 本地断网模式")}
              </span>
            )}
            <span className="truncate">
            {health?.ocr_available
              ? t("PDFs & camera photos · OCR ready", "支持 PDF 与拍照 · OCR 已就绪")
              : t("PDFs & camera photos · Vision OCR", "支持 PDF 与拍照 · Vision OCR")}
            {health
              ? ` · ${
                  byok?.apiKey
                    ? t("Custom API key", "自定义 API Key")
                    : health.mock_llm
                      ? t("Demo mode", "演示模式")
                      : t("Live AI", "实时 AI")
                }`
              : ""}
            {health?.quota?.enabled && !byok?.apiKey
              ? health.quota.owner_unlocked
                ? t(" · Unlimited pass", " · 无限通行口令")
                : t(
                    ` · ${health.quota.remaining_today}/${health.quota.per_visitor_limit} free left today`,
                    ` · 今日剩余 ${health.quota.remaining_today}/${health.quota.per_visitor_limit} 次免费`
                  )
              : ""}
            </span>
          </span>
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 shrink-0">
            {visitStats?.enabled && !health?.offline_privacy_mode && (
              <span
                className="inline-flex items-center gap-1.5 rounded-full bg-black/[0.04] px-2.5 py-0.5 text-[11.5px] text-[#6e6e73] tabular-nums"
                title={
                  visitStats.persistent
                    ? t(
                        `All-time anonymous visits · Today: ${visitStats.today_visitors.toLocaleString()} visitors, ${visitStats.today_views.toLocaleString()} views (no ads; Shipmas sharing is opt-in)`,
                        `累计匿名访客统计 · 今日 ${visitStats.today_visitors.toLocaleString()} 位访客，${visitStats.today_views.toLocaleString()} 次访问（无广告；Shipmas 分享需主动加入）`
                      )
                    : t(
                        `Anonymous visits since last server restart · Today: ${visitStats.today_visitors.toLocaleString()} visitors, ${visitStats.today_views.toLocaleString()} views`,
                        `自上次服务重启以来的匿名访客统计 · 今日 ${visitStats.today_visitors.toLocaleString()} 位访客，${visitStats.today_views.toLocaleString()} 次访问`
                      )
                }
                aria-label={t(
                  `${visitStats.unique_visitors} unique visitors, ${visitStats.total_views} total views`,
                  `独立访客 ${visitStats.unique_visitors} 位，总访问 ${visitStats.total_views} 次`
                )}
              >
                <Users className="h-3 w-3 text-[#86868b] shrink-0" aria-hidden="true" />
                <span>
                  {t(
                    `${visitStats.unique_visitors.toLocaleString()} ${visitStats.unique_visitors === 1 ? "visitor" : "visitors"}`,
                    `${visitStats.unique_visitors.toLocaleString()} 位访客`
                  )}
                </span>
                <span className="hidden sm:inline text-[#aeaeb2]" aria-hidden="true">
                  ·
                </span>
                <span className="hidden sm:inline text-[#86868b]">
                  {t(
                    `${visitStats.total_views.toLocaleString()} ${visitStats.total_views === 1 ? "view" : "views"}`,
                    `${visitStats.total_views.toLocaleString()} 次访问`
                  )}
                </span>
              </span>
            )}
            {showInstallTrigger && (
              <button
                type="button"
                onClick={() => void handleInstallClick()}
                className="inline-flex items-center gap-1 font-medium text-[#0071e3] hover:underline underline-offset-2 cursor-pointer"
              >
                <Smartphone className="h-3.5 w-3.5" />
                <span>{t("Install app", "安装到桌面")}</span>
              </button>
            )}
            {health?.shipmas_opt_in_enabled && (
              <span className="inline-flex flex-wrap items-center gap-x-2 gap-y-1">
                {shipmasJoined ? (
                  <span className="text-[#6e6e73]">
                    {t("Joined MerryShipmas", "已加入 MerryShipmas")}
                  </span>
                ) : (
                  <>
                    <span className="text-[#6e6e73]">
                      {t(
                        "Optional: send a one-time pseudonymous ID to MerryShipmas (not your raw cookie).",
                        "可选：向 MerryShipmas 发送一次性假名化 ID（不会发送原始 Cookie）。"
                      )}
                    </span>
                    <button
                      type="button"
                      onClick={() => void handleShipmasOptIn()}
                      disabled={shipmasJoining}
                      className="font-medium text-[#0071e3] hover:underline underline-offset-2 disabled:opacity-60"
                    >
                      {shipmasJoining
                        ? t("Joining…", "正在加入…")
                        : t("Join Shipmas", "加入 Shipmas")}
                    </button>
                  </>
                )}
                {shipmasError && (
                  <span role="alert" className="text-[#b42318]">
                    {shipmasError}
                  </span>
                )}
              </span>
            )}
            <a
              href="/demo"
              onClick={(e) => {
                e.preventDefault();
                onNavigate("/demo");
              }}
              className="text-[#6e6e73] hover:text-[#1d1d1f] transition-colors"
            >
              {t("Demo", "评审演示")}
            </a>
            <a
              href="/benchmark"
              onClick={(e) => {
                e.preventDefault();
                onNavigate("/benchmark");
              }}
              className="text-[#6e6e73] hover:text-[#1d1d1f] transition-colors"
            >
              {t("Benchmarks", "评测基准")}
            </a>
            <a
              href="/privacy"
              className="text-[#6e6e73] hover:text-[#1d1d1f] transition-colors"
            >
              {t("Privacy", "隐私政策")}
            </a>
            <button
              type="button"
              onClick={() => setLimitationsOpen(true)}
              className="text-[#6e6e73] hover:text-[#1d1d1f] transition-colors cursor-pointer"
            >
              {t("Limitations", "使用限制")}
            </button>
          </div>
        </div>
      </footer>

      <UploadPanel
        isOpen={uploadOpen}
        initialSourceMode={uploadInitialTab}
        onClose={() => {
          setUploadOpen(false);
          setByokPromptExpand(false);
        }}
        onSubmit={(params) => executeAudit(params, true)}
        onCompare={executeCompare}
        onBattle={executeBattle}
        urlFetchEnabled={health?.url_fetch_enabled ?? true}
        samples={samples}
        initialByok={byok}
        quota={health?.quota}
        autoExpandByok={byokPromptExpand}
        onUnlockAccessCode={handleUnlockAccessCode}
        onClearAccessCode={handleClearAccessCode}
        isLoading={isAuditing}
        maxFileMb={health?.limits.max_file_mb ?? 30}
        maxPages={health?.limits.max_pages ?? 30}
        errorMessage={auditError}
      />

      <CorrectedSummaryModal
        isOpen={rewriteOpen}
        isLoading={rewriteLoading}
        error={rewriteError}
        data={rewriteData}
        originalSummary={audit?.summary_text ?? null}
        originalScore={audit?.trust_score ?? 0}
        onClose={() => setRewriteOpen(false)}
        onRetry={() => {
          setRewriteData(null);
          void handleOpenRewrite();
        }}
        onReaudit={handleReauditSummary}
        onApplyReaudit={handleApplyReaudit}
      />

      <EmailDraftModal
        isOpen={emailOpen}
        onClose={() => setEmailOpen(false)}
        audit={audit}
      />

      {audit && (
        <ShareReportModal
          isOpen={shareModalOpen}
          audit={audit}
          correctedSummary={rewriteData?.corrected_summary ?? null}
          exportingPdf={exportingPdf}
          onDownloadPdf={handleDownloadAnnotatedPdf}
          onClose={() => setShareModalOpen(false)}
        />
      )}

      {installGuideOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center apple-backdrop p-4"
          role="dialog"
          aria-modal="true"
          aria-labelledby="install-guide-modal-title"
        >
          <div className="fixed inset-0" onClick={() => setInstallGuideOpen(false)} />
          <div className="relative z-10 w-full max-w-sm rounded-[26px] bg-white p-6 apple-sheet-shadow space-y-4 animate-apple-scale-in">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2.5">
                <div className="flex h-8 w-8 items-center justify-center rounded-[10px] bg-gradient-to-b from-[#2c2c2e] to-[#141416] text-white shadow-xs">
                  <ShieldCheck className="h-4 w-4 text-[#34c759]" strokeWidth={2.2} />
                </div>
                <h2
                  id="install-guide-modal-title"
                  className="text-[16px] font-semibold tracking-[-0.02em] text-[#1d1d1f]"
                >
                  Install ClaimAudit
                </h2>
              </div>
              <button
                type="button"
                onClick={() => setInstallGuideOpen(false)}
                className="flex h-7 w-7 items-center justify-center rounded-full bg-black/[0.05] text-[#6e6e73] hover:bg-black/[0.09] hover:text-[#1d1d1f] cursor-pointer"
                aria-label="Close"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
            <p className="text-[13px] leading-relaxed text-[#6e6e73]">
              Add ClaimAudit to your iPhone or iPad Home Screen for a full-screen app experience:
            </p>
            <ol className="space-y-2.5 text-[13px] leading-relaxed text-[#1d1d1f] list-decimal pl-4">
              <li>
                Tap the{" "}
                <span className="inline-flex items-center gap-1 font-semibold text-[#0071e3]">
                  <Share className="h-3.5 w-3.5 inline" />
                  Share
                </span>{" "}
                button in Safari&apos;s toolbar.
              </li>
              <li>
                Scroll down and tap{" "}
                <span className="font-semibold">Add to Home Screen</span>, then tap{" "}
                <span className="font-semibold">Add</span>.
              </li>
            </ol>
          </div>
        </div>
      )}

      {limitationsOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center apple-backdrop p-4"
          role="dialog"
          aria-modal="true"
          aria-labelledby="limitations-modal-title"
        >
          <div className="fixed inset-0" onClick={() => setLimitationsOpen(false)} />
          <div className="relative z-10 w-full max-w-md rounded-[26px] bg-white p-6 apple-sheet-shadow space-y-4 animate-apple-scale-in">
            <div className="flex items-center justify-between">
              <h2
                id="limitations-modal-title"
                className="text-[16px] font-semibold tracking-[-0.02em] text-[#1d1d1f]"
              >
                {t("Limitations", "使用说明与限制")}
              </h2>
              <button
                type="button"
                onClick={() => setLimitationsOpen(false)}
                className="flex h-7 w-7 items-center justify-center rounded-full bg-black/[0.05] text-[#6e6e73] hover:bg-black/[0.09] hover:text-[#1d1d1f] cursor-pointer"
                aria-label={t("Close", "关闭")}
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
            <ul className="space-y-2.5 text-[13px] leading-relaxed text-[#424245] list-disc pl-4">
              <li>
                {t(
                  "Embedded text and vector tables are parsed natively; scanned PDFs fall back to Tesseract OCR when available (included in Docker).",
                  "原生文本与矢量表格直接解析；扫描件和拍照自动启用中英文 Tesseract OCR / Vision OCR。"
                )}
              </li>
              <li>
                {t(
                  "Multi-page cross-table arithmetic should still receive human review.",
                  "跨页、跨表格的复杂派生计算仍建议人工复核。"
                )}
              </li>
              <li>
                {t(
                  "Quotes, omissions, and Trust Scores are verified deterministically in Python; semantic nuance depends on the configured LLM.",
                  "引用定位、漏项校验与可信度评分均由 Python 确定性代码计算；细微语义推断取决于所配置的模型。"
                )}
              </li>
              <li>
                {t(
                  `Stateless limits: ${health?.limits.max_file_mb ?? 30} MB, ${health?.limits.max_pages ?? 30} pages per run (page ranges supported), ${health?.limits.max_claims ?? 25} claims, 60-minute in-memory cache; BYOK keys are sent via header only and never stored.`,
                  `无状态限制：单文件最大 ${health?.limits.max_file_mb ?? 30} MB、单次最多 ${health?.limits.max_pages ?? 30} 页（超长 PDF 支持选页码范围）、${health?.limits.max_claims ?? 25} 条陈述、内存缓存 60 分钟；BYOK 密钥仅通过请求头透传且绝不存储。`
                )}
              </li>
            </ul>
          </div>
        </div>
      )}
    </div>
  );
}
