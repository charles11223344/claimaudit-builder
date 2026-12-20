"""Strict Pydantic v2 data contracts for ClaimAudit."""

from __future__ import annotations

from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


TRUST_SCORE_FORMULA_NOTE = (
    "(Supported + 0.5*Partial - 0.5*Contradicted) / Resolved Verifiable Claims"
)


class AuditLens(str, Enum):
    """Domain-specific auditing focus guiding claim checks and omission scanning."""

    GENERAL = "general"
    LEGAL = "legal"
    FINANCIAL = "financial"
    RESEARCH = "research"

    @classmethod
    def coerce(cls, value: str | None) -> "AuditLens":
        if not value:
            return cls.GENERAL
        lowered = value.strip().lower().replace("-", "_").replace(" ", "_")
        mapping = {
            "general": cls.GENERAL,
            "default": cls.GENERAL,
            "legal": cls.LEGAL,
            "lease": cls.LEGAL,
            "legal_lease": cls.LEGAL,
            "contract": cls.LEGAL,
            "financial": cls.FINANCIAL,
            "finance": cls.FINANCIAL,
            "earnings": cls.FINANCIAL,
            "research": cls.RESEARCH,
            "academic": cls.RESEARCH,
            "clinical": cls.RESEARCH,
            "paper": cls.RESEARCH,
        }
        return mapping.get(lowered, cls.GENERAL)


class Verdict(str, Enum):
    """Canonical verification verdict for an atomic claim."""

    SUPPORTED = "SUPPORTED"
    PARTIAL = "PARTIAL"
    CONTRADICTED = "CONTRADICTED"
    UNSUPPORTED = "UNSUPPORTED"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    OPINION = "OPINION"


class ClaimType(str, Enum):
    """Category of an extracted claim."""

    NUMERIC = "numeric"
    FACTUAL = "factual"
    CAUSAL = "causal"
    POLICY = "policy"
    DATE = "date"
    OPINION = "opinion"

    @classmethod
    def coerce(cls, value: str | None) -> "ClaimType":
        if not value:
            return cls.FACTUAL
        lowered = value.strip().lower()
        mapping = {
            "numeric": cls.NUMERIC,
            "number": cls.NUMERIC,
            "quantitative": cls.NUMERIC,
            "financial": cls.NUMERIC,
            "statistical": cls.NUMERIC,
            "factual": cls.FACTUAL,
            "fact": cls.FACTUAL,
            "causal": cls.CAUSAL,
            "policy": cls.POLICY,
            "legal": cls.POLICY,
            "clause": cls.POLICY,
            "date": cls.DATE,
            "temporal": cls.DATE,
            "opinion": cls.OPINION,
            "subjective": cls.OPINION,
            "filler": cls.OPINION,
        }
        return mapping.get(lowered, cls.FACTUAL)


class ExtractedTable(BaseModel):
    """Structured table extracted from a PDF page via PyMuPDF."""

    page_number: int = Field(..., ge=1)
    table_index: int = Field(..., ge=0)
    headers: list[str] = Field(default_factory=list)
    rows: list[list[str]] = Field(default_factory=list)
    markdown: str = ""
    bbox: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)


class ExtractedPage(BaseModel):
    """Extracted text, structured tables, and geometry for a single PDF page."""

    page_number: int = Field(..., ge=1)
    text: str = ""
    tables: list[ExtractedTable] = Field(default_factory=list)
    combined_text: str = ""
    width: float = 0.0
    height: float = 0.0
    char_count: int = 0
    has_extractable_text: bool = True
    ocr_applied: bool = False


class ExtractedDocument(BaseModel):
    """Full parsed representation of an uploaded or sample PDF."""

    title: str
    page_count: int = Field(..., ge=1)
    pages: list[ExtractedPage] = Field(default_factory=list)
    total_chars: int = 0
    is_scanned_warning: bool = False
    ocr_used: bool = False
    vision_ocr_used: bool = False


