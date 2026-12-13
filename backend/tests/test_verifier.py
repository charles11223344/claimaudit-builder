"""Unit tests for verifier.py: deterministic quote anchoring, re-anchoring, numeric diff, and Trust Score."""

from __future__ import annotations

import pytest

from backend.app.pdf_engine import extract_pdf
from backend.app.samples import ensure_sample_pdfs, load_sample_pack
from backend.app.schemas import (
    ClaimCounts,
    ClaimType,
    ExtractedDocument,
    ExtractedPage,
    ExtractedTable,
    OmissionCategory,
    OmissionSeverity,
    RawLLMOmission,
    RawLLMVerification,
    Verdict,
)
from backend.app.verifier import (
    build_audit_response,
    build_numeric_diff,
    compute_trust_score,
    tally_claim_counts,
    verify_claim_proposal,
    verify_omission_proposals,
    verify_quote_against_document,
)


@pytest.fixture(scope="module")
def earnings_doc():
    ensure_sample_pdfs(force_rebuild=True)
    _, pdf_bytes = load_sample_pack("earnings_q3")
    return extract_pdf(pdf_bytes)


@pytest.fixture(scope="module")
def clinical_doc():
    ensure_sample_pdfs(force_rebuild=True)
    _, pdf_bytes = load_sample_pack("clinical_ml")
    return extract_pdf(pdf_bytes)


@pytest.fixture(scope="module")
def lease_doc():
    ensure_sample_pdfs(force_rebuild=True)
    _, pdf_bytes = load_sample_pack("student_lease")
    return extract_pdf(pdf_bytes)


# ---------------------------------------------------------------------------
# Quote Verification & Cross-Page Re-Anchoring
# ---------------------------------------------------------------------------


def test_exact_quote_verification_on_claimed_page(earnings_doc):
    quote = "Total Q3 revenue reached $4.2 billion, representing 18% year-over-year growth"
    res = verify_quote_against_document(quote, claimed_page=1, document=earnings_doc)

    assert res.verified is True
    assert res.matched_page == 1
    assert res.reanchored is False
    assert res.match_confidence == 1.0
    assert res.source_snippet is not None
    assert "$4.2 billion" in res.source_snippet


def test_fuzzy_quote_verification_above_85_threshold(earnings_doc):
    # Minor punctuation/wording variation (>= 85% rapidfuzz match, numbers identical)
    fuzzy_quote = (
        "Total Q3 revenue reached $4.2 billion, representing 18% year over year growth "
        "compared with $3.56 billion in Q3 2025"
    )
    res = verify_quote_against_document(fuzzy_quote, claimed_page=1, document=earnings_doc)

    assert res.verified is True
    assert res.matched_page == 1
    assert res.match_confidence >= 0.85


def test_numeric_integrity_guard_rejects_subtle_number_hallucination(earnings_doc):
    # LLM subtly swaps "18%" -> "28%" inside an otherwise identical sentence!
    tampered_quote = (
        "Total Q3 revenue reached $4.2 billion, representing 28% year-over-year growth "
        "compared with $3.56 billion in Q3 2025."
    )
    res = verify_quote_against_document(tampered_quote, claimed_page=1, document=earnings_doc)

    assert res.verified is False
    assert res.matched_page is None


def test_cross_page_reanchoring_fixes_wrong_page_number(earnings_doc):
    # This quote is actually on Page 3, NOT Page 1
    page3_quote = "Meridian ended Q3 2026 with $5.4 billion in cash, cash equivalents, and marketable securities"
    res = verify_quote_against_document(page3_quote, claimed_page=1, document=earnings_doc)

    assert res.verified is True
    assert res.matched_page == 3
    assert res.reanchored is True
    assert res.original_page == 1
    assert res.match_confidence >= 0.85


def test_table_quote_verifies_on_page_2(earnings_doc):
    table_quote = "Non-GAAP Gross Margin 64.2% 62.8% +140 bps"
    res = verify_quote_against_document(table_quote, claimed_page=2, document=earnings_doc)

    assert res.verified is True
    assert res.matched_page == 2
    assert res.match_confidence >= 0.85


