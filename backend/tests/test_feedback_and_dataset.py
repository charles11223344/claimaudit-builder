"""Tests for anonymous text-free feedback labels and public synthetic dataset pipeline."""

from __future__ import annotations

import io
import json
from pathlib import Path
import random

import fitz
import pytest
from fastapi.testclient import TestClient

from backend.app import main as main_mod
from backend.app.config import settings
from backend.app.feedback import (
    LOG_PREFIX,
    MAX_EVENTS_PER_VISITOR_PER_DAY,
    FeedbackStore,
)
from eval.analyze_feedback import parse_feedback_lines
from eval.build_dataset import (
    PublicDocument,
    build_sft_examples,
    fetch_builtin_docs,
    generate_cases_for_document,
    html_to_text,
    paginate_text,
    tamper_sentence_number,
    write_jsonl,
)
from eval.run_benchmark import run_dataset_benchmark


def _make_simple_pdf(text: str) -> bytes:
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), text, fontsize=11)
    buf = io.BytesIO()
    doc.save(buf)
    doc.close()
    return buf.getvalue()


@pytest.fixture()
def isolated_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(main_mod.audit_cache, "_shared_store", None)
    monkeypatch.setattr(settings, "mock_llm", True)
    monkeypatch.setattr(settings, "owner_access_code", "secret-owner-pass")
    monkeypatch.setattr(settings, "access_codes", "")
    log_file = tmp_path / "feedback.jsonl"
    store = FeedbackStore(log_path=log_file, emit_stdout=True)
    monkeypatch.setattr(main_mod, "feedback_store", store)
    main_mod.audit_cache.clear()
    main_mod.quota_tracker.reset()
    with TestClient(main_mod.app) as client:
        yield client, store, log_file


def test_feedback_privacy_zero_user_text_and_forbids_free_text(
    isolated_client, capsys: pytest.CaptureFixture[str]
):
    client, store, log_file = isolated_client

    secret_name = "SECRET_PATIENT_ZEBRA_991"
    secret_addr = "CONFIDENTIAL_STREET_4200"
    secret_summary = "SUMMARY_TOKEN_OMEGA_77"
    secret_filename = "PRIVATE_UPLOAD_TOKEN_88.pdf"
    pdf_bytes = _make_simple_pdf(
        f"Lease for {secret_name} at {secret_addr}.\n"
        "Monthly rent is $1,500 due on the 1st. Early termination fee is $3,000."
    )
    audit_res = client.post(
        "/api/audit",
        files={"file": (secret_filename, pdf_bytes, "application/pdf")},
        data={
            "summary_text": f"{secret_summary}: Monthly rent is $1,500 due on the 1st.",
            "lens": "legal",
        },
        headers={"X-Forwarded-For": "203.0.113.77"},
    )
    assert audit_res.status_code == 200
    audit = audit_res.json()
    audit_id = audit["audit_id"]
    first_claim = audit["claims"][0]

    # Free-form extra text field MUST be rejected (HTTP 422)
    bad = client.post(
        f"/api/audit/{audit_id}/feedback",
        json={
            "item_id": first_claim["id"],
            "item_type": "claim",
            "vote": "down",
            "reason": "wrong_verdict",
            "comment": "SHOULD_NEVER_BE_ACCEPTED",
        },
    )
    assert bad.status_code == 422

    # Valid 👍 vote forces reason="correct" and expected_verdict=None
    capsys.readouterr()
    up = client.post(
        f"/api/audit/{audit_id}/feedback",
        json={
            "item_id": first_claim["id"],
            "item_type": "claim",
            "vote": "up",
            "reason": "wrong_page",
            "expected_verdict": "CONTRADICTED",
            "client": "web",
        },
        headers={"X-Forwarded-For": "203.0.113.77"},
    )
    assert up.status_code == 200
    up_body = up.json()
    assert up_body["accepted"] is True and up_body["duplicate"] is False and up_body["event_id"]

    # Exact duplicate vote is suppressed
    dup = client.post(
        f"/api/audit/{audit_id}/feedback",
        json={
            "item_id": first_claim["id"],
            "item_type": "claim",
            "vote": "up",
            "client": "web",
        },
        headers={"X-Forwarded-For": "203.0.113.77"},
    )
    assert dup.status_code == 200
    assert dup.json()["duplicate"] is True

    # Changing vote to 👎 with expected verdict records a second event
    down = client.post(
        f"/api/audit/{audit_id}/feedback",
        json={
            "item_id": first_claim["id"],
            "item_type": "claim",
            "vote": "down",
            "reason": "wrong_verdict",
            "expected_verdict": "CONTRADICTED",
            "client": "extension",
        },
        headers={"X-Forwarded-For": "203.0.113.77"},
    )
    assert down.status_code == 200
    assert down.json()["duplicate"] is False

    stdout_text = capsys.readouterr().out
    raw_log = log_file.read_text(encoding="utf-8")
    for blob in (raw_log, stdout_text):
        for forbidden in (
            secret_name,
            secret_addr,
            secret_summary,
            secret_filename,
            first_claim["claim_text"],
            "203.0.113.77",
            audit_id,
            "SHOULD_NEVER_BE_ACCEPTED",
        ):
            assert forbidden not in blob

    rows = [json.loads(line) for line in raw_log.splitlines() if line.strip()]
    assert len(rows) == 2
    assert rows[0]["vote"] == "up"
    assert rows[0]["reason"] == "correct"
    assert rows[0]["expected_verdict"] is None
    assert rows[0]["doc"]["source_kind"] == "pdf"
    assert rows[0]["doc"]["sample_id"] is None
    assert rows[0]["doc"]["lens"] == "legal"
    assert rows[0]["doc"]["is_reaudit"] is False
    assert rows[1]["vote"] == "down"
    assert rows[1]["reason"] == "wrong_verdict"
    assert rows[1]["expected_verdict"] == "CONTRADICTED"
    assert rows[1]["client"] == "extension"
    assert rows[0]["audit_ref"] == rows[1]["audit_ref"]

    # Verify log parser extracts prefixed stdout lines cleanly
    parsed = parse_feedback_lines(["INFO boot ok", *stdout_text.splitlines(), "other log"])
    assert len(parsed) == 2
    assert LOG_PREFIX in stdout_text