class NumericDiff(BaseModel):
    """Transparent comparison between claimed and source numeric expressions."""

    has_numeric: bool = False
    claimed_numbers: list[str] = Field(default_factory=list)
    source_numbers: list[str] = Field(default_factory=list)
    claimed_value: Optional[str] = None
    source_value: Optional[str] = None
    discrepancy_detected: bool = False
    summary: Optional[str] = None


class QuoteAnchorResult(BaseModel):
    """Outcome of deterministic quote verification and cross-page re-anchoring."""

    verified: bool = False
    matched_page: Optional[int] = None
    original_page: Optional[int] = None
    reanchored: bool = False
    match_confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    matched_text: Optional[str] = None
    source_snippet: Optional[str] = None
    method: str = "none"


class RawDecomposedClaim(BaseModel):
    """Atomic claim decomposed from the input summary prior to verification."""

    id: str
    claim_text: str
    claim_type: ClaimType = ClaimType.FACTUAL
    claimed_value: Optional[str] = None


class RawLLMVerification(BaseModel):
    """Unverified LLM verdict proposal before deterministic quote/numeric checks."""

    id: str
    claim_text: str
    claim_type: ClaimType = ClaimType.FACTUAL
    verdict: Verdict
    claimed_value: Optional[str] = None
    source_value: Optional[str] = None
    page_number: Optional[int] = None
    evidence_quote: Optional[str] = None
    explanation: str = ""


class AuditedClaim(BaseModel):
    """Final verified claim entry returned in AuditResponse."""

    id: str
    claim_text: str
    claim_type: ClaimType
    verdict: Verdict
    claimed_value: Optional[str] = None
    source_value: Optional[str] = None
    page_number: Optional[int] = None
    evidence_quote: Optional[str] = None
    citation_verified: bool = False
    unverified_citation: bool = False
    reanchored_from_page: Optional[int] = None
    match_confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    explanation: str
    highlight_image_url: Optional[str] = None
    source_snippet: Optional[str] = None
    numeric_diff: Optional[NumericDiff] = None


class OmissionCategory(str, Enum):
    """Category of a material clause omitted from the summary."""

    FEE_PENALTY = "fee_penalty"
    TERMINATION_LOCKIN = "termination_lockin"
    LEGAL_RESTRICTION = "legal_restriction"
    FINANCIAL_RISK = "financial_risk"
    METHODOLOGY_LIMITATION = "methodology_limitation"
    MATERIAL_TERM = "material_term"

    @classmethod
    def coerce(cls, value: str | None) -> "OmissionCategory":
        if not value:
            return cls.MATERIAL_TERM
        lowered = value.strip().lower().replace("-", "_").replace(" ", "_")
        mapping = {
            "fee_penalty": cls.FEE_PENALTY,
            "fee": cls.FEE_PENALTY,
            "penalty": cls.FEE_PENALTY,
            "late_fee": cls.FEE_PENALTY,
            "termination_lockin": cls.TERMINATION_LOCKIN,
            "termination": cls.TERMINATION_LOCKIN,
            "buyout": cls.TERMINATION_LOCKIN,
            "lockin": cls.TERMINATION_LOCKIN,
            "legal_restriction": cls.LEGAL_RESTRICTION,
            "legal": cls.LEGAL_RESTRICTION,
            "restriction": cls.LEGAL_RESTRICTION,
            "policy": cls.LEGAL_RESTRICTION,
            "financial_risk": cls.FINANCIAL_RISK,
            "financial": cls.FINANCIAL_RISK,
            "risk": cls.FINANCIAL_RISK,
            "debt": cls.FINANCIAL_RISK,
            "methodology_limitation": cls.METHODOLOGY_LIMITATION,
            "limitation": cls.METHODOLOGY_LIMITATION,
            "methodology": cls.METHODOLOGY_LIMITATION,
            "statistical": cls.METHODOLOGY_LIMITATION,
            "material_term": cls.MATERIAL_TERM,
        }
        return mapping.get(lowered, cls.MATERIAL_TERM)


