import type {
  AuditResponse,
  HealthResponse,
  RunAuditParams,
  SamplePackMetadata,
} from "./types";

const API_BASE = (import.meta.env.VITE_API_BASE_URL as string | undefined)?.replace(/\/$/, "") ?? "";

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

export async function fetchHealth(): Promise<HealthResponse> {
  const res = await fetch(`${API_BASE}/api/health`);
  if (!res.ok) {
    throw await parseErrorResponse(res);
  }
  return (await res.json()) as HealthResponse;
}

export async function fetchSamples(): Promise<SamplePackMetadata[]> {
  const res = await fetch(`${API_BASE}/api/samples`);
  if (!res.ok) {
    throw await parseErrorResponse(res);
  }
  const data = (await res.json()) as { samples: SamplePackMetadata[] };
  return data.samples;
}

export async function runAudit(params: RunAuditParams): Promise<AuditResponse> {
  const form = new FormData();
  if (params.file) {
    form.append("file", params.file);
  }
  if (params.sampleId) {
    form.append("sample_id", params.sampleId);
  }
  if (params.summaryText && params.summaryText.trim()) {
    form.append("summary_text", params.summaryText.trim());
  }
  form.append(
    "auto_generate_summary",
    params.autoGenerateSummary ? "true" : "false"
  );

  const res = await fetch(`${API_BASE}/api/audit`, {
    method: "POST",
    body: form,
  });
  if (!res.ok) {
    throw await parseErrorResponse(res);
  }
  return (await res.json()) as AuditResponse;
}

export interface PageImagePayload {
  objectUrl: string;
  highlightApplied: boolean;
  highlightMethod: string;
  highlightRects: number;
}

export interface PageHighlightTarget {
  kind: "claim" | "omission";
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
      : `?claim_id=${encodeURIComponent(target.id)}`
    : "";
  const url = `${API_BASE}/api/audit/${encodeURIComponent(auditId)}/page/${pageNum}${query}`;
  const res = await fetch(url, { signal });
  if (!res.ok) {
    throw await parseErrorResponse(res);
  }
  const blob = await res.blob();
  const objectUrl = URL.createObjectURL(blob);
  const highlightApplied = res.headers.get("X-Highlight-Applied") === "true";
  const highlightMethod = res.headers.get("X-Highlight-Method") ?? "none";
  const highlightRects = Number(res.headers.get("X-Highlight-Rects") ?? "0") || 0;
  return {
    objectUrl,
    highlightApplied,
    highlightMethod,
    highlightRects,
  };
}