def test_feedback_omission_reaudit_auth_and_errors(
    isolated_client, monkeypatch: pytest.MonkeyPatch
):
    client, store, _ = isolated_client

    # Run built-in sample audit
    res = client.post("/api/audit", data={"sample_id": "student_lease"})
    assert res.status_code == 200
    audit = res.json()
    audit_id = audit["audit_id"]
    assert audit["omissions"], "student_lease demo should include omissions"
    om_id = audit["omissions"][0]["id"]

    # Omission feedback clears any accidentally supplied expected_verdict
    fb_om = client.post(
        f"/api/audit/{audit_id}/feedback",
        json={
            "item_id": om_id,
            "item_type": "omission",
            "vote": "down",
            "reason": "not_omitted",
            "expected_verdict": "SUPPORTED",
        },
    )
    assert fb_om.status_code == 200
    rec = store.events()[-1]
    assert rec["item_type"] == "omission"
    assert rec["expected_verdict"] is None
    assert rec["doc"]["source_kind"] == "sample"
    assert rec["doc"]["sample_id"] == "student_lease"

    # Re-audit preserves source_kind and flags is_reaudit=True
    re_res = client.post(
        f"/api/audit/{audit_id}/reaudit",
        json={"summary_text": "Monthly rent is $1,350 due on the 1st of every month."},
    )
    assert re_res.status_code == 200
    re_audit = re_res.json()
    fb_re = client.post(
        f"/api/audit/{re_audit['audit_id']}/feedback",
        json={
            "item_id": re_audit["claims"][0]["id"],
            "item_type": "claim",
            "vote": "up",
        },
    )
    assert fb_re.status_code == 200
    assert store.events()[-1]["doc"]["is_reaudit"] is True
    assert store.events()[-1]["doc"]["source_kind"] == "sample"

    # Missing audit or item returns 404
    assert (
        client.post(
            "/api/audit/nonexistent-id/feedback",
            json={"item_id": "c1", "item_type": "claim", "vote": "up"},
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"/api/audit/{audit_id}/feedback",
            json={"item_id": "missing_99", "item_type": "claim", "vote": "up"},
        ).status_code
        == 404
    )

    # Admin summary & export endpoints require valid access code
    assert client.get("/api/feedback/summary").status_code == 403
    assert client.get("/api/feedback/export").status_code == 403
    assert (
        client.get("/api/feedback/summary", headers={"X-Access-Code": "wrong"}).status_code == 403
    )

    summary_res = client.get(
        "/api/feedback/summary", headers={"X-Access-Code": "secret-owner-pass"}
    )
    assert summary_res.status_code == 200
    summary = summary_res.json()
    assert summary["total"] == 2
    assert summary["up"] == 1
    assert summary["down"] == 1
    assert summary["down_reasons"] == {"not_omitted": 1}

    export_res = client.get(
        "/api/feedback/export", headers={"X-Access-Code": "secret-owner-pass"}
    )
    assert export_res.status_code == 200
    assert export_res.headers["content-type"].startswith("application/x-ndjson")
    exported_lines = [l for l in export_res.text.splitlines() if l.strip()]
    assert len(exported_lines) == 2

    # When no access code is configured, admin endpoints stay locked (403)
    monkeypatch.setattr(settings, "owner_access_code", "")
    assert (
        client.get("/api/feedback/summary", headers={"X-Access-Code": "anything"}).status_code
        == 403
    )

    # Rate limit triggers HTTP 429 once daily cap is hit
    for k in list(store._per_visitor_counts.keys()):
        store._per_visitor_counts[k] = MAX_EVENTS_PER_VISITOR_PER_DAY
    limited = client.post(
        f"/api/audit/{audit_id}/feedback",
        json={
            "item_id": audit["claims"][0]["id"],
            "item_type": "claim",
            "vote": "down",
            "reason": "other",
        },
    )
    assert limited.status_code == 429

    # Privacy page discloses anonymous text-free feedback labels
    priv = client.get("/privacy")
    assert priv.status_code == 200
    assert "Anonymous Feedback Labels" in priv.text
    assert "No document text" in priv.text