class OmissionSeverity(str, Enum):
    """Risk severity of an omitted material clause."""

    HIGH = "HIGH"
    MEDIUM = "MEDIUM"

    @classmethod
    def coerce(cls, value: str | None) -> "OmissionSeverity":
        if not value:
            return cls.MEDIUM
        upper = value.strip().upper()
        if upper in ("HIGH", "CRITICAL", "SEVERE"):
            return cls.HIGH
        return cls.MEDIUM


class RawLLMOmission(BaseModel):
    """Unverified LLM proposal for a material clause omitted from the summary."""

    id: str
    title: str
    category: OmissionCategory = OmissionCategory.MATERIAL_TERM
    severity: OmissionSeverity = OmissionSeverity.MEDIUM
    omitted_detail: str
    key_value: Optional[str] = None
    page_number: Optional[int] = None
    evidence_quote: Optional[str] = None
    why_it_matters: str = ""


class VerifiedOmission(BaseModel):
    """Deterministically verified material clause omitted from the audited summary."""

    id: str
    title: str
    category: OmissionCategory
    severity: OmissionSeverity
    omitted_detail: str
    key_value: Optional[str] = None
    page_number: int = Field(..., ge=1)
    evidence_quote: str
    citation_verified: bool = True
    reanchored_from_page: Optional[int] = None
    match_confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    why_it_matters: str
    highlight_image_url: str
    source_snippet: Optional[str] = None


class ClaimCounts(BaseModel):
    """Exact verdict breakdown used to compute the deterministic Trust Score."""

    supported: int = 0
    partial: int = 0
    contradicted: int = 0
    unsupported: int = 0
    needs_review: int = 0
    opinion: int = 0
    total_verifiable: int = 0


class InferenceMetadata(BaseModel):
    """Per-audit inference provenance, fallback status, and measured latency (never leaks keys)."""

    mode: Literal["live", "mock"] = "live"
    provider: str = "unknown"
    configured_provider: Optional[str] = None
    model: str = ""
    fallback_used: bool = False
    fallback_provider: Optional[str] = None
    fallback_reason: Optional[str] = None
    latency_ms: float = 0.0
    llm_latency_ms: float = 0.0
    llm_calls: int = 0
    byok_used: bool = False


class AuditResponse(BaseModel):
    """Strict top-level API response contract for POST /api/audit."""

    audit_id: str
    document_title: str
    page_count: int
    trust_score: int = Field(..., ge=0, le=100)
    formula_note: str = TRUST_SCORE_FORMULA_NOTE
    counts: ClaimCounts
    claims: list[AuditedClaim]
    omissions: list[VerifiedOmission] = Field(default_factory=list)
    summary_text: Optional[str] = None
    generated_summary: bool = False
    model_used: Optional[str] = None
    inference: Optional[InferenceMetadata] = None
    scanned_pdf_warning: bool = False
    ocr_used: bool = False
    vision_ocr_used: bool = False
    lens: str = "general"
    source_page_range: Optional[str] = None
    original_page_count: Optional[int] = None


class AskCitation(BaseModel):
    """Verified verbatim citation supporting an Ask & Verify document answer."""

    id: str
    page_number: int = Field(..., ge=1)
    evidence_quote: str
    match_confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    reanchored_from_page: Optional[int] = None
    highlight_image_url: str
    source_snippet: Optional[str] = None


class AskDocumentRequest(BaseModel):
    """User question asked against an already-audited cached document."""

    question: str = Field(..., min_length=2, max_length=600)
    provider: Optional[str] = None
    force_live: bool = False


class AskDocumentResponse(BaseModel):
    """Grounded Q&A answer where every citation passed deterministic Python verification."""

    audit_id: str
    question: str
    answer: str
    found_in_document: bool = True
    citations: list[AskCitation] = Field(default_factory=list)
    unverified_dropped: int = 0
    mode: str = "live"
    inference: Optional[InferenceMetadata] = None


class DocumentDiffChange(BaseModel):
    """A verified change detected between Document v1 and Document v2."""

    id: str
    title: str
    change_type: str = "modified"  # numeric_change | modified | added | removed
    severity: OmissionSeverity = OmissionSeverity.MEDIUM
    v1_value: Optional[str] = None
    v2_value: Optional[str] = None
    v1_page: Optional[int] = None
    v2_page: Optional[int] = None
    v1_quote: Optional[str] = None
    v2_quote: Optional[str] = None
    v1_verified: bool = False
    v2_verified: bool = False
    v1_highlight_url: Optional[str] = None
    v2_highlight_url: Optional[str] = None
    impact: str


