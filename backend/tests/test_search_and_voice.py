"""Comprehensive tests for authoritative source search (SEC/arXiv/Keenable),
focused page slicing, /api/search-audit, and microphone header policy."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

import httpx
import pymupdf as fitz
import pytest
from fastapi.testclient import TestClient

from backend.app import main as main_mod
from backend.app import source_search
from backend.app.doc_converters import html_to_pdf_bytes, plain_text_to_pdf_bytes
from backend.app.pdf_engine import extract_pdf
from backend.app.source_search import (
    SourceSearchCandidate,
    resolve_source_candidates,
    search_arxiv_paper,
    search_keenable_web,
    search_sec_edgar_filing,
    search_serper_web,
    search_web_sources,
    select_focused_pdf_pages,
)
from backend.app.visitor_stats import VisitorStatsStore
from fetchai_agent.service import AgentConfig, ClaimAuditAgentService


@pytest.fixture()
def isolated_env(monkeypatch):
    monkeypatch.setattr(main_mod.audit_cache, "_shared_store", None)
    main_mod.audit_cache.clear()
    monkeypatch.setattr(main_mod, "visitor_stats", VisitorStatsStore())
    monkeypatch.setattr(main_mod.settings, "mock_llm", True)
    monkeypatch.setattr(main_mod.settings, "llm_api_key", "")
    monkeypatch.setattr(main_mod.settings, "llm_fallback_api_key", "")
    monkeypatch.setattr(main_mod.settings, "nebius_api_key", "")
    monkeypatch.setattr(main_mod.settings, "offline_privacy_mode", False)
    monkeypatch.setattr(main_mod.settings, "disable_url_fetch", False)
    monkeypatch.setattr(main_mod.settings, "keenable_api_key", "")
    monkeypatch.setattr(main_mod.settings, "serper_api_key", "")
    main_mod.heavy_rate_limiter.reset()
    main_mod.quota_tracker.reset()
    main_mod.ask_quota_tracker.reset()
    return main_mod.app


def test_security_header_allows_microphone_self(isolated_env):
    client = TestClient(isolated_env)
    resp = client.get("/api/health")
    assert resp.status_code == 200
    pp = resp.headers.get("permissions-policy", "")
    assert "camera=(self)" in pp
    assert "microphone=(self)" in pp


def test_sec_edgar_lookup_arxiv_and_keenable_ssrf_guard(monkeypatch):
    async def _scenario():
        source_search._sec_tickers_cache = []
        source_search._sec_tickers_loaded_at = 0.0

        def _handler(request: httpx.Request) -> httpx.Response:
            u = str(request.url)
            if "company_tickers.json" in u:
                return httpx.Response(
                    200,
                    json={"0": {"cik_str": 789019, "ticker": "MSFT", "title": "MICROSOFT CORP"}},
                )
            if "CIK0000789019.json" in u:
                return httpx.Response(
                    200,
                    json={
                        "name": "MICROSOFT CORP",
                        "filings": {
                            "recent": {
                                "form": ["8-K", "10-Q"],
                                "accessionNumber": ["0000950170-26-000001", "0000950170-26-012345"],
                                "primaryDocument": ["item8k.htm", "msft-20260930.htm"],
                                "filingDate": ["2026-10-20", "2026-10-29"],
                                "primaryDocDescription": ["8-K", "10-Q"],
                            }
                        },
                    },
                )
            if "export.arxiv.org" in u:
                return httpx.Response(
                    200,
                    text=(
                        '<?xml version="1.0" encoding="UTF-8"?>'
                        '<feed xmlns="http://www.w3.org/2005/Atom">'
                        "<entry><id>http://arxiv.org/abs/1706.03762v7</id>"
                        "<title>Attention Is All You Need</title>"
                        "<summary>The dominant sequence transduction models...</summary>"
                        "<published>2017-06-12T17:57:34Z</published></entry></feed>"
                    ),
                )
            if "google.serper.dev" in u:
                assert request.headers.get("x-api-key") == "serper_test_123"
                import json as _json
                body = _json.loads(request.content.decode("utf-8"))
                if any(ord(ch) > 127 for ch in body.get("q", "")):
                    assert "gl" not in body
                return httpx.Response(
                    200,
                    json={
                        "organic": [
                            {
                                "title": "Private IP",
                                "link": "http://169.254.169.254/latest/meta-data",
                                "snippet": "blocked SSRF",
                            },
                            {
                                "title": "Microsoft Q1 Press Release",
                                "link": "https://investor.microsoft.com/earnings/fy26q1.pdf",
                                "snippet": "Intelligent Cloud revenue grew 21%...",
                                "date": "2026-10-29",
                            },
                        ]
                    },
                )
            if "api.keenable.ai" in u:
                assert request.headers.get("x-api-key") == "keen_test_123"
                return httpx.Response(
                    200,
                    json={
                        "results": [
                            {
                                "title": "Local Metadata",
                                "url": "http://169.254.169.254/latest/meta-data",
                                "snippet": "blocked SSRF",
                            },
                            {
                                "title": "Microsoft Investor Press Release",
                                "url": "https://www.microsoft.com/en-us/investor/earnings/fy-2026-q1/press-release",
                                "snippet": "Intelligent Cloud revenue increased 21%...",
                                "published_at": "2026-10-29T00:00:00Z",
                            },
                        ]
                    },
                )
            raise AssertionError(f"Unexpected URL: {u}")

        real_async_client = httpx.AsyncClient

        class _MockAsyncClient:
            def __init__(self, *args, **kwargs):
                self._transport = httpx.MockTransport(_handler)

            async def __aenter__(self):
                self._client = real_async_client(transport=self._transport)
                return self._client

            async def __aexit__(self, *args):
                await self._client.aclose()

        monkeypatch.setattr(source_search.httpx, "AsyncClient", _MockAsyncClient)
        monkeypatch.setattr(source_search.settings, "keenable_api_key", "keen_test_123")
        monkeypatch.setattr(source_search.settings, "serper_api_key", "serper_test_123")
        with patch.object(source_search, "validate_public_fetch_url", side_effect=lambda x: (_ for _ in ()).throw(ValueError("blocked")) if "169.254." in x else x):
            sec_cand = await search_sec_edgar_filing("微软")
            assert sec_cand is not None
            assert sec_cand.form_type == "10-Q"
            assert sec_cand.url == "https://www.sec.gov/Archives/edgar/data/789019/000095017026012345/msft-20260930.htm"

            typo_sec = await search_sec_edgar_filing("miscrosoft")
            assert typo_sec is not None
            assert typo_sec.form_type == "10-Q"

            non_ascii_serper = await search_serper_web("Énergie nucléaire France rapport 2026")
            assert len(non_ascii_serper) == 1

            arxiv_cands = await search_arxiv_paper("Attention Is All You Need")
            assert len(arxiv_cands) == 1
            assert arxiv_cands[0].url == "https://arxiv.org/pdf/1706.03762v7.pdf"

            serper_cands = await search_serper_web("Microsoft earnings cloud growth")
            assert len(serper_cands) == 1
            assert "169.254." not in serper_cands[0].url
            assert serper_cands[0].search_provider == "serper"

            keen_cands = await search_keenable_web("Microsoft earnings cloud growth")
            assert len(keen_cands) == 1
            assert "169.254." not in keen_cands[0].url
            assert keen_cands[0].search_provider == "keenable"

            merged_cands = await search_web_sources("Microsoft earnings cloud growth")
            assert {c.search_provider for c in merged_cands} == {"serper", "keenable"}
            assert merged_cands[0].url.startswith("https://investor.microsoft.com/")

            resolved = await resolve_source_candidates(
                source_hint="sec_edgar",
                company_or_topic="Microsoft",
                search_query="Microsoft Azure cloud growth",
            )
            assert resolved[0].source_kind == "sec_edgar"

    asyncio.run(_scenario())


def test_focused_html_and_long_pdf_slicing_keep_relevant_tables():
    # 1. Build a 40-page synthetic filing PDF where page 28 contains the Intelligent Cloud figure
    doc = fitz.open()
    for pno in range(1, 41):
        page = doc.new_page()
        if pno == 28:
            page.insert_text(
                fitz.Point(50, 72),
                "Segment Performance Table: Microsoft Intelligent Cloud / Azure revenue grew 21% year-over-year to $24.1 billion.",
            )
        else:
            page.insert_text(fitz.Point(50, 72), f"Routine boilerplate disclosure note section {pno}.")
    big_pdf = doc.tobytes()
    doc.close()

    sliced_bytes, orig_count, page_range = select_focused_pdf_pages(
        big_pdf,
        focus_query="Microsoft Intelligent Cloud Azure revenue growth 35%",
        max_pages=8,
    )
    assert orig_count == 40
    assert page_range is not None
    assert "28" in page_range
    extracted = extract_pdf(sliced_bytes, fallback_title="MSFT 10-Q")
    assert any("21%" in p.combined_text for p in extracted.pages)

    # 1b. Multilingual accented query focuses page 19 in an oversized PDF
    doc_fr = fitz.open()
    for pno in range(1, 35):
        page = doc_fr.new_page()
        if pno == 19:
            page.insert_text(
                fitz.Point(50, 72),
                "Rapport annuel sur la transition energetique et nucléaire: capacité 61,4 GW.",
            )
        else:
            page.insert_text(fitz.Point(50, 72), f"Note juridique standard section {pno}.")
    fr_pdf = doc_fr.tobytes()
    doc_fr.close()
    fr_sliced, _, fr_range = select_focused_pdf_pages(
        fr_pdf,
        focus_query="rapport nucléaire transition",
        max_pages=6,
    )
    assert fr_range is not None and "19" in fr_range
    assert len(fr_sliced) > 0

    # 2. Build large HTML filing (>600 blocks) where segment table sits near block 720
    filler = "".join(f"<p>Standard legal accounting disclosure paragraph number {i}.</p>" for i in range(700))
    target = (
        "<h2>Segment Results</h2>"
        "<p>Intelligent Cloud and Azure server products revenue increased 21% year-over-year in Q1.</p>"
    )
    html = f"<html><head><title>MSFT 10-Q</title></head><body><h1>Cover</h1>{filler}{target}</body></html>"
    html_pdf, _ = html_to_pdf_bytes(
        html,
        "https://www.sec.gov/Archives/edgar/data/789019/0001/msft.htm",
        focus_query="Microsoft Intelligent Cloud Azure revenue growth 35%",
    )
    html_doc = extract_pdf(html_pdf, fallback_title="MSFT 10-Q")
    full_text = " ".join(p.combined_text for p in html_doc.pages)
    assert "21%" in full_text


def test_search_audit_endpoint_and_fetchai_integration(isolated_env):
    filing_pdf, _ = plain_text_to_pdf_bytes(
        "Microsoft Corporation Form 10-Q. Segment Results: Intelligent Cloud / Azure revenue grew 21% year-over-year to $24.1 billion.",
        title="MICROSOFT CORP (MSFT) — SEC Form 10-Q (2026-10-29)",
    )
    mock_cand = SourceSearchCandidate(
        title="MICROSOFT CORP (MSFT) — SEC Form 10-Q (2026-10-29)",
        url="https://www.sec.gov/Archives/edgar/data/789019/000095017026012345/msft-10q.htm",
        source_kind="sec_edgar",
        search_provider="sec_edgar",
        snippet="Quarterly report",
        form_type="10-Q",
    )

    with (
        patch.object(main_mod, "resolve_source_candidates", new=AsyncMock(return_value=[mock_cand])),
        patch.object(
            main_mod,
            "fetch_url_as_pdf_bytes",
            new=AsyncMock(return_value=(filing_pdf, mock_cand.title)),
        ),
    ):
        client = TestClient(isolated_env)
        resp = client.post(
            "/api/search-audit",
            json={"query": "帮我查下微软最新财报，新闻说它云业务增长了 35%，是真的吗？"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["source_kind"] == "sec_edgar"
        assert data["search_provider"] == "sec_edgar"
        assert data["audit"]["counts"]["contradicted"] >= 1
        assert data["audit"]["trust_score"] == 0

        # Also verify Fetch.ai chat service routes that exact Chinese query end-to-end
        async def _agent_flow():
            transport = httpx.ASGITransport(app=isolated_env)
            svc = ClaimAuditAgentService(
                AgentConfig(api_base_url="http://testserver", rate_limit_requests=20),
                transport=transport,
            )
            r = await svc.handle_message(
                "agent1q_voice_search",
                "帮我查下微软最新财报，新闻说它云业务增长了 35%，是真的吗？",
            )
            assert r.ok is True
            assert r.action == "search_audit"
            assert "SEC Form 10-Q" in r.markdown
            assert "CONTRADICTED" in r.markdown

        asyncio.run(_agent_flow())
