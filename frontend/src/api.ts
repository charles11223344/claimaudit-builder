import type {
  AdoptionMetricsResponse,
  AskDocumentResponse,
  AuditedClaim,
  AuditLens,
  AuditResponse,
  BenchmarkApiResponse,
  ByokConfig,
  CorrectedSummaryResponse,
  DocumentCompareResponse,
  FeedbackResponse,
  FeedbackSubmission,
  HealthResponse,
  InferenceProviderOption,
  PublicReportResponse,
  RunAuditParams,
  RunBattleParams,
  RunCompareParams,
  SamplePackMetadata,
  SearchAuditResponse,
  ShareReportRequest,
  ShareReportResponse,
  SummaryBattleResponse,
  VerifiedOmission,
  VisitorStatsResponse,
} from "./types";

const API_BASE =
  (import.meta.env.VITE_API_BASE_URL as string | undefined)?.replace(/\/$/, "") ?? "";

const ACCESS_CODE_STORAGE_KEY = "claimaudit_access_code_v1";
const VISIT_SESSION_STORAGE_KEY = "claimaudit_visit_counted_v1";
let visitStatsInFlight: Promise<VisitorStatsResponse> | null = null;

export function getStoredAccessCode(): string | null {
  try {
    const val = window.sessionStorage.getItem(ACCESS_CODE_STORAGE_KEY);
    if (val && val.trim()) return val.trim();
    // Migrate away from legacy persistent localStorage if present
    const legacy = window.localStorage.getItem(ACCESS_CODE_STORAGE_KEY);
    if (legacy && legacy.trim()) {
      window.sessionStorage.setItem(ACCESS_CODE_STORAGE_KEY, legacy.trim());
      window.localStorage.removeItem(ACCESS_CODE_STORAGE_KEY);
      return legacy.trim();
    }
    return null;
  } catch {
    return null;
  }
}

export function setStoredAccessCode(code: string): void {
  try {
    const cleaned = code.trim();
    window.localStorage.removeItem(ACCESS_CODE_STORAGE_KEY);
    if (cleaned) {
      window.sessionStorage.setItem(ACCESS_CODE_STORAGE_KEY, cleaned);
    } else {
      window.sessionStorage.removeItem(ACCESS_CODE_STORAGE_KEY);
    }
  } catch {
    // ignore private mode storage restrictions
  }
}

export function clearStoredAccessCode(): void {
  try {
    window.sessionStorage.removeItem(ACCESS_CODE_STORAGE_KEY);
    window.localStorage.removeItem(ACCESS_CODE_STORAGE_KEY);
  } catch {
    // ignore
  }
}