class DocumentCompareResponse(BaseModel):
    """Side-by-side verified comparison of two document versions (v1 vs v2)."""

    compare_id: str
    v1_title: str
    v2_title: str
    v1_page_count: int
    v2_page_count: int
    summary: str
    high_risk_count: int = 0
    numeric_change_count: int = 0
    added_count: int = 0
    removed_count: int = 0
    modified_count: int = 0
    changes: list[DocumentDiffChange] = Field(default_factory=list)
    model_used: Optional[str] = None
    inference: Optional[InferenceMetadata] = None


class ReauditSummaryRequest(BaseModel):
    """Re-audit an edited or rewritten summary against the same cached source document."""

    summary_text: str = Field(..., min_length=10, max_length=20000)
    lens: Optional[str] = None
    provider: Optional[str] = None
    force_live: bool = False


class CorrectedSummaryResponse(BaseModel):
    """Verified safe-rewrite summary generated from audited claims and omissions."""

    audit_id: str
    corrected_summary: str
    changes_applied: list[str] = Field(default_factory=list)
    contradictions_fixed: int = 0
    unsupported_removed: int = 0
    omissions_added: int = 0
    verified_claims_used: int = 0
    mode: str = "deterministic"
    inference: Optional[InferenceMetadata] = None


class FeedbackItemType(str, Enum):
    """Which audited finding a feedback label refers to."""

    CLAIM = "claim"
    OMISSION = "omission"


class FeedbackVote(str, Enum):
    """Thumbs up (finding is correct) or thumbs down (finding is wrong)."""

    UP = "up"
    DOWN = "down"


class FeedbackReason(str, Enum):
    """Fixed, text-free reason codes so no free-form user content is ever stored."""

    CORRECT = "correct"
    WRONG_VERDICT = "wrong_verdict"
    WRONG_PAGE = "wrong_page"
    NUMBERS_MISREAD = "numbers_misread"
    NOT_OMITTED = "not_omitted"
    NOT_IMPORTANT = "not_important"
    OTHER = "other"


class FeedbackClient(str, Enum):
    """Surface that submitted the feedback label."""

    WEB = "web"
    EXTENSION = "extension"


class FeedbackRequest(BaseModel):
    """Anonymous 👍/👎 label on one audited claim or omission (no free text accepted)."""

    model_config = ConfigDict(extra="forbid")

    item_id: str = Field(..., min_length=1, max_length=32, pattern=r"^[A-Za-z0-9_\-]+$")
    item_type: FeedbackItemType
    vote: FeedbackVote
    reason: Optional[FeedbackReason] = None
    expected_verdict: Optional[Verdict] = None
    client: FeedbackClient = FeedbackClient.WEB


class FeedbackResponse(BaseModel):
    """Acknowledgement for a recorded anonymous feedback label."""

    accepted: bool = True
    duplicate: bool = False
    event_id: Optional[str] = None


class SummaryBattleEntry(BaseModel):
    """One AI summary contestant evaluated deterministically against the same source doc."""

    label: str
    audit: AuditResponse


class SummaryBattleResponse(BaseModel):
    """Head-to-head anti-hallucination comparison of two summaries on the same source document."""

    battle_id: str
    document_title: str
    page_count: int
    source_page_range: Optional[str] = None
    original_page_count: Optional[int] = None
    lens: str = "general"
    winner: str  # "A" | "B" | "TIE"
    score_gap: int = 0
    verdict_reason: str
    entry_a: SummaryBattleEntry
    entry_b: SummaryBattleEntry


class SamplePackMetadata(BaseModel):
    """Metadata for one-click synthetic demo packs."""

    sample_id: str
    title: str
    category: str
    description: str
    document_title: str
    filename: str
    page_count: int
    summary_text: str
    highlights_preview: list[str] = Field(default_factory=list)


