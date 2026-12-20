import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  ArrowRight,
  Check,
  Clock,
  Download,
  ExternalLink,
  FileJson,
  FileText,
  FileUp,
  Link2,
  Loader2,
  Mic,
  MicOff,
  Play,
  RefreshCw,
  RotateCcw,
  Search,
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
  runSearchAudit,
  runSummaryBattle,
  setStoredAccessCode,
  submitAuditFeedback,
  trackFunnelEvent,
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
import { SPEECH_LANGUAGE_OPTIONS, useVoiceInput } from "./hooks/useVoiceInput";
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
  const [singleFixLoading, setSingleFixLoading] = useState<boolean>(false);
  const [singleEditDelta, setSingleEditDelta] = useState<{
    flippedClaimId: string;
    prevScore: number;
    newScore: number;
    originalSummary: string;
  } | null>(null);
  const [isDesktop, setIsDesktop] = useState<boolean>(() =>
    typeof window === "undefined"
      ? true
      : window.matchMedia("(min-width: 1024px)").matches
  );
  const evidenceTrackedRef = useRef<Set<string>>(new Set());

  const { locale, t } = useI18n();
  const [voiceQuery, setVoiceQuery] = useState<string>("");
  const [searchProvenance, setSearchProvenance] = useState<{
    title: string;
    url: string;
    sourceKind: string;
    searchProvider: string;
    claim: string | null;
  } | null>(null);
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

  useEffect(() => {
    if (typeof window === "undefined") return;
    const mql = window.matchMedia("(min-width: 1024px)");
    const onChange = (event: MediaQueryListEvent) => setIsDesktop(event.matches);
    setIsDesktop(mql.matches);
    mql.addEventListener("change", onChange);
    return () => mql.removeEventListener("change", onChange);
  }, []);

  const markEvidenceOpened = useCallback(
    (auditId: string | undefined) => {
      if (!auditId || health?.offline_privacy_mode) return;
      if (evidenceTrackedRef.current.has(auditId)) return;
      evidenceTrackedRef.current.add(auditId);
      trackFunnelEvent("evidence_opened");
    },
    [health?.offline_privacy_mode]
  );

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
      setSingleEditDelta(null);
      setLoadingSampleId(params.sampleId ?? null);

      const isCustomAudit = Boolean(
        params.file ||
          (params.files && params.files.length > 0) ||
          params.sourceUrl ||
          params.sourceText
      );
      if (!health?.offline_privacy_mode) {
        if (isCustomAudit) {
          trackFunnelEvent("custom_audit_started");
        } else if (params.sampleId) {
          trackFunnelEvent("sample_clicked");
        }
      }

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
        setSearchProvenance(null);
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
    [byok, health?.offline_privacy_mode]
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

  const handleRunEarningsDemo = useCallback(() => {
    void executeAudit({
      sampleId: "earnings_q3",
      autoGenerateSummary: false,
    });
  }, [executeAudit]);

  const executeSearchAudit = useCallback(
    async (rawQuery: string) => {
      const cleaned = rawQuery.trim();
      if (cleaned.length < 3 || isAuditing) return;
      setIsAuditing(true);
      setAuditError(null);
      setAuditProgress(28);
      setAuditProgressMessage(
        t(
          "Searching SEC EDGAR, arXiv & web sources and verifying claim…",
          "正在检索 SEC 财报、arXiv 论文或权威网页并核验真伪…"
        )
      );
      setStreamedClaims([]);
      setRewriteData(null);
      setRewriteError(null);
      setSingleEditDelta(null);

      if (!health?.offline_privacy_mode) {
        trackFunnelEvent("custom_audit_started");
      }

      try {
        const res = await runSearchAudit(cleaned, byok);
        setAuditProgress(100);
        setCompareResult(null);
        setBattleResult(null);
        setActiveSampleId(null);
        setSearchProvenance({
          title: res.resolved_title,
          url: res.resolved_url,
          sourceKind: res.source_kind,
          searchProvider: res.search_provider,
          claim: res.extracted_claim,
        });
        setAudit(res.audit);
        setRecentHistory(saveAuditToHistory(res.audit));
        setActiveWorkspaceTab("audit");
        setSelectedCitation(null);
        setAskHistory([]);
        setActiveFilter("ALL");
        const initialClaim = pickDefaultClaim(res.audit.claims);
        setSelectedClaimId(initialClaim?.id ?? null);
        setSelectedOmissionId(null);
        setCurrentPage(initialClaim?.page_number ?? 1);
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
              : t(
                  "Could not find or verify a source for that query.",
                  "未能检索或核验到对应的权威来源，请尝试换个问法或直接贴链接。"
                )
          );
        }
      } finally {
        setIsAuditing(false);
      }
    },
    [byok, health?.offline_privacy_mode, isAuditing, t]
  );

  const heroVoice = useVoiceInput({
    locale,
    onTranscript: (text) => setVoiceQuery(text),
  });

  const isEarnings28Claim = useCallback(
    (currentAudit: AuditResponse, claim: AuditedClaim): boolean => {
      if (claim.verdict !== "CONTRADICTED") return false;
      const mentions28 =
        /\b28%/.test(claim.claim_text) ||
        /\b28%/.test(claim.claimed_value ?? "");
      const summaryHas28 = /\b28%\s+year-over-year\b/i.test(
        currentAudit.summary_text ?? ""
      );
      return mentions28 && summaryHas28;
    },
    []
  );

  const handleSingleNumberFix = useCallback(
    async (claim: AuditedClaim) => {
      if (!audit || singleFixLoading) return;
      const originalSummary = audit.summary_text;
      if (!originalSummary) return;
      const editedSummary = originalSummary.replace(
        /\b28%(\s+year-over-year\b)/i,
        "18%$1"
      );
      if (editedSummary === originalSummary) return;

      setSingleFixLoading(true);
      setAuditError(null);
      try {
        const nextAudit = await reauditSummary(
          audit.audit_id,
          editedSummary,
          audit.lens,
          byok
        );
        const flippedClaim =
          nextAudit.claims.find(
            (c) =>
              c.verdict === "SUPPORTED" &&
              /\b18%/.test(c.claim_text) &&
              /growth|year-over-year/i.test(c.claim_text)
          ) ??
          nextAudit.claims.find((c) => /\b18%/.test(c.claim_text)) ??
          nextAudit.claims[0] ??
          null;

        setSingleEditDelta({
          flippedClaimId: flippedClaim?.id ?? claim.id,
          prevScore: audit.trust_score,
          newScore: nextAudit.trust_score,
          originalSummary,
        });
        setAudit(nextAudit);
        setRecentHistory(saveAuditToHistory(nextAudit));
        setRewriteData(null);
        setActiveFilter("ALL");
        setActiveWorkspaceTab("audit");
        setSelectedCitation(null);
        setSelectedOmissionId(null);
        setSelectedClaimId(flippedClaim?.id ?? null);
        setCurrentPage(flippedClaim?.page_number ?? 1);
      } catch (err: unknown) {
        setAuditError(
          err instanceof ApiError
            ? err.detail
            : t(
                "Could not re-verify the edited claim. If the 60-minute cache expired, re-run the demo.",
                "无法重新核验修改后的陈述。如果 60 分钟缓存已过期，请重新运行示例。"
              )
        );
      } finally {
        setSingleFixLoading(false);
      }
    },
    [audit, byok, singleFixLoading, t]
  );

  const handleResetSingleNumberDemo = useCallback(async () => {
    if (!audit || !singleEditDelta || singleFixLoading) return;
    if (!singleEditDelta.originalSummary) return;
    setSingleFixLoading(true);
    setAuditError(null);
    try {
      const restored = await reauditSummary(
        audit.audit_id,
        singleEditDelta.originalSummary,
        audit.lens,
        byok
      );
      setSingleEditDelta(null);
      setAudit(restored);
      setRecentHistory(saveAuditToHistory(restored));
      setRewriteData(null);
      setActiveFilter("ALL");
      setActiveWorkspaceTab("audit");
      setSelectedCitation(null);
      setSelectedOmissionId(null);
      const initialClaim = pickDefaultClaim(restored.claims);
      setSelectedClaimId(initialClaim?.id ?? null);
      setCurrentPage(initialClaim?.page_number ?? 1);
    } catch (err: unknown) {
      setAuditError(
        err instanceof ApiError
          ? err.detail
          : t("Could not reset the demo summary.", "无法重置示例摘要。")
      );
    } finally {
      setSingleFixLoading(false);
    }
  }, [audit, byok, singleEditDelta, singleFixLoading, t]);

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
      if (!params.sampleCompare && !health?.offline_privacy_mode) {
        trackFunnelEvent("custom_audit_started");
      }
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
    [byok, health?.offline_privacy_mode]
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
      if (!params.sampleBattle && !health?.offline_privacy_mode) {
        trackFunnelEvent("custom_audit_started");
      }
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
    [byok, health?.offline_privacy_mode]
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
    setSingleEditDelta(null);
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
    setSingleEditDelta(null);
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

  const handleSelectClaim = useCallback(
    (claim: AuditedClaim) => {
      setSelectedCitation(null);
      setSelectedOmissionId(null);
      setSelectedClaimId(claim.id);
      if (claim.citation_verified && claim.page_number !== null) {
        setCurrentPage(claim.page_number);
      }
      markEvidenceOpened(audit?.audit_id);
    },
    [audit?.audit_id, markEvidenceOpened]
  );

  const handleSelectOmission = useCallback(
    (omission: VerifiedOmission) => {
      setSelectedCitation(null);
      setSelectedClaimId(null);
      setSelectedOmissionId(omission.id);
      setCurrentPage(omission.page_number);
      markEvidenceOpened(audit?.audit_id);
    },
    [audit?.audit_id, markEvidenceOpened]
  );

  const handleSelectCitation = useCallback(
    (citation: AskCitation) => {
      setSelectedClaimId(null);
      setSelectedOmissionId(null);
      setSelectedCitation(citation);
      setCurrentPage(citation.page_number);
      markEvidenceOpened(audit?.audit_id);
    },
    [audit?.audit_id, markEvidenceOpened]
  );

  const handleEvidencePageChange = useCallback(
    (page: number) => {
      setCurrentPage(page);
      markEvidenceOpened(audit?.audit_id);
    },
    [audit?.audit_id, markEvidenceOpened]
  );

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
              setSingleEditDelta(null);
              setSearchProvenance(null);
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
          /* Proof-First Landing View: Primary Upload CTA + Secondary Demo Preview */
          <div className="mx-auto max-w-[1080px] pt-8 pb-10 sm:pt-14 sm:pb-16 space-y-12 sm:space-y-16 animate-apple-fade-up">
            <section className="grid grid-cols-1 lg:grid-cols-12 gap-8 lg:gap-10 items-center">
              {/* Left: Crisp Value Prop & Primary Upload CTA */}
              <div className="lg:col-span-6 text-center lg:text-left space-y-5">
                <div className="inline-flex items-center gap-2 rounded-full border border-black/[0.06] bg-white/85 px-3.5 py-1 text-[12px] font-medium text-[#6e6e73] shadow-[0_1px_2px_rgba(0,0,0,0.03)]">
                  <span className="h-1.5 w-1.5 rounded-full bg-[#34c759]" />
                  <span>
                    {t(
                      "PDF · Word · Photo · Web URL · Paste text",
                      "PDF · Word · 拍照 OCR · 网页链接 · 纯文本粘贴"
                    )}
                  </span>
                </div>

                <h1 className="text-[36px] sm:text-[50px] font-semibold tracking-[-0.04em] leading-[1.06] text-[#1d1d1f]">
                  {t("Verify AI summaries", "对照原文逐条核验")}
                  <br />
                  <span className="bg-gradient-to-b from-[#1d1d1f] to-[#6e6e73] bg-clip-text text-transparent">
                    {t("against the source.", "不再轻信 AI 总结。")}
                  </span>
                </h1>

                <p className="mx-auto lg:mx-0 max-w-[490px] text-[15px] sm:text-[17px] leading-[1.52] tracking-[-0.012em] text-[#6e6e73]">
                  {t(
                    "See every altered number, unsupported claim, and omitted clause — anchored directly to the original page in your earnings report, paper, or contract.",
                    "精准标出被改写的数字、缺乏依据的陈述与遗漏条款——直接锚定到财报、论文或合同的原始页码。"
                  )}
                </p>

                <div className="pt-1 flex flex-wrap items-center justify-center lg:justify-start gap-3">
                  <button
                    type="button"
                    disabled={isAuditing}
                    onClick={() => {
                      setAuditError(null);
                      setUploadInitialTab("upload");
                      setUploadOpen(true);
                    }}
                    className="inline-flex items-center gap-2.5 rounded-full bg-[#1d1d1f] px-8 py-4 text-[16px] font-semibold tracking-[-0.01em] text-white shadow-[0_2px_6px_rgba(0,0,0,0.14),0_10px_24px_-10px_rgba(0,0,0,0.3)] hover:bg-[#2c2c2e] hover:-translate-y-[1px] active:translate-y-0 active:scale-[0.98] transition-all cursor-pointer disabled:opacity-45"
                  >
                    <FileUp className="h-[18px] w-[18px]" />
                    <span>{t("Audit my document", "核验我的文档")}</span>
                  </button>

                  <button
                    type="button"
                    disabled={isAuditing}
                    onClick={handleRunEarningsDemo}
                    className="inline-flex items-center gap-1.5 rounded-full border border-black/[0.1] bg-white/80 px-4 py-2 text-[12.5px] font-medium tracking-[-0.01em] text-[#424245] hover:bg-white hover:text-[#1d1d1f] active:scale-[0.98] transition-all cursor-pointer disabled:opacity-45"
                  >
                    {loadingSampleId === "earnings_q3" ? (
                      <Loader2 className="h-3 w-3 animate-spin" />
                    ) : (
                      <Play className="h-3 w-3 fill-current" />
                    )}
                    <span>
                      {t(
                        "Try the 28% vs. 18% demo",
                        "体验 28% vs. 18% 示例"
                      )}
                    </span>
                  </button>
                </div>

                <p className="flex flex-wrap items-center justify-center lg:justify-start gap-x-2 gap-y-1 text-[12.5px] tracking-[-0.006em] text-[#86868b]">
                  <button
                    type="button"
                    disabled={isAuditing}
                    onClick={() => {
                      setAuditError(null);
                      setUploadInitialTab("url");
                      setUploadOpen(true);
                    }}
                    className="text-[#6e6e73] hover:text-[#1d1d1f] underline-offset-4 hover:underline transition-colors cursor-pointer disabled:opacity-45"
                  >
                    {t("Paste link or text", "贴链接或文本")}
                  </button>
                  <span className="text-[#aeaeb2]" aria-hidden="true">
                    ·
                  </span>
                  <button
                    type="button"
                    disabled={isAuditing}
                    onClick={() => {
                      setAuditError(null);
                      setUploadInitialTab("compare");
                      setUploadOpen(true);
                    }}
                    className="text-[#6e6e73] hover:text-[#1d1d1f] underline-offset-4 hover:underline transition-colors cursor-pointer disabled:opacity-45"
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
                    className="text-[#6e6e73] hover:text-[#1d1d1f] underline-offset-4 hover:underline transition-colors cursor-pointer disabled:opacity-45"
                  >
                    {t("Compare two AI summaries", "对比两个 AI 总结")}
                  </button>
                </p>

                {health?.url_fetch_enabled !== false && (
                  <div className="pt-1 max-w-[520px] mx-auto lg:mx-0 space-y-1.5">
                    <form
                      onSubmit={(e) => {
                        e.preventDefault();
                        heroVoice.stop();
                        void executeSearchAudit(voiceQuery);
                      }}
                      className="flex items-center gap-1.5 rounded-full border border-black/[0.1] bg-white/90 pl-3.5 pr-1.5 py-1.5 shadow-[0_6px_18px_-14px_rgba(0,0,0,0.22)] focus-within:border-[#0071e3] focus-within:ring-3 focus-within:ring-[#0071e3]/15 transition-all"
                    >
                      <Search className="h-3.5 w-3.5 text-[#86868b] shrink-0" aria-hidden="true" />
                      <input
                        type="text"
                        value={voiceQuery}
                        disabled={isAuditing}
                        onChange={(e) => setVoiceQuery(e.target.value)}
                        placeholder={
                          heroVoice.listening
                            ? t(
                                "Listening… keep speaking freely, then click Search",
                                "正在聆听…请放心说完，结束后点「检索核验」"
                              )
                            : t(
                                "Ask by voice or text: “Did Microsoft cloud grow 35%?”",
                                "语音或输入查证：“微软最新财报云业务增长 35% 是真的吗？”"
                              )
                        }
                        className="min-w-0 flex-1 bg-transparent text-[12.5px] text-[#1d1d1f] placeholder:text-[#86868b] focus:outline-none"
                      />
                      {voiceQuery.length > 0 && !heroVoice.listening && !isAuditing && (
                        <button
                          type="button"
                          onClick={() => setVoiceQuery("")}
                          title={t("Clear", "清空")}
                          aria-label={t("Clear", "清空")}
                          className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-[#86868b] hover:bg-black/[0.06] hover:text-[#1d1d1f] transition-colors cursor-pointer"
                        >
                          <X className="h-3 w-3" />
                        </button>
                      )}
                      {heroVoice.supported && (
                        <>
                          <select
                            value={heroVoice.speechLang}
                            disabled={isAuditing || heroVoice.listening}
                            onChange={(e) => heroVoice.setSpeechLang(e.target.value)}
                            aria-label={t("Voice input language", "语音识别语言")}
                            title={t("Voice input language", "语音识别语言")}
                            className="h-7 shrink-0 rounded-full border border-black/[0.08] bg-black/[0.03] px-2 text-[11px] font-medium text-[#424245] focus:outline-none hover:bg-black/[0.06] cursor-pointer disabled:opacity-50"
                          >
                            {SPEECH_LANGUAGE_OPTIONS.map((opt) => (
                              <option key={opt.code} value={opt.code}>
                                {opt.shortLabel}
                              </option>
                            ))}
                          </select>
                          <button
                            type="button"
                            disabled={isAuditing}
                            onClick={() => heroVoice.toggle({ initialText: voiceQuery })}
                            title={
                              heroVoice.listening
                                ? t("Stop recording (keeps text so you can edit)", "停止录音（保留文字方便修改）")
                                : t("Speak claim to search & verify", "点击语音输入要核验的问题")
                            }
                            className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-full transition-all cursor-pointer ${
                              heroVoice.listening
                                ? "bg-[#ff3b30] text-white animate-pulse"
                                : "bg-black/[0.045] text-[#424245] hover:bg-black/[0.09] hover:text-[#1d1d1f]"
                            }`}
                            aria-label={heroVoice.listening ? "Stop voice input" : "Start voice input"}
                          >
                            {heroVoice.listening ? (
                              <MicOff className="h-3.5 w-3.5" />
                            ) : (
                              <Mic className="h-3.5 w-3.5" />
                            )}
                          </button>
                        </>
                      )}
                      <button
                        type="submit"
                        disabled={isAuditing || voiceQuery.trim().length < 3}
                        className="inline-flex shrink-0 items-center gap-1 rounded-full bg-black/[0.06] px-3 py-1 text-[11.5px] font-medium text-[#1d1d1f] hover:bg-[#1d1d1f] hover:text-white transition-colors cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
                      >
                        {t("Search", "检索核验")}
                      </button>
                    </form>
                    {heroVoice.listening && (
                      <p className="text-[11px] text-[#0071e3] px-2">
                        {t(
                          "Recording continues across pauses — click the red mic to pause/edit, or click Search when ready.",
                          "停顿不会打断录音或提前搜索；说完请点红色按钮暂停修改，或直接点「检索核验」。"
                        )}
                      </p>
                    )}
                    {heroVoice.error && (
                      <p className="text-[11px] text-[#b91c1c] px-2">{heroVoice.error}</p>
                    )}
                  </div>
                )}
              </div>

              {/* Right: Zero-Backend Static Real-Result Preview Card */}
              <div className="lg:col-span-6">
                <button
                  type="button"
                  disabled={isAuditing}
                  onClick={handleRunEarningsDemo}
                  className="group w-full text-left apple-surface rounded-[24px] border border-black/[0.07] p-5 sm:p-6 shadow-[0_12px_36px_-20px_rgba(0,0,0,0.22)] hover:border-black/[0.15] hover:shadow-[0_18px_42px_-20px_rgba(0,0,0,0.28)] transition-all cursor-pointer disabled:opacity-60 space-y-4"
                >
                  {/* Card Top Bar */}
                  <div className="flex flex-wrap items-center justify-between gap-2 text-[11.5px]">
                    <div className="flex items-center gap-2 min-w-0">
                      <span className="inline-flex items-center gap-1.5 rounded-full bg-[#ff3b30]/10 px-2.5 py-0.5 font-semibold text-[#c81e1e]">
                        <span className="h-1.5 w-1.5 rounded-full bg-[#ff3b30]" />
                        {t("Contradicted", "与原文矛盾")}
                      </span>
                      <span className="truncate font-medium text-[#6e6e73]">
                        {t(
                          "Meridian Q3 2026 Earnings",
                          "Meridian 2026 Q3 财报样例"
                        )}
                      </span>
                    </div>
                    <span className="inline-flex items-center gap-1 font-mono text-[11px] font-medium text-[#15803d] tabular-nums">
                      <Check className="h-3 w-3 text-[#34c759]" strokeWidth={2.5} />
                      {t("Page 1 verified", "第 1 页已锚定")}
                    </span>
                  </div>

                  {/* Side-by-Side 28% -> 18% Mismatch Callout */}
                  <div className="grid grid-cols-[1fr_auto_1fr] items-center gap-2.5 sm:gap-3">
                    <div className="rounded-[16px] border border-[#ff3b30]/20 bg-[#ff3b30]/[0.06] px-3.5 py-3">
                      <div className="text-[10.5px] font-semibold uppercase tracking-[0.04em] text-[#b91c1c]">
                        {t("AI summary", "AI 摘要写了")}
                      </div>
                      <div className="mt-1 font-mono text-[26px] sm:text-[30px] font-bold tracking-[-0.03em] text-[#c81e1e] line-through decoration-[#ff3b30]/55 tabular-nums leading-none">
                        28%
                      </div>
                      <div className="mt-1 text-[11px] text-[#7f1d1d]/80">
                        {t("YoY revenue growth", "营收同比增长")}
                      </div>
                    </div>

                    <div className="flex h-8 w-8 items-center justify-center rounded-full bg-[#f5f5f7] text-[#6e6e73]">
                      <ArrowRight className="h-4 w-4" />
                    </div>

                    <div className="rounded-[16px] border border-[#34c759]/28 bg-[#34c759]/[0.08] px-3.5 py-3">
                      <div className="text-[10.5px] font-semibold uppercase tracking-[0.04em] text-[#15803d]">
                        {t("Source, page 1", "原文第 1 页")}
                      </div>
                      <div className="mt-1 font-mono text-[26px] sm:text-[30px] font-bold tracking-[-0.03em] text-[#15803d] tabular-nums leading-none">
                        18%
                      </div>
                      <div className="mt-1 text-[11px] text-[#14532d]/80">
                        {t("Verified verbatim", "原文原句核实")}
                      </div>
                    </div>
                  </div>

                  {/* Verbatim Page 1 Excerpt */}
                  <div className="rounded-[14px] border border-black/[0.06] bg-[#f5f5f7]/80 px-3.5 py-3 space-y-1">
                    <div className="flex items-center justify-between text-[10.5px] font-medium text-[#6e6e73]">
                      <span>
                        {t(
                          "Page 1 · Verbatim PDF excerpt",
                          "第 1 页 · 原文原句定位"
                        )}
                      </span>
                      <span className="font-mono text-[#86868b]">p.1 / 3</span>
                    </div>
                    <p className="text-[12px] leading-[1.55] text-[#1d1d1f]">
                      “Total Q3 revenue reached $4.2 billion, representing{" "}
                      <mark className="rounded bg-[#ff3b30]/15 px-1 py-0.5 font-semibold text-[#991b1b]">
                        18% year-over-year growth
                      </mark>{" "}
                      compared with $3.56 billion in Q3 2025.”
                    </p>
                  </div>

                  {/* Issues-First Summary Strip */}
                  <div className="flex flex-wrap items-center gap-1.5 text-[11px] font-medium">
                    <span className="inline-flex items-center gap-1 rounded-full bg-[#ff3b30]/10 px-2.5 py-1 text-[#c81e1e] tabular-nums">
                      <span className="h-1.5 w-1.5 rounded-full bg-[#ff3b30]" />
                      {t("2 Contradicted", "2 处与原文矛盾")}
                    </span>
                    <span className="inline-flex items-center gap-1 rounded-full bg-[#af52de]/10 px-2.5 py-1 text-[#7e22ce] tabular-nums">
                      <span className="h-1.5 w-1.5 rounded-full bg-[#af52de]" />
                      {t("3 Missing from summary", "3 处原文遗漏")}
                    </span>
                    <span className="inline-flex items-center gap-1 rounded-full bg-black/[0.055] px-2.5 py-1 text-[#424245] tabular-nums">
                      <span className="h-1.5 w-1.5 rounded-full bg-[#8e8e93]" />
                      {t("1 No evidence found", "1 处缺少证据")}
                    </span>
                  </div>

                  {/* Interactive Footer Cue */}
                  <div className="flex items-center justify-between border-t border-black/[0.06] pt-3 text-[11.5px]">
                    <span className="text-[#86868b]">
                      {t(
                        "Sample result · Click to run & edit 28% → 18%",
                        "真实样例结果 · 点此运行并亲手把 28% 改成 18%"
                      )}
                    </span>
                    <span className="inline-flex items-center gap-1 font-semibold text-[#0071e3] group-hover:translate-x-0.5 transition-transform shrink-0">
                      {t("Open live", "立即运行")}
                      <ArrowRight className="h-3.5 w-3.5" />
                    </span>
                  </div>
                </button>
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
            {searchProvenance && (
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-[16px] border border-[#0071e3]/20 bg-white/90 px-4 py-2.5 text-[12px] text-[#1d1d1f] shadow-2xs">
                <div className="flex min-w-0 flex-wrap items-center gap-2">
                  <span className="inline-flex items-center rounded-full bg-[#0071e3]/10 px-2.5 py-0.5 text-[11px] font-semibold uppercase tracking-[0.03em] text-[#0071e3]">
                    {searchProvenance.searchProvider === "sec_edgar"
                      ? "SEC EDGAR"
                      : searchProvenance.searchProvider === "arxiv"
                        ? "arXiv"
                        : "Web Search"}
                  </span>
                  <span className="truncate font-medium">
                    {t("Auto-resolved source:", "已自动定位权威原文：")}{" "}
                    {searchProvenance.title}
                  </span>
                </div>
                <a
                  href={searchProvenance.url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1 font-medium text-[#0071e3] hover:underline shrink-0"
                >
                  <span>{t("Open original", "查看原文链接")}</span>
                  <ExternalLink className="h-3 w-3" />
                </a>
              </div>
            )}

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
                    {singleEditDelta && (
                      <div
                        role="status"
                        className="rounded-[18px] border border-[#34c759]/30 bg-[#34c759]/[0.08] px-4 py-3 text-[12.5px] text-[#14532d] flex flex-wrap items-center justify-between gap-2.5 animate-apple-fade-up"
                      >
                        <div className="min-w-0 flex-1 space-y-0.5">
                          <div className="font-semibold flex flex-wrap items-center gap-1.5">
                            <Check className="h-3.5 w-3.5 text-[#15803d] shrink-0" strokeWidth={2.5} />
                            <span>
                              {t(
                                `Updated 28% → 18%: this claim flipped Contradicted → Supported (Trust Score ${singleEditDelta.prevScore} → ${singleEditDelta.newScore}).`,
                                `已将 28% 改为 18%：该条判定从「与原文矛盾」变为「原文已证实」（可信度 ${singleEditDelta.prevScore} → ${singleEditDelta.newScore}）。`
                              )}
                            </span>
                          </div>
                          <p className="text-[11.5px] text-[#15803d]/90">
                            {t(
                              "Only that one number changed — the other issues (72.4% margin, missing evidence, and omissions) stayed intact.",
                              "仅修改了这一处数字，其余问题（72.4% 毛利率、缺少证据与遗漏项）均保持原样。"
                            )}
                          </p>
                        </div>
                        <button
                          type="button"
                          disabled={singleFixLoading}
                          onClick={() => void handleResetSingleNumberDemo()}
                          className="inline-flex items-center gap-1 rounded-full border border-[#34c759]/35 bg-white px-3 py-1 text-[11.5px] font-medium text-[#15803d] hover:bg-[#34c759]/10 transition-colors cursor-pointer disabled:opacity-50 shrink-0"
                        >
                          {singleFixLoading ? (
                            <Loader2 className="h-3 w-3 animate-spin" />
                          ) : (
                            <RotateCcw className="h-3 w-3" />
                          )}
                          <span>{t("Reset to 28%", "还原为 28%")}</span>
                        </button>
                      </div>
                    )}

                    {!isDesktop && (
                      <p className="text-[11.5px] text-[#6e6e73] px-1">
                        {t(
                          "Tap any issue card to expand its highlighted source page inline.",
                          "点击任意问题卡片，即可在下方直接展开对应的原文高亮页。"
                        )}
                      </p>
                    )}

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
                          filteredClaims.map((claim) => {
                            const isCardSelected =
                              selectedCitation === null &&
                              selectedOmissionId === null &&
                              claim.id === selectedClaimId;
                            const showSingleFix = isEarnings28Claim(audit, claim);
                            const isJustFlipped =
                              singleEditDelta?.flippedClaimId === claim.id &&
                              claim.verdict === "SUPPORTED";
                            return (
                              <ClaimCard
                                key={claim.id}
                                claim={claim}
                                isSelected={isCardSelected}
                                onSelect={handleSelectClaim}
                                feedback={feedbackMap[`${audit.audit_id}:claim:${claim.id}`]}
                                onFeedback={handleSubmitFeedback}
                                singleFixAction={
                                  showSingleFix
                                    ? {
                                        label: t(
                                          "Change 28% → 18% & re-verify",
                                          "改成 18% 并重新核验"
                                        ),
                                        loading: singleFixLoading,
                                        onTrigger: () =>
                                          void handleSingleNumberFix(claim),
                                      }
                                    : undefined
                                }
                                justFlippedFrom={isJustFlipped ? "CONTRADICTED" : null}
                                mobileInlineEvidence={
                                  !isDesktop && isCardSelected ? (
                                    <EvidenceViewer
                                      compact
                                      auditId={audit.audit_id}
                                      documentTitle={audit.document_title}
                                      pageCount={audit.page_count}
                                      selectedClaim={claim}
                                      selectedOmission={null}
                                      selectedCitation={null}
                                      currentPage={currentPage}
                                      onPageChange={handleEvidencePageChange}
                                    />
                                  ) : undefined
                                }
                              />
                            );
                          })
                        )}
                      </div>
                    )}

                    {visibleOmissions.length > 0 && (
                      <div className="space-y-2.5">
                        <div className="flex items-center justify-between px-1.5">
                          <span className="text-[12px] font-semibold tracking-[-0.01em] text-[#7e22ce]">
                            {t(
                              `In the source, missing from summary (${visibleOmissions.length})`,
                              `原文有写，摘要遗漏（${visibleOmissions.length}）`
                            )}
                          </span>
                        </div>
                        {visibleOmissions.map((omission) => {
                          const isCardSelected =
                            selectedCitation === null &&
                            omission.id === selectedOmissionId;
                          return (
                            <OmissionCard
                              key={omission.id}
                              omission={omission}
                              isSelected={isCardSelected}
                              onSelect={handleSelectOmission}
                              feedback={
                                feedbackMap[`${audit.audit_id}:omission:${omission.id}`]
                              }
                              onFeedback={handleSubmitFeedback}
                              mobileInlineEvidence={
                                !isDesktop && isCardSelected ? (
                                  <EvidenceViewer
                                    compact
                                    auditId={audit.audit_id}
                                    documentTitle={audit.document_title}
                                    pageCount={audit.page_count}
                                    selectedClaim={null}
                                    selectedOmission={omission}
                                    selectedCitation={null}
                                    currentPage={currentPage}
                                    onPageChange={handleEvidencePageChange}
                                  />
                                ) : undefined
                              }
                            />
                          );
                        })}
                      </div>
                    )}
                  </>
                )}
              </div>

              {/* Right: Source PDF Viewer (55% on desktop; also shown on mobile Ask tab) */}
              {(isDesktop || activeWorkspaceTab === "ask" || (!selectedClaim && !selectedOmission)) && (
                <div className="lg:col-span-7">
                  <EvidenceViewer
                    compact={!isDesktop}
                    auditId={audit.audit_id}
                    documentTitle={audit.document_title}
                    pageCount={audit.page_count}
                    selectedClaim={selectedClaim}
                    selectedOmission={selectedOmission}
                    selectedCitation={selectedCitation}
                    currentPage={currentPage}
                    onPageChange={handleEvidencePageChange}
                  />
                </div>
              )}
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
