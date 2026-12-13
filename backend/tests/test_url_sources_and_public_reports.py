"""Tests for arXiv / SEC EDGAR / public PDF URL normalization & opt-in shareable /r/{share_id} reports."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import httpx
import pymupdf as fitz
import pytest
from fastapi.testclient import TestClient

from backend.app import main as main_mod
from backend.app.config import settings
from backend.app.doc_converters import (
    _build_fetch_headers,
    fetch_url_as_pdf_bytes,
    html_to_pdf_bytes,
    normalize_document_source_url,
)
from backend.app.pdf_engine import extract_pdf
from backend.app.public_reports import PublicReportStore


def _make_sample_pdf_bytes(text: str = "GoogLeNet achieves 6.67% top-5 error on ILSVRC 2014.") -> bytes:
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), text, fontsize=11)
    raw = doc.tobytes()
    doc.close()
    return raw


# ---------------------------------------------------------------------------
# URL Normalization: arXiv, SEC EDGAR, OpenReview, ACL, GitHub, Drive, Dropbox
# ---------------------------------------------------------------------------


def test_normalize_document_source_urls_for_arxiv_sec_and_public_pdfs():
    # arXiv variants (modern, versioned, html, bare ID, legacy)
    assert normalize_document_source_url("https://arxiv.org/abs/1409.4842") == (
        "https://arxiv.org/pdf/1409.4842.pdf",
        "arxiv",
    )
    assert normalize_document_source_url("https://arxiv.org/html/2401.12345v2") == (
        "https://arxiv.org/pdf/2401.12345v2.pdf",
        "arxiv",
    )
    assert normalize_document_source_url("https://arxiv.org/pdf/1409.4842") == (
        "https://arxiv.org/pdf/1409.4842.pdf",
        "arxiv",
    )
    assert normalize_document_source_url("arXiv:1409.4842v6") == (
        "https://arxiv.org/pdf/1409.4842v6.pdf",
        "arxiv",
    )
    assert normalize_document_source_url("https://export.arxiv.org/abs/hep-th/9901001") == (
        "https://arxiv.org/pdf/hep-th/9901001.pdf",
        "arxiv",
    )

    # SEC EDGAR iXBRL wrapper -> direct Archives HTML document
    sec_ix = "https://www.sec.gov/ix?doc=/Archives/edgar/data/320193/000032019324000123/aapl-20240928.htm"
    assert normalize_document_source_url(sec_ix) == (
        "https://www.sec.gov/Archives/edgar/data/320193/000032019324000123/aapl-20240928.htm",
        "sec_edgar",
    )

    # SEC wrapper must NEVER redirect to an attacker or metadata host via doc=
    evil_ix = "https://www.sec.gov/ix?doc=http://169.254.169.254/latest/meta-data"
    norm_evil, kind_evil = normalize_document_source_url(evil_ix)
    assert norm_evil == evil_ix
    assert kind_evil == "sec_edgar"

    # OpenReview, ACL Anthology, GitHub PDF blob, Google Drive, Dropbox
    assert normalize_document_source_url("https://openreview.net/forum?id=AbCdEf123") == (
        "https://openreview.net/pdf?id=AbCdEf123",
        "openreview",
    )
    assert normalize_document_source_url("https://aclanthology.org/2023.acl-long.1/") == (
        "https://aclanthology.org/2023.acl-long.1.pdf",
        "acl",
    )
    assert normalize_document_source_url("https://github.com/org/repo/blob/main/docs/report.pdf") == (
        "https://raw.githubusercontent.com/org/repo/main/docs/report.pdf",
        "github_pdf",
    )
    assert normalize_document_source_url(
        "https://drive.google.com/file/d/1AbCdEfGhIjKlMnOpQrStUvWxYz/view?usp=sharing"
    ) == (
        "https://drive.google.com/uc?export=download&id=1AbCdEfGhIjKlMnOpQrStUvWxYz",
        "gdrive",
    )
    dbx_url, dbx_kind = normalize_document_source_url(
        "https://www.dropbox.com/s/xyz123/sample.pdf?dl=0"
    )
    assert dbx_kind == "dropbox"
    assert "dl=1" in dbx_url


def test_sec_edgar_headers_and_ixbrl_div_html_extraction(monkeypatch: pytest.MonkeyPatch):
    sec_headers = _build_fetch_headers("https://www.sec.gov/Archives/edgar/data/320193/aapl.htm")
    assert "contact@claimaudit-builder.me" in sec_headers["User-Agent"]
    assert not sec_headers["User-Agent"].startswith("Mozilla/")

    sec_html = """<!doctype html>
    <html>
      <head><title>Apple Inc. Form 10-K</title></head>
      <body>
        <ix:header><ix:hidden>HIDDEN_XBRL_METADATA_SHOULD_NOT_APPEAR</ix:hidden></ix:header>
        <div style="display:none"><span>HIDDEN_STYLE_NOISE_999999</span></div>
        <div><span>Item 7. Management Discussion and Analysis</span></div>
        <div>Total net sales reached $391.0 billion in fiscal year 2024, up 2.0% year-over-year.</div>
        <table>
          <tr><th>Segment</th><th>FY 2024</th><th>FY 2023</th></tr>
          <tr><td>Services</td><td>$96.2 billion</td><td>$85.2 billion</td></tr>
        </table>
      </body>
    </html>"""

    pdf_bytes, title = html_to_pdf_bytes(
        sec_html, "https://www.sec.gov/Archives/edgar/data/320193/aapl-20240928.htm"
    )
    assert "Apple Inc. Form 10-K" in title
    extracted = extract_pdf(pdf_bytes)
    full_text = " ".join(p.combined_text for p in extracted.pages)
    assert "$391.0 billion" in full_text
    assert "$96.2 billion" in full_text
    assert "HIDDEN_XBRL_METADATA_SHOULD_NOT_APPEAR" not in full_text
    assert "HIDDEN_STYLE_NOISE_999999" not in full_text

    # Mock full async fetch of arXiv /abs/ link -> auto-downloads /pdf/.pdf
    requested_urls: list[str] = []
    sample_pdf = _make_sample_pdf_bytes()

    class _FakeStreamResp:
        def __init__(self, url: str) -> None:
            self.status_code = 200
            self.headers = {"content-type": "application/pdf", "content-length": str(len(sample_pdf))}
            self.encoding = None
            requested_urls.append(url)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def aiter_bytes(self, chunk_size: int = 65536):
            yield sample_pdf

    class _FakeAsyncClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        def stream(self, method: str, url: str, headers: dict[str, str] | None = None):
            return _FakeStreamResp(url)

    monkeypatch.setattr(
        "backend.app.doc_converters.socket.getaddrinfo",
        lambda host, port: [(2, 1, 6, "", ("151.101.1.1", 443))],
    )
    monkeypatch.setattr(httpx, "AsyncClient", _FakeAsyncClient)

    fetched_bytes, fetched_title = asyncio.run(
        fetch_url_as_pdf_bytes("https://arxiv.org/abs/1409.4842")
    )
    assert requested_urls == ["https://arxiv.org/pdf/1409.4842.pdf"]
    assert fetched_bytes.startswith(b"%PDF-")
    assert fetched_title == "arXiv:1409.4842"


# ---------------------------------------------------------------------------
# Opt-In Shareable Read-Only Public Audit Reports (/r/{share_id})
# ---------------------------------------------------------------------------


def test_shareable_public_report_lifecycle_evidence_og_and_revocation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    store = PublicReportStore(local_dir=str(tmp_path / "reports"), offline_mode=True)
    monkeypatch.setattr(main_mod, "public_report_store", store)
    monkeypatch.setattr(main_mod.audit_cache, "_shared_store", None)
    monkeypatch.setattr(settings, "mock_llm", True)
    main_mod.audit_cache.clear()
    main_mod.heavy_rate_limiter.reset()

    with TestClient(main_mod.app) as client:
        # 1. Run an audit first
        audit_resp = client.post(
            "/api/audit",
            data={"sample_id": "earnings_q3", "auto_generate_summary": "false"},
        )
        assert audit_resp.status_code == 200
        audit_data = audit_resp.json()
        audit_id = audit_data["audit_id"]

        # 2. Publish opt-in shareable report WITH evidence screenshots & corrected summary
        share_resp = client.post(
            f"/api/audit/{audit_id}/share",
            json={
                "ttl_days": 7,
                "include_evidence_images": True,
                "corrected_summary": "Q3 revenue reached $4.2B (+18% YoY) with 64.2% gross margin.",
            },
        )
        assert share_resp.status_code == 200
        shared = share_resp.json()
        share_id = shared["share_id"]
        revoke_token = shared["revoke_token"]
        assert shared["share_path"] == f"/r/{share_id}"
        assert shared["include_evidence_images"] is True
        assert shared["evidence_image_count"] >= 1
        assert shared["storage_backend"] == "file"

        # 3. Fetch public read-only report JSON
        get_resp = client.get(f"/api/reports/{share_id}")
        assert get_resp.status_code == 200
        assert get_resp.headers.get("x-robots-tag") == "noindex, nofollow"
        pub = get_resp.json()
        assert pub["share_id"] == share_id
        assert pub["audit"]["trust_score"] == audit_data["trust_score"]
        assert pub["corrected_summary"].startswith("Q3 revenue reached")
        # Claims must point to public report evidence URLs, never private session /api/audit/ URLs
        ev_urls = [
            c["highlight_image_url"]
            for c in pub["audit"]["claims"]
            if c.get("highlight_image_url")
        ]
        assert len(ev_urls) >= 1
        assert all(u.startswith(f"/api/reports/{share_id}/evidence/") for u in ev_urls)

        # 4. Fetch a pre-rendered highlighted evidence screenshot
        img_resp = client.get(ev_urls[0])
        assert img_resp.status_code == 200
        assert img_resp.headers["content-type"] in ("image/png", "image/jpeg")
        assert len(img_resp.content) > 500
        assert img_resp.headers.get("x-robots-tag") == "noindex, nofollow"

        # 5. Fetch HTML page /r/{share_id} -> dynamic OG meta + noindex
        page_resp = client.get(f"/r/{share_id}")
        assert page_resp.status_code == 200
        assert page_resp.headers.get("x-robots-tag") == "noindex, nofollow"
        assert f"Trust Score {audit_data['trust_score']}/100" in page_resp.text
        assert 'property="og:title"' in page_resp.text
        assert 'name="robots" content="noindex, nofollow"' in page_resp.text

        # 6. Text-only privacy share (include_evidence_images=False) strips all screenshots
        text_only_resp = client.post(
            f"/api/audit/{audit_id}/share",
            json={"ttl_days": 30, "include_evidence_images": False},
        )
        assert text_only_resp.status_code == 200
        text_only = text_only_resp.json()
        assert text_only["include_evidence_images"] is False
        assert text_only["evidence_image_count"] == 0
        pub_text = client.get(f"/api/reports/{text_only['share_id']}").json()
        assert all(c["highlight_image_url"] is None for c in pub_text["audit"]["claims"])

        # 7. Revocation requires exact creator token
        assert client.delete(f"/api/reports/{share_id}").status_code == 403
        assert (
            client.delete(
                f"/api/reports/{share_id}", headers={"X-Revoke-Token": "wrong-token"}
            ).status_code
            == 403
        )
        del_resp = client.delete(
            f"/api/reports/{share_id}", headers={"X-Revoke-Token": revoke_token}
        )
        assert del_resp.status_code == 200
        assert del_resp.json()["revoked"] is True

        # 8. After revocation, report JSON and evidence screenshots return 404
        assert client.get(f"/api/reports/{share_id}").status_code == 404
        assert client.get(ev_urls[0]).status_code == 404

        # 9. Path traversal share_id rejected safely
        assert client.get("/api/reports/..%2Fetc%2Fpasswd").status_code == 404
