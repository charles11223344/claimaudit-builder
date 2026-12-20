export type AuditLens = "general" | "legal" | "financial" | "research";

export type Verdict =
  | "SUPPORTED"
  | "PARTIAL"
  | "CONTRADICTED"
  | "UNSUPPORTED"
  | "NEEDS_REVIEW"
  | "OPINION";

export type ClaimType =
  | "numeric"
  | "factual"
  | "causal"
  | "policy"
  | "date"
  | "opinion";

export type VerdictFilter = "ALL" | Verdict | "OMISSIONS";

export type OmissionCategory =
  | "fee_penalty"
  | "termination_lockin"
  | "legal_restriction"
  | "financial_risk"
  | "methodology_limitation"
  | "material_term";

export type OmissionSeverity = "HIGH" | "MEDIUM";

export interface VerifiedOmission {
  id: string;
  title: string;
  category: OmissionCategory;
  severity: OmissionSeverity;
  omitted_detail: string;
  key_value: string | null;
  page_number: number;
  evidence_quote: string;
  citation_verified: boolean;
  reanchored_from_page: number | null;
  match_confidence: number;
  why_it_matters: string;
  highlight_image_url: string;
  source_snippet: string | null;
}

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
  needs_review: number;
  opinion: number;
  total_verifiable: number;
}

export interface InferenceMetadata {
  mode: "live" | "mock";
  provider: string;
  configured_provider?: string | null;
  model: string;
  fallback_used: boolean;
  fallback_provider?: string | null;
  fallback_reason?: string | null;
  latency_ms: number;
  llm_latency_ms: number;
  llm_calls: number;
  byok_used: boolean;
}

export interface AuditResponse {
  audit_id: string;
  document_title: string;
  page_count: number;
  trust_score: number;
  formula_note: string;
  counts: ClaimCounts;
  claims: AuditedClaim[];
  omissions: VerifiedOmission[];
  summary_text: string | null;
  generated_summary: boolean;
  model_used: string | null;
  inference?: InferenceMetadata | null;
  scanned_pdf_warning: boolean;
  ocr_used?: boolean;
  vision_ocr_used?: boolean;
  lens?: AuditLens | string;
  source_page_range?: string | null;
  original_page_count?: number | null;
}

export interface AskCitation {
  id: string;
  page_number: number;
  evidence_quote: string;
  match_confidence: number;
  reanchored_from_page: number | null;
  highlight_image_url: string;
  source_snippet: string | null;
}

export interface AskDocumentResponse {
  audit_id: string;
  question: string;
  answer: string;
  found_in_document: boolean;
  citations: AskCitation[];
  unverified_dropped: number;
  mode: string;
  inference?: InferenceMetadata | null;
}

export type DiffChangeType = "numeric_change" | "modified" | "added" | "removed";

export interface DocumentDiffChange {
  id: string;
  title: string;
  change_type: DiffChangeType;
  severity: OmissionSeverity;
  v1_value: string | null;
  v2_value: string | null;
  v1_page: number | null;
  v2_page: number | null;
  v1_quote: string | null;
  v2_quote: string | null;
  v1_verified: boolean;
  v2_verified: boolean;
  v1_highlight_url: string | null;
  v2_highlight_url: string | null;
  impact: string;
}

export interface DocumentCompareResponse {
  compare_id: string;
  v1_title: string;
  v2_title: string;
  v1_page_count: number;
  v2_page_count: number;
  summary: string;
  high_risk_count: number;
  numeric_change_count: number;
  added_count: number;
  removed_count: number;
  modified_count: number;
  changes: DocumentDiffChange[];
  model_used: string | null;
  inference?: InferenceMetadata | null;
}

export interface CorrectedSummaryResponse {
  audit_id: string;
  corrected_summary: string;
  changes_applied: string[];
  contradictions_fixed: number;
  unsupported_removed: number;
  omissions_added: number;
  verified_claims_used: number;
  mode: string;
  inference?: InferenceMetadata | null;
}