def test_tamper_sentence_number_covers_all_numeric_kinds():
    rng = random.Random(123)
    samples = [
        ("Revenue rose 18.4% year-over-year in Q3.", "percent"),
        ("Buyout penalty equals $2,700 due prior to move-out.", "currency"),
        ("A total of N = 420 adult patients met inclusion criteria.", "sample_size"),
        ("Improvement was significant (DeLong test p = 0.018).", "pvalue"),
        ("Tenant must provide 60 days advance written notice.", "duration"),
    ]
    for sent, expected_kind in samples:
        mut = tamper_sentence_number(sent, rng)
        assert mut is not None, f"Failed to tamper: {sent}"
        assert mut["mutation_kind"] == expected_kind
        assert mut["tampered_quote"] != sent
        assert mut["claimed_value"] != mut["source_value"]


def test_public_dataset_pipeline_and_benchmark_roundtrip(tmp_path: Path):
    text = html_to_text(
        "<html><head><style>body{color:red}</style></head>"
        "<body><h1>Notice</h1><p>Fee is $75 after 3 days.</p><script>evil()</script></body></html>"
    )
    assert "Fee is $75 after 3 days." in text
    assert "evil" not in text and "color:red" not in text

    pages = paginate_text("\n".join(f"Paragraph {i}: sample text content." for i in range(200)), chars_per_page=400, max_pages=4)
    assert len(pages) == 4

    docs = fetch_builtin_docs()
    assert len(docs) == 3
    cases = []
    for d in docs:
        cases.extend(generate_cases_for_document(d, seed=2026))
    task_types = {c["task_type"] for c in cases}
    assert {
        "supported_exact",
        "tampered_number",
        "cross_page_reanchor",
        "fabricated_citation",
        "omission_true",
        "omission_false_alarm",
        "omission_hallucinated",
    }.issubset(task_types)

    # SFT export matches chat schema
    sft = build_sft_examples({d.doc_id: d for d in docs}, cases)
    assert len(sft) > 0
    first_msg_roles = [m["role"] for m in sft[0]["messages"]]
    assert first_msg_roles == ["system", "user", "assistant"]
    parsed_assistant = json.loads(sft[0]["messages"][2]["content"])
    assert parsed_assistant["verdict"] in {"SUPPORTED", "CONTRADICTED", "UNSUPPORTED"}

    # Benchmark runner works end-to-end on written JSONL
    docs_path = tmp_path / "public_docs.jsonl"
    bench_path = tmp_path / "public_benchmark.jsonl"
    write_jsonl(docs_path, (d.to_json_dict() for d in docs))
    write_jsonl(bench_path, cases)

    metrics = run_dataset_benchmark(bench_path, docs_path)
    assert metrics["documents"] == 3
    assert metrics["total_cases"] == len(cases)
    assert metrics["by_task"]["tampered_number"]["passed"] == metrics["by_task"]["tampered_number"]["total"]
    assert metrics["by_task"]["fabricated_citation"]["passed"] == metrics["by_task"]["fabricated_citation"]["total"]
    assert metrics["naive_tamper_baseline"]["caught"] == 0

    # Empty synthetic document produces zero cases cleanly
    empty_doc = PublicDocument(
        doc_id="empty",
        source="local",
        domain="general",
        title="Empty",
        source_url="local://empty",
        license_note="test",
        pages=["short"],
        fetched_at="2026-12-06T00:00:00+00:00",
    )
    assert generate_cases_for_document(empty_doc) == []