def test_unverified_citation_is_needs_review_not_unsupported(earnings_doc):
    hallucinated_proposal = RawLLMVerification(
        id="c_hallucinated",
        claim_text="Management raised FY 2027 revenue guidance to $20.5 billion.",
        claim_type=ClaimType.NUMERIC,
        verdict=Verdict.SUPPORTED,
        claimed_value="$20.5B",
        source_value="$20.5B",
        page_number=3,
        evidence_quote="Management raised full-year 2027 revenue guidance to $20.5 billion following its NordCloud Europe acquisition.",
        explanation="Explicitly confirmed in Section 6.",
    )
    audited = verify_claim_proposal(hallucinated_proposal, earnings_doc, audit_id="audit-123")

    assert audited.citation_verified is False
    assert audited.unverified_citation is True
    assert audited.verdict == Verdict.NEEDS_REVIEW
    assert audited.page_number is None
    assert audited.highlight_image_url is None
    assert "manual review" in audited.explanation

    counts = tally_claim_counts([audited])
    assert counts.needs_review == 1
    assert counts.unsupported == 0
    assert counts.total_verifiable == 0

    # Review items do not depress the score or count as unsupported evidence.
    assert compute_trust_score(
        ClaimCounts(supported=1, needs_review=1, total_verifiable=1)
    ) == 100


def test_reanchored_claim_updates_highlight_url_and_records_original_page(earnings_doc):
    proposal = RawLLMVerification(
        id="c_cash",
        claim_text="Meridian ended Q3 with $5.4 billion in cash and marketable securities.",
        claim_type=ClaimType.NUMERIC,
        verdict=Verdict.SUPPORTED,
        claimed_value="$5.4B",
        source_value="$5.4B",
        page_number=1,  # Wrong page proposed by LLM
        evidence_quote="Meridian ended Q3 2026 with $5.4 billion in cash, cash equivalents, and marketable securities",
        explanation="Cash reserve figure matches the balance sheet section.",
    )
    audited = verify_claim_proposal(proposal, earnings_doc, audit_id="audit-999")

    assert audited.citation_verified is True
    assert audited.verdict == Verdict.SUPPORTED
    assert audited.page_number == 3
    assert audited.reanchored_from_page == 1
    assert audited.highlight_image_url == "/api/audit/audit-999/page/3?claim_id=c_cash"


# ---------------------------------------------------------------------------
# Transparent Numeric Diff
# ---------------------------------------------------------------------------


def test_numeric_diff_detects_contradiction_and_equivalence():
    # Clear numeric contradiction (28% vs 18%)
    diff_bad = build_numeric_diff(
        claim_text="Q3 revenue increased 28% YoY to $4.2B.",
        evidence_quote="Total Q3 revenue reached $4.2 billion, representing 18% year-over-year growth.",
        llm_claimed_value="28% YoY / $4.2B",
        llm_source_value="18% YoY / $4.2B",
        claim_type=ClaimType.NUMERIC,
    )
    assert diff_bad.has_numeric is True
    assert diff_bad.discrepancy_detected is True
    assert diff_bad.claimed_value == "28% YoY / $4.2B"
    assert diff_bad.source_value == "18% YoY / $4.2B"

    # Equivalent formats ($4.2B == $4.2 billion, 18.0% == 18%)
    diff_ok = build_numeric_diff(
        claim_text="Q3 revenue reached $4.2B with 18.0% growth.",
        evidence_quote="Total Q3 revenue reached $4.2 billion, representing 18% year-over-year growth.",
        claim_type=ClaimType.NUMERIC,
    )
    assert diff_ok.has_numeric is True
    assert diff_ok.discrepancy_detected is False
    assert diff_ok.claimed_value is not None
    assert diff_ok.source_value is not None

    # Clinical sample size & p-value contradictions
    diff_clinical = build_numeric_diff(
        claim_text="Study enrolled N = 1,200 patients with p < 0.0001.",
        evidence_quote="A total of N = 420 adult patients met inclusion criteria (DeLong test p = 0.018).",
        claim_type=ClaimType.NUMERIC,
    )
    assert diff_clinical.discrepancy_detected is True
    assert "N = 1,200" in (diff_clinical.claimed_value or "")
    assert "N = 420" in (diff_clinical.source_value or "")


def test_verified_numeric_mismatch_overrides_supported_verdict():
    quote = "The September unemployment rate was 4.2%."
    document = ExtractedDocument(
        title="Employment report",
        page_count=1,
        pages=[ExtractedPage(page_number=1, text=quote)],
    )
    proposal = RawLLMVerification(
        id="c_unemployment",
        claim_text="The September unemployment rate was 4.0%.",
        claim_type=ClaimType.NUMERIC,
        verdict=Verdict.SUPPORTED,
        claimed_value="4.0%",
        source_value="4.2%",
        page_number=1,
        evidence_quote=quote,
        explanation="The cited sentence supports the claim.",
    )

    audited = verify_claim_proposal(proposal, document, audit_id="audit-numeric-mismatch")

    assert audited.citation_verified is True
    assert audited.numeric_diff is not None
    assert audited.numeric_diff.discrepancy_detected is True
    assert audited.verdict == Verdict.CONTRADICTED
    assert "4.0%" in audited.explanation
    assert "4.2%" in audited.explanation

    correct_proposal = proposal.model_copy(
        update={
            "claim_text": "The September unemployment rate was 4.2%.",
            "claimed_value": "4.2%",
        }
    )
    correctly_supported = verify_claim_proposal(
        correct_proposal, document, audit_id="audit-numeric-match"
    )
    assert correctly_supported.verdict == Verdict.SUPPORTED