export class ApiError extends Error {
  status: number;
  detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

function buildRequestHeaders(
  byok?: ByokConfig | null,
  explicitAccessCode?: string | null
): Record<string, string> {
  const headers: Record<string, string> = {};
  if (byok?.apiKey && byok.apiKey.trim()) {
    headers["X-LLM-API-Key"] = byok.apiKey.trim();
    if (byok.baseUrl && byok.baseUrl.trim()) {
      headers["X-LLM-Base-Url"] = byok.baseUrl.trim();
    }
    if (byok.model && byok.model.trim()) {
      headers["X-LLM-Model"] = byok.model.trim();
    }
  }
  const code =
    explicitAccessCode !== undefined
      ? (explicitAccessCode || "").trim()
      : (getStoredAccessCode() || "").trim();
  if (code) {
    headers["X-Access-Code"] = code;
  }
  return headers;
}

function buildAuditFormData(params: RunAuditParams): FormData {
  const form = new FormData();
  if (params.files && params.files.length > 0) {
    for (const f of params.files) {
      form.append("files", f);
    }
  } else if (params.file) {
    form.append("file", params.file);
  }
  if (params.sampleId) form.append("sample_id", params.sampleId);
  if (params.sourceUrl && params.sourceUrl.trim()) {
    form.append("source_url", params.sourceUrl.trim());
  }
  if (params.sourceText && params.sourceText.trim()) {
    form.append("source_text", params.sourceText.trim());
  }
  if (params.sourceTitle && params.sourceTitle.trim()) {
    form.append("source_title", params.sourceTitle.trim());
  }
  if (params.pageRange && params.pageRange.trim()) {
    form.append("page_range", params.pageRange.trim());
  }
  if (params.summaryText && params.summaryText.trim()) {
    form.append("summary_text", params.summaryText.trim());
  }
  if (params.lens && params.lens !== "general") {
    form.append("lens", params.lens);
  }
  if (params.provider && params.provider !== "default") {
    form.append("provider", params.provider);
  }
  if (params.forceLive) {
    form.append("force_live", "true");
  }
  form.append(
    "auto_generate_summary",
    params.autoGenerateSummary ? "true" : "false"
  );
  return form;
}

async function parseErrorResponse(res: Response): Promise<ApiError> {
  let detail = `Request failed with status ${res.status}.`;
  try {
    const body = (await res.json()) as { detail?: string | { msg?: string }[] };
    if (typeof body.detail === "string" && body.detail.trim()) {
      detail = body.detail;
    } else if (Array.isArray(body.detail) && body.detail.length > 0) {
      detail = body.detail.map((item) => item.msg ?? JSON.stringify(item)).join("; ");
    }
  } catch {
    try {
      const text = await res.text();
      if (text.trim()) detail = text.slice(0, 300);
    } catch {
      // ignore
    }
  }
  return new ApiError(res.status, detail);
}

export async function fetchHealth(
  explicitAccessCode?: string | null
): Promise<HealthResponse> {
  const res = await fetch(`${API_BASE}/api/health`, {
    headers: buildRequestHeaders(null, explicitAccessCode),
  });
  if (!res.ok) throw await parseErrorResponse(res);
  return (await res.json()) as HealthResponse;
}

export async function fetchSamples(): Promise<SamplePackMetadata[]> {
  const res = await fetch(`${API_BASE}/api/samples`);
  if (!res.ok) throw await parseErrorResponse(res);
  const data = (await res.json()) as { samples: SamplePackMetadata[] };
  return data.samples;
}

export async function fetchBenchmarks(): Promise<BenchmarkApiResponse> {
  const res = await fetch(`${API_BASE}/api/benchmarks`);
  if (!res.ok) throw await parseErrorResponse(res);
  return (await res.json()) as BenchmarkApiResponse;
}

export async function fetchAdoptionMetrics(): Promise<AdoptionMetricsResponse> {
  const res = await fetch(`${API_BASE}/api/metrics`);
  if (!res.ok) throw await parseErrorResponse(res);
  return (await res.json()) as AdoptionMetricsResponse;
}

export type FunnelEventType =
  | "sample_clicked"
  | "evidence_opened"
  | "custom_audit_started";

export function trackFunnelEvent(event: FunnelEventType): void {
  try {
    void fetch(`${API_BASE}/api/funnel`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ event }),
      keepalive: true,
    }).catch(() => {
      // Never interrupt user workflows if analytics ping fails
    });
  } catch {
    // ignore
  }
}

export async function trackVisitOnce(): Promise<VisitorStatsResponse> {
  if (visitStatsInFlight) return visitStatsInFlight;

  let alreadyCounted = false;
  try {
    alreadyCounted =
      window.sessionStorage.getItem(VISIT_SESSION_STORAGE_KEY) === "1";
  } catch {
    alreadyCounted = false;
  }

  visitStatsInFlight = (async () => {
    const res = await fetch(`${API_BASE}/api/visits`, {
      method: alreadyCounted ? "GET" : "POST",
    });
    if (!res.ok) throw await parseErrorResponse(res);
    let data = (await res.json()) as VisitorStatsResponse;

    // If the server restarted (ephemeral memory counter reset to 0) while this tab stayed open,
    // re-record the active tab once instead of showing an impossible "0 visitors · 0 views".
    if (alreadyCounted && data.enabled && data.total_views === 0) {
      const postRes = await fetch(`${API_BASE}/api/visits`, { method: "POST" });
      if (postRes.ok) {
        data = (await postRes.json()) as VisitorStatsResponse;
      }
    }

    if (data.enabled) {
      try {
        window.sessionStorage.setItem(VISIT_SESSION_STORAGE_KEY, "1");
      } catch {
        // ignore private-mode sessionStorage restrictions
      }
    }
    return data;
  })();

  try {
    return await visitStatsInFlight;
  } finally {
    visitStatsInFlight = null;
  }
}

export async function runAudit(params: RunAuditParams): Promise<AuditResponse> {
  const res = await fetch(`${API_BASE}/api/audit`, {
    method: "POST",
    headers: buildRequestHeaders(params.byok),
    body: buildAuditFormData(params),
  });
  if (!res.ok) throw await parseErrorResponse(res);
  return (await res.json()) as AuditResponse;
}

