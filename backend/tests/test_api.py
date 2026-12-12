"""End-to-end FastAPI, retriever, cache, and LLM resilience tests."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
from types import SimpleNamespace
from typing import Any, cast

import fitz
import pytest
from fastapi.testclient import TestClient

from backend.app.config import settings
from backend.app.llm_client import LLMClient, LLMClientError, LLMConfigurationError
from backend.app.main import AuditCache, app, audit_cache, quota_tracker
from backend.app.quota import VISITOR_COOKIE_NAME
from backend.app.pdf_engine import extract_pdf
from backend.app.retriever import DocumentRetriever
from backend.app.samples import ensure_sample_pdfs, load_sample_pack
from backend.app.schemas import (
    AuditResponse,
    ClaimType,
    ClaimCounts,
    ExtractedDocument,
    ExtractedPage,
    RawDecomposedClaim,
    RawLLMVerification,
    Verdict,
)
from backend.app.verifier import compute_trust_score, verify_claim_proposal


@pytest.fixture(autouse=True)
def reset_runtime_state(monkeypatch):
    """Ensure clean cache, quota counters, and MOCK_LLM=true by default for API tests."""
    monkeypatch.setattr(audit_cache, "_shared_store", None)
    audit_cache.clear()
    quota_tracker.reset()
    monkeypatch.setattr(settings, "mock_llm", True)
    monkeypatch.setattr(settings, "llm_fallback_api_key", "")
    monkeypatch.setattr(settings, "owner_access_code", "")
    monkeypatch.setattr(settings, "access_codes", "")
    monkeypatch.setattr(settings, "upgrade_payment_url", "")
    monkeypatch.setattr(settings, "shipmas_tracking_enabled", False)
    monkeypatch.setattr(settings, "ms_ingest_key", "")
    yield
    audit_cache.clear()
    quota_tracker.reset()


@pytest.fixture(scope="module")
def client():
    ensure_sample_pdfs(force_rebuild=True)
    with TestClient(app) as c:
        yield c


def _make_custom_pdf(pages_spec: list[tuple[str, list[list[str]] | None]]) -> bytes:
    """Create a synthetic PDF in memory with optional bordered tables per page."""
    doc = fitz.open()
    for page_text, table_rows in pages_spec:
        page = doc.new_page(width=612, height=792)
        page.insert_textbox(fitz.Rect(50, 50, 562, 320), page_text, fontsize=11, fontname="helv")
        if table_rows:
            x_cols = [50, 250, 400, 550]
            y_top = 340
            row_h = 26
            for r_idx, row in enumerate(table_rows):
                y0 = y_top + r_idx * row_h
                y1 = y0 + row_h
                for c_idx in range(len(x_cols) - 1):
                    rect = fitz.Rect(x_cols[c_idx], y0, x_cols[c_idx + 1], y1)
                    page.draw_rect(rect, color=(0.5, 0.5, 0.5), width=0.8)
                    val = row[c_idx] if c_idx < len(row) else ""
                    page.insert_textbox(
                        fitz.Rect(rect.x0 + 4, rect.y0 + 4, rect.x1 - 4, rect.y1 - 2),
                        val,
                        fontsize=9.5,
                        fontname="helv",
                    )
    try:
        return doc.tobytes()
    finally:
        doc.close()


def _retriever_with_initial_top_three(document: ExtractedDocument):
    base_retriever = DocumentRetriever(document)

    class _StagedRetriever:
        def format_context_for_claim(self, claim_text: str, top_k: int = 3):
            if top_k == 3:
                return base_retriever.format_pages(document.pages[:3]), [
                    page.page_number for page in document.pages[:3]
                ]
            return base_retriever.format_context_for_claim(claim_text, top_k=top_k)

    return cast(DocumentRetriever, _StagedRetriever())


# ---------------------------------------------------------------------------
# Health, Samples & CORS
# ---------------------------------------------------------------------------


def test_health_endpoint_hides_api_key_and_exposes_model(client, monkeypatch):
    monkeypatch.setattr(settings, "llm_api_key", "sk-super-secret-value-12345")
    resp = client.get("/api/health", headers={"Origin": "http://localhost:5173"})

    assert resp.status_code == 200
    assert resp.headers.get("access-control-allow-origin") == "http://localhost:5173"
    data = resp.json()
    assert data["status"] == "ok"
    assert data["model"] == settings.llm_model
    assert data["limits"]["max_file_mb"] == 30
    assert data["limits"]["max_pages"] == 30
    assert data["limits"]["max_claims"] == 25
    assert "sk-super-secret" not in resp.text


def test_samples_endpoint_lists_three_synthetic_packs(client):
    resp = client.get("/api/samples")
    assert resp.status_code == 200
    data = resp.json()
    samples = data["samples"]
    assert len(samples) == 3
    ids = [s["sample_id"] for s in samples]
    assert ids == ["earnings_q3", "clinical_ml", "student_lease"]
    for sample in samples:
        assert len(sample["summary_text"]) > 100
        assert sample["page_count"] in (2, 3)


# ---------------------------------------------------------------------------
# POST /api/audit (Sample Packs & Multipart Upload) + Highlighted PNG Serving
# ---------------------------------------------------------------------------


def test_audit_earnings_sample_runs_real_verifier_and_renders_pngs(client):
    resp = client.post("/api/audit", data={"sample_id": "earnings_q3"})
    assert resp.status_code == 200
    payload = resp.json()
    parsed = AuditResponse.model_validate(payload)

    assert parsed.page_count == 3
    assert parsed.counts.supported >= 4
    assert parsed.counts.contradicted >= 2
    assert parsed.counts.unsupported >= 1
    assert parsed.counts.opinion >= 1
    assert parsed.trust_score == compute_trust_score(parsed.counts)
    assert len(parsed.omissions) >= 2
    assert any("$1.1 billion" in (o.key_value or "") for o in parsed.omissions)

    # Confirm real verifier.py cross-page re-anchoring fired on the $5.4B cash claim (p1 -> p3)
    reanchored = [c for c in parsed.claims if c.reanchored_from_page is not None]
    assert len(reanchored) >= 1
    cash_claim = reanchored[0]
    assert cash_claim.reanchored_from_page == 1
    assert cash_claim.page_number == 3
    assert cash_claim.citation_verified is True
    assert cash_claim.highlight_image_url == f"/api/audit/{parsed.audit_id}/page/3?claim_id={cash_claim.id}"

    # Confirm numeric diff surfaced on contradicted claims and NOT falsely flagged on supported claims
    supported_c1 = next(c for c in parsed.claims if "$4.2 billion" in c.claim_text and c.verdict == Verdict.SUPPORTED)
    assert supported_c1.numeric_diff is not None
    assert supported_c1.numeric_diff.discrepancy_detected is False

    contradicted = [c for c in parsed.claims if c.verdict == Verdict.CONTRADICTED]
    assert any("28%" in (c.claimed_value or "") and "18%" in (c.source_value or "") for c in contradicted)
    assert any("72.4%" in (c.claimed_value or "") and "64.2%" in (c.source_value or "") for c in contradicted)

    # Fetch highlighted PNGs for a contradicted table-row claim (Page 2) and re-anchored claim (Page 3)
    margin_claim = next(c for c in contradicted if "72.4%" in c.claim_text)
    assert margin_claim.highlight_image_url is not None
    png_resp = client.get(margin_claim.highlight_image_url)
    assert png_resp.status_code == 200
    assert png_resp.headers["content-type"] == "image/png"
    assert png_resp.content.startswith(b"\x89PNG\r\n\x1a\n")
    assert png_resp.headers.get("x-highlight-applied") == "true"
    assert int(png_resp.headers.get("x-highlight-rects", "0")) >= 1

    # Also verify omission PNG rendering on earnings pack ($1.1B debt omission on Page 3)
    debt_omission = next(o for o in parsed.omissions if "$1.1 billion" in (o.key_value or ""))
    debt_png = client.get(debt_omission.highlight_image_url)
    assert debt_png.status_code == 200
    assert debt_png.content.startswith(b"\x89PNG\r\n\x1a\n")
    assert debt_png.headers.get("x-highlight-applied") == "true"

    cash_png_resp = client.get(cash_claim.highlight_image_url)
    assert cash_png_resp.status_code == 200
    assert cash_png_resp.content.startswith(b"\x89PNG\r\n\x1a\n")
    assert cash_png_resp.headers.get("x-highlight-applied") == "true"


def test_audit_clinical_and_lease_samples_work_end_to_end(client):
    for sample_id in ("clinical_ml", "student_lease"):
        resp = client.post("/api/audit", data={"sample_id": sample_id})
        assert resp.status_code == 200
        parsed = AuditResponse.model_validate(resp.json())
        assert parsed.counts.supported >= 2
        assert parsed.counts.contradicted >= 2
        assert parsed.trust_score == compute_trust_score(parsed.counts)

        # Fetch at least one verified claim's highlighted PNG
        verified = next(c for c in parsed.claims if c.citation_verified and c.highlight_image_url)
        png_resp = client.get(verified.highlight_image_url)
        assert png_resp.status_code == 200
        assert png_resp.content.startswith(b"\x89PNG\r\n\x1a\n")

        # Confirm reverse omission detection surfaced verified omissions & renders violet PNG
        assert len(parsed.omissions) >= 2
        first_omission = parsed.omissions[0]
        assert first_omission.citation_verified is True
        omission_png = client.get(first_omission.highlight_image_url)
        assert omission_png.status_code == 200
        assert omission_png.headers["content-type"] == "image/png"
        assert omission_png.content.startswith(b"\x89PNG\r\n\x1a\n")
        assert omission_png.headers.get("x-highlight-applied") == "true"

        if sample_id == "student_lease":
            assert any("$2,700" in (o.key_value or "") for o in parsed.omissions)
            nsf = next(o for o in parsed.omissions if "$35 NSF" in (o.key_value or ""))
            assert nsf.reanchored_from_page == 1
            assert nsf.page_number == 2


def test_audit_multipart_pdf_upload_with_supported_contradicted_and_unsupported(client):
    custom_pdf = _make_custom_pdf(
        [
            (
                "Aurora Robotics Annual Reliability Memo.\n"
                "Total autonomous warehouse deliveries reached 14,500 units in 2026 across twelve hubs.\n"
                "Average battery replacement cost declined to $8.4 million during the fiscal year.",
                [
                    ["Metric", "2026 Actual", "Target"],
                    ["Battery Spend", "$8.4 million", "$9.0 million"],
                    ["Fleet Uptime", "99.4%", "99.0%"],
                ],
            ),
            (
                "Safety compliance audits were completed with zero OSHA recordable incidents in Q4 2026.\n"
                "Early contract termination incurs a mandatory $500,000 penalty and 90 days written notice.",
                None,
            ),
        ]
    )

    summary = (
        "Total autonomous warehouse deliveries reached 14,500 units in 2026 across twelve hubs. "
        "Average battery replacement cost surged to $19.2 million during the fiscal year. "
        "Aurora Robotics also acquired an orbital satellite constellation in Antarctica."
    )

    resp = client.post(
        "/api/audit",
        files={"file": ("aurora_memo.pdf", custom_pdf, "application/pdf")},
        data={"summary_text": summary},
    )
    assert resp.status_code == 200
    parsed = AuditResponse.model_validate(resp.json())

    assert parsed.page_count == 2
    assert parsed.counts.supported >= 1
    assert parsed.counts.contradicted >= 1
    assert parsed.counts.unsupported >= 1
    assert parsed.trust_score == compute_trust_score(parsed.counts)

    # Verify highlighted PNG renders cleanly for an uploaded PDF claim
    grounded = next(c for c in parsed.claims if c.citation_verified and c.highlight_image_url)
    png_resp = client.get(grounded.highlight_image_url)
    assert png_resp.status_code == 200
    assert png_resp.headers["content-type"] == "image/png"
    assert png_resp.content.startswith(b"\x89PNG\r\n\x1a\n")

    # Generic uploaded PDF must also detect the omitted $500,000 termination penalty!
    assert len(parsed.omissions) >= 1
    assert any("500,000" in o.evidence_quote for o in parsed.omissions)
    om_png = client.get(parsed.omissions[0].highlight_image_url)
    assert om_png.status_code == 200
    assert om_png.content.startswith(b"\x89PNG\r\n\x1a\n")
    assert om_png.headers.get("x-highlight-applied") == "true"


def test_audit_auto_generate_summary_mode(client):
    resp = client.post(
        "/api/audit",
        data={"sample_id": "earnings_q3", "auto_generate_summary": "true"},
    )
    assert resp.status_code == 200
    parsed = AuditResponse.model_validate(resp.json())
    assert parsed.generated_summary is True
    assert parsed.summary_text and len(parsed.summary_text) > 50
    assert len(parsed.claims) >= 3
    assert parsed.trust_score == compute_trust_score(parsed.counts)


# ---------------------------------------------------------------------------
# Validation & Error Handling (400 / 404 / 413 / 502 / 503)
# ---------------------------------------------------------------------------


def test_audit_error_handling_for_invalid_oversized_and_too_many_pages(client):
    # Neither file nor sample_id -> 400
    r_missing = client.post("/api/audit", data={"summary_text": "Some claim."})
    assert r_missing.status_code == 400

    # Unknown sample_id -> 404
    r_unknown = client.post("/api/audit", data={"sample_id": "does_not_exist"})
    assert r_unknown.status_code == 404

    # Invalid file extension -> 400
    r_ext = client.post(
        "/api/audit",
        files={"file": ("notes.txt", b"hello world", "text/plain")},
        data={"summary_text": "Hello."},
    )
    assert r_ext.status_code == 400

    # Invalid PDF magic bytes with .pdf extension -> 400
    r_corrupt = client.post(
        "/api/audit",
        files={"file": ("fake.pdf", b"not actually a pdf", "application/pdf")},
        data={"summary_text": "Hello."},
    )
    assert r_corrupt.status_code == 400

    # Missing summary_text with auto_generate_summary=false on upload -> 400
    _, lease_bytes = load_sample_pack("student_lease")
    r_nosum = client.post(
        "/api/audit",
        files={"file": ("lease.pdf", lease_bytes, "application/pdf")},
    )
    assert r_nosum.status_code == 400

    # Oversized payload (> 30 MB) -> 413
    oversized = b"%PDF-1.4\n" + (b"0" * (30 * 1024 * 1024 + 512))
    r_big = client.post(
        "/api/audit",
        files={"file": ("huge.pdf", oversized, "application/pdf")},
        data={"summary_text": "Check limit."},
    )
    assert r_big.status_code == 413
    assert "30 MB" in r_big.json()["detail"]

    # Too many pages (31 > MAX_PAGES=30) -> 400
    many_pages_pdf = _make_custom_pdf([(f"Synthetic page {i + 1}", None) for i in range(31)])
    r_pages = client.post(
        "/api/audit",
        files={"file": ("31pages.pdf", many_pages_pdf, "application/pdf")},
        data={"summary_text": "Synthetic page 1."},
    )
    assert r_pages.status_code == 400
    assert "30 pages" in r_pages.json()["detail"]


def test_page_endpoint_error_cases(client):
    # Unknown audit_id -> 404
    assert client.get("/api/audit/nonexistent-uuid/page/1").status_code == 404

    # Create valid audit, then test bad page_num (400) & bad claim_id (404)
    audit = client.post("/api/audit", data={"sample_id": "student_lease"}).json()
    aid = audit["audit_id"]
    assert client.get(f"/api/audit/{aid}/page/99").status_code == 400
    assert client.get(f"/api/audit/{aid}/page/1?claim_id=invalid_claim").status_code == 404
    assert client.get(f"/api/audit/{aid}/page/1?omission_id=invalid_omission").status_code == 404

    # Page render without claim_id still succeeds as clean PNG
    clean_png = client.get(f"/api/audit/{aid}/page/1")
    assert clean_png.status_code == 200
    assert clean_png.content.startswith(b"\x89PNG\r\n\x1a\n")
    assert clean_png.headers.get("x-highlight-applied") == "false"


# ---------------------------------------------------------------------------
# Table-Safe Retriever (<=5 full doc vs. >5 BM25 top-3)
# ---------------------------------------------------------------------------


def test_retriever_full_doc_under_5_pages_and_bm25_over_5_pages():
    # <= 5 pages: full document context with intact Markdown table
    _, earnings_bytes = load_sample_pack("earnings_q3")
    earnings_doc = extract_pdf(earnings_bytes)
    short_retriever = DocumentRetriever(earnings_doc, full_doc_page_limit=5)
    assert short_retriever.uses_bm25 is False
    ctx, pages = short_retriever.format_context_for_claim("Non-GAAP gross margin 64.2%")
    assert pages == [1, 2, 3]
    assert "| Financial Metric | Q3 2026 | Q3 2025 | YoY Change |" in ctx
    assert "| Non-GAAP Gross Margin | 64.2% | 62.8% | +140 bps |" in ctx

    # > 5 pages (8-page PDF): BM25 retrieves top 3 pages including page 7 with intact table
    eight_page_pdf = _make_custom_pdf(
        [
            ("Page 1: General corporate introduction and governance charter.", None),
            ("Page 2: Human resources benefits and vacation accrual overview.", None),
            ("Page 3: Office facilities and sustainability recycling targets.", None),
            ("Page 4: Marketing brand typography and press release templates.", None),
            ("Page 5: Customer support escalation tiers and SLA response times.", None),
            ("Page 6: Vendor onboarding and procurement invoice procedures.", None),
            (
                "Page 7: Quantum Cryogenics Lab quarterly thermal efficiency report.",
                [
                    ["Cryostat Model", "Thermal Loss", "Operating Temp"],
                    ["Helios-9", "0.42 W", "4.2 K"],
                    ["CryoCore-X", "0.19 W", "1.8 K"],
                ],
            ),
            ("Page 8: Appendix glossary and legal disclaimers.", None),
        ]
    )
    long_doc = extract_pdf(eight_page_pdf)
    long_retriever = DocumentRetriever(long_doc, full_doc_page_limit=5)
    assert long_retriever.uses_bm25 is True
    ctx_long, selected_pages = long_retriever.format_context_for_claim(
        "CryoCore-X achieved thermal loss of 0.19 W at 1.8 K.", top_k=3
    )
    assert len(selected_pages) == 3
    assert 7 in selected_pages
    assert "| Cryostat Model | Thermal Loss | Operating Temp |" in ctx_long
    assert "| CryoCore-X | 0.19 W | 1.8 K |" in ctx_long


# ---------------------------------------------------------------------------
# LLM Client Resilience: JSON Mode, 1 Automatic Retry, Semaphore, Missing Key
# ---------------------------------------------------------------------------


class _FakeCompletions:
    def __init__(self, responses: list[str]) -> None:
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        content = self._responses.pop(0)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=content))]
        )


def test_llm_client_json_retry_and_failure_surfacing():
    # First response is malformed JSON; retry returns valid JSON -> succeeds!
    fake_completions = _FakeCompletions(
        [
            "{not valid json!!!",
            json.dumps(
                {
                    "claims": [
                        {
                            "id": "c1",
                            "claim_text": "Revenue was $4.2 billion.",
                            "claim_type": "numeric",
                            "claimed_value": "$4.2 billion",
                        }
                    ]
                }
            ),
        ]
    )
    fake_openai = SimpleNamespace(chat=SimpleNamespace(completions=fake_completions))
    llm = LLMClient(api_key="test-key", model="gpt-4o-mini", mock_llm=False, openai_client=fake_openai)

    claims = asyncio.run(llm.decompose_claims("Revenue was $4.2 billion."))
    assert len(claims) == 1
    assert claims[0].claim_text == "Revenue was $4.2 billion."
    assert len(fake_completions.calls) == 2
    assert fake_completions.calls[0]["response_format"] == {"type": "json_object"}

    # Two consecutive invalid JSON responses -> raises LLMClientError (never silently swallowed)
    broken_completions = _FakeCompletions(["{broken 1", "{broken 2"])
    broken_openai = SimpleNamespace(chat=SimpleNamespace(completions=broken_completions))
    broken_llm = LLMClient(api_key="test-key", model="gpt-4o-mini", mock_llm=False, openai_client=broken_openai)

    with pytest.raises(LLMClientError, match="invalid structured JSON"):
        asyncio.run(broken_llm.decompose_claims("Revenue was $4.2 billion."))

    # Missing API key when MOCK_LLM=false -> raises LLMConfigurationError
    unconfigured = LLMClient(api_key="", model="gpt-4o-mini", mock_llm=False)
    with pytest.raises(LLMConfigurationError, match="LLM_API_KEY"):
        asyncio.run(unconfigured.decompose_claims("Revenue was $4.2 billion."))


def test_llm_client_repairs_near_miss_citation_without_changing_verdict():
    source_quote = (
        "LENDER MAKES NO REPRESENTATIONS OR WARRANTIES REGARDING THE SERVICES, "
        "EXPRESS OR IMPLIED, INCLUDING WITHOUT LIMITATION WARRANTIES AS TO "
        "MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE."
    )
    document = extract_pdf(_make_custom_pdf([(source_quote, None)]))
    retriever = DocumentRetriever(document)
    claim = RawDecomposedClaim(
        id="c_warranty",
        claim_text=(
            "The Lender makes no representations or warranties regarding the Services, "
            "including merchantability and fitness for a particular purpose."
        ),
        claim_type=ClaimType.FACTUAL,
    )
    fake_completions = _FakeCompletions(
        [
            json.dumps(
                {
                    "verdict": "SUPPORTED",
                    "page_number": 1,
                    "evidence_quote": (
                        "The Lender makes no representations or warranties for the "
                        "Services, including merchantability and fitness."
                    ),
                    "explanation": "The source explicitly states the warranty disclaimer.",
                }
            ),
            json.dumps(
                {
                    "page_number": 1,
                    "evidence_quote": source_quote,
                }
            ),
        ]
    )
    llm = LLMClient(
        api_key="test-key",
        model="gpt-4o-mini",
        mock_llm=False,
        openai_client=SimpleNamespace(
            chat=SimpleNamespace(completions=fake_completions)
        ),
    )

    proposal = asyncio.run(llm.verify_single_claim(claim, document, retriever))
    audited = verify_claim_proposal(proposal, document, audit_id="audit-citation-repair")

    assert len(fake_completions.calls) == 2
    assert proposal.verdict == Verdict.SUPPORTED
    assert " ".join(proposal.evidence_quote.split()) == " ".join(
        source_quote.rstrip(".").split()
    )
    assert "Citation repaired" in proposal.explanation
    assert audited.verdict == Verdict.SUPPORTED
    assert audited.citation_verified is True
    assert audited.page_number == 1


def test_llm_client_rejects_unverifiable_citation_repair():
    source_quote = "The agreement requires encrypted electronic requests."
    document = extract_pdf(_make_custom_pdf([(source_quote, None)]))
    retriever = DocumentRetriever(document)
    claim = RawDecomposedClaim(
        id="c_encryption",
        claim_text="Electronic requests must be encrypted.",
        claim_type=ClaimType.FACTUAL,
    )
    fake_completions = _FakeCompletions(
        [
            json.dumps(
                {
                    "verdict": "SUPPORTED",
                    "page_number": 1,
                    "evidence_quote": "Electronic requests must use secure encryption.",
                    "explanation": "The source requires encryption.",
                }
            ),
            json.dumps(
                {
                    "page_number": 1,
                    "evidence_quote": "The borrower may use unsecured email.",
                }
            ),
        ]
    )
    llm = LLMClient(
        api_key="test-key",
        model="gpt-4o-mini",
        mock_llm=False,
        openai_client=SimpleNamespace(
            chat=SimpleNamespace(completions=fake_completions)
        ),
    )

    proposal = asyncio.run(llm.verify_single_claim(claim, document, retriever))
    audited = verify_claim_proposal(proposal, document, audit_id="audit-repair-fail")

    assert len(fake_completions.calls) == 2
    assert proposal.evidence_quote == "Electronic requests must use secure encryption."
    assert audited.verdict == Verdict.NEEDS_REVIEW
    assert audited.citation_verified is False
    assert audited.unverified_citation is True


def test_llm_client_retries_unsupported_claim_with_full_document_context():
    target_quote = "Page 6: The study enrolled 412 participants across 18 clinics."
    document = extract_pdf(
        _make_custom_pdf(
            [
                ("Page 1: Corporate governance and board responsibilities.", None),
                ("Page 2: Office locations and facilities overview.", None),
                ("Page 3: Procurement policies and vendor onboarding.", None),
                ("Page 4: Marketing plans and customer communication.", None),
                ("Page 5: Information security and access controls.", None),
                (target_quote, None),
                ("Page 7: Glossary and definitions.", None),
                ("Page 8: Appendix and acknowledgements.", None),
            ]
        )
    )
    staged_retriever = _retriever_with_initial_top_three(document)

    claim = RawDecomposedClaim(
        id="c_enrollment",
        claim_text="The study enrolled 412 participants across 18 clinics.",
        claim_type=ClaimType.NUMERIC,
        claimed_value="412 participants / 18 clinics",
    )
    fake_completions = _FakeCompletions(
        [
            json.dumps(
                {
                    "verdict": "UNSUPPORTED",
                    "page_number": None,
                    "evidence_quote": None,
                    "explanation": "No evidence found in the retrieved pages.",
                }
            ),
            json.dumps(
                {
                    "verdict": "SUPPORTED",
                    "page_number": 6,
                    "evidence_quote": target_quote,
                    "explanation": "The study enrolled 412 participants across 18 clinics.",
                }
            ),
        ]
    )
    llm = LLMClient(
        api_key="test-key",
        model="gpt-4o-mini",
        mock_llm=False,
        openai_client=SimpleNamespace(
            chat=SimpleNamespace(completions=fake_completions)
        ),
    )

    proposal = asyncio.run(
        llm.verify_single_claim(claim, document, staged_retriever)
    )
    audited = verify_claim_proposal(proposal, document, audit_id="audit-expanded-search")

    assert len(fake_completions.calls) == 2
    assert "Page 6" in fake_completions.calls[1]["messages"][1]["content"]
    assert proposal.verdict == Verdict.SUPPORTED
    assert audited.verdict == Verdict.SUPPORTED
    assert audited.citation_verified is True


def test_llm_client_retries_unanchored_evidence_with_full_document_context():
    target_quote = "The study enrolled 412 participants across 18 clinics."
    document = extract_pdf(
        _make_custom_pdf(
            [
                ("Page 1: Corporate governance and board responsibilities.", None),
                ("Page 2: Office locations and facilities overview.", None),
                ("Page 3: Procurement policies and vendor onboarding.", None),
                ("Page 4: Marketing plans and customer communication.", None),
                ("Page 5: Information security and access controls.", None),
                (target_quote, None),
                ("Page 7: Glossary and definitions.", None),
                ("Page 8: Appendix and acknowledgements.", None),
            ]
        )
    )
    claim = RawDecomposedClaim(
        id="c_enrollment",
        claim_text=target_quote,
        claim_type=ClaimType.NUMERIC,
        claimed_value="412 participants / 18 clinics",
    )
    fake_completions = _FakeCompletions(
        [
            json.dumps(
                {
                    "verdict": "SUPPORTED",
                    "page_number": 6,
                    "evidence_quote": (
                        "The research included four hundred twelve individuals "
                        "from eighteen medical centers."
                    ),
                    "explanation": "The study reports this enrollment figure.",
                }
            ),
            json.dumps(
                {
                    "page_number": 1,
                    "evidence_quote": "A fabricated sentence absent from the document.",
                }
            ),
            json.dumps(
                {
                    "verdict": "SUPPORTED",
                    "page_number": 6,
                    "evidence_quote": target_quote,
                    "explanation": "The study enrolled 412 participants across 18 clinics.",
                }
            ),
        ]
    )
    llm = LLMClient(
        api_key="test-key",
        model="gpt-4o-mini",
        mock_llm=False,
        openai_client=SimpleNamespace(
            chat=SimpleNamespace(completions=fake_completions)
        ),
    )

    proposal = asyncio.run(
        llm.verify_single_claim(
            claim,
            document,
            _retriever_with_initial_top_three(document),
        )
    )
    audited = verify_claim_proposal(
        proposal, document, audit_id="audit-expanded-citation-repair"
    )

    assert len(fake_completions.calls) == 3
    assert "=== PAGE 6 ===" in fake_completions.calls[2]["messages"][1]["content"]
    assert proposal.verdict == Verdict.SUPPORTED
    assert audited.citation_verified is True
    assert audited.verdict == Verdict.SUPPORTED


def test_llm_client_returns_unsupported_only_after_expanded_search():
    document = extract_pdf(
        _make_custom_pdf(
            [
                (f"Page {page}: Unrelated administrative content and procedures.", None)
                for page in range(1, 9)
            ]
        )
    )
    claim = RawDecomposedClaim(
        id="c_missing",
        claim_text="The report states that the facility opened in 2042.",
        claim_type=ClaimType.DATE,
        claimed_value="2042",
    )
    fake_completions = _FakeCompletions(
        [
            json.dumps(
                {
                    "verdict": "UNSUPPORTED",
                    "page_number": None,
                    "evidence_quote": None,
                    "explanation": "No evidence found in the retrieved pages.",
                }
            ),
            json.dumps(
                {
                    "verdict": "UNSUPPORTED",
                    "page_number": None,
                    "evidence_quote": None,
                    "explanation": "No evidence found after reviewing all pages.",
                }
            ),
        ]
    )
    llm = LLMClient(
        api_key="test-key",
        model="gpt-4o-mini",
        mock_llm=False,
        openai_client=SimpleNamespace(
            chat=SimpleNamespace(completions=fake_completions)
        ),
    )

    proposal = asyncio.run(
        llm.verify_single_claim(
            claim,
            document,
            _retriever_with_initial_top_three(document),
        )
    )
    audited = verify_claim_proposal(
        proposal, document, audit_id="audit-expanded-unsupported"
    )

    assert len(fake_completions.calls) == 2
    assert "Page 8" in fake_completions.calls[1]["messages"][1]["content"]
    assert audited.verdict == Verdict.UNSUPPORTED
    assert audited.unverified_citation is False


def test_llm_client_verify_claims_respects_semaphore_concurrency_limit():
    _, earnings_bytes = load_sample_pack("earnings_q3")
    doc = extract_pdf(earnings_bytes)
    retriever = DocumentRetriever(doc)

    active = 0
    peak = 0

    class _ConcurrentCompletions:
        async def create(self, **kwargs: Any) -> Any:
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0.02)
            active -= 1
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(
                            content=json.dumps(
                                {
                                    "verdict": "SUPPORTED",
                                    "claimed_value": "$4.2B",
                                    "source_value": "$4.2 billion",
                                    "page_number": 1,
                                    "evidence_quote": "Total Q3 revenue reached $4.2 billion, representing 18% year-over-year growth",
                                    "explanation": "Matched.",
                                }
                            )
                        )
                    )
                ]
            )

    fake_openai = SimpleNamespace(chat=SimpleNamespace(completions=_ConcurrentCompletions()))
    llm = LLMClient(
        api_key="test-key",
        model="gpt-4o-mini",
        mock_llm=False,
        max_concurrency=5,
        openai_client=fake_openai,
    )
    claims = [
        RawDecomposedClaim(id=f"c{i}", claim_text=f"Claim {i}: revenue reached $4.2B.")
        for i in range(1, 11)
    ]
    results = asyncio.run(llm.verify_claims(claims, doc, retriever))
    assert len(results) == 10
    assert 2 <= peak <= 5


def test_llm_client_missing_key_returns_503_from_api(client, monkeypatch):
    monkeypatch.setattr(settings, "mock_llm", False)
    monkeypatch.setattr(settings, "llm_api_key", "")
    resp = client.post("/api/audit", data={"sample_id": "earnings_q3"})
    assert resp.status_code == 503
    assert "LLM_API_KEY" in resp.json()["detail"]


def test_lru_cache_bounds_and_eviction():
    cache = AuditCache(max_size=2, ttl_seconds=60)

    def _dummy_resp(aid: str) -> AuditResponse:
        return AuditResponse(
            audit_id=aid,
            document_title="Doc",
            page_count=1,
            trust_score=100,
            counts=ClaimCounts(),
            claims=[],
        )

    cache.put("a1", b"%PDF-", _dummy_resp("a1"))
    cache.put("a2", b"%PDF-", _dummy_resp("a2"))
    # Touch a1 so a2 becomes LRU
    assert cache.get("a1") is not None
    cache.put("a3", b"%PDF-", _dummy_resp("a3"))

    assert len(cache) == 2
    assert cache.get("a2") is None
    assert cache.get("a1") is not None
    assert cache.get("a3") is not None


def test_frontend_static_mount_serves_spa_without_shadowing_api(client):
    from backend.app.main import FRONTEND_INDEX_FILE

    if not FRONTEND_INDEX_FILE.is_file():
        pytest.skip("frontend/dist not built yet")

    root_resp = client.get("/")
    assert root_resp.status_code == 200
    assert "text/html" in root_resp.headers["content-type"]
    assert "ClaimAudit" in root_resp.text

    # Unknown /api/* paths must still return JSON 404, never fall back to index.html
    missing_api = client.get("/api/nonexistent-route")
    assert missing_api.status_code == 404
    assert "application/json" in missing_api.headers["content-type"]


def test_pwa_manifest_service_worker_and_icons_served(client):
    from backend.app.main import FRONTEND_INDEX_FILE

    if not FRONTEND_INDEX_FILE.is_file():
        pytest.skip("frontend/dist not built yet")

    manifest_resp = client.get("/manifest.webmanifest")
    assert manifest_resp.status_code == 200
    assert "application/manifest+json" in manifest_resp.headers["content-type"]
    manifest = manifest_resp.json()
    assert manifest["name"] == "ClaimAudit"
    assert manifest["display"] == "standalone"
    assert len(manifest["icons"]) >= 3

    sw_resp = client.get("/sw.js")
    assert sw_resp.status_code == 200
    assert "javascript" in sw_resp.headers["content-type"]
    assert "no-cache" in sw_resp.headers.get("cache-control", "")
    assert 'url.pathname.startsWith("/api/")' in sw_resp.text

    apple_icon = client.get("/icons/apple-touch-icon.png")
    assert apple_icon.status_code == 200
    assert apple_icon.content.startswith(b"\x89PNG\r\n\x1a\n")

    favicon = client.get("/favicon.svg")
    assert favicon.status_code == 200
    assert "<svg" in favicon.text


# ---------------------------------------------------------------------------
# SSE Streaming, Safe Rewrite, and BYOK Security Tests
# ---------------------------------------------------------------------------


def test_sse_stream_audit_emits_stages_claims_omissions_and_complete(client):
    resp = client.post("/api/audit/stream", data={"sample_id": "student_lease"})
    assert resp.status_code == 200
    assert "text/event-stream" in resp.headers["content-type"]

    events: list[tuple[str, dict[str, Any]]] = []
    for raw_block in resp.text.strip().split("\n\n"):
        if not raw_block.strip():
            continue
        ev_name = "message"
        data_str = ""
        for line in raw_block.splitlines():
            if line.startswith("event:"):
                ev_name = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                data_str = line.split(":", 1)[1].strip()
        if data_str:
            events.append((ev_name, json.loads(data_str)))

    names = [e[0] for e in events]
    assert "stage" in names
    assert "claim" in names
    assert "omissions" in names
    assert names[-1] == "complete"

    final_audit = AuditResponse.model_validate(events[-1][1])
    assert final_audit.page_count == 2
    assert len(final_audit.claims) >= 5
    assert len(final_audit.omissions) >= 2
    assert final_audit.trust_score == compute_trust_score(final_audit.counts)

    # Cached session from SSE stream must support PNG highlight rendering immediately
    first_omission = final_audit.omissions[0]
    png_resp = client.get(first_omission.highlight_image_url)
    assert png_resp.status_code == 200
    assert png_resp.content.startswith(b"\x89PNG\r\n\x1a\n")


def test_safe_rewrite_endpoint_fixes_contradictions_removes_unsupported_and_adds_omissions(client):
    audit_resp = client.post("/api/audit", data={"sample_id": "earnings_q3"})
    assert audit_resp.status_code == 200
    audit_id = audit_resp.json()["audit_id"]

    rewrite_resp = client.post(f"/api/audit/{audit_id}/rewrite")
    assert rewrite_resp.status_code == 200
    data = rewrite_resp.json()
    assert data["audit_id"] == audit_id
    assert data["contradictions_fixed"] >= 2
    assert data["unsupported_removed"] >= 1
    assert data["omissions_added"] >= 2
    assert len(data["changes_applied"]) >= 5
    assert "18%" in data["corrected_summary"]
    assert "64.2%" in data["corrected_summary"]
    assert "$20.5 billion" not in data["corrected_summary"]
    assert "$1.1 billion" in data["corrected_summary"]

    # Unknown audit_id -> 404
    assert client.post("/api/audit/nonexistent-id/rewrite").status_code == 404


def test_byok_headers_override_mock_mode_and_block_unsafe_base_urls(client):
    from backend.app.main import get_llm_client

    # Unsafe metadata IP base URL must be rejected with HTTP 400
    bad_meta = client.post(
        "/api/audit",
        data={"sample_id": "earnings_q3"},
        headers={
            "X-LLM-API-Key": "sk-test-byok",
            "X-LLM-Base-Url": "https://169.254.169.254/latest/meta-data",
        },
    )
    assert bad_meta.status_code == 400

    # Unsafe non-HTTPS remote URL must be rejected with HTTP 400
    bad_scheme = client.post(
        "/api/audit",
        data={"sample_id": "earnings_q3"},
        headers={
            "X-LLM-API-Key": "sk-test-byok",
            "X-LLM-Base-Url": "http://example.com/v1",
        },
    )
    assert bad_scheme.status_code == 400

    # Valid BYOK headers construct a real non-mock LLMClient without mutating global settings
    resolved = get_llm_client(
        x_llm_api_key="sk-byok-demo-key",
        x_llm_base_url="https://api.groq.com/openai/v1",
        x_llm_model="llama-3.3-70b-versatile",
    )
    assert resolved.mock_llm is False
    assert resolved.api_key == "sk-byok-demo-key"
    assert resolved.base_url == "https://api.groq.com/openai/v1"
    assert resolved.model == "llama-3.3-70b-versatile"
    assert settings.mock_llm is True  # Global server mode untouched

    # Health endpoint reports BYOK & OCR capability cleanly without leaking keys
    health = client.get("/api/health").json()
    assert health["byok_supported"] is True
    assert "ocr_available" in health
    assert resolved.max_concurrency <= 2


def test_live_quota_enforces_3_per_visitor_global_cap_demo_free_and_byok_bypass(client, monkeypatch):
    monkeypatch.setattr(settings, "mock_llm", False)
    monkeypatch.setattr(settings, "llm_api_key", "gsk-fake-server-key-for-test")
    monkeypatch.setattr(settings, "llm_base_url", "https://api.groq.com/openai/v1")
    monkeypatch.setattr(settings, "llm_model", "llama-3.3-70b-versatile")
    monkeypatch.setattr(settings, "daily_live_limit_per_visitor", 3)
    monkeypatch.setattr(settings, "daily_global_live_limit", 4)
    monkeypatch.setattr(settings, "demo_samples_use_mock", True)
    monkeypatch.setattr(settings, "owner_access_code", "owner-secret-123")

    fail_upstream = {"flag": False}

    class _QuotaFakeCompletions:
        async def create(self, **kwargs: Any) -> Any:
            if fail_upstream["flag"]:
                raise RuntimeError("Simulated upstream outage")
            sys_prompt = kwargs["messages"][0]["content"]
            if "claim decomposer" in sys_prompt:
                body = {
                    "claims": [
                        {
                            "id": "c1",
                            "claim_text": "Fleet uptime reached 99.4%.",
                            "claim_type": "numeric",
                            "claimed_value": "99.4%",
                        }
                    ]
                }
            elif "reverse omission" in sys_prompt:
                body = {"omissions": []}
            else:
                body = {
                    "verdict": "SUPPORTED",
                    "claimed_value": "99.4%",
                    "source_value": "99.4%",
                    "page_number": 1,
                    "evidence_quote": "Fleet uptime reached 99.4% in 2026.",
                    "explanation": "Matches source.",
                }
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(body)))]
            )

    fake_openai = SimpleNamespace(chat=SimpleNamespace(completions=_QuotaFakeCompletions()))
    monkeypatch.setattr(LLMClient, "_get_async_client", lambda self: fake_openai)

    sample_pdf = _make_custom_pdf([("Fleet uptime reached 99.4% in 2026.", None)])

    # 1. Unmodified 1-click built-in demo stays zero-cost and does NOT consume quota
    demo_resp = client.post(
        "/api/audit",
        data={"sample_id": "earnings_q3"},
        headers={"X-Forwarded-For": "203.0.113.10"},
    )
    assert demo_resp.status_code == 200
    assert (demo_resp.json().get("model_used") or "").startswith("mock (")

    health_before = client.get(
        "/api/health", headers={"X-Forwarded-For": "203.0.113.10"}
    ).json()
    assert health_before["quota"]["enabled"] is True
    assert health_before["quota"]["remaining_today"] == 3

    # 2. Failed upstream LLM call refunds quota (still 3 left)
    fail_upstream["flag"] = True
    failed_resp = client.post(
        "/api/audit",
        files={"file": ("fleet.pdf", sample_pdf, "application/pdf")},
        data={"summary_text": "Fleet uptime reached 99.4%."},
        headers={"X-Forwarded-For": "203.0.113.10"},
    )
    assert failed_resp.status_code == 502
    fail_upstream["flag"] = False
    assert (
        client.get("/api/health", headers={"X-Forwarded-For": "203.0.113.10"})
        .json()["quota"]["remaining_today"]
        == 3
    )

    # 3. Visitor A succeeds 3 times; 4th hits HTTP 429
    for expected_left in (2, 1, 0):
        r = client.post(
            "/api/audit",
            files={"file": ("fleet.pdf", sample_pdf, "application/pdf")},
            data={"summary_text": "Fleet uptime reached 99.4%."},
            headers={"X-Forwarded-For": "203.0.113.10"},
        )
        assert r.status_code == 200
        assert r.json()["model_used"] == "llama-3.3-70b-versatile"
        q = client.get("/api/health", headers={"X-Forwarded-For": "203.0.113.10"}).json()["quota"]
        assert q["remaining_today"] == expected_left

    blocked = client.post(
        "/api/audit/stream",
        files={"file": ("fleet.pdf", sample_pdf, "application/pdf")},
        data={"summary_text": "Fleet uptime reached 99.4%."},
        headers={"X-Forwarded-For": "203.0.113.10"},
    )
    assert blocked.status_code == 429
    assert "3 free live AI audits" in blocked.json()["detail"]

    # 4. BYOK bypasses quota completely for the same visitor
    byok_ok = client.post(
        "/api/audit",
        files={"file": ("fleet.pdf", sample_pdf, "application/pdf")},
        data={"summary_text": "Fleet uptime reached 99.4%."},
        headers={
            "X-Forwarded-For": "203.0.113.10",
            "X-LLM-API-Key": "sk-visitor-own-key",
            "X-LLM-Base-Url": "https://api.groq.com/openai/v1",
            "X-LLM-Model": "llama-3.3-70b-versatile",
        },
    )
    assert byok_ok.status_code == 200

    # 5. Owner access code also bypasses quota
    owner_ok = client.post(
        "/api/audit",
        files={"file": ("fleet.pdf", sample_pdf, "application/pdf")},
        data={"summary_text": "Fleet uptime reached 99.4%."},
        headers={
            "X-Forwarded-For": "203.0.113.10",
            "X-Owner-Code": "owner-secret-123",
        },
    )
    assert owner_ok.status_code == 200

    # 6. Global daily circuit breaker (limit=4) triggers after visitor B uses the 4th shared slot
    client.cookies.clear()
    visitor_b = client.post(
        "/api/audit",
        files={"file": ("fleet.pdf", sample_pdf, "application/pdf")},
        data={"summary_text": "Fleet uptime reached 99.4%."},
        headers={"X-Forwarded-For": "203.0.113.20"},
    )
    assert visitor_b.status_code == 200

    client.cookies.clear()
    visitor_c = client.post(
        "/api/audit",
        files={"file": ("fleet.pdf", sample_pdf, "application/pdf")},
        data={"summary_text": "Fleet uptime reached 99.4%."},
        headers={"X-Forwarded-For": "203.0.113.30"},
    )
    assert visitor_c.status_code == 429
    assert "shared free AI quota is full" in visitor_c.json()["detail"]


def test_llm_client_fails_over_to_openrouter_fallback_and_isolates_byok(client, monkeypatch):
    from backend.app.main import get_llm_client

    primary_calls = 0
    fallback_calls = 0

    class _FailingPrimaryCompletions:
        async def create(self, **kwargs: Any) -> Any:
            nonlocal primary_calls
            primary_calls += 1
            raise RuntimeError("429 Groq quota exhausted")

    class _HealthyFallbackCompletions:
        async def create(self, **kwargs: Any) -> Any:
            nonlocal fallback_calls
            fallback_calls += 1
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(
                            content=json.dumps(
                                {
                                    "claims": [
                                        {
                                            "id": "c1",
                                            "claim_text": "Revenue was $4.2 billion.",
                                            "claim_type": "numeric",
                                            "claimed_value": "$4.2 billion",
                                        }
                                    ]
                                }
                            )
                        )
                    )
                ]
            )

    llm = LLMClient(
        api_key="gsk-primary",
        base_url="https://api.groq.com/openai/v1",
        model="llama-3.3-70b-versatile",
        mock_llm=False,
        openai_client=SimpleNamespace(chat=SimpleNamespace(completions=_FailingPrimaryCompletions())),
        fallback_api_key="sk-or-v1-fallback",
        fallback_base_url="https://openrouter.ai/api/v1",
        fallback_model="openai/gpt-4o-mini",
        fallback_openai_client=SimpleNamespace(
            chat=SimpleNamespace(completions=_HealthyFallbackCompletions())
        ),
    )

    claims = asyncio.run(llm.decompose_claims("Revenue was $4.2 billion."))
    assert len(claims) == 1
    assert primary_calls == 1
    assert fallback_calls == 1
    assert llm.active_model_label == "openai/gpt-4o-mini (fallback)"

    # Subsequent calls on the same audit stick to fallback without re-hitting failing primary
    claims_second = asyncio.run(llm.decompose_claims("Revenue was $4.2 billion."))
    assert len(claims_second) == 1
    assert primary_calls == 1
    assert fallback_calls == 2

    # Server client inherits fallback key; BYOK client does NOT inherit server's fallback key
    monkeypatch.setattr(settings, "llm_fallback_api_key", "sk-or-v1-secret-fallback")
    server_client = get_llm_client(x_llm_api_key=None, x_llm_base_url=None, x_llm_model=None)
    assert server_client.has_fallback is True
    byok_client = get_llm_client(
        x_llm_api_key="sk-user-own",
        x_llm_base_url="https://api.openai.com/v1",
        x_llm_model="gpt-4o-mini",
    )
    assert byok_client.has_fallback is False

    # Health exposes boolean only, never leaks fallback key
    health_resp = client.get("/api/health")
    assert health_resp.status_code == 200
    assert health_resp.json()["fallback_configured"] is True
    assert "sk-or-v1-secret-fallback" not in health_resp.text


def test_llm_client_supports_azure_openai_and_foundry_url_formats():
    from openai import AsyncAzureOpenAI

    # 1. Classic Azure OpenAI deployment Target URI -> AsyncAzureOpenAI
    classic = LLMClient._build_async_client(
        api_key="az-test-key",
        base_url="https://demo-res.openai.azure.com/openai/deployments/gpt-4o-mini/chat/completions?api-version=2025-01-01-preview",
    )
    assert isinstance(classic, AsyncAzureOpenAI)

    # 2. Modern Foundry / Azure OpenAI v1 endpoint -> normalized /openai/v1/ + api-key header
    v1_client = LLMClient._build_async_client(
        api_key="az-test-key",
        base_url="https://demo-res.services.ai.azure.com/openai/v1/chat/completions",
    )
    assert not isinstance(v1_client, AsyncAzureOpenAI)
    assert str(v1_client.base_url) == "https://demo-res.services.ai.azure.com/openai/v1/"
    assert v1_client.default_headers.get("api-key") == "az-test-key"

    # 3. Bare Azure host -> auto-normalized to /openai/v1/
    bare = LLMClient._build_async_client(
        api_key="az-test-key",
        base_url="https://demo-res.openai.azure.com/",
    )
    assert str(bare.base_url) == "https://demo-res.openai.azure.com/openai/v1/"

    # 4. Foundry Model Inference /models Target URI -> strips /chat/completions and keeps api-version
    models_client = LLMClient._build_async_client(
        api_key="az-test-key",
        base_url="https://demo-res.services.ai.azure.com/models/chat/completions?api-version=2024-05-01-preview",
    )
    assert str(models_client.base_url).rstrip("/") == "https://demo-res.services.ai.azure.com/models"
    assert models_client.default_headers.get("api-key") == "az-test-key"
    assert models_client._custom_query.get("api-version") == "2024-05-01-preview"


def test_images_to_pdf_handles_exif_rotation_and_low_quality_ocr_heuristic():
    import io
    from PIL import Image
    from backend.app.pdf_engine import (
        PDFValidationError,
        images_to_pdf_bytes,
        is_ocr_text_low_quality,
    )

    # Create a landscape 400x200 JPEG carrying EXIF Orientation=6 (90 deg CW portrait phone shot)
    img = Image.new("RGB", (400, 200), color=(245, 245, 245))
    exif = img.getexif()
    exif[0x0112] = 6
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=exif)

    pdf_bytes = images_to_pdf_bytes([buf.getvalue()])
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    try:
        assert doc.page_count == 1
        rect = doc.load_page(0).rect
        # After EXIF transpose, 400x200 becomes 200x400 (portrait: height > width)
        assert rect.height > rect.width
    finally:
        doc.close()

    with pytest.raises(PDFValidationError, match="not a valid JPG"):
        images_to_pdf_bytes([b"definitely-not-an-image"])

    assert is_ocr_text_low_quality("tiny") is True
    assert is_ocr_text_low_quality("| ~ ^ ; ! @ _ * # ` ~ ^ | ; ! @ _ * # | ~ ^ ; ! @ _ * # | ~ ^ ; ! @ _ * #") is True
    assert (
        is_ocr_text_low_quality(
            "Cedar Grove Lease: Monthly rent is $1,350 due on the 1st of each month, "
            "with a 3-day grace period and a $75 initial late fee plus $15 per day."
        )
        is False
    )


def test_multi_photo_upload_triggers_vision_ocr_and_gracefully_handles_text_only_models(
    client, monkeypatch
):
    import io
    from PIL import Image

    monkeypatch.setattr(settings, "mock_llm", False)
    monkeypatch.setattr(settings, "llm_api_key", "az-fake-vision-key")
    monkeypatch.setattr(
        settings, "llm_base_url", "https://demo.openai.azure.com/openai/v1/"
    )
    monkeypatch.setattr(settings, "llm_model", "gpt-4.1-mini")

    vision_calls = 0

    class _FakeVisionAndAuditCompletions:
        async def create(self, **kwargs: Any) -> Any:
            nonlocal vision_calls
            sys_prompt = kwargs["messages"][0]["content"]
            user_content = kwargs["messages"][1]["content"]
            if "OCR transcriber" in sys_prompt and isinstance(user_content, list):
                vision_calls += 1
                prompt_text = str(user_content[0].get("text") or "")
                page_text = (
                    "Residential Lease Agreement - Page 1. Monthly rent is $1,350. 押金 $1,350."
                    if "page 1" in prompt_text.lower()
                    else "Page 2 Fee Schedule. Early termination buyout is $2,700 with 60 days notice."
                )
                body = {"text": page_text}
            elif "claim decomposer" in sys_prompt:
                body = {
                    "claims": [
                        {
                            "id": "c1",
                            "claim_text": "Monthly rent is $1,350.",
                            "claim_type": "numeric",
                            "claimed_value": "$1,350",
                        }
                    ]
                }
            elif "reverse omission" in sys_prompt:
                body = {
                    "omissions": [
                        {
                            "id": "o1",
                            "title": "Early Termination Buyout ($2,700)",
                            "category": "termination_lockin",
                            "severity": "HIGH",
                            "omitted_detail": "Requires $2,700 buyout and 60 days notice.",
                            "key_value": "$2,700",
                            "page_number": 2,
                            "evidence_quote": "Early termination buyout is $2,700 with 60 days notice.",
                            "why_it_matters": "Major exit penalty omitted from summary.",
                        }
                    ]
                }
            else:
                body = {
                    "verdict": "SUPPORTED",
                    "claimed_value": "$1,350",
                    "source_value": "$1,350",
                    "page_number": 1,
                    "evidence_quote": "Monthly rent is $1,350.",
                    "explanation": "Confirmed on photographed page 1.",
                }
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(content=json.dumps(body))
                    )
                ]
            )

    fake_client = SimpleNamespace(
        chat=SimpleNamespace(completions=_FakeVisionAndAuditCompletions())
    )
    monkeypatch.setattr(
        LLMClient,
        "_get_async_client",
        lambda self: self._client if self._client is not None else fake_client,
    )

    def _make_png(color: tuple[int, int, int]) -> bytes:
        im = Image.new("RGB", (320, 420), color=color)
        b = io.BytesIO()
        im.save(b, format="PNG")
        return b.getvalue()

    p1 = _make_png((250, 250, 248))
    p2 = _make_png((246, 248, 252))

    resp = client.post(
        "/api/audit",
        files=[
            ("files", ("lease_p1.png", p1, "image/png")),
            ("files", ("lease_p2.png", p2, "image/png")),
        ],
        data={"summary_text": "Monthly rent is $1,350."},
    )
    assert resp.status_code == 200
    parsed = AuditResponse.model_validate(resp.json())
    assert parsed.page_count == 2
    assert parsed.ocr_used is True
    assert parsed.vision_ocr_used is True
    assert vision_calls == 2
    assert parsed.counts.supported == 1
    assert len(parsed.omissions) == 1
    assert parsed.omissions[0].page_number == 2

    # Both photo pages render cleanly through the page endpoint
    for pnum in (1, 2):
        page_resp = client.get(f"/api/audit/{parsed.audit_id}/page/{pnum}")
        assert page_resp.status_code == 200
        assert page_resp.content.startswith(b"\x89PNG\r\n\x1a\n")

    # Reject mixed PDF + photo uploads cleanly
    mixed = client.post(
        "/api/audit",
        files=[
            ("files", ("doc.pdf", b"%PDF-1.4\n", "application/pdf")),
            ("files", ("photo.png", p1, "image/png")),
        ],
        data={"summary_text": "Test."},
    )
    assert mixed.status_code == 400

    # Reject invalid image bytes with .jpg extension
    bad_img = client.post(
        "/api/audit",
        files={"file": ("broken.jpg", b"not-a-jpeg", "image/jpeg")},
        data={"summary_text": "Test."},
    )
    assert bad_img.status_code == 400

    # Text-only LLM rejecting multimodal input returns None gracefully without crashing
    class _TextOnlyCompletions:
        async def create(self, **kwargs: Any) -> Any:
            raise RuntimeError("400 image_url is not supported by this model")

    text_only_llm = LLMClient(
        api_key="test",
        model="text-only-model",
        mock_llm=False,
        openai_client=SimpleNamespace(chat=SimpleNamespace(completions=_TextOnlyCompletions())),
    )
    assert asyncio.run(text_only_llm.extract_page_text_with_vision("AAAA", 1)) is None


def test_multi_access_codes_revocation_and_safe_upgrade_url(client, monkeypatch):
    monkeypatch.setattr(settings, "mock_llm", False)
    monkeypatch.setattr(settings, "llm_api_key", "az-fake-key")
    monkeypatch.setattr(settings, "owner_access_code", "master-owner-99")
    monkeypatch.setattr(settings, "access_codes", "judge2026, alice88 , vip-demo")
    monkeypatch.setattr(
        settings, "upgrade_payment_url", "https://buy.stripe.com/test_claimaudit"
    )

    # Without code -> locked, exposes access_code_configured & safe https upgrade_url, NEVER leaks codes
    r_locked = client.get("/api/health")
    assert r_locked.status_code == 200
    q_locked = r_locked.json()["quota"]
    assert q_locked["owner_unlocked"] is False
    assert q_locked["access_code_configured"] is True
    assert q_locked["upgrade_url"] == "https://buy.stripe.com/test_claimaudit"
    assert "judge2026" not in r_locked.text
    assert "alice88" not in r_locked.text
    assert "master-owner-99" not in r_locked.text

    # Valid code via X-Access-Code unlocks cleanly
    for valid_code in ("judge2026", "alice88", "vip-demo", "master-owner-99"):
        r_ok = client.get("/api/health", headers={"X-Access-Code": valid_code})
        assert r_ok.status_code == 200
        assert r_ok.json()["quota"]["owner_unlocked"] is True

    # Invalid code stays locked
    r_bad = client.get("/api/health", headers={"X-Access-Code": "wrong-code"})
    assert r_bad.json()["quota"]["owner_unlocked"] is False

    # Revoking alice88 immediately locks alice88 while keeping judge2026 active
    monkeypatch.setattr(settings, "access_codes", "judge2026")
    assert (
        client.get("/api/health", headers={"X-Access-Code": "alice88"})
        .json()["quota"]["owner_unlocked"]
        is False
    )
    assert (
        client.get("/api/health", headers={"X-Access-Code": "judge2026"})
        .json()["quota"]["owner_unlocked"]
        is True
    )

    # Unsafe non-https upgrade_payment_url (e.g. javascript:) is rejected/stripped to None
    monkeypatch.setattr(settings, "upgrade_payment_url", "javascript:alert(1)")
    assert client.get("/api/health").json()["quota"]["upgrade_url"] is None


# ---------------------------------------------------------------------------
# New Feature Tests: Annotated PDF, Re-Audit, Ask & Verify, Compare, DOCX, URL, Privacy/CORS, Lens
# ---------------------------------------------------------------------------


def _build_minimal_docx_bytes(title: str, paragraph: str, table_rows: list[list[str]]) -> bytes:
    """Create a valid minimal OOXML .docx archive strictly with stdlib zipfile."""
    import io
    import zipfile
    from xml.sax.saxutils import escape

    ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    rows_xml = []
    for row in table_rows:
        cells = "".join(
            f"<w:tc><w:p><w:r><w:t>{escape(cell)}</w:t></w:r></w:p></w:tc>"
            for cell in row
        )
        rows_xml.append(f"<w:tr>{cells}</w:tr>")
    doc_xml = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{ns}"><w:body>'
        f'<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr>'
        f'<w:r><w:t>{escape(title)}</w:t></w:r></w:p>'
        f'<w:p><w:r><w:t>{escape(paragraph)}</w:t></w:r></w:p>'
        f'<w:tbl>{"".join(rows_xml)}</w:tbl>'
        f"</w:body></w:document>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", doc_xml.encode("utf-8"))
    return buf.getvalue()


def test_export_annotated_pdf_has_cover_page_and_native_annotations(client):
    r = client.post(
        "/api/audit",
        data={"sample_id": "earnings_q3", "auto_generate_summary": "false"},
    )
    assert r.status_code == 200
    audit = r.json()
    audit_id = audit["audit_id"]
    orig_pages = audit["page_count"]

    exp = client.get(f"/api/audit/{audit_id}/export/pdf")
    assert exp.status_code == 200
    assert exp.headers["content-type"].startswith("application/pdf")
    assert "-audited.pdf" in exp.headers.get("content-disposition", "")
    assert exp.content.startswith(b"%PDF-")

    doc = fitz.open(stream=exp.content, filetype="pdf")
    try:
        # Cover page prepended -> page_count == original + 1
        assert doc.page_count == orig_pages + 1
        cover_text = doc.load_page(0).get_text()
        assert "CLAIMAUDIT VERIFICATION REPORT" in cover_text
        assert str(audit["trust_score"]) in cover_text
        # Never leak backend model name inside exported PDF
        assert "gpt-4.1-mini" not in cover_text.lower()

        annot_count = 0
        comment_found = False
        for p_idx in range(1, doc.page_count):
            pg = doc.load_page(p_idx)
            for annot in pg.annots() or []:
                annot_count += 1
                info = annot.info or {}
                if info.get("content") and "ClaimAudit" in (info.get("title") or ""):
                    comment_found = True
        assert annot_count >= 3
        assert comment_found is True
    finally:
        doc.close()


def test_reaudit_corrected_summary_improves_trust_score(client):
    r = client.post(
        "/api/audit",
        data={"sample_id": "earnings_q3", "auto_generate_summary": "false"},
    )
    assert r.status_code == 200
    orig = r.json()
    assert orig["trust_score"] < 80

    rw = client.post(f"/api/audit/{orig['audit_id']}/rewrite")
    assert rw.status_code == 200
    corrected_text = rw.json()["corrected_summary"]

    re_r = client.post(
        f"/api/audit/{orig['audit_id']}/reaudit",
        json={"summary_text": corrected_text, "lens": "financial"},
    )
    assert re_r.status_code == 200
    updated = re_r.json()
    assert updated["audit_id"] != orig["audit_id"]
    assert updated["lens"] == "financial"
    assert updated["trust_score"] > orig["trust_score"]
    assert updated["counts"]["contradicted"] == 0

    # Newly cached re-audit session also serves highlighted pages
    pg = client.get(f"/api/audit/{updated['audit_id']}/page/1")
    assert pg.status_code == 200
    assert pg.headers["content-type"] == "image/png"


def test_ask_document_verifies_citations_and_renders_highlight_png(client):
    r = client.post(
        "/api/audit",
        data={"sample_id": "student_lease", "auto_generate_summary": "false"},
    )
    assert r.status_code == 200
    audit_id = r.json()["audit_id"]

    ask_r = client.post(
        f"/api/audit/{audit_id}/ask",
        json={"question": "What is the early termination buyout penalty?"},
    )
    assert ask_r.status_code == 200
    body = ask_r.json()
    assert body["found_in_document"] is True
    assert len(body["citations"]) >= 1
    first = body["citations"][0]
    assert first["page_number"] in (1, 2)
    assert "citation_id=" in first["highlight_image_url"]

    png = client.get(first["highlight_image_url"])
    assert png.status_code == 200
    assert png.headers["content-type"] == "image/png"
    assert png.content.startswith(b"\x89PNG")


def test_ask_document_drops_fabricated_citations(client, monkeypatch):
    r = client.post(
        "/api/audit",
        data={"sample_id": "student_lease", "auto_generate_summary": "false"},
    )
    assert r.status_code == 200
    audit_id = r.json()["audit_id"]

    async def fake_answer(self, question, document, retriever):
        return (
            "Rent is $1,350 and a free helicopter pad is included.",
            True,
            [
                {
                    "page_number": 1,
                    "evidence_quote": "Base monthly rent is $1,350, due in full on the 1st day",
                },
                {
                    "page_number": 2,
                    "evidence_quote": "Complimentary rooftop helicopter pad is included for every tenant.",
                },
            ],
        )

    monkeypatch.setattr(LLMClient, "answer_document_question", fake_answer)

    ask_r = client.post(
        f"/api/audit/{audit_id}/ask",
        json={"question": "What is the monthly rent?"},
    )
    assert ask_r.status_code == 200
    data = ask_r.json()
    assert len(data["citations"]) == 1
    assert data["unverified_dropped"] == 1
    assert "$1,350" in data["citations"][0]["evidence_quote"]


def test_compare_sample_lease_v1_vs_v2_and_render_highlighted_pages(client):
    r = client.post("/api/compare", data={"sample_compare": "true"})
    assert r.status_code == 200
    data = r.json()
    assert data["high_risk_count"] >= 4
    assert data["numeric_change_count"] >= 4
    assert data["added_count"] >= 1
    assert len(data["changes"]) >= 6

    first_both = next(c for c in data["changes"] if c["v1_verified"] and c["v2_verified"])
    png1 = client.get(first_both["v1_highlight_url"])
    png2 = client.get(first_both["v2_highlight_url"])
    assert png1.status_code == 200 and png1.headers["content-type"] == "image/png"
    assert png2.status_code == 200 and png2.headers["content-type"] == "image/png"
    assert png1.headers["x-highlight-applied"] == "true"
    assert png2.headers["x-highlight-applied"] == "true"


def test_compare_custom_two_pdf_upload(client):
    d1 = fitz.open()
    p1 = d1.new_page()
    p1.insert_text((50, 72), "Master Service Agreement v1. Annual license fee is $10,000 due within 30 days.")
    b1 = d1.tobytes()
    d1.close()

    d2 = fitz.open()
    p2 = d2.new_page()
    p2.insert_text(
        (50, 72),
        "Master Service Agreement v2. Annual license fee is $14,500 due within 15 days. Mandatory binding arbitration applies.",
    )
    b2 = d2.tobytes()
    d2.close()

    r = client.post(
        "/api/compare",
        files={
            "file_v1": ("msa_v1.pdf", b1, "application/pdf"),
            "file_v2": ("msa_v2.pdf", b2, "application/pdf"),
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert len(body["changes"]) >= 1
    assert any(c["v2_verified"] for c in body["changes"])


def test_docx_upload_conversion_and_audit(client):
    docx_bytes = _build_minimal_docx_bytes(
        title="Acme Vendor Contract 2026",
        paragraph="Total subscription fee is $2,400 per year billed annually. Early cancellation carries a $600 buyout fee.",
        table_rows=[
            ["Item", "Amount"],
            ["Annual License", "$2,400"],
            ["Late Penalty", "$150"],
        ],
    )
    r = client.post(
        "/api/audit",
        files={
            "file": (
                "acme_vendor_contract.docx",
                docx_bytes,
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
        data={
            "summary_text": "Total subscription fee is $2,400 per year billed annually.",
            "auto_generate_summary": "false",
            "lens": "legal",
        },
    )
    assert r.status_code == 200
    data = r.json()
    assert data["page_count"] >= 1
    assert data["lens"] == "legal"
    assert data["counts"]["supported"] >= 1
    pg = client.get(f"/api/audit/{data['audit_id']}/page/1")
    assert pg.status_code == 200 and pg.headers["content-type"] == "image/png"


def test_source_url_ssrf_guard_blocks_private_hosts_and_html_converter_works(client):
    from backend.app.doc_converters import html_to_pdf_bytes

    for blocked in (
        "http://127.0.0.1:8000/api/health",
        "http://localhost/admin",
        "http://169.254.169.254/latest/meta-data/",
        "file:///etc/passwd",
    ):
        r = client.post(
            "/api/audit",
            data={"source_url": blocked, "auto_generate_summary": "true"},
        )
        assert r.status_code == 400, f"Expected 400 for {blocked}, got {r.status_code}"

    pdf_bytes, title = html_to_pdf_bytes(
        "<html><head><title>Sample Terms</title></head>"
        "<body><h1>Terms of Service</h1><p>Subscriptions renew monthly at $19 unless canceled 7 days prior.</p></body></html>",
        "https://example.com/terms",
    )
    assert title == "Sample Terms"
    assert pdf_bytes.startswith(b"%PDF-")


def test_shipmas_opt_in_requires_explicit_consent(client, monkeypatch):
    monkeypatch.setattr(settings, "ms_ingest_key", "test-ingest-key")

    response = client.post("/api/shipmas/opt-in", json={"consent": False})

    assert response.status_code == 400


def test_shipmas_opt_in_stays_disabled_without_feature_flag(client, monkeypatch):
    monkeypatch.setattr(settings, "shipmas_tracking_enabled", False)
    monkeypatch.setattr(settings, "ms_ingest_key", "test-ingest-key")

    class NoNetworkClient:
        def __init__(self, **kwargs):
            raise AssertionError("Shipmas API must not be called while disabled.")

    monkeypatch.setattr("backend.app.main.httpx.AsyncClient", NoNetworkClient)

    response = client.post("/api/shipmas/opt-in", json={"consent": True})

    assert response.status_code == 503


def test_shipmas_opt_in_requires_server_ingest_key(client, monkeypatch):
    monkeypatch.setattr(settings, "shipmas_tracking_enabled", True)
    monkeypatch.setattr(settings, "ms_ingest_key", "")

    response = client.post("/api/shipmas/opt-in", json={"consent": True})

    assert response.status_code == 503


def test_shipmas_opt_in_sends_only_hmac_of_visitor_cookie(client, monkeypatch):
    ingest_key = "test-ingest-key"
    visitor_id = "visitorcookie123456"
    captured = {}
    monkeypatch.setattr(settings, "shipmas_tracking_enabled", True)
    monkeypatch.setattr(settings, "ms_ingest_key", ingest_key)

    class FakeResponse:
        is_success = True

    class FakeAsyncClient:
        def __init__(self, **kwargs):
            captured["client_kwargs"] = kwargs

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc_value, traceback):
            return None

        async def post(self, url, *, headers, json):
            captured.update(url=url, headers=headers, payload=json)
            return FakeResponse()

    monkeypatch.setattr("backend.app.main.httpx.AsyncClient", FakeAsyncClient)

    response = client.post(
        "/api/shipmas/opt-in",
        json={"consent": True},
        headers={"Cookie": f"{VISITOR_COOKIE_NAME}={visitor_id}"},
    )

    digest = hmac.new(
        ingest_key.encode(),
        f"claimaudit-builder-c9cdf8:linq:{visitor_id}".encode(),
        hashlib.sha256,
    ).hexdigest()
    assert response.status_code == 204
    assert captured["url"] == "https://app.merryshipmas.com/api/v1/public/users"
    assert captured["headers"]["X-MS-Ingest-Key"] == ingest_key
    assert captured["payload"] == {
        "project_id": "claimaudit-builder-c9cdf8",
        "channel": "linq",
        "hashed_person_id": f"u_{digest[:24]}",
    }
    assert visitor_id not in str(captured["payload"])
    assert captured["client_kwargs"]["follow_redirects"] is False


def test_privacy_route_chrome_extension_cors_and_audit_lens(client):
    priv = client.get("/privacy")
    assert priv.status_code == 200
    assert "text/html" in priv.headers["content-type"]
    assert "charlesdataaws@gmail.com" in priv.text
    assert "Optional MerryShipmas Participation" in priv.text
    assert "Your raw cookie" in priv.text

    ext_origin = "chrome-extension://abcdefghijklmnopqrstuvwxyzabcdef"
    cors_r = client.options(
        "/api/audit",
        headers={
            "Origin": ext_origin,
            "Access-Control-Request-Method": "POST",
        },
    )
    assert cors_r.status_code == 200
    assert cors_r.headers.get("access-control-allow-origin") == ext_origin

    evil_r = client.options(
        "/api/audit",
        headers={
            "Origin": "https://evil.example.com",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert evil_r.headers.get("access-control-allow-origin") != "https://evil.example.com"

    for lens_val, expected in (
        ("legal", "legal"),
        ("financial", "financial"),
        ("research", "research"),
        ("unknown-value", "general"),
    ):
        r = client.post(
            "/api/audit",
            data={
                "sample_id": "student_lease",
                "auto_generate_summary": "false",
                "lens": lens_val,
            },
        )
        assert r.status_code == 200
        assert r.json()["lens"] == expected