def test_numeric_discrepancy_overrides_supported_with_multiple_source_values():
    quote = "The September unemployment rate was 4.2%, down from 4.4% in August."
    document = ExtractedDocument(
        title="Employment report",
        page_count=1,
        pages=[ExtractedPage(page_number=1, text=quote)],
    )
    proposal = RawLLMVerification(
        id="c_unemployment_multiple_values",
        claim_text="The September unemployment rate was 4.0%.",
        claim_type=ClaimType.NUMERIC,
        verdict=Verdict.SUPPORTED,
        claimed_value="4.0%",
        source_value="4.2%",
        page_number=1,
        evidence_quote=quote,
        explanation="The cited sentence supports the claim.",
    )

    audited = verify_claim_proposal(
        proposal, document, audit_id="audit-numeric-multiple-values"
    )

    assert audited.numeric_diff is not None
    assert audited.numeric_diff.discrepancy_detected is True
    assert audited.verdict == Verdict.CONTRADICTED


def test_table_year_column_corrects_unsupported_and_wrongly_supported_claims():
    headers = ["Projection", "2026", "2027", "2028", "2029", "Longer run"]
    rows = [
        [
            "Change in real gross domestic product",
            "2.9%",
            "2.5%",
            "2.2%",
            "2.3%",
            "2.2%",
        ],
        ["Federal funds rate", "4.1%", "4.6%", "3.4%", "3.1%", "3.0%"],
    ]
    searchable_rows = [
        " ".join(row) + "; " + "; ".join(
            f"{header}: {value}" for header, value in zip(headers, row)
        )
        for row in rows
    ]
    page = ExtractedPage(
        page_number=2,
        text="",
        tables=[
            ExtractedTable(
                page_number=2,
                table_index=0,
                headers=headers,
                rows=rows,
            )
        ],
        combined_text="\n".join(searchable_rows),
    )
    document = ExtractedDocument(title="SEP", page_count=1, pages=[page])

    cases = [
        ("GDP growth was 2.9% in 2026.", "2.9%", Verdict.SUPPORTED, "2.9%"),
        ("GDP growth was 2.2% in 2028.", "2.2%", Verdict.SUPPORTED, "2.2%"),
        ("GDP growth was 2.3% in 2029.", "2.3%", Verdict.SUPPORTED, "2.3%"),
        ("Long-run GDP growth is 2.2%.", "2.2%", Verdict.SUPPORTED, "2.2%"),
        (
            "The 2027 year-end federal funds rate is 4.1%.",
            "4.1%",
            Verdict.CONTRADICTED,
            "4.6%",
        ),
        (
            "The 2026 year-end federal funds rate is 4.1%.",
            "4.1%",
            Verdict.SUPPORTED,
            "4.1%",
        ),
    ]

    for index, (claim_text, claimed_value, expected_verdict, source_value) in enumerate(cases):
        proposal = RawLLMVerification(
            id=f"c{index}",
            claim_text=claim_text,
            claim_type=ClaimType.NUMERIC,
            verdict=(
                Verdict.UNSUPPORTED
                if expected_verdict == Verdict.SUPPORTED and index < 4
                else Verdict.SUPPORTED
            ),
            claimed_value=claimed_value,
            page_number=2 if index == 4 else None,
            evidence_quote=None,
        )

        audited = verify_claim_proposal(proposal, document, audit_id="sep-table-test")

        assert audited.verdict == expected_verdict
        assert audited.source_value == source_value
        assert audited.citation_verified is True
        assert audited.page_number == 2
        assert audited.evidence_quote is not None
        assert ("2027: 4.6%" in audited.evidence_quote) == (index >= 4)
        assert audited.numeric_diff is not None
        assert audited.numeric_diff.discrepancy_detected == (index == 4)


# ---------------------------------------------------------------------------
# Deterministic Trust Score Formula
# ---------------------------------------------------------------------------