export interface ByokConfig {
  apiKey: string;
  baseUrl?: string;
  model?: string;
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

export interface HealthQuota {
  enabled: boolean;
  per_visitor_limit: number;
  used_today: number;
  remaining_today: number;
  global_exhausted: boolean;
  owner_unlocked?: boolean;
  access_code_configured?: boolean;
  upgrade_url?: string | null;
}

export interface HealthAgentInfo {
  protocol: string;
  registered: boolean;
  address?: string | null;
  agentverse_url?: string | null;
  asione_url?: string | null;
}

export interface HealthResponse {
  status: string;
  model: string;
  provider?: string;
  mock_llm: boolean;
  ocr_available?: boolean;
  byok_supported?: boolean;
  fallback_configured?: boolean;
  fallback_provider?: string | null;
  nebius_configured?: boolean;
  nebius_model?: string | null;
  nebius_base_url?: string | null;
  offline_privacy_mode?: boolean;
  shipmas_opt_in_enabled?: boolean;
  url_fetch_enabled?: boolean;
  agent?: HealthAgentInfo | null;
  limits: {
    max_file_mb: number;
    max_pages: number;
    max_claims: number;
  };
  quota?: HealthQuota | null;
}

export interface AdoptionMetricsResponse {
  enabled: boolean;
  persistent: boolean;
  backend: string;
  unique_visitors: number;
  returning_visitors: number;
  total_views: number;
  today_visitors: number;
  today_views: number;
  audits_completed: number;
  live_audits_completed: number;
  demo_audits_completed: number;
  nebius_audits_completed: number;
  reaudits_completed: number;
  unique_auditors: number;
  returning_auditors: number;
  funnel_sample_clicked?: number;
  funnel_evidence_opened?: number;
  funnel_custom_audit_started?: number;
  funnel_unique_sample_clickers?: number;
  funnel_unique_evidence_openers?: number;
  funnel_unique_custom_auditors?: number;
}

export interface BenchmarkBucket {
  passed: number;
  total: number;
}

export interface BenchmarkFailureCase {
  case_id: string;
  task_type: string;
  source: string;
  expected_kept?: boolean;
  got_kept?: boolean;
  key_value?: string | null;
  quote?: string;
}

export interface BenchmarkApiResponse {
  evaluation_scope: {
    kind: string;
    title: string;
    description: string;
    reproduce_commands: string[];
    contains_user_uploads: boolean;
  };
  deterministic_benchmark: {
    dataset: string;
    documents: number;
    total_cases: number;
    total_passed: number;
    overall_accuracy_pct: number;
    elapsed_ms: number;
    ms_per_case: number;
    naive_tamper_baseline: {
      caught: number;
      total: number;
      avg_raw_rapidfuzz_score: number;
    };
    by_task: Record<string, BenchmarkBucket>;
    by_source: Record<string, BenchmarkBucket>;
    failure_count: number;
    sample_failures: BenchmarkFailureCase[];
  };
  manifest?: {
    generated_at?: string;
    seed?: number;
    documents_count?: number;
    total_pages?: number;
    cases_count?: number;
    cases_by_source?: Record<string, number>;
    cases_by_task?: Record<string, number>;
    cases_by_split?: Record<string, number>;
  } | null;
}

export interface VisitorStatsResponse {
  enabled: boolean;
  unique_visitors: number;
  total_views: number;
  today_visitors: number;
  today_views: number;
  persistent: boolean;
  backend: string;
  counted: boolean;
}

export type InferenceProviderOption = "default" | "nebius" | "mock";

export interface RunAuditParams {
  file?: File | null;
  files?: File[] | null;
  sampleId?: string | null;
  sourceUrl?: string | null;
  sourceText?: string | null;
  sourceTitle?: string | null;
  pageRange?: string | null;
  summaryText?: string;
  autoGenerateSummary?: boolean;
  lens?: AuditLens;
  provider?: InferenceProviderOption | null;
  forceLive?: boolean;
  byok?: ByokConfig | null;
}

export type FeedbackItemType = "claim" | "omission";

export type FeedbackVote = "up" | "down";

export type FeedbackReason =
  | "correct"
  | "wrong_verdict"
  | "wrong_page"
  | "numbers_misread"
  | "not_omitted"
  | "not_important"
  | "other";

export interface FeedbackSubmission {
  itemId: string;
  itemType: FeedbackItemType;
  vote: FeedbackVote;
  reason?: FeedbackReason;
  expectedVerdict?: Verdict;
}

export interface FeedbackRecordState {
  vote: FeedbackVote;
  reason?: FeedbackReason;
  expectedVerdict?: Verdict;
}

export interface FeedbackResponse {
  accepted: boolean;
  duplicate: boolean;
  event_id: string | null;
}

export interface SummaryBattleEntry {
  label: string;
  audit: AuditResponse;
}

export interface SummaryBattleResponse {
  battle_id: string;
  document_title: string;
  page_count: number;
  source_page_range?: string | null;
  original_page_count?: number | null;
  lens: string;
  winner: "A" | "B" | "TIE";
  score_gap: number;
  verdict_reason: string;
  entry_a: SummaryBattleEntry;
  entry_b: SummaryBattleEntry;
}

export interface RunBattleParams {
  file?: File | null;
  sampleId?: string | null;
  sourceText?: string | null;
  pageRange?: string | null;
  lens?: AuditLens;
  labelA?: string;
  summaryA?: string;
  labelB?: string;
  summaryB?: string;
  sampleBattle?: boolean;
  provider?: InferenceProviderOption | null;
  forceLive?: boolean;
  byok?: ByokConfig | null;
}

export interface RunCompareParams {
  fileV1?: File | null;
  fileV2?: File | null;
  v1PageRange?: string | null;
  v2PageRange?: string | null;
  sampleCompare?: boolean;
  provider?: InferenceProviderOption | null;
  forceLive?: boolean;
  byok?: ByokConfig | null;
}

export interface ShareReportRequest {
  ttl_days?: number;
  include_evidence_images?: boolean;
  corrected_summary?: string | null;
}

export interface ShareReportResponse {
  share_id: string;
  share_path: string;
  share_url: string;
  revoke_token: string;
  created_at: string;
  expires_at: string;
  include_evidence_images: boolean;
  evidence_image_count: number;
  storage_backend: string;
}

export interface PublicReportResponse {
  share_id: string;
  created_at: string;
  expires_at: string;
  include_evidence_images: boolean;
  evidence_image_count: number;
  corrected_summary?: string | null;
  audit: AuditResponse;
}

export interface SearchAuditCandidate {
  title: string;
  url: string;
  source_kind: string;
  search_provider: string;
  snippet: string;
  filing_date?: string | null;
  form_type?: string | null;
}

export interface SearchAuditResponse {
  query: string;
  resolved_url: string;
  resolved_title: string;
  source_kind: string;
  search_provider: string;
  extracted_claim: string | null;
  focus_query: string;
  alternatives: SearchAuditCandidate[];
  audit: AuditResponse;
}
