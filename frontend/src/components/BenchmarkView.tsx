import { useEffect, useState } from "react";
import {
  AlertTriangle,
  BarChart3,
  CheckCircle2,
  Loader2,
  Play,
  ShieldCheck,
  Terminal,
  Users,
} from "lucide-react";
import { fetchAdoptionMetrics, fetchBenchmarks } from "../api";
import type { AdoptionMetricsResponse, BenchmarkApiResponse } from "../types";

interface BenchmarkViewProps {
  onNavigate: (path: string) => void;
}

const TASK_LABELS: Record<string, string> = {
  tampered_number: "Subtle Numeric Tampering Detection",
  cross_page_reanchor: "Cross-Page Citation Re-Anchoring",
  fabricated_citation: "Fabricated Quote Rejection",
  supported_exact: "Exact Citation Verification",
  omission_true: "True Omitted Clause Retention",
  omission_false_alarm: "Already-Covered Omission Rejection",
  omission_hallucinated: "Hallucinated Omission Rejection",
};

const SOURCE_LABELS: Record<string, string> = {
  arxiv: "arXiv Papers (Research)",
  sec_edgar: "SEC EDGAR 10-K / 10-Q (Financial)",
  pubmed: "PubMed Clinical Studies (Biomedical)",
  lease_tos: "Leases & Terms of Service (Legal)",
  builtin: "Built-in Synthetic Packs",
};

function pct(passed: number, total: number): string {
  if (total <= 0) return "0.0%";
  return `${((passed / total) * 100).toFixed(1)}%`;
}