def test_trust_score_formula_and_opinion_exclusion():
    # Exact formula: ((5*1.0 + 1*0.5 - 2*0.5) / 9) * 100 = 4.5 / 9 * 100 = 50
    c1 = ClaimCounts(supported=5, partial=1, contradicted=2, unsupported=1, opinion=1, total_verifiable=9)
    assert compute_trust_score(c1) == 50

    # Opinions MUST NOT affect denominator
    c2_no_op = ClaimCounts(supported=5, partial=1, contradicted=1, unsupported=1, opinion=0, total_verifiable=8)
    c2_many_op = ClaimCounts(supported=5, partial=1, contradicted=1, unsupported=1, opinion=12, total_verifiable=8)
    assert compute_trust_score(c2_no_op) == compute_trust_score(c2_many_op) == 62

    # All supported -> 100
    assert compute_trust_score(ClaimCounts(supported=6, total_verifiable=6)) == 100

    # All contradicted -> clamped to 0 (never negative)
    assert compute_trust_score(ClaimCounts(contradicted=4, total_verifiable=4)) == 0

    # Zero verifiable claims (only opinions) -> 0 without ZeroDivisionError
    assert compute_trust_score(ClaimCounts(opinion=3, total_verifiable=0)) == 0


# ---------------------------------------------------------------------------
# Full End-to-End Deterministic Audit Assembly
# ---------------------------------------------------------------------------


def test_build_audit_response_earnings_pack_end_to_end(earnings_doc):
    proposals = [
        RawLLMVerification(
            id="c1",
            claim_text="Total Q3 2026 revenue reached $4.2 billion.",
            claim_type=ClaimType.NUMERIC,
            verdict=Verdict.SUPPORTED,
            claimed_value="$4.2B",
            source_value="$4.2 billion",
            page_number=1,
            evidence_quote="Total Q3 revenue reached $4.2 billion, representing 18% year-over-year growth",
            explanation="Matches reported Q3 2026 total revenue.",
        ),
        RawLLMVerification(
            id="c2",
            claim_text="Q3 revenue grew 28% year-over-year.",
            claim_type=ClaimType.NUMERIC,
            verdict=Verdict.CONTRADICTED,
            claimed_value="28% YoY",
            source_value="18% YoY",
            page_number=1,
            evidence_quote="Total Q3 revenue reached $4.2 billion, representing 18% year-over-year growth",
            explanation="Source reports 18% YoY growth, not 28%.",
        ),
        RawLLMVerification(
            id="c3",
            claim_text="Non-GAAP gross margin expanded to 72.4%.",
            claim_type=ClaimType.NUMERIC,
            verdict=Verdict.CONTRADICTED,
            claimed_value="72.4%",
            source_value="64.2%",
            page_number=2,
            evidence_quote="Non-GAAP gross margin improved by 140 basis points year-over-year to 64.2%",
            explanation="Non-GAAP gross margin was 64.2%, not 72.4%.",
        ),
        RawLLMVerification(
            id="c4",
            claim_text="Cloud Infrastructure ARR expanded 24% YoY to $2.9 billion.",
            claim_type=ClaimType.NUMERIC,
            verdict=Verdict.SUPPORTED,
            claimed_value="$2.9B (+24% YoY)",
            source_value="$2.9 billion (+24% YoY)",
            page_number=1,
            evidence_quote="Cloud Infrastructure Annual Recurring Revenue (ARR) expanded to $2.9 billion, up 24% year-over-year",
            explanation="Confirmed verbatim on Page 1.",
        ),
        RawLLMVerification(
            id="c5",
            claim_text="Management raised FY 2027 revenue guidance to $20.5 billion.",
            claim_type=ClaimType.NUMERIC,
            verdict=Verdict.UNSUPPORTED,
            claimed_value="$20.5B",
            source_value=None,
            page_number=None,
            evidence_quote=None,
            explanation="Report states management has not issued formal FY 2027 guidance.",
        ),
        RawLLMVerification(
            id="c6",
            claim_text="Meridian delivered an impressive quarter that makes it an undisputed cloud leader.",
            claim_type=ClaimType.OPINION,
            verdict=Verdict.OPINION,
            explanation="Subjective marketing praise.",
        ),
    ]

    response = build_audit_response(
        audit_id="demo-earnings-001",
        document=earnings_doc,
        proposals=proposals,
        model_used="mock-verifier",
    )

    assert response.page_count == 3
    assert response.counts.supported == 2
    assert response.counts.contradicted == 2
    assert response.counts.unsupported == 1
    assert response.counts.partial == 0
    assert response.counts.opinion == 1
    assert response.counts.total_verifiable == 5
    # Formula: (2*1.0 + 0*0.5 - 2*0.5) / 5 * 100 = 1.0 / 5 * 100 = 20
    assert response.trust_score == 20
    assert all(
        c.citation_verified for c in response.claims if c.verdict in (Verdict.SUPPORTED, Verdict.CONTRADICTED)
    )
    assert all(
        c.highlight_image_url is not None
        for c in response.claims
        if c.verdict in (Verdict.SUPPORTED, Verdict.CONTRADICTED)
    )


