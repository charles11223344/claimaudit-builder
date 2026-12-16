import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  AlertTriangle,
  ArrowRight,
  BarChart3,
  Bot,
  CheckCircle2,
  Cpu,
  ExternalLink,
  KeyRound,
  Loader2,
  Play,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  XCircle,
} from "lucide-react";
import {
  ApiError,
  fetchBenchmarks,
  fetchHealth,
  fetchPageImage,
  fetchSamples,
  reauditSummary,
  requestCorrectedSummary,
  runAudit,
  type PageImagePayload,
} from "../api";
import type {
  AuditedClaim,
  AuditResponse,
  BenchmarkApiResponse,
  ByokConfig,
  CorrectedSummaryResponse,
  HealthResponse,
  SamplePackMetadata,
} from "../types";

interface JudgeDemoViewProps {
  onNavigate: (path: string) => void;
}

const NEBIUS_DEFAULT_BASE = "https://api.tokenfactory.nebius.com/v1/";
const NEBIUS_DEFAULT_MODEL = "meta-llama/Llama-3.3-70B-Instruct";

function scoreColor(score: number): string {
  if (score >= 80) return "text-[#15803d]";
  if (score >= 50) return "text-[#b45309]";
  return "text-[#b91c1c]";
}

function verdictPillStyle(verdict: AuditedClaim["verdict"]): string {
  switch (verdict) {
    case "CONTRADICTED":
      return "bg-[#ff3b30]/12 text-[#b91c1c] border-[#ff3b30]/20";
    case "SUPPORTED":
      return "bg-[#34c759]/12 text-[#15803d] border-[#34c759]/20";
    case "PARTIAL":
    case "NEEDS_REVIEW":
      return "bg-[#ff9500]/12 text-[#92400e] border-[#ff9500]/20";
    default:
      return "bg-black/[0.055] text-[#424245] border-black/10";
  }
}