def test_audit_and_compare_cache_evict_by_total_byte_budget():
    from backend.app.pdf_engine import RenderedPageResult
    from backend.app.schemas import AuditResponse, ClaimCounts, DocumentCompareResponse

    def _dummy_audit(aid: str) -> AuditResponse:
        return AuditResponse(
            audit_id=aid,
            document_title="Doc",
            page_count=1,
            trust_score=100,
            counts=ClaimCounts(),
            claims=[],
        )

    def _dummy_compare(cid: str) -> DocumentCompareResponse:
        return DocumentCompareResponse(
            compare_id=cid,
            v1_title="v1",
            v2_title="v2",
            v1_page_count=1,
            v2_page_count=1,
            summary="ok",
        )

    # Budget of 100 KB: inserting three 45 KB audits keeps only the 2 newest (90 KB <= 100 KB)
    ac = main_mod.AuditCache(max_size=20, ttl_seconds=3600, max_bytes=100_000)
    ac.put("a1", b"x" * 45_000, _dummy_audit("a1"))
    e2 = ac.put("a2", b"y" * 45_000, _dummy_audit("a2"))
    assert len(ac) == 2 and ac.total_bytes == 90_000

    # Accessing a1 promotes it to MRU, so inserting a3 evicts a2 instead of a1
    assert ac.get("a1") is not None
    e3 = ac.put("a3", b"z" * 45_000, _dummy_audit("a3"))
    assert ac.get("a2") is None
    assert ac.get("a1") is not None
    assert ac.get("a3") is not None
    assert ac.total_bytes == 90_000

    # Caching a large rendered PNG on a3 pushes total over 100 KB and evicts a1
    big_png = RenderedPageResult(
        page_number=1,
        png_bytes=b"p" * 20_000,
        highlight_applied=True,
        highlight_method="exact",
        highlight_rect_count=1,
        width=100,
        height=100,
        matched_bboxes=(),
    )
    ac.cache_rendered_page(e3, (1, None), big_png)
    assert len(ac) == 1
    assert ac.get("a1") is None
    assert ac.get("a3") is not None
    assert ac.total_bytes == 65_000

    # Single entry larger than budget is still retained (never drops active session)
    ac.put("huge", b"h" * 150_000, _dummy_audit("huge"))
    assert len(ac) == 1
    assert ac.get("huge") is not None
    assert e2.audit_id == "a2"

    # CompareCache enforces v1 + v2 + PNG byte budget identically
    cc = main_mod.CompareCache(max_size=10, ttl_seconds=3600, max_bytes=100_000)
    cc.put("c1", b"1" * 30_000, b"2" * 30_000, _dummy_compare("c1"))
    cc.put("c2", b"3" * 30_000, b"4" * 30_000, _dummy_compare("c2"))
    assert len(cc) == 1
    assert cc.get("c1") is None
    assert cc.get("c2") is not None
    assert cc.total_bytes == 60_000


def _make_multipage_pdf(num_pages: int, prefix: str = "Section") -> bytes:
    doc = fitz.open()
    for i in range(1, num_pages + 1):
        pg = doc.new_page()
        pg.insert_text(
            (72, 72),
            f"{prefix} Page {i}\nMonthly fee on page {i} is ${1000 + i * 10}. Notice is 30 days.",
            fontsize=11,
        )
    buf = io.BytesIO()
    doc.save(buf)
    doc.close()
    return buf.getvalue()