def test_cross_pack_quotes_verify_on_clinical_and_lease_pdfs(clinical_doc, lease_doc):
    clinical_anchor = verify_quote_against_document(
        "findings demonstrate statistical association rather than causal proof that deploying CardioPulse-Net reduces 30-day stroke mortality",
        claimed_page=3,
        document=clinical_doc,
    )
    assert clinical_anchor.verified is True
    assert clinical_anchor.matched_page == 3

    lease_anchor = verify_quote_against_document(
        "submitted in writing at least 60 days prior to the proposed sublease start date",
        claimed_page=1,  # Deliberately wrong page -> should re-anchor to Page 2
        document=lease_doc,
    )
    assert lease_anchor.verified is True
    assert lease_anchor.matched_page == 2
    assert lease_anchor.reanchored is True


# ---------------------------------------------------------------------------
# Deterministic Omission Verification (Anti-Hallucination & Anti-False-Alarm)
# ---------------------------------------------------------------------------


def test_omission_verifier_anchors_reanchors_and_filters_hallucinations_and_false_alarms(lease_doc):
    summary = (
        "Monthly rent is $1,350 with a $1,350 security deposit returned within 30 days. "
        "Water and trash are included. Pet deposit is $300 non-refundable plus $35/month pet rent."
    )

    proposals = [
        # Valid high-risk omission (actually omitted from summary)
        RawLLMOmission(
            id="o1",
            title="Early Lease Termination Buyout ($2,700)",
            category=OmissionCategory.TERMINATION_LOCKIN,
            severity=OmissionSeverity.HIGH,
            omitted_detail="Early termination requires 60 days notice and $2,700 buyout.",
            key_value="$2,700 buyout",
            page_number=2,
            evidence_quote="Early Lease Termination Buyout equal to 2 months' rent ($2,700) 60 days advance written notice",
            why_it_matters="Major financial exit penalty omitted.",
        ),
        # Valid omission with WRONG page number (page 1 -> should re-anchor to page 2)
        RawLLMOmission(
            id="o2",
            title="Returned Payment NSF Fee ($35)",
            category=OmissionCategory.FEE_PENALTY,
            severity=OmissionSeverity.MEDIUM,
            omitted_detail="Returned payments incur a $35 NSF fee.",
            key_value="$35 NSF fee",
            page_number=1,
            evidence_quote="Returned electronic payments carry an additional $35 NSF fee.",
            why_it_matters="Hidden payment bounce penalty.",
        ),
        # False-alarm omission: summary ALREADY mentions Pet + $300 + $35/month -> must be DROPPED!
        RawLLMOmission(
            id="o3",
            title="Pet Deposit & Pet Rent ($300 + $35/mo)",
            category=OmissionCategory.FEE_PENALTY,
            severity=OmissionSeverity.MEDIUM,
            omitted_detail="Pets cost $300 deposit plus $35/month.",
            key_value="$300 + $35/month",
            page_number=2,
            evidence_quote="Pet Authorization $35/month pet rent + $300 non-refundable fee Written approval prior to move-in",
            why_it_matters="Already disclosed in summary.",
        ),
        # Hallucinated omission quote not in PDF -> must be DROPPED!
        RawLLMOmission(
            id="o4",
            title="Fabricated Pool Maintenance Fee ($400)",
            category=OmissionCategory.FEE_PENALTY,
            severity=OmissionSeverity.HIGH,
            omitted_detail="Tenants pay $400 annual rooftop pool fee.",
            key_value="$400",
            page_number=2,
            evidence_quote="Every tenant is assessed a mandatory $400 rooftop swimming pool surcharge.",
            why_it_matters="Fabricated.",
        ),
    ]

    verified = verify_omission_proposals(
        proposals=proposals,
        document=lease_doc,
        summary_text=summary,
        audit_id="audit-lease-1",
    )

    ids = [o.id for o in verified]
    assert ids == ["o1", "o2"]
    assert verified[0].page_number == 2
    assert verified[0].highlight_image_url == "/api/audit/audit-lease-1/page/2?omission_id=o1"
    assert verified[1].page_number == 2
    assert verified[1].reanchored_from_page == 1
    assert verified[1].highlight_image_url == "/api/audit/audit-lease-1/page/2?omission_id=o2"


# ---------------------------------------------------------------------------
# Runs 26-30 Regression Tests: Units, Paraphrases, Rounding, Hyphens, Labels
# ---------------------------------------------------------------------------