export function BenchmarkView({ onNavigate }: BenchmarkViewProps) {
  const [data, setData] = useState<BenchmarkApiResponse | null>(null);
  const [metrics, setMetrics] = useState<AdoptionMetricsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    void (async () => {
      try {
        const bench = await fetchBenchmarks();
        if (active) setData(bench);
      } catch (err) {
        if (active) {
          setError(err instanceof Error ? err.message : "Failed to load benchmark artifact.");
        }
      } finally {
        if (active) setLoading(false);
      }
      try {
        const m = await fetchAdoptionMetrics();
        if (active) setMetrics(m);
      } catch {
        // Optional aggregate metrics
      }
    })();
    return () => {
      active = false;
    };
  }, []);

  const bench = data?.deterministic_benchmark;

  return (
    <div className="min-h-screen flex flex-col bg-[#f5f5f7] text-[#1d1d1f]">
      <header className="sticky top-0 z-30 h-[56px] border-b border-black/[0.06] bg-white/85 backdrop-blur-xl">
        <div className="mx-auto flex h-full max-w-[1220px] items-center justify-between px-4 sm:px-8">
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => onNavigate("/")}
              className="flex items-center gap-2 text-left cursor-pointer"
            >
              <div className="flex h-7 w-7 items-center justify-center rounded-[8px] bg-gradient-to-b from-[#2c2c2e] to-[#141416] text-white shadow-xs">
                <ShieldCheck className="h-3.5 w-3.5 text-[#34c759]" strokeWidth={2.2} />
              </div>
              <span className="text-[15px] font-semibold tracking-[-0.02em] text-[#1d1d1f]">
                ClaimAudit
              </span>
            </button>
            <span className="rounded-full bg-black/[0.06] px-2.5 py-0.5 text-[11px] font-semibold text-[#424245]">
              Benchmarks &amp; Evaluation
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
              onClick={() => onNavigate("/demo")}
              className="inline-flex items-center gap-1.5 rounded-full bg-[#1d1d1f] px-3 py-1 font-medium text-white hover:bg-[#2c2c2e] transition-colors cursor-pointer"
            >
              <Play className="h-3 w-3" />
              <span>Judge Demo</span>
            </button>
          </nav>
        </div>
      </header>

      <main className="mx-auto w-full max-w-[1220px] flex-1 px-4 sm:px-8 py-8 space-y-6">
        {loading ? (
          <div className="apple-surface rounded-[22px] p-12 flex items-center justify-center gap-2.5 text-[#6e6e73] text-[13.5px]">
            <Loader2 className="h-4 w-4 animate-spin text-[#0071e3]" />
            <span>Loading reproducible benchmark artifacts…</span>
          </div>
        ) : error || !data || !bench ? (
          <div className="apple-surface rounded-[22px] p-8 text-[13.5px] text-[#b91c1c]">
            {error || "Benchmark results unavailable."}
          </div>
        ) : (
          <>
            {/* Scope & Honesty Header */}
            <section className="apple-surface rounded-[24px] p-6 sm:p-8 space-y-4">
              <div className="flex flex-wrap items-center gap-2 text-[11.5px] font-medium">
                <span className="rounded-full bg-[#0071e3]/10 px-2.5 py-0.5 text-[#005bb5]">
                  Reproducible Evaluation Artifact
                </span>
                <span className="rounded-full bg-black/[0.05] px-2.5 py-0.5 text-[#424245]">
                  Dataset: {bench.dataset}
                </span>
                {data.manifest?.seed !== undefined && (
                  <span className="rounded-full bg-black/[0.05] px-2.5 py-0.5 text-[#424245]">
                    Seed: {data.manifest.seed}
                  </span>
                )}
              </div>

              <h1 className="text-[26px] sm:text-[32px] font-semibold tracking-[-0.03em] text-[#1d1d1f]">
                {data.evaluation_scope.title}
              </h1>

              <div className="rounded-2xl border border-[#ff9500]/25 bg-[#ff9500]/[0.06] p-4 flex items-start gap-3 text-[12.5px] text-[#7c2d12]">
                <AlertTriangle className="h-4 w-4 shrink-0 mt-0.5 text-[#d97706]" />
                <div>
                  <strong className="font-semibold">Explicit Evaluation Scope: </strong>
                  {data.evaluation_scope.description}
                </div>
              </div>

              {/* Hero Metrics */}
              <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 pt-1">
                <div className="rounded-2xl bg-[#f5f5f7] p-4">
                  <div className="text-[11.5px] text-[#6e6e73]">Deterministic Accuracy</div>
                  <div className="text-[26px] font-bold tracking-[-0.03em] text-[#15803d] tabular-nums mt-1">
                    {bench.overall_accuracy_pct}%
                  </div>
                  <div className="text-[12px] text-[#424245] tabular-nums">
                    {bench.total_passed} / {bench.total_cases} passed ({bench.failure_count} failure)
                  </div>
                </div>

                <div className="rounded-2xl bg-[#f5f5f7] p-4">
                  <div className="text-[11.5px] text-[#6e6e73]">Numeric Tampering Guard</div>
                  <div className="text-[26px] font-bold tracking-[-0.03em] text-[#0071e3] tabular-nums mt-1">
                    {bench.by_task.tampered_number?.passed ?? 0}/
                    {bench.by_task.tampered_number?.total ?? 0}
                  </div>
                  <div className="text-[12px] text-[#424245]">
                    vs {bench.naive_tamper_baseline.caught}/{bench.naive_tamper_baseline.total} naive
                    fuzzy match ({bench.naive_tamper_baseline.avg_raw_rapidfuzz_score}% avg sim)
                  </div>
                </div>

                <div className="rounded-2xl bg-[#f5f5f7] p-4">
                  <div className="text-[11.5px] text-[#6e6e73]">Public Corpus Coverage</div>
                  <div className="text-[26px] font-bold tracking-[-0.03em] text-[#1d1d1f] tabular-nums mt-1">
                    {bench.documents} docs
                  </div>
                  <div className="text-[12px] text-[#424245] tabular-nums">
                    {data.manifest?.total_pages ? `${data.manifest.total_pages} pages · ` : ""}5 public domains
                  </div>
                </div>

                <div className="rounded-2xl bg-[#f5f5f7] p-4">
                  <div className="text-[11.5px] text-[#6e6e73]">Deterministic Latency</div>
                  <div className="text-[26px] font-bold tracking-[-0.03em] text-[#1d1d1f] tabular-nums mt-1">
                    {bench.ms_per_case} ms
                  </div>
                  <div className="text-[12px] text-[#424245] tabular-nums">
                    per case ({bench.elapsed_ms} ms total)
                  </div>
                </div>
              </div>
            </section>

            {/* Task & Source Breakdown Tables */}
            <section className="grid grid-cols-1 lg:grid-cols-2 gap-5">
              <div className="apple-surface rounded-[22px] p-6 space-y-3">
                <h2 className="text-[15.5px] font-semibold text-[#1d1d1f] flex items-center gap-2">
                  <BarChart3 className="h-4 w-4 text-[#0071e3]" />
                  <span>Results by Verification Task</span>
                </h2>
                <div className="divide-y divide-black/[0.06] text-[13px]">
                  {Object.entries(bench.by_task).map(([key, bucket]) => (
                    <div key={key} className="py-2.5 flex items-center justify-between gap-3">
                      <span className="text-[#1d1d1f] font-medium">
                        {TASK_LABELS[key] || key}
                      </span>
                      <span className="font-mono text-[12px] tabular-nums text-[#424245]">
                        {bucket.passed}/{bucket.total} ({pct(bucket.passed, bucket.total)})
                      </span>
                    </div>
                  ))}
                </div>
              </div>

              <div className="apple-surface rounded-[22px] p-6 space-y-3">
                <h2 className="text-[15.5px] font-semibold text-[#1d1d1f] flex items-center gap-2">
                  <CheckCircle2 className="h-4 w-4 text-[#34c759]" />
                  <span>Results by Public Document Domain</span>
                </h2>
                <div className="divide-y divide-black/[0.06] text-[13px]">
                  {Object.entries(bench.by_source).map(([key, bucket]) => (
                    <div key={key} className="py-2.5 flex items-center justify-between gap-3">
                      <span className="text-[#1d1d1f] font-medium">
                        {SOURCE_LABELS[key] || key}
                      </span>
                      <span className="font-mono text-[12px] tabular-nums text-[#424245]">
                        {bucket.passed}/{bucket.total} ({pct(bucket.passed, bucket.total)})
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            </section>

            {/* Transparent Failure Analysis */}
            {bench.sample_failures.length > 0 && (
              <section className="apple-surface rounded-[22px] p-6 space-y-3">
                <h2 className="text-[15.5px] font-semibold text-[#1d1d1f]">
                  Documented Failure Cases ({bench.failure_count} of {bench.total_cases})
                </h2>
                <p className="text-[12.5px] text-[#6e6e73]">
                  We report failures openly instead of filtering them out.
                </p>
                {bench.sample_failures.map((f) => (
                  <div
                    key={f.case_id}
                    className="rounded-2xl border border-black/[0.08] bg-[#f5f5f7] p-4 text-[12.5px] space-y-1"
                  >
                    <div className="font-mono text-[12px] font-semibold text-[#1d1d1f]">
                      {f.case_id} · {f.task_type} ({f.source})
                    </div>
                    <div className="text-[#6e6e73]">
                      Expected kept: <code>{String(f.expected_kept)}</code> · Actual kept:{" "}
                      <code>{String(f.got_kept)}</code>
                    </div>
                    {f.quote && (
                      <p className="text-[#424245] italic pt-1">&ldquo;{f.quote}&rdquo;</p>
                    )}
                  </div>
                ))}
              </section>
            )}

            {/* End-to-End Live Verification & Reproduction Commands */}
            <section className="grid grid-cols-1 lg:grid-cols-2 gap-5">
              <div className="apple-surface rounded-[22px] p-6 space-y-3">
                <h2 className="text-[15.5px] font-semibold text-[#1d1d1f] flex items-center gap-2">
                  <Terminal className="h-4 w-4 text-[#1d1d1f]" />
                  <span>Reproduce Locally</span>
                </h2>
                <p className="text-[12.5px] text-[#6e6e73]">
                  Run the deterministic benchmark or execute a genuine live Nebius Token Factory end-to-end
                  smoke test:
                </p>
                <div className="space-y-2">
                  {data.evaluation_scope.reproduce_commands.map((cmd) => (
                    <pre
                      key={cmd}
                      className="rounded-xl bg-[#1d1d1f] text-[#f5f5f7] px-3.5 py-2.5 text-[12px] font-mono overflow-x-auto"
                    >
                      {cmd}
                    </pre>
                  ))}
                </div>
              </div>

              {/* Privacy-Preserving Aggregate Usage Metrics */}
              <div className="apple-surface rounded-[22px] p-6 space-y-3">
                <h2 className="text-[15.5px] font-semibold text-[#1d1d1f] flex items-center gap-2">
                  <Users className="h-4 w-4 text-[#0071e3]" />
                  <span>Privacy-Preserving Usage Metrics</span>
                </h2>
                <p className="text-[12px] text-[#6e6e73]">
                  Aggregate counters only (<code>GET /api/metrics</code>). Zero document content, summaries,
                  raw cookies/IPs, or API keys are ever logged or transmitted.
                </p>
                {metrics?.enabled ? (
                  <div className="grid grid-cols-2 sm:grid-cols-3 gap-2.5 text-[12px]">
                    <div className="rounded-xl bg-[#f5f5f7] p-3">
                      <div className="text-[#6e6e73]">Unique visitors</div>
                      <div className="text-[17px] font-bold tabular-nums text-[#1d1d1f]">
                        {metrics.unique_visitors.toLocaleString()}
                      </div>
                    </div>
                    <div className="rounded-xl bg-[#f5f5f7] p-3">
                      <div className="text-[#6e6e73]">Returning visitors</div>
                      <div className="text-[17px] font-bold tabular-nums text-[#1d1d1f]">
                        {metrics.returning_visitors.toLocaleString()}
                      </div>
                    </div>
                    <div className="rounded-xl bg-[#f5f5f7] p-3">
                      <div className="text-[#6e6e73]">Audits completed</div>
                      <div className="text-[17px] font-bold tabular-nums text-[#1d1d1f]">
                        {metrics.audits_completed.toLocaleString()}
                      </div>
                    </div>
                    <div className="rounded-xl bg-[#f5f5f7] p-3">
                      <div className="text-[#6e6e73]">Live / Demo audits</div>
                      <div className="text-[15px] font-semibold tabular-nums text-[#1d1d1f]">
                        {metrics.live_audits_completed} / {metrics.demo_audits_completed}
                      </div>
                    </div>
                    <div className="rounded-xl bg-[#f5f5f7] p-3">
                      <div className="text-[#6e6e73]">Nebius / Re-audits</div>
                      <div className="text-[15px] font-semibold tabular-nums text-[#1d1d1f]">
                        {metrics.nebius_audits_completed} / {metrics.reaudits_completed}
                      </div>
                    </div>
                    <div className="rounded-xl bg-[#f5f5f7] p-3">
                      <div className="text-[#6e6e73]">Returning auditors</div>
                      <div className="text-[15px] font-semibold tabular-nums text-[#1d1d1f]">
                        {metrics.returning_auditors} / {metrics.unique_auditors}
                      </div>
                    </div>
                  </div>
                ) : (
                  <div className="rounded-xl bg-[#f5f5f7] p-4 text-[12.5px] text-[#6e6e73]">
                    Usage metrics are disabled on this server (e.g. Offline Privacy Mode).
                  </div>
                )}
              </div>
            </section>
          </>
        )}
      </main>
    </div>
  );
}