def test_page_range_slicing_and_oversized_page_audit(isolated_client):
    from backend.app.pdf_engine import PDFValidationError, parse_page_range, slice_pdf_pages

    client, _, _ = isolated_client

    pages, label = parse_page_range("1-3, 7, 9–10", total_pages=20, max_pages=10)
    assert pages == [1, 2, 3, 7, 9, 10]
    assert label == "1-3, 7, 9-10"

    # Clamps end beyond total_pages while respecting max_pages
    pages2, label2 = parse_page_range("18-50", total_pages=20, max_pages=5)
    assert pages2 == [18, 19, 20]
    assert label2 == "18-20"

    with pytest.raises(PDFValidationError):
        parse_page_range("1-35", total_pages=50, max_pages=30)
    with pytest.raises(PDFValidationError):
        parse_page_range("10-5", total_pages=20, max_pages=10)
    with pytest.raises(PDFValidationError):
        parse_page_range("abc", total_pages=20, max_pages=10)
    with pytest.raises(PDFValidationError):
        parse_page_range("99", total_pages=20, max_pages=10)

    big_pdf = _make_multipage_pdf(45, prefix="Annual Report")

    # Without page_range, 45-page PDF is rejected with helpful page-range hint
    r_fail = client.post(
        "/api/audit",
        files={"file": ("report_45p.pdf", big_pdf, "application/pdf")},
        data={"summary_text": "Monthly fee is $1,310 with 30 days notice."},
    )
    assert r_fail.status_code == 400
    assert "45 pages" in r_fail.json()["detail"]
    assert "page range" in r_fail.json()["detail"].lower()

    # With page_range="31-40", succeeds cleanly and records metadata
    r_ok = client.post(
        "/api/audit",
        files={"file": ("report_45p.pdf", big_pdf, "application/pdf")},
        data={
            "page_range": "31-40",
            "summary_text": "Monthly fee is $1,310 with 30 days notice.",
        },
    )
    assert r_ok.status_code == 200
    body = r_ok.json()
    assert body["page_count"] == 10
    assert body["original_page_count"] == 45
    assert body["source_page_range"] == "31-40"

    # Direct slice helper preserves exact extracted page count
    sliced, orig_count, range_label = slice_pdf_pages(big_pdf, "1-2, 45", max_pages=30)
    assert orig_count == 45 and range_label == "1-2, 45"
    with fitz.open(stream=sliced, filetype="pdf") as d:
        assert d.page_count == 3
        assert "Page 45" in d[2].get_text("text")


def test_paste_plain_text_source_and_compare_pdf_export(isolated_client):
    client, store, _ = isolated_client

    pasted = (
        "# 房屋租赁补充协议\n\n"
        "Monthly rent is $1,800 due on the 1st of each month. "
        "提前退租违约金为两个月租金（$3,600），需提前 60 天书面通知。"
    )
    res = client.post(
        "/api/audit",
        data={
            "source_text": pasted,
            "source_title": "Lease Addendum",
            "summary_text": "Monthly rent is $1,800 due on the 1st.",
            "lens": "legal",
        },
    )
    assert res.status_code == 200
    audit = res.json()
    assert audit["document_title"] == "Lease Addendum"
    assert audit["page_count"] >= 1

    # Verify page preview PNG renders cleanly for pasted text PDF
    pg_res = client.get(f"/api/audit/{audit['audit_id']}/page/1")
    assert pg_res.status_code == 200
    assert pg_res.headers["content-type"] == "image/png"

    # Feedback records source_kind="text" without storing pasted content
    fb = client.post(
        f"/api/audit/{audit['audit_id']}/feedback",
        json={"item_id": audit["claims"][0]["id"], "item_type": "claim", "vote": "up"},
    )
    assert fb.status_code == 200
    assert store.events()[-1]["doc"]["source_kind"] == "text"

    # Too-short pasted text returns 400
    short_res = client.post(
        "/api/audit",
        data={"source_text": "too short", "summary_text": "Summary text here."},
    )
    assert short_res.status_code == 400

    # Sample comparison + PDF diff report export
    cmp_res = client.post("/api/compare", data={"sample_compare": "true"})
    assert cmp_res.status_code == 200
    cmp_data = cmp_res.json()
    assert cmp_data["changes"]

    pdf_res = client.get(f"/api/compare/{cmp_data['compare_id']}/export/pdf")
    assert pdf_res.status_code == 200
    assert pdf_res.headers["content-type"] == "application/pdf"
    assert pdf_res.content[:5] == b"%PDF-"
    with fitz.open(stream=pdf_res.content, filetype="pdf") as pdf_doc:
        assert pdf_doc.page_count >= 1
        assert "Version Diff Report" in pdf_doc[0].get_text("text")

    assert client.get("/api/compare/nonexistent/export/pdf").status_code == 404

    # Compare also supports v1_page_range / v2_page_range on >30-page PDFs
    v1_big = _make_multipage_pdf(35, prefix="Policy v1")
    v2_big = _make_multipage_pdf(35, prefix="Policy v2")
    cmp_range = client.post(
        "/api/compare",
        files={
            "file_v1": ("v1.pdf", v1_big, "application/pdf"),
            "file_v2": ("v2.pdf", v2_big, "application/pdf"),
        },
        data={"v1_page_range": "1-3", "v2_page_range": "1-3"},
    )
    assert cmp_range.status_code == 200
    assert cmp_range.json()["v1_page_count"] == 3
    assert cmp_range.json()["v2_page_count"] == 3