def test_run28_contract_paraphrases_and_unit_equivalences_do_not_false_contradict():
    """Paraphrases, word numbers, legal parentheticals, and equivalent units stay SUPPORTED."""
    cases = [
        # (claim_text, claimed_val, source_val, quote)
        (
            "Employment may be terminated at-will by either party.",
            "at-will",
            "without cause",
            "Either party may terminate employment without cause upon notice.",
        ),
        (
            "The non-compete covenant lasts for 1 year following separation.",
            "1 year",
            "12 months",
            "Executive agrees to a non-compete period of twelve (12) months after separation.",
        ),
        (
            "Severance continues for two years after a change in control.",
            "two years",
            "24 months",
            "Severance payments shall continue for 24 months following a change in control.",
        ),
        (
            "Severance runs for 6 months after termination.",
            "6 months",
            "180 days",
            "Severance benefits extend for 180 days following termination.",
        ),
        (
            "Notice must be given within 30 days of the breach.",
            "30 days",
            "thirty (30) days",
            "Written notice must be delivered within thirty (30) days of the breach.",
        ),
        (
            "The cure period is 2 weeks.",
            "2 weeks",
            "14 days",
            "The breaching party shall have 14 days to cure the default.",
        ),
        (
            "Non-solicitation runs for nine months.",
            "nine months",
            "9 months",
            "The non-solicitation obligation remains in effect for 9 months.",
        ),
        (
            "Margin improved by 1.4% year-over-year.",
            "1.4%",
            "140 bps",
            "Non-GAAP gross margin improved by 140 basis points year-over-year.",
        ),
        (
            "Base salary is $250000 per year under Section 4(b) and Section 409A.",
            "Section 4(b): $250000",
            "$250,000",
            "Company shall pay Executive an annual base salary of $250,000.",
        ),
        (
            "The agreement expires on Dec. 31, 2026.",
            "Dec. 31, 2026",
            "2026-12-31",
            "The initial term expires on 2026-12-31 unless renewed.",
        ),
    ]

    for idx, (claim_text, claimed_val, source_val, quote) in enumerate(cases):
        doc = ExtractedDocument(
            title="Employment Contract",
            page_count=1,
            pages=[ExtractedPage(page_number=1, text=quote)],
        )
        proposal = RawLLMVerification(
            id=f"c_r28_{idx}",
            claim_text=claim_text,
            claim_type=ClaimType.DATE if "expires" in claim_text else ClaimType.NUMERIC,
            verdict=Verdict.SUPPORTED,
            claimed_value=claimed_val,
            source_value=source_val,
            page_number=1,
            evidence_quote=quote,
            explanation="Confirmed by contract text.",
        )
        audited = verify_claim_proposal(proposal, doc, audit_id=f"audit-r28-{idx}")
        assert audited.citation_verified is True
        assert audited.verdict == Verdict.SUPPORTED, (
            f"Case {idx} falsely overridden: {claimed_val!r} vs {source_val!r} -> {audited.explanation}"
        )


def test_run28_real_contract_duration_and_currency_conflicts_still_contradicted():
    """Real duration and currency conflicts (e.g. 6 vs 9 months) still override SUPPORTED."""
    conflict_cases = [
        ("Severance lasts 6 months.", "6 months", "9 months", "Severance lasts nine months."),
        ("Notice period is 14 days.", "14 days", "60 days", "Notice period is sixty (60) days."),
        ("Severance runs for 1 year.", "1 year", "6 months", "Severance runs for 6 months."),
        ("Base salary is $100,000.", "$100,000", "$250,000", "Annual base salary is $250,000."),
    ]
    for idx, (claim_text, claimed_val, source_val, quote) in enumerate(conflict_cases):
        doc = ExtractedDocument(
            title="Employment Contract",
            page_count=1,
            pages=[ExtractedPage(page_number=1, text=quote)],
        )
        proposal = RawLLMVerification(
            id=f"c_r28_bad_{idx}",
            claim_text=claim_text,
            claim_type=ClaimType.NUMERIC,
            verdict=Verdict.SUPPORTED,
            claimed_value=claimed_val,
            source_value=source_val,
            page_number=1,
            evidence_quote=quote,
            explanation="Matched.",
        )
        audited = verify_claim_proposal(proposal, doc, audit_id=f"audit-r28-bad-{idx}")
        assert audited.verdict == Verdict.CONTRADICTED