export interface StreamAuditCallbacks {
  onProgress?: (percent: number, message: string) => void;
  onClaim?: (claim: AuditedClaim, completed: number, total: number) => void;
  onOmissions?: (omissions: VerifiedOmission[]) => void;
}

export async function runAuditStream(
  params: RunAuditParams,
  callbacks: StreamAuditCallbacks = {}
): Promise<AuditResponse> {
  const res = await fetch(`${API_BASE}/api/audit/stream`, {
    method: "POST",
    headers: buildRequestHeaders(params.byok),
    body: buildAuditFormData(params),
  });
  if (!res.ok) throw await parseErrorResponse(res);
  if (!res.body) {
    // Fallback if browser doesn't expose ReadableStream
    return runAudit(params);
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let finalAudit: AuditResponse | null = null;

  const processBlock = (block: string) => {
    const lines = block.split(/\r?\n/);
    let eventName = "message";
    const dataLines: string[] = [];
    for (const line of lines) {
      if (line.startsWith("event:")) {
        eventName = line.slice(6).trim();
      } else if (line.startsWith("data:")) {
        dataLines.push(line.slice(5).trim());
      }
    }
    if (dataLines.length === 0) return;

    const payload = JSON.parse(dataLines.join("\n")) as Record<string, unknown>;
    if (eventName === "stage") {
      callbacks.onProgress?.(
        Number(payload.percent ?? 0),
        String(payload.message ?? "Processing…")
      );
    } else if (eventName === "claim") {
      callbacks.onProgress?.(
        Number(payload.percent ?? 0),
        String(payload.message ?? "Verifying claims…")
      );
      if (payload.claim) {
        callbacks.onClaim?.(
          payload.claim as AuditedClaim,
          Number(payload.completed ?? 0),
          Number(payload.total ?? 0)
        );
      }
    } else if (eventName === "omissions") {
      callbacks.onProgress?.(
        Number(payload.percent ?? 95),
        String(payload.message ?? "Checking omitted risks…")
      );
      if (Array.isArray(payload.omissions)) {
        callbacks.onOmissions?.(payload.omissions as VerifiedOmission[]);
      }
    } else if (eventName === "complete") {
      callbacks.onProgress?.(100, "Audit complete");
      finalAudit = payload as unknown as AuditResponse;
    } else if (eventName === "error") {
      throw new ApiError(
        Number(payload.status ?? 500),
        String(payload.detail ?? "Audit stream failed.")
      );
    }
  };

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const blocks = buffer.split(/\r?\n\r?\n/);
    buffer = blocks.pop() ?? "";
    for (const block of blocks) {
      if (block.trim()) processBlock(block);
    }
  }

  if (buffer.trim()) {
    processBlock(buffer);
  }

  if (!finalAudit) {
    throw new ApiError(502, "Audit stream ended unexpectedly before completion.");
  }
  return finalAudit;
}

export async function requestCorrectedSummary(
  auditId: string,
  byok?: ByokConfig | null,
  options?: { provider?: InferenceProviderOption | null; forceLive?: boolean }
): Promise<CorrectedSummaryResponse> {
  const qs = new URLSearchParams();
  if (options?.provider && options.provider !== "default") {
    qs.set("provider", options.provider);
  }
  if (options?.forceLive) {
    qs.set("force_live", "true");
  }
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  const res = await fetch(
    `${API_BASE}/api/audit/${encodeURIComponent(auditId)}/rewrite${suffix}`,
    {
      method: "POST",
      headers: buildRequestHeaders(byok),
    }
  );
  if (!res.ok) throw await parseErrorResponse(res);
  return (await res.json()) as CorrectedSummaryResponse;
}

export async function downloadAnnotatedPdf(
  auditId: string,
  documentTitle: string
): Promise<void> {
  const res = await fetch(
    `${API_BASE}/api/audit/${encodeURIComponent(auditId)}/export/pdf`
  );
  if (!res.ok) throw await parseErrorResponse(res);
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const slug =
    documentTitle
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-+|-+$/g, "")
      .slice(0, 60) || "claimaudit-report";
  const a = document.createElement("a");
  a.href = url;
  a.download = `${slug}-audited.pdf`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export async function reauditSummary(
  auditId: string,
  summaryText: string,
  lens?: AuditLens | string | null,
  byok?: ByokConfig | null,
  options?: { provider?: InferenceProviderOption | null; forceLive?: boolean }
): Promise<AuditResponse> {
  const res = await fetch(
    `${API_BASE}/api/audit/${encodeURIComponent(auditId)}/reaudit`,
    {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...buildRequestHeaders(byok),
      },
      body: JSON.stringify({
        summary_text: summaryText,
        lens: lens || undefined,
        provider:
          options?.provider && options.provider !== "default"
            ? options.provider
            : undefined,
        force_live: options?.forceLive ? true : undefined,
      }),
    }
  );
  if (!res.ok) throw await parseErrorResponse(res);
  return (await res.json()) as AuditResponse;
}