class ShareReportRequest(BaseModel):
    """Opt-in request to publish a read-only shareable audit report snapshot."""

    ttl_days: int = Field(default=7, ge=1, le=30)
    include_evidence_images: bool = Field(default=True)
    corrected_summary: Optional[str] = Field(default=None, max_length=12000)


class ShareReportResponse(BaseModel):
    """Metadata returned when a user publishes a read-only shareable report link."""

    share_id: str
    share_path: str
    share_url: str
    revoke_token: str
    created_at: str
    expires_at: str
    include_evidence_images: bool
    evidence_image_count: int = 0
    storage_backend: str = "file"


class PublicReportResponse(BaseModel):
    """Read-only public audit report snapshot returned by GET /api/reports/{share_id}."""

    share_id: str
    created_at: str
    expires_at: str
    include_evidence_images: bool
    evidence_image_count: int = 0
    corrected_summary: Optional[str] = None
    audit: AuditResponse


class AgentChatHistoryTurn(BaseModel):
    """Sanitized single turn of chat history for the Fetch.ai conversational router."""

    role: Literal["user", "assistant"]
    content: str = Field(..., min_length=1, max_length=1200)


class AgentChatRequest(BaseModel):
    """Natural-language message routed via the ClaimAudit Fetch.ai conversational agent."""

    message: str = Field(..., min_length=1, max_length=24_000)
    has_active_audit: bool = False
    document_title: Optional[str] = Field(default=None, max_length=240)
    trust_score: Optional[int] = Field(default=None, ge=0, le=100)
    has_rewritten_summary: bool = False
    recent_history: list[AgentChatHistoryTurn] = Field(default_factory=list, max_length=6)
    provider: Optional[str] = None
    force_live: bool = False


class AgentChatRouteResponse(BaseModel):
    """AI intent routing decision or direct conversational answer for ASI:One chat."""

    action: Literal[
        "reply",
        "search_audit",
        "audit_demo",
        "audit_url",
        "audit_text",
        "ask",
        "rewrite",
        "reaudit",
        "compare_demo",
        "compare_urls",
        "compare_text",
        "reset",
    ]
    reply_markdown: str = ""
    sample_id: Optional[str] = None
    source_url: Optional[str] = None
    source_text: Optional[str] = None
    summary_text: Optional[str] = None
    question: Optional[str] = None
    search_query: Optional[str] = None
    source_hint: Optional[str] = None
    lens: str = "general"
    v1_url: Optional[str] = None
    v2_url: Optional[str] = None
    v1_text: Optional[str] = None
    v2_text: Optional[str] = None
    mode: str = "live"


class SearchAuditPlan(BaseModel):
    """Structured search + verification plan decomposed from a natural-language query."""

    source_hint: Literal["sec_edgar", "arxiv", "web", "auto"] = "auto"
    company_or_topic: str = ""
    preferred_forms: list[str] = Field(default_factory=lambda: ["10-Q", "10-K", "20-F", "8-K"])
    search_query: str = ""
    focus_query: str = ""
    claim_to_verify: Optional[str] = None
    lens: str = "general"


class SearchAuditCandidate(BaseModel):
    """Public document candidate returned from SEC EDGAR, arXiv, or Keenable Search."""

    title: str
    url: str
    source_kind: str
    search_provider: str
    snippet: str = ""
    filing_date: Optional[str] = None
    form_type: Optional[str] = None


class SearchAuditRequest(BaseModel):
    """Natural-language query asking ClaimAudit to search a public source and verify a claim."""

    query: str = Field(..., min_length=3, max_length=2000)
    lens: Optional[str] = None
    provider: Optional[str] = None
    force_live: bool = False


class SearchAuditResponse(BaseModel):
    """Full audit result paired with provenance of the searched authoritative source."""

    query: str
    resolved_url: str
    resolved_title: str
    source_kind: str
    search_provider: str
    extracted_claim: Optional[str] = None
    focus_query: str = ""
    alternatives: list[SearchAuditCandidate] = Field(default_factory=list)
    audit: AuditResponse