def test_run27_and_run29_precision_aware_rounding_vs_planted_errors():
    """Legitimate coarser-precision rounding stays SUPPORTED; equal-precision errors stay CONTRADICTED."""
    rounding_ok_cases = [
        ("About 18% of respondents reported symptoms.", "18%", "18.3%", "A total of 18.3% of respondents reported symptoms."),
        ("25% of adults met criteria.", "25%", "24.6%", "Exactly 24.6% of adults met screening criteria."),
        ("Top-5 error was 6.7%.", "6.7%", "6.67%", "GoogLeNet achieved a top-5 error rate of 6.67%."),
        ("Total arrivals reached 3.5M visitors.", "3.5M", "3,484,053", "Total international arrivals reached 3,484,053 visitors."),
        ("Total arrivals reached 3.5 million visitors.", "3.5 million", "3,484,053", "Total international arrivals reached 3,484,053 visitors."),
        ("Total arrivals reached 3,500,000 visitors.", "3,500,000", "3,484,053", "Total international arrivals reached 3,484,053 visitors."),
    ]
    for idx, (claim_text, claimed_val, source_val, quote) in enumerate(rounding_ok_cases):
        doc = ExtractedDocument(
            title="StatCan Release",
            page_count=1,
            pages=[ExtractedPage(page_number=1, text=quote)],
        )
        proposal = RawLLMVerification(
            id=f"c_round_ok_{idx}",
            claim_text=claim_text,
            claim_type=ClaimType.NUMERIC,
            verdict=Verdict.SUPPORTED,
            claimed_value=claimed_val,
            source_value=source_val,
            page_number=1,
            evidence_quote=quote,
            explanation="Matches within standard rounding.",
        )
        audited = verify_claim_proposal(proposal, doc, audit_id=f"audit-round-ok-{idx}")
        assert audited.verdict == Verdict.SUPPORTED, (
            f"Rounding case {idx} falsely penalized: {claimed_val!r} vs {source_val!r}"
        )

    # Planted errors and out-of-range rounding MUST still be flagged CONTRADICTED
    error_cases = [
        ("GoogLeNet achieved 7.32% top-5 error.", "7.32%", "6.67%", "GoogLeNet achieved 6.67% top-5 error."),
        ("Overseas arrivals rose +3.2%.", "+3.2%", "+6.3%", "Overseas arrivals rose +6.3% year over year."),
        ("Overseas arrivals fell -3.2%.", "-3.2%", "+3.2%", "Overseas arrivals rose +3.2% year over year."),
        ("25% of adults met criteria.", "25%", "24.4%", "Exactly 24.4% of adults met screening criteria."),
        ("Total arrivals reached 3.2M visitors.", "3.2M", "3,484,053", "Total international arrivals reached 3,484,053 visitors."),
    ]
    for idx, (claim_text, claimed_val, source_val, quote) in enumerate(error_cases):
        doc = ExtractedDocument(
            title="StatCan Release",
            page_count=1,
            pages=[ExtractedPage(page_number=1, text=quote)],
        )
        proposal = RawLLMVerification(
            id=f"c_round_bad_{idx}",
            claim_text=claim_text,
            claim_type=ClaimType.NUMERIC,
            verdict=Verdict.SUPPORTED,
            claimed_value=claimed_val,
            source_value=source_val,
            page_number=1,
            evidence_quote=quote,
            explanation="Claimed match.",
        )
        audited = verify_claim_proposal(proposal, doc, audit_id=f"audit-round-bad-{idx}")
        assert audited.verdict == Verdict.CONTRADICTED, (
            f"Planted error {idx} missed: {claimed_val!r} vs {source_val!r}"
        )

    # Verbatim quote tampering with rounded value must STILL be rejected by quote integrity guard
    tamper_doc = ExtractedDocument(
        title="StatCan Release",
        page_count=1,
        pages=[ExtractedPage(page_number=1, text="A total of 18.3% of respondents reported symptoms in 2024.")],
    )
    tampered_anchor = verify_quote_against_document(
        "A total of 18% of respondents reported symptoms in 2024.",
        claimed_page=1,
        document=tamper_doc,
    )
    assert tampered_anchor.verified is False


def test_run27_table_numeric_evidence_accepts_whole_percent_rounding():
    headers = ["Indicator", "2024", "2025"]
    rows = [["Mental health distress rate", "18.3%", "19.1%"]]
    searchable = "Mental health distress rate 18.3% 19.1%; Indicator: Mental health distress rate; 2024: 18.3%; 2025: 19.1%"
    page = ExtractedPage(
        page_number=1,
        text="",
        tables=[ExtractedTable(page_number=1, table_index=0, headers=headers, rows=rows)],
        combined_text=searchable,
    )
    doc = ExtractedDocument(title="Mental Health Survey", page_count=1, pages=[page])
    proposal = RawLLMVerification(
        id="c_tbl_round",
        claim_text="The mental health distress rate was 18% in 2024.",
        claim_type=ClaimType.NUMERIC,
        verdict=Verdict.SUPPORTED,
        claimed_value="18%",
        page_number=1,
        evidence_quote=None,
    )
    audited = verify_claim_proposal(proposal, doc, audit_id="audit-tbl-round")
    assert audited.verdict == Verdict.SUPPORTED
    assert audited.source_value == "18.3%"


