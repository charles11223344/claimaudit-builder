export type Verdict =
  | "SUPPORTED"
  | "PARTIAL"
  | "CONTRADICTED"
  | "UNSUPPORTED"
  | "OPINION";

export type ClaimType =
  | "numeric"
  | "factual"
  | "causal"
  | "policy"
  | "date"
  | "opinion";

export type VerdictFilter = "ALL" | Verdict;

export interface NumericDiff {
  has_numeric: boolean;
  claimed_numbers: string[];
  source_numbers: string[];
  claimed_value: string | null;
  source_value: string | null;
  discrepancy_detected: boolean;
  summary: string | null;
}

export interface AuditedClaim {
  id: string;
  claim_text: string;
  claim_type: ClaimType;
  verdict: Verdict;
  claimed_value: string | null;
  source_value: string | null;
  page_number: number | null;
  evidence_quote: string | null;
  citation_verified: boolean;
  unverified_citation: boolean;
  reanchored_from_page: number | null;
  match_confidence: number;
  explanation: string;
  highlight_image_url: string | null;
  source_snippet: string | null;
  numeric_diff: NumericDiff | null;
}

export interface ClaimCounts {
  supported: number;
  partial: number;
  contradicted: number;
  unsupported: number;
  opinion: number;
  total_verifiable: number;
}

export interface AuditResponse {
  audit_id: string;
  document_title: string;
  page_count: number;
  trust_score: number;
  formula_note: string;
  counts: ClaimCounts;
  claims: AuditedClaim[];
  summary_text: string | null;
  generated_summary: boolean;
  model_used: string | null;
  scanned_pdf_warning: boolean;
}

export interface SamplePackMetadata {
  sample_id: string;
  title: string;
  category: string;
  description: string;
  document_title: string;
  filename: string;
  page_count: number;
  summary_text: string;
  highlights_preview: string[];
}

export interface HealthResponse {
  status: string;
  model: string;
  mock_llm: boolean;
  limits: {
    max_file_mb: number;
    max_pages: number;
    max_claims: number;
  };
}

export interface RunAuditParams {
  file?: File | null;
  sampleId?: string | null;
  summaryText?: string;
  autoGenerateSummary?: boolean;
}