export async function askDocument(
  auditId: string,
  question: string,
  byok?: ByokConfig | null
): Promise<AskDocumentResponse> {
  const res = await fetch(
    `${API_BASE}/api/audit/${encodeURIComponent(auditId)}/ask`,
    {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...buildRequestHeaders(byok),
      },
      body: JSON.stringify({ question }),
    }
  );
  if (!res.ok) throw await parseErrorResponse(res);
  return (await res.json()) as AskDocumentResponse;
}

export async function registerShipmasOptIn(): Promise<void> {
  const res = await fetch(`${API_BASE}/api/shipmas/opt-in`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ consent: true }),
  });
  if (!res.ok) throw await parseErrorResponse(res);
}

export async function submitAuditFeedback(
  auditId: string,
  feedback: FeedbackSubmission
): Promise<FeedbackResponse> {
  const res = await fetch(
    `${API_BASE}/api/audit/${encodeURIComponent(auditId)}/feedback`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        item_id: feedback.itemId,
        item_type: feedback.itemType,
        vote: feedback.vote,
        reason: feedback.reason,
        expected_verdict: feedback.expectedVerdict,
        client: "web",
      }),
    }
  );
  if (!res.ok) throw await parseErrorResponse(res);
  return (await res.json()) as FeedbackResponse;
}

export async function runSummaryBattle(
  params: RunBattleParams
): Promise<SummaryBattleResponse> {
  const form = new FormData();
  if (params.sampleBattle) {
    form.append("sample_battle", "true");
  } else {
    if (params.file) form.append("file", params.file);
    if (params.sampleId) form.append("sample_id", params.sampleId);
    if (params.sourceText && params.sourceText.trim()) {
      form.append("source_text", params.sourceText.trim());
    }
    if (params.pageRange && params.pageRange.trim()) {
      form.append("page_range", params.pageRange.trim());
    }
    if (params.lens && params.lens !== "general") {
      form.append("lens", params.lens);
    }
    if (params.labelA && params.labelA.trim()) form.append("label_a", params.labelA.trim());
    if (params.summaryA && params.summaryA.trim()) form.append("summary_a", params.summaryA.trim());
    if (params.labelB && params.labelB.trim()) form.append("label_b", params.labelB.trim());
    if (params.summaryB && params.summaryB.trim()) form.append("summary_b", params.summaryB.trim());
  }
  const res = await fetch(`${API_BASE}/api/battle`, {
    method: "POST",
    headers: buildRequestHeaders(params.byok),
    body: form,
  });
  if (!res.ok) throw await parseErrorResponse(res);
  return (await res.json()) as SummaryBattleResponse;
}

export async function runDocumentCompare(
  params: RunCompareParams
): Promise<DocumentCompareResponse> {
  const form = new FormData();
  if (params.sampleCompare) {
    form.append("sample_compare", "true");
  } else {
    if (params.fileV1) form.append("file_v1", params.fileV1);
    if (params.fileV2) form.append("file_v2", params.fileV2);
    if (params.v1PageRange && params.v1PageRange.trim()) {
      form.append("v1_page_range", params.v1PageRange.trim());
    }
    if (params.v2PageRange && params.v2PageRange.trim()) {
      form.append("v2_page_range", params.v2PageRange.trim());
    }
  }
  const res = await fetch(`${API_BASE}/api/compare`, {
    method: "POST",
    headers: buildRequestHeaders(params.byok),
    body: form,
  });
  if (!res.ok) throw await parseErrorResponse(res);
  return (await res.json()) as DocumentCompareResponse;
}