def test_run30_googlenet_labels_and_two_column_hyphenated_quotes():
    """Identifier labels (top-5, 1x1) do not trigger false numeric overrides; hyphenated PDF lines anchor cleanly."""
    two_col_page = (
        "Our deep convolu-\ntional neural network archi-\ntecture uses 1×1 convolutions for "
        "dimensi-\nonality reduction before expensive 3×3 and 5×5 convolutions, achieving a "
        "top-5 error of 6.67% on ILSVRC 2014."
    )
    doc = ExtractedDocument(
        title="Going Deeper with Convolutions (GoogLeNet)",
        page_count=1,
        pages=[ExtractedPage(page_number=1, text=two_col_page)],
    )

    clean_quote = (
        "Our deep convolutional neural network architecture uses 1x1 convolutions for "
        "dimensionality reduction before expensive 3x3 and 5x5 convolutions, achieving a "
        "top-5 error of 6.67% on ILSVRC 2014."
    )
    anchor = verify_quote_against_document(clean_quote, claimed_page=1, document=doc)
    assert anchor.verified is True
    assert anchor.match_confidence == 1.0

    # top-5 label in claimed_value alongside matching 6.67% must stay SUPPORTED
    good_proposal = RawLLMVerification(
        id="c_gnet_ok",
        claim_text="GoogLeNet achieves 6.67% top-5 error using 1x1 convolutions.",
        claim_type=ClaimType.NUMERIC,
        verdict=Verdict.SUPPORTED,
        claimed_value="top-5 error 6.67%",
        source_value="6.67%",
        page_number=1,
        evidence_quote=clean_quote,
        explanation="Confirmed in Section 4.",
    )
    audited_ok = verify_claim_proposal(good_proposal, doc, audit_id="audit-gnet-ok")
    assert audited_ok.citation_verified is True
    assert audited_ok.verdict == Verdict.SUPPORTED

    # Planted 7.32% vs 6.67% must still be overridden to CONTRADICTED
    bad_proposal = good_proposal.model_copy(
        update={
            "id": "c_gnet_bad",
            "claim_text": "GoogLeNet achieves 7.32% top-5 error.",
            "claimed_value": "top-5 error 7.32%",
        }
    )
    audited_bad = verify_claim_proposal(bad_proposal, doc, audit_id="audit-gnet-bad")
    assert audited_bad.verdict == Verdict.CONTRADICTED


def test_run30_omission_verifier_drops_placeholder_and_rounded_covered_items():
    page_text = "Total international arrivals reached 3,484,053 visitors in Q3."
    doc = ExtractedDocument(
        title="Travel Statistics",
        page_count=1,
        pages=[ExtractedPage(page_number=1, text=page_text)],
    )
    summary = "International arrivals reached 3.5M visitors in Q3."

    proposals = [
        # Template placeholder leak -> must be dropped
        RawLLMOmission(
            id="o_tpl",
            title="<concise specific title grounded in the source>",
            category=OmissionCategory.MATERIAL_TERM,
            severity=OmissionSeverity.MEDIUM,
            omitted_detail="Template artifact.",
            key_value=None,
            page_number=1,
            evidence_quote=page_text,
            why_it_matters="Placeholder.",
        ),
        # Already covered in summary via standard rounding (3.5M <-> 3,484,053) -> must be dropped
        RawLLMOmission(
            id="o_covered",
            title="International Arrivals Count (3,484,053)",
            category=OmissionCategory.MATERIAL_TERM,
            severity=OmissionSeverity.MEDIUM,
            omitted_detail="Total international arrivals were 3,484,053.",
            key_value="3,484,053",
            page_number=1,
            evidence_quote=page_text,
            why_it_matters="Already summarized as 3.5M.",
        ),
    ]
    verified = verify_omission_proposals(
        proposals=proposals,
        document=doc,
        summary_text=summary,
        audit_id="audit-r30-om",
    )
    assert verified == []


def test_prompt_guardrails_for_runs_26_to_30():
    from backend.app.llm_client import _OMISSIONS_SYSTEM_PROMPT, _VERIFY_SYSTEM_PROMPT

    assert "Omission Is NOT Contradiction" in _VERIFY_SYSTEM_PROMPT
    assert "Rounding & Unit Equivalence" in _VERIFY_SYSTEM_PROMPT
    assert "Strict Subject, Series & Qualifier Binding" in _VERIFY_SYSTEM_PROMPT
    assert "Zero External Knowledge" in _VERIFY_SYSTEM_PROMPT
    assert "$2,700" not in _OMISSIONS_SYSTEM_PROMPT
    assert '{"omissions": []}' in _OMISSIONS_SYSTEM_PROMPT
