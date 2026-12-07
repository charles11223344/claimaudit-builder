"""ClaimAudit Python SDK — deterministic quote, numeric, and omission verification for AI agents.

Zero LLM API key required for deterministic verification:

    import claimaudit

    doc, pdf_bytes = claimaudit.load_document("lease.pdf", page_range="1-10")
    anchor = claimaudit.verify_quote(doc, "Base monthly rent is $1,350", claimed_page=2)
    print(anchor.verified, anchor.matched_page, anchor.reanchored)
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any, Iterable, Optional, Union

from backend.app.doc_converters import (
    docx_to_pdf_bytes,
    is_docx_filename,
    plain_text_to_pdf_bytes,
)
from backend.app.pdf_engine import (
    PDFValidationError,
    export_annotated_pdf,
    extract_pdf,
    images_to_pdf_bytes,
    is_supported_image_filename,
    slice_pdf_pages,
)
from backend.app.schemas import (
    AuditResponse,
    ClaimType,
    ExtractedDocument,
    NumericDiff,
    OmissionCategory,
    OmissionSeverity,
    QuoteAnchorResult,
    RawLLMOmission,
    RawLLMVerification,
    Verdict,
    VerifiedOmission,
)
from backend.app.verifier import (
    build_audit_response,
    build_numeric_diff,
    verify_claim_proposal,
    verify_omission_proposals,
    verify_quote_against_document,
)

__version__ = "0.6.0"


def _coerce_verdict(value: Any) -> Verdict:
    if isinstance(value, Verdict):
        return value
    cleaned = str(value or "SUPPORTED").strip().upper()
    try:
        return Verdict(cleaned)
    except ValueError:
        return Verdict.UNSUPPORTED


def load_document(
    source: Union[str, Path, bytes],
    *,
    filename: Optional[str] = None,
    page_range: Optional[str] = None,
    max_pages: int = 30,
    max_file_mb: int = 30,
) -> tuple[ExtractedDocument, bytes]:
    """Load and parse a PDF, .docx, image, or plain-text file into (ExtractedDocument, pdf_bytes)."""
    max_bytes = max(1, max_file_mb) * 1024 * 1024
    fallback_title: Optional[str] = None

    if isinstance(source, (str, Path)):
        path = Path(source).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f"Document not found: {path}")
        if path.stat().st_size > max_bytes:
            raise PDFValidationError(f"File exceeds maximum allowed size of {max_file_mb} MB.")
        raw_bytes = path.read_bytes()
        name = filename or path.name
        fallback_title = path.stem.replace("_", " ").strip() or path.name
    else:
        raw_bytes = bytes(source)
        name = filename or "document.pdf"
        if len(raw_bytes) > max_bytes:
            raise PDFValidationError(f"File exceeds maximum allowed size of {max_file_mb} MB.")

    lower = name.lower()
    if is_docx_filename(lower):
        pdf_bytes, fallback_title = docx_to_pdf_bytes(raw_bytes, fallback_title=fallback_title)
    elif is_supported_image_filename(lower):
        pdf_bytes = images_to_pdf_bytes([raw_bytes], max_pages=max_pages)
    elif lower.endswith((".txt", ".md")):
        text = raw_bytes.decode("utf-8", errors="replace")
        pdf_bytes, fallback_title = plain_text_to_pdf_bytes(
            text, title=fallback_title, max_pages=max_pages
        )
    else:
        pdf_bytes = raw_bytes

    pdf_bytes, _, _ = slice_pdf_pages(
        pdf_bytes,
        page_range=page_range,
        max_pages=max_pages,
        max_file_bytes=max_bytes,
    )
    document = extract_pdf(
        pdf_bytes=pdf_bytes,
        fallback_title=fallback_title,
        max_file_bytes=max_bytes,
        max_pages=max_pages,
    )
    return document, pdf_bytes


def verify_quote(
    document: ExtractedDocument,
    quote: str,
    *,
    claimed_page: Optional[int] = None,
    threshold: float = 85.0,
) -> QuoteAnchorResult:
    """Deterministically verify a quote (>= threshold fuzzy + strict numeric integrity)."""
    return verify_quote_against_document(
        quote=quote,
        claimed_page=claimed_page,
        document=document,
        threshold=threshold,
    )


def verify_claims(
    document: ExtractedDocument,
    claims: Iterable[Union[RawLLMVerification, dict[str, Any]]],
    *,
    omissions: Optional[Iterable[Union[RawLLMOmission, dict[str, Any]]]] = None,
    summary_text: Optional[str] = None,
    lens: str = "general",
    threshold: float = 85.0,
    audit_id: Optional[str] = None,
) -> AuditResponse:
    """Deterministically verify a batch of proposed claims (and optional omissions)."""
    proposals: list[RawLLMVerification] = []
    for idx, item in enumerate(claims, start=1):
        if isinstance(item, RawLLMVerification):
            proposals.append(item)
            continue
        proposals.append(
            RawLLMVerification(
                id=str(item.get("id") or f"c{idx}"),
                claim_text=str(item.get("claim_text") or "").strip(),
                claim_type=ClaimType.coerce(item.get("claim_type")),
                verdict=_coerce_verdict(item.get("verdict")),
                claimed_value=item.get("claimed_value"),
                source_value=item.get("source_value"),
                page_number=item.get("page_number"),
                evidence_quote=item.get("evidence_quote"),
                explanation=str(item.get("explanation") or "").strip(),
            )
        )

    om_proposals: list[RawLLMOmission] = []
    if omissions:
        for idx, item in enumerate(omissions, start=1):
            if isinstance(item, RawLLMOmission):
                om_proposals.append(item)
                continue
            om_proposals.append(
                RawLLMOmission(
                    id=str(item.get("id") or f"o{idx}"),
                    title=str(item.get("title") or f"Omission {idx}").strip(),
                    category=OmissionCategory.coerce(item.get("category")),
                    severity=OmissionSeverity.coerce(item.get("severity")),
                    omitted_detail=str(item.get("omitted_detail") or item.get("title") or "").strip(),
                    key_value=item.get("key_value"),
                    page_number=item.get("page_number"),
                    evidence_quote=item.get("evidence_quote"),
                    why_it_matters=str(item.get("why_it_matters") or "").strip(),
                )
            )

    return build_audit_response(
        audit_id=audit_id or f"sdk-{uuid.uuid4().hex[:12]}",
        document=document,
        proposals=proposals,
        omission_proposals=om_proposals or None,
        summary_text=summary_text,
        model_used="deterministic-sdk",
        threshold=threshold,
        lens=lens,
    )


def verify_omissions(
    document: ExtractedDocument,
    omissions: Iterable[Union[RawLLMOmission, dict[str, Any]]],
    *,
    summary_text: str = "",
    threshold: float = 85.0,
    audit_id: Optional[str] = None,
) -> list[VerifiedOmission]:
    """Verify proposed omitted risk clauses against the document and suppress false alarms."""
    proposals: list[RawLLMOmission] = []
    for idx, item in enumerate(omissions, start=1):
        if isinstance(item, RawLLMOmission):
            proposals.append(item)
            continue
        proposals.append(
            RawLLMOmission(
                id=str(item.get("id") or f"o{idx}"),
                title=str(item.get("title") or f"Omission {idx}").strip(),
                category=OmissionCategory.coerce(item.get("category")),
                severity=OmissionSeverity.coerce(item.get("severity")),
                omitted_detail=str(item.get("omitted_detail") or item.get("title") or "").strip(),
                key_value=item.get("key_value"),
                page_number=item.get("page_number"),
                evidence_quote=item.get("evidence_quote"),
                why_it_matters=str(item.get("why_it_matters") or "").strip(),
            )
        )
    return verify_omission_proposals(
        proposals=proposals,
        document=document,
        summary_text=summary_text,
        audit_id=audit_id or f"sdk-{uuid.uuid4().hex[:12]}",
        threshold=threshold,
    )


def compare_numbers(
    claim_text: str,
    source_text: str,
    *,
    claim_type: ClaimType = ClaimType.NUMERIC,
) -> NumericDiff:
    """Deterministically compare numeric expressions ($, %, N=, p=, dates, durations)."""
    return build_numeric_diff(
        claim_text=claim_text,
        evidence_quote=source_text,
        claim_type=claim_type,
    )


def export_annotated_pdf_file(
    pdf_bytes: bytes,
    audit: AuditResponse,
    output_path: Union[str, Path],
) -> Path:
    """Write the original PDF with Trust Score cover page + native highlight/comment annotations."""
    out = Path(output_path).expanduser().resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(export_annotated_pdf(pdf_bytes, audit))
    return out


__all__ = [
    "__version__",
    "AuditResponse",
    "ClaimType",
    "ExtractedDocument",
    "NumericDiff",
    "OmissionCategory",
    "OmissionSeverity",
    "PDFValidationError",
    "QuoteAnchorResult",
    "RawLLMOmission",
    "RawLLMVerification",
    "Verdict",
    "VerifiedOmission",
    "compare_numbers",
    "export_annotated_pdf",
    "export_annotated_pdf_file",
    "load_document",
    "verify_claim_proposal",
    "verify_claims",
    "verify_omissions",
    "verify_quote",
]