export async function downloadComparePdf(
  compareId: string,
  v1Title: string,
  v2Title: string
): Promise<void> {
  const res = await fetch(
    `${API_BASE}/api/compare/${encodeURIComponent(compareId)}/export/pdf`
  );
  if (!res.ok) throw await parseErrorResponse(res);
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const slug =
    `${v1Title}-vs-${v2Title}`
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-+|-+$/g, "")
      .slice(0, 60) || "claimaudit-diff";
  const a = document.createElement("a");
  a.href = url;
  a.download = `${slug}-diff.pdf`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export async function fetchComparePageImage(
  compareId: string,
  side: "v1" | "v2",
  pageNum: number,
  changeId?: string | null,
  signal?: AbortSignal
): Promise<PageImagePayload> {
  const query = changeId ? `?change_id=${encodeURIComponent(changeId)}` : "";
  const url = `${API_BASE}/api/compare/${encodeURIComponent(compareId)}/${side}/page/${pageNum}${query}`;
  const res = await fetch(url, { signal });
  if (!res.ok) throw await parseErrorResponse(res);
  const blob = await res.blob();
  return {
    objectUrl: URL.createObjectURL(blob),
    highlightApplied: res.headers.get("X-Highlight-Applied") === "true",
    highlightMethod: res.headers.get("X-Highlight-Method") ?? "none",
    highlightRects: Number(res.headers.get("X-Highlight-Rects") ?? "0") || 0,
  };
}

export interface PageImagePayload {
  objectUrl: string;
  highlightApplied: boolean;
  highlightMethod: string;
  highlightRects: number;
}

export interface PageHighlightTarget {
  kind: "claim" | "omission" | "citation";
  id: string;
}

export async function fetchPageImage(
  auditId: string,
  pageNum: number,
  target?: PageHighlightTarget | null,
  signal?: AbortSignal
): Promise<PageImagePayload> {
  const query = target
    ? target.kind === "omission"
      ? `?omission_id=${encodeURIComponent(target.id)}`
      : target.kind === "citation"
        ? `?citation_id=${encodeURIComponent(target.id)}`
        : `?claim_id=${encodeURIComponent(target.id)}`
    : "";
  const url = `${API_BASE}/api/audit/${encodeURIComponent(auditId)}/page/${pageNum}${query}`;
  const res = await fetch(url, { signal });
  if (!res.ok) throw await parseErrorResponse(res);
  const blob = await res.blob();
  const objectUrl = URL.createObjectURL(blob);
  return {
    objectUrl,
    highlightApplied: res.headers.get("X-Highlight-Applied") === "true",
    highlightMethod: res.headers.get("X-Highlight-Method") ?? "none",
    highlightRects: Number(res.headers.get("X-Highlight-Rects") ?? "0") || 0,
  };
}

export async function createShareableReport(
  auditId: string,
  payload: ShareReportRequest = {}
): Promise<ShareReportResponse> {
  const res = await fetch(
    `${API_BASE}/api/audit/${encodeURIComponent(auditId)}/share`,
    {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...buildRequestHeaders(null),
      },
      body: JSON.stringify({
        ttl_days: payload.ttl_days ?? 7,
        include_evidence_images: payload.include_evidence_images ?? true,
        corrected_summary: payload.corrected_summary ?? null,
      }),
    }
  );
  if (!res.ok) throw await parseErrorResponse(res);
  return (await res.json()) as ShareReportResponse;
}

export async function fetchPublicReport(
  shareId: string
): Promise<PublicReportResponse> {
  const res = await fetch(
    `${API_BASE}/api/reports/${encodeURIComponent(shareId)}`
  );
  if (!res.ok) throw await parseErrorResponse(res);
  return (await res.json()) as PublicReportResponse;
}

export async function revokePublicReport(
  shareId: string,
  revokeToken: string
): Promise<void> {
  const res = await fetch(
    `${API_BASE}/api/reports/${encodeURIComponent(shareId)}`,
    {
      method: "DELETE",
      headers: {
        "X-Revoke-Token": revokeToken,
      },
    }
  );
  if (!res.ok) throw await parseErrorResponse(res);
}

export function resolveApiAssetUrl(pathOrUrl: string | null | undefined): string | null {
  if (!pathOrUrl) return null;
  if (/^https?:\/\//i.test(pathOrUrl)) return pathOrUrl;
  return `${API_BASE}${pathOrUrl}`;
}

export async function runSearchAudit(
  query: string,
  byok?: ByokConfig | null
): Promise<SearchAuditResponse> {
  const res = await fetch(`${API_BASE}/api/search-audit`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...buildRequestHeaders(byok),
    },
    body: JSON.stringify({ query: query.trim() }),
  });
  if (!res.ok) throw await parseErrorResponse(res);
  return (await res.json()) as SearchAuditResponse;
}