export function JudgeDemoView({ onNavigate }: JudgeDemoViewProps) {
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [samples, setSamples] = useState<SamplePackMetadata[]>([]);
  const [benchmarks, setBenchmarks] = useState<BenchmarkApiResponse | null>(null);
  const [selectedSampleId, setSelectedSampleId] = useState<string>("earnings_q3");

  const [beforeAudit, setBeforeAudit] = useState<AuditResponse | null>(null);
  const [rewrite, setRewrite] = useState<CorrectedSummaryResponse | null>(null);
  const [afterAudit, setAfterAudit] = useState<AuditResponse | null>(null);

  const [selectedClaim, setSelectedClaim] = useState<AuditedClaim | null>(null);
  const [pagePreview, setPagePreview] = useState<PageImagePayload | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);

  const [runningMode, setRunningMode] = useState<"mock" | "nebius" | "closed_loop" | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Optional judge BYOK Nebius key (header-only, never persisted) if server NEBIUS_API_KEY is unset
  const [showByokNebius, setShowByokNebius] = useState(false);
  const [nebiusByokKey, setNebiusByokKey] = useState("");
  const [nebiusByokModel, setNebiusByokModel] = useState(NEBIUS_DEFAULT_MODEL);
  const [activeByokUsed, setActiveByokUsed] = useState<ByokConfig | null>(null);

  useEffect(() => {
    let active = true;
    void (async () => {
      try {
        const [h, s] = await Promise.all([fetchHealth(), fetchSamples()]);
        if (!active) return;
        setHealth(h);
        setSamples(s);
        if (h.nebius_model) setNebiusByokModel(h.nebius_model);
      } catch {
        // Non-blocking; individual actions surface errors explicitly
      }
      try {
        const b = await fetchBenchmarks();
        if (active) setBenchmarks(b);
      } catch {
        // Optional benchmark artifact
      }
    })();
    return () => {
      active = false;
    };
  }, []);

  // Load highlighted evidence page image for selected claim
  useEffect(() => {
    let revokedUrl: string | null = null;
    const controller = new AbortController();

    if (!beforeAudit || !selectedClaim || !selectedClaim.page_number) {
      setPagePreview(null);
      setPreviewLoading(false);
      return () => controller.abort();
    }

    setPreviewLoading(true);
    void fetchPageImage(
      beforeAudit.audit_id,
      selectedClaim.page_number,
      { kind: "claim", id: selectedClaim.id },
      controller.signal
    )
      .then((payload) => {
        revokedUrl = payload.objectUrl;
        setPagePreview(payload);
      })
      .catch(() => {
        if (!controller.signal.aborted) setPagePreview(null);
      })
      .finally(() => {
        if (!controller.signal.aborted) setPreviewLoading(false);
      });

    return () => {
      controller.abort();
      if (revokedUrl) URL.revokeObjectURL(revokedUrl);
    };
  }, [beforeAudit, selectedClaim]);

  const currentSample = useMemo(
    () => samples.find((s) => s.sample_id === selectedSampleId) ?? samples[0] ?? null,
    [samples, selectedSampleId]
  );

  const runInitialAudit = useCallback(
    async (mode: "mock" | "nebius") => {
      setError(null);
      setRewrite(null);
      setAfterAudit(null);
      setRunningMode(mode);

      const byok: ByokConfig | null =
        mode === "nebius" && nebiusByokKey.trim()
          ? {
              apiKey: nebiusByokKey.trim(),
              baseUrl: health?.nebius_base_url || NEBIUS_DEFAULT_BASE,
              model: nebiusByokModel.trim() || NEBIUS_DEFAULT_MODEL,
            }
          : null;

      try {
        const result = await runAudit({
          sampleId: selectedSampleId,
          provider: mode === "nebius" ? "nebius" : "mock",
          forceLive: mode === "nebius",
          lens:
            selectedSampleId === "student_lease"
              ? "legal"
              : selectedSampleId === "clinical_ml"
                ? "research"
                : "financial",
          byok,
        });
        setActiveByokUsed(byok);
        setBeforeAudit(result);
        const firstInteresting =
          result.claims.find((c) => c.verdict === "CONTRADICTED" && c.citation_verified) ??
          result.claims.find((c) => c.citation_verified) ??
          result.claims[0] ??
          null;
        setSelectedClaim(firstInteresting);
      } catch (err) {
        const msg =
          err instanceof ApiError
            ? err.detail
            : err instanceof Error
              ? err.message
              : "Audit failed.";
        setError(msg);
        if (mode === "nebius" && !health?.nebius_configured && !nebiusByokKey.trim()) {
          setShowByokNebius(true);
        }
      } finally {
        setRunningMode(null);
      }
    },
    [health, nebiusByokKey, nebiusByokModel, selectedSampleId]
  );

  const runClosedLoopComparison = useCallback(async () => {
    if (!beforeAudit) return;
    setError(null);
    setRunningMode("closed_loop");
    const isNebius = beforeAudit.inference?.provider === "nebius" && beforeAudit.inference?.mode === "live";
    const isMock = beforeAudit.inference?.mode === "mock";
    const opts = isNebius
      ? { provider: "nebius" as const, forceLive: true }
      : isMock
        ? { provider: "mock" as const, forceLive: false }
        : undefined;

    try {
      const rw = await requestCorrectedSummary(beforeAudit.audit_id, activeByokUsed, opts);
      setRewrite(rw);
      const reaudited = await reauditSummary(
        beforeAudit.audit_id,
        rw.corrected_summary,
        beforeAudit.lens,
        activeByokUsed,
        opts
      );
      setAfterAudit(reaudited);
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Before-vs-after comparison failed.");
    } finally {
      setRunningMode(null);
    }
  }, [activeByokUsed, beforeAudit]);

  const contradictions = useMemo(
    () => (beforeAudit?.claims ?? []).filter((c) => c.verdict === "CONTRADICTED"),
    [beforeAudit]
  );

  return (
    <div className="min-h-screen flex flex-col bg-[#f5f5f7] text-[#1d1d1f]">
      {/* Minimal Apple-clean Header */}
      <header className="sticky top-0 z-30 h-[56px] border-b border-black/[0.06] bg-white/85 backdrop-blur-xl">
        <div className="mx-auto flex h-full max-w-[1220px] items-center justify-between px-4 sm:px-8">
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => onNavigate("/")}
              className="flex items-center gap-2 text-left cursor-pointer group"
            >
              <div className="flex h-7 w-7 items-center justify-center rounded-[8px] bg-gradient-to-b from-[#2c2c2e] to-[#141416] text-white shadow-xs">
                <ShieldCheck className="h-3.5 w-3.5 text-[#34c759]" strokeWidth={2.2} />
              </div>
              <span className="text-[15px] font-semibold tracking-[-0.02em] text-[#1d1d1f]">
                ClaimAudit
              </span>
            </button>
            <span className="rounded-full bg-[#0071e3]/10 px-2.5 py-0.5 text-[11px] font-semibold text-[#005bb5]">
              Judge Demo · v3
            </span>
          </div>

          <nav className="flex items-center gap-1.5 text-[12.5px]">
            <button
              type="button"
              onClick={() => onNavigate("/")}
              className="rounded-full px-3 py-1 text-[#6e6e73] hover:bg-black/[0.05] hover:text-[#1d1d1f] transition-colors cursor-pointer"
            >
              Full Workspace
            </button>
            <button
              type="button"
              onClick={() => onNavigate("/benchmark")}
              className="inline-flex items-center gap-1.5 rounded-full bg-black/[0.05] px-3 py-1 font-medium text-[#1d1d1f] hover:bg-black/[0.09] transition-colors cursor-pointer"
            >
              <BarChart3 className="h-3.5 w-3.5 text-[#0071e3]" />
              <span>Benchmarks</span>
            </button>
          </nav>
        </div>
      </header>

      <main className="mx-auto w-full max-w-[1220px] flex-1 px-4 sm:px-8 py-8 space-y-6">
        {/* Hero / Quick Judge Controls */}
        <section className="apple-surface rounded-[24px] p-6 sm:p-8 space-y-5">
          <div className="flex flex-col lg:flex-row lg:items-start lg:justify-between gap-4">
            <div className="space-y-2 max-w-2xl">
              <div className="inline-flex items-center gap-2 rounded-full border border-black/[0.08] bg-[#f5f5f7] px-3 py-1 text-[11.5px] font-medium text-[#424245]">
                <span>No login required</span>
                <span className="text-black/20">·</span>
                <span>Explicit Mock vs. Live Inference Tracking</span>
              </div>
              <h1 className="text-[26px] sm:text-[32px] font-semibold tracking-[-0.03em] text-[#1d1d1f] leading-tight">
                Verify AI summaries with deterministic citation &amp; numeric guards.
              </h1>
              <p className="text-[14px] leading-relaxed text-[#6e6e73]">
                Test ClaimAudit in one click: run the zero-cost synthetic demo or trigger genuine live
                open-model inference via Nebius Token Factory, inspect page-anchored numeric mismatches,
                and run a closed-loop Before vs. After rewrite comparison.
              </p>
            </div>

            {/* Live Server Capability Pill Stack */}
            <div className="rounded-2xl border border-black/[0.07] bg-[#f5f5f7]/80 p-4 text-[12px] space-y-1.5 min-w-[260px]">
              <div className="font-semibold text-[#1d1d1f] flex items-center gap-1.5">
                <Cpu className="h-3.5 w-3.5 text-[#0071e3]" />
                <span>Server Inference Status</span>
              </div>
              <div className="flex items-center justify-between text-[#424245]">
                <span>Verification engine</span>
                <span className="font-mono text-[11.5px] font-medium">
                  {health
                    ? health.mock_llm
                      ? "Mock demo mode"
                      : "Live verification ready"
                    : "Checking…"}
                </span>
              </div>
              <div className="flex items-center justify-between text-[#424245]">
                <span>Nebius Token Factory</span>
                <span
                  className={`font-medium ${
                    health?.nebius_configured ? "text-[#15803d]" : "text-[#92400e]"
                  }`}
                >
                  {health
                    ? health.nebius_configured
                      ? `Configured (${health.nebius_model})`
                      : "Server key unset (BYOK ok)"
                    : "Checking…"}
                </span>
              </div>
              <div className="flex items-center justify-between text-[#424245]">
                <span>Fallback chain</span>
                <span className="font-mono text-[11.5px]">
                  {health?.fallback_configured
                    ? health.fallback_provider === "nebius"
                      ? "nebius"
                      : "Configured"
                    : "None"}
                </span>
              </div>
            </div>
          </div>

          {/* Sample Selector + Action Buttons */}
          <div className="flex flex-wrap items-center gap-2 pt-1">
            {(samples.length > 0
              ? samples
              : [
                  { sample_id: "earnings_q3", title: "Tech Earnings Report", category: "Financial" },
                  { sample_id: "student_lease", title: "Student Housing Lease", category: "Legal" },
                  { sample_id: "clinical_ml", title: "ML / Clinical Study", category: "Research" },
                ]
            ).map((s) => (
              <button
                key={s.sample_id}
                type="button"
                onClick={() => setSelectedSampleId(s.sample_id)}
                className={`rounded-full px-3.5 py-1.5 text-[12.5px] font-medium transition-all cursor-pointer border ${
                  selectedSampleId === s.sample_id
                    ? "bg-[#1d1d1f] text-white border-[#1d1d1f]"
                    : "bg-white text-[#424245] border-black/10 hover:border-black/25"
                }`}
              >
                {s.title}
              </button>
            ))}
          </div>

          {currentSample && (
            <div className="rounded-2xl bg-[#f5f5f7] px-4 py-3 text-[12.5px] text-[#424245] border border-black/[0.05]">
              <span className="font-semibold text-[#1d1d1f]">Seeded synthetic sample: </span>
              {currentSample.description}{" "}
              <span className="text-[#6e6e73]">
                (Intentionally includes altered numbers or omitted obligations to test detection.)
              </span>
            </div>
          )}

          <div className="flex flex-wrap items-center gap-3">
            <button
              type="button"
              disabled={runningMode !== null}
              onClick={() => void runInitialAudit("mock")}
              className="inline-flex items-center gap-2 rounded-full bg-[#1d1d1f] px-5 py-2.5 text-[13px] font-medium text-white shadow-xs hover:bg-[#2c2c2e] active:scale-[0.98] transition-all cursor-pointer disabled:opacity-50"
            >
              {runningMode === "mock" ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <Play className="h-4 w-4" />
              )}
              <span>Run 1-Click Synthetic Demo (Mock)</span>
            </button>

            <button
              type="button"
              disabled={runningMode !== null}
              onClick={() => void runInitialAudit("nebius")}
              className="inline-flex items-center gap-2 rounded-full bg-[#0071e3] px-5 py-2.5 text-[13px] font-medium text-white shadow-xs hover:bg-[#0064c9] active:scale-[0.98] transition-all cursor-pointer disabled:opacity-50"
            >
              {runningMode === "nebius" ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <Sparkles className="h-4 w-4" />
              )}
              <span>Run Live Nebius Open-Model Audit</span>
            </button>

            <button
              type="button"
              onClick={() => setShowByokNebius((v) => !v)}
              className="inline-flex items-center gap-1.5 rounded-full border border-black/12 bg-white px-3.5 py-2 text-[12px] font-medium text-[#424245] hover:bg-black/[0.03] cursor-pointer"
            >
              <KeyRound className="h-3.5 w-3.5 text-[#6e6e73]" />
              <span>{showByokNebius ? "Hide Nebius BYOK" : "Use Judge Nebius Key (BYOK)"}</span>
            </button>
          </div>

          {showByokNebius && (
            <div className="rounded-2xl border border-[#0071e3]/20 bg-[#0071e3]/[0.04] p-4 space-y-2.5 text-[12.5px]">
              <p className="text-[#1d1d1f] font-medium">
                Optional Judge BYOK for Live Nebius Token Factory Verification
              </p>
              <p className="text-[12px] text-[#6e6e73]">
                If this server does not have a server-side <code>NEBIUS_API_KEY</code> configured, you can supply a
                Nebius key here. It is sent only in the request header (<code>X-LLM-API-Key</code>) and never stored.
              </p>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                <input
                  type="password"
                  value={nebiusByokKey}
                  onChange={(e) => setNebiusByokKey(e.target.value)}
                  placeholder="Nebius API key (header-only, never stored)"
                  className="rounded-xl border border-black/12 bg-white px-3 py-2 text-[12.5px] text-[#1d1d1f] focus:border-[#0071e3] focus:outline-none"
                />
                <input
                  type="text"
                  value={nebiusByokModel}
                  onChange={(e) => setNebiusByokModel(e.target.value)}
                  placeholder={NEBIUS_DEFAULT_MODEL}
                  className="rounded-xl border border-black/12 bg-white px-3 py-2 font-mono text-[12px] text-[#1d1d1f] focus:border-[#0071e3] focus:outline-none"
                />
              </div>
            </div>
          )}

          {error && (
            <div
              role="alert"
              className="flex items-start gap-2.5 rounded-2xl border border-[#ff3b30]/20 bg-[#ff3b30]/[0.05] px-4 py-3 text-[12.5px] text-[#b91c1c]"
            >
              <AlertCircle className="h-4 w-4 shrink-0 mt-0.5" />
              <span>{error}</span>
            </div>
          )}
        </section>

        {/* Active Audit Result + Provenance + Before-vs-After */}
        {beforeAudit && (
          <section className="space-y-5">
            {/* Explicit Inference Provenance Banner */}
            <div className="apple-surface rounded-[22px] p-5 flex flex-wrap items-center justify-between gap-4">
              <div className="space-y-1">
                <div className="flex flex-wrap items-center gap-2">
                  <span
                    className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold uppercase tracking-wide ${
                      beforeAudit.inference?.mode === "live"
                        ? "bg-[#34c759]/15 text-[#15803d]"
                        : "bg-black/[0.07] text-[#424245]"
                    }`}
                  >
                    {beforeAudit.inference?.mode === "live"
                      ? "Genuine Live Inference"
                      : "Synthetic Mock Demo (No Live LLM Call)"}
                  </span>
                  {beforeAudit.inference?.fallback_used && (
                    <span className="rounded-full bg-[#ff9500]/15 px-2.5 py-0.5 text-[11px] font-semibold text-[#92400e]">
                      Fallback Triggered ({beforeAudit.inference.fallback_reason || "primary failed"})
                    </span>
                  )}
                </div>
                <div className="text-[13px] text-[#424245] font-mono">
                  {beforeAudit.inference?.mode === "mock"
                    ? "mode=mock · deterministic synthetic demo · llm_calls=0"
                    : beforeAudit.inference?.provider === "nebius"
                      ? `provider=nebius · model=${beforeAudit.inference.model} · llm_calls=${beforeAudit.inference.llm_calls}`
                      : `mode=live · deterministic citation & numeric verification · llm_calls=${beforeAudit.inference?.llm_calls ?? 0}`}
                </div>
              </div>

              <button
                type="button"
                disabled={runningMode !== null}
                onClick={() => void runClosedLoopComparison()}
                className="inline-flex items-center gap-2 rounded-full bg-[#1d1d1f] px-4 py-2 text-[12.5px] font-medium text-white hover:bg-[#2c2c2e] transition-colors cursor-pointer disabled:opacity-50"
              >
                {runningMode === "closed_loop" ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <RefreshCw className="h-3.5 w-3.5" />
                )}
                <span>Run Before vs. After Rewrite &amp; Re-Audit</span>
              </button>
            </div>

            {/* Before vs After Comparison Card */}
            {afterAudit && rewrite && (
              <div className="apple-surface rounded-[22px] p-6 space-y-4 border border-[#34c759]/25">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <h2 className="text-[16px] font-semibold text-[#1d1d1f]">
                      Closed-Loop Before vs. After Audit Comparison
                    </h2>
                    <p className="text-[12.5px] text-[#6e6e73]">
                      Verified rewrite fixed {rewrite.contradictions_fixed} contradiction(s), removed{" "}
                      {rewrite.unsupported_removed} unsupported claim(s), and added {rewrite.omissions_added}{" "}
                      omitted obligation(s), then re-audited against the same source PDF.
                    </p>
                  </div>
                  <div className="inline-flex items-center gap-2 rounded-full bg-[#34c759]/12 px-3.5 py-1.5 text-[13px] font-semibold text-[#15803d] tabular-nums">
                    <span>{beforeAudit.trust_score}/100</span>
                    <ArrowRight className="h-4 w-4" />
                    <span>{afterAudit.trust_score}/100</span>
                    <span>
                      ({afterAudit.trust_score - beforeAudit.trust_score >= 0 ? "+" : ""}
                      {afterAudit.trust_score - beforeAudit.trust_score})
                    </span>
                  </div>
                </div>

                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  <div className="rounded-2xl border border-[#ff3b30]/20 bg-[#ff3b30]/[0.03] p-4 space-y-2">
                    <div className="flex items-center justify-between">
                      <span className="text-[12px] font-semibold uppercase tracking-wide text-[#b91c1c]">
                        Before (Original AI Summary)
                      </span>
                      <span className={`text-[18px] font-bold tabular-nums ${scoreColor(beforeAudit.trust_score)}`}>
                        {beforeAudit.trust_score}/100
                      </span>
                    </div>
                    <div className="text-[12px] text-[#6e6e73] tabular-nums">
                      Supported: {beforeAudit.counts.supported} · Contradicted: {beforeAudit.counts.contradicted} ·
                      Omissions: {beforeAudit.omissions.length}
                    </div>
                    <p className="text-[12.5px] leading-relaxed text-[#424245]">
                      {beforeAudit.summary_text}
                    </p>
                  </div>

                  <div className="rounded-2xl border border-[#34c759]/25 bg-[#34c759]/[0.04] p-4 space-y-2">
                    <div className="flex items-center justify-between">
                      <span className="text-[12px] font-semibold uppercase tracking-wide text-[#15803d]">
                        After (Verified Rewrite Re-Audited)
                      </span>
                      <span className={`text-[18px] font-bold tabular-nums ${scoreColor(afterAudit.trust_score)}`}>
                        {afterAudit.trust_score}/100
                      </span>
                    </div>
                    <div className="text-[12px] text-[#6e6e73] tabular-nums">
                      Supported: {afterAudit.counts.supported} · Contradicted: {afterAudit.counts.contradicted} ·
                      Omissions: {afterAudit.omissions.length}
                    </div>
                    <p className="text-[12.5px] leading-relaxed text-[#1d1d1f]">
                      {afterAudit.summary_text}
                    </p>
                  </div>
                </div>
              </div>
            )}

            {/* Verified Evidence & Numeric Mismatch Visualization */}
            <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
              <div className="lg:col-span-7 apple-surface rounded-[22px] p-5 space-y-4">
                <div className="flex items-center justify-between">
                  <div>
                    <h2 className="text-[16px] font-semibold text-[#1d1d1f]">
                      {beforeAudit.document_title}
                    </h2>
                    <p className="text-[12px] text-[#6e6e73] tabular-nums">
                      Trust Score{" "}
                      <strong className={scoreColor(beforeAudit.trust_score)}>
                        {beforeAudit.trust_score}/100
                      </strong>{" "}
                      · {beforeAudit.claims.length} claims · {beforeAudit.omissions.length} omitted risks
                    </p>
                  </div>
                </div>

                {contradictions.length > 0 && (
                  <div className="rounded-2xl border border-[#ff3b30]/20 bg-[#ff3b30]/[0.04] p-3.5 space-y-2">
                    <div className="text-[12px] font-semibold text-[#b91c1c] flex items-center gap-1.5">
                      <XCircle className="h-3.5 w-3.5" />
                      <span>Numeric Mismatches Caught</span>
                    </div>
                    <div className="flex flex-wrap gap-2">
                      {contradictions.map((c) => {
                        const claimed = c.numeric_diff?.claimed_value || c.claimed_value;
                        const source = c.numeric_diff?.source_value || c.source_value;
                        return (
                          <button
                            key={c.id}
                            type="button"
                            onClick={() => setSelectedClaim(c)}
                            className="inline-flex items-center gap-1.5 rounded-full bg-white border border-[#ff3b30]/25 px-3 py-1 text-[12px] font-mono text-[#1d1d1f] hover:border-[#ff3b30] cursor-pointer"
                          >
                            <span className="line-through text-[#b91c1c]">{claimed || "Claimed"}</span>
                            <ArrowRight className="h-3 w-3 text-[#6e6e73]" />
                            <span className="font-semibold text-[#15803d]">{source || "Source"}</span>
                            {c.page_number && (
                              <span className="text-[10.5px] text-[#6e6e73]">p.{c.page_number}</span>
                            )}
                          </button>
                        );
                      })}
                    </div>
                  </div>
                )}

                <div className="space-y-2.5">
                  {beforeAudit.claims.map((claim) => {
                    const isSelected = selectedClaim?.id === claim.id;
                    return (
                      <button
                        key={claim.id}
                        type="button"
                        onClick={() => setSelectedClaim(claim)}
                        className={`w-full text-left rounded-2xl border p-3.5 transition-all cursor-pointer ${
                          isSelected
                            ? "border-[#0071e3] bg-[#0071e3]/[0.04]"
                            : "border-black/[0.07] bg-white hover:border-black/20"
                        }`}
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2 mb-1">
                          <span
                            className={`rounded-full border px-2 py-0.5 text-[10.5px] font-semibold ${verdictPillStyle(claim.verdict)}`}
                          >
                            {claim.verdict}
                          </span>
                          <span className="text-[11px] text-[#6e6e73] tabular-nums">
                            {claim.page_number ? `Page ${claim.page_number}` : "No page anchor"} ·{" "}
                            {claim.citation_verified ? "Verified quote" : "Unverified"}
                          </span>
                        </div>
                        <p className="text-[13px] font-medium text-[#1d1d1f]">{claim.claim_text}</p>
                        {claim.evidence_quote && (
                          <p className="mt-1.5 text-[12px] text-[#424245] border-l-2 border-black/15 pl-2.5 italic">
                            &ldquo;{claim.evidence_quote}&rdquo;
                          </p>
                        )}
                      </button>
                    );
                  })}
                </div>

                {beforeAudit.omissions.length > 0 && (
                  <div className="pt-2 space-y-2">
                    <div className="text-[12.5px] font-semibold text-[#6b21a8] flex items-center gap-1.5">
                      <AlertTriangle className="h-3.5 w-3.5" />
                      <span>Verified Omitted Material Clauses ({beforeAudit.omissions.length})</span>
                    </div>
                    {beforeAudit.omissions.map((o) => (
                      <div
                        key={o.id}
                        className="rounded-2xl border border-[#af52de]/20 bg-[#af52de]/[0.04] p-3 text-[12.5px]"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-semibold text-[#1d1d1f]">
                            [{o.severity}] {o.title} {o.key_value ? `(${o.key_value})` : ""}
                          </span>
                          <span className="text-[11px] text-[#6e6e73]">Page {o.page_number}</span>
                        </div>
                        <p className="text-[#424245] mt-1">{o.omitted_detail}</p>
                      </div>
                    ))}
                  </div>
                )}
              </div>

              {/* Right Column: Highlighted Source Page Proof */}
              <div className="lg:col-span-5 apple-surface rounded-[22px] p-5 space-y-3 h-fit lg:sticky lg:top-[76px]">
                <div className="flex items-center justify-between">
                  <h3 className="text-[14px] font-semibold text-[#1d1d1f]">
                    Highlighted Source Evidence
                  </h3>
                  {selectedClaim?.page_number && (
                    <span className="rounded-full bg-black/[0.05] px-2.5 py-0.5 text-[11px] font-medium text-[#424245]">
                      Page {selectedClaim.page_number} of {beforeAudit.page_count}
                    </span>
                  )}
                </div>

                {previewLoading ? (
                  <div className="flex h-72 items-center justify-center rounded-2xl bg-[#f5f5f7] text-[#6e6e73] text-[12.5px] gap-2">
                    <Loader2 className="h-4 w-4 animate-spin text-[#0071e3]" />
                    <span>Rendering highlighted PDF proof…</span>
                  </div>
                ) : pagePreview ? (
                  <div className="space-y-2">
                    <img
                      src={pagePreview.objectUrl}
                      alt={`Highlighted page ${selectedClaim?.page_number ?? ""}`}
                      className="w-full rounded-xl border border-black/10 shadow-xs"
                    />
                    <div className="text-[11px] text-[#6e6e73] flex items-center justify-between">
                      <span>
                        Highlight: {pagePreview.highlightApplied ? pagePreview.highlightMethod : "page view"}
                      </span>
                      <span>{pagePreview.highlightRects} region(s)</span>
                    </div>
                  </div>
                ) : (
                  <div className="flex h-64 items-center justify-center rounded-2xl bg-[#f5f5f7] text-[12.5px] text-[#6e6e73] text-center px-6">
                    Select any audited claim on the left to inspect its deterministic highlighted source page.
                  </div>
                )}
              </div>
            </div>
          </section>
        )}

        {/* Bottom Grid: Reproducible Benchmarks + Fetch.ai Agentverse / ASI:One */}
        <section className="grid grid-cols-1 md:grid-cols-2 gap-5">
          {/* Existing Benchmarks Card */}
          <div className="apple-surface rounded-[22px] p-6 space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="text-[15.5px] font-semibold text-[#1d1d1f] flex items-center gap-2">
                <BarChart3 className="h-4 w-4 text-[#0071e3]" />
                <span>Reproducible Verifier Benchmark</span>
              </h2>
              <button
                type="button"
                onClick={() => onNavigate("/benchmark")}
                className="text-[12px] font-medium text-[#0071e3] hover:underline cursor-pointer"
              >
                Full report →
              </button>
            </div>
            {benchmarks ? (
              <>
                <div className="grid grid-cols-3 gap-2.5 text-center">
                  <div className="rounded-xl bg-[#f5f5f7] p-3">
                    <div className="text-[18px] font-bold text-[#1d1d1f] tabular-nums">
                      {benchmarks.deterministic_benchmark.overall_accuracy_pct}%
                    </div>
                    <div className="text-[11px] text-[#6e6e73]">
                      {benchmarks.deterministic_benchmark.total_passed}/
                      {benchmarks.deterministic_benchmark.total_cases} cases
                    </div>
                  </div>
                  <div className="rounded-xl bg-[#f5f5f7] p-3">
                    <div className="text-[18px] font-bold text-[#15803d] tabular-nums">
                      {benchmarks.deterministic_benchmark.by_task.tampered_number?.passed ?? 0}/
                      {benchmarks.deterministic_benchmark.by_task.tampered_number?.total ?? 0}
                    </div>
                    <div className="text-[11px] text-[#6e6e73]">Numeric tampers caught</div>
                  </div>
                  <div className="rounded-xl bg-[#f5f5f7] p-3">
                    <div className="text-[18px] font-bold text-[#1d1d1f] tabular-nums">
                      {benchmarks.deterministic_benchmark.documents}
                    </div>
                    <div className="text-[11px] text-[#6e6e73]">Public docs</div>
                  </div>
                </div>
                <p className="text-[12px] leading-relaxed text-[#6e6e73]">
                  <strong>Scope:</strong> {benchmarks.evaluation_scope.description}
                </p>
              </>
            ) : (
              <p className="text-[12.5px] text-[#6e6e73]">
                Run <code>python eval/run_benchmark.py --dataset eval/datasets/public_benchmark.jsonl</code> to
                reproduce the deterministic verifier benchmark.
              </p>
            )}
          </div>

          {/* Fetch.ai Agentverse & ASI:One Discovery Card */}
          <div className="apple-surface rounded-[22px] p-6 space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="text-[15.5px] font-semibold text-[#1d1d1f] flex items-center gap-2">
                <Bot className="h-4 w-4 text-[#0071e3]" />
                <span>Fetch.ai Agentverse &amp; ASI:One</span>
              </h2>
              <span
                className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${
                  health?.agent?.registered
                    ? "bg-[#34c759]/14 text-[#15803d]"
                    : "bg-[#ff9500]/14 text-[#92400e]"
                }`}
              >
                {health?.agent?.registered ? "Registered" : "Pending Deployment Registration"}
              </span>
            </div>

            {health?.agent?.registered ? (
              <div className="space-y-2.5 text-[12.5px]">
                <p className="text-[#424245]">
                  Hire ClaimAudit directly inside ASI:One using the official Agent Chat Protocol without opening
                  the web frontend.
                </p>
                {health.agent.address && (
                  <div className="rounded-xl bg-[#f5f5f7] px-3 py-2 font-mono text-[11.5px] text-[#1d1d1f] break-all">
                    {health.agent.address}
                  </div>
                )}
                <div className="flex flex-wrap gap-2">
                  {health.agent.agentverse_url && (
                    <a
                      href={health.agent.agentverse_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-1.5 rounded-full bg-[#1d1d1f] px-3.5 py-1.5 text-[12px] font-medium text-white hover:bg-[#2c2c2e]"
                    >
                      <span>Open in Agentverse</span>
                      <ExternalLink className="h-3.5 w-3.5" />
                    </a>
                  )}
                  {health.agent.asione_url && (
                    <a
                      href={health.agent.asione_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-1.5 rounded-full bg-[#0071e3] px-3.5 py-1.5 text-[12px] font-medium text-white hover:bg-[#0064c9]"
                    >
                      <span>Chat in ASI:One</span>
                      <ExternalLink className="h-3.5 w-3.5" />
                    </a>
                  )}
                </div>
              </div>
            ) : (
              <div className="space-y-2 text-[12.5px] text-[#6e6e73]">
                <p>
                  The Fetch.ai uAgents + official Agent Chat Protocol worker is implemented in{" "}
                  <code>fetchai_agent/agent.py</code> and verified via automated integration tests.
                </p>
                <p>
                  Live Agentverse &amp; ASI:One links will appear here automatically once deployed and registered
                  with <code>FETCHAI_AGENT_ADDRESS</code>, <code>AGENTVERSE_AGENT_URL</code>, and{" "}
                  <code>ASIONE_AGENT_URL</code>. See <code>docs/FETCHAI_INTEGRATION.md</code>.
                </p>
                <div className="flex items-center gap-1.5 text-[#15803d] text-[12px] font-medium pt-1">
                  <CheckCircle2 className="h-3.5 w-3.5" />
                  <span>Protocol: uagents-core Agent Chat Protocol (publish_manifest=True)</span>
                </div>
              </div>
            )}
          </div>
        </section>
      </main>
    </div>
  );
}
