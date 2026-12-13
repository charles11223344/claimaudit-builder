"""Regression tests for High (1-3) and Medium (4-7) security hardening fixes."""

from __future__ import annotations

import asyncio
import io
import json
import zipfile
from types import SimpleNamespace
from typing import Any

import httpx
import pymupdf as fitz
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from backend.app.config import settings
from backend.app.doc_converters import (
    _MAX_DOCX_XML_BYTES,
    docx_to_pdf_bytes,
    fetch_url_as_pdf_bytes,
    validate_public_fetch_url,
)
from backend.app.llm_client import LLMClient
from backend.app.main import (
    MAX_SUMMARY_CHARS,
    app,
    ask_quota_tracker,
    audit_cache,
    heavy_rate_limiter,
    quota_tracker,
)
from backend.app.pdf_engine import PDFValidationError
from backend.app.quota import extract_client_ip


def _make_pdf(text: str = "Quarterly revenue rose 18% to $4.2 billion in Q3 2026.") -> bytes:
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), text, fontsize=11)
    raw = doc.tobytes()
    doc.close()
    return raw


@pytest.fixture
def sec_client(monkeypatch):
    monkeypatch.setattr(audit_cache, "_shared_store", None)
    audit_cache.clear()
    quota_tracker.reset()
    ask_quota_tracker.reset()
    heavy_rate_limiter.reset()
    monkeypatch.setattr(settings, "mock_llm", True)
    monkeypatch.setattr(settings, "offline_privacy_mode", False)
    with TestClient(app) as client:
        yield client
    audit_cache.clear()
    quota_tracker.reset()
    ask_quota_tracker.reset()
    heavy_rate_limiter.reset()


def test_extract_client_ip_uses_rightmost_proxy_hop_and_strips_azure_envoy_port():
    # Spoofed leftmost X-Forwarded-For IP must be ignored; rightmost real proxy hop wins
    req_spoofed = SimpleNamespace(
        headers={"x-forwarded-for": "1.2.3.4, 198.51.100.77:54321"},
        client=SimpleNamespace(host="10.0.0.5"),
    )
    assert extract_client_ip(req_spoofed) == "198.51.100.77"  # type: ignore[arg-type]

    # Single-hop Azure Envoy IPv6 with port
    req_ipv6 = SimpleNamespace(
        headers={"x-forwarded-for": "203.0.113.1, [2001:db8::42]:44321"},
        client=SimpleNamespace(host="10.0.0.5"),
    )
    assert extract_client_ip(req_ipv6) == "2001:db8::42"  # type: ignore[arg-type]

    # IPv4-mapped IPv6 unwraps cleanly
    req_mapped = SimpleNamespace(
        headers={"x-forwarded-for": "::ffff:198.51.100.12"},
        client=SimpleNamespace(host="10.0.0.5"),
    )
    assert extract_client_ip(req_mapped) == "198.51.100.12"  # type: ignore[arg-type]


def test_byok_ssrf_blocks_localhost_private_ips_ports_credentials_and_dns(sec_client, monkeypatch):
    bad_urls = [
        "http://localhost:11434/v1",
        "http://127.0.0.1:8080/v1",
        "https://10.0.0.5/v1",
        "https://172.16.0.10/v1",
        "https://192.168.1.1/v1",
        "https://[::ffff:169.254.169.254]/v1",
        "https://api.openai.com:8443/v1",
        "https://user:pass@api.openai.com/v1",
        "https://internal.service.local/v1",
        "https://app.azurecontainerapps.internal/v1",
    ]
    for bad in bad_urls:
        r = sec_client.post(
            "/api/audit",
            data={"sample_id": "earnings_q3"},
            headers={"X-LLM-API-Key": "sk-test", "X-LLM-Base-Url": bad},
        )
        assert r.status_code == 400, f"Expected 400 for BYOK URL {bad}, got {r.status_code}"

    # DNS resolving to private IP must also be rejected
    monkeypatch.setattr(
        "backend.app.main.socket.getaddrinfo",
        lambda host, port: [(2, 1, 6, "", ("10.20.30.40", 443))],
    )
    r_dns = sec_client.post(
        "/api/audit",
        data={"sample_id": "earnings_q3"},
        headers={"X-LLM-API-Key": "sk-test", "X-LLM-Base-Url": "https://rebind.example.com/v1"},
    )
    assert r_dns.status_code == 400

    # Localhost IS allowed only when OFFLINE_PRIVACY_MODE=true
    monkeypatch.setattr(settings, "offline_privacy_mode", True)
    from backend.app.main import _validate_custom_base_url

    assert _validate_custom_base_url("http://localhost:11434/v1") == "http://localhost:11434/v1"

    # LLM HTTP client must disable redirects to prevent redirect-based SSRF
    built = LLMClient._build_async_client("sk-test", "https://api.openai.com/v1")
    assert getattr(built._client, "follow_redirects", True) is False


def test_live_quota_enforced_on_rewrite_reaudit_and_ask(sec_client, monkeypatch):
    monkeypatch.setattr(settings, "mock_llm", False)
    monkeypatch.setattr(settings, "llm_api_key", "sk-server-live-test")
    monkeypatch.setattr(settings, "daily_live_limit_per_visitor", 2)
    monkeypatch.setattr(settings, "daily_global_live_limit", 10)
    monkeypatch.setattr(settings, "daily_ask_limit_per_visitor", 1)
    monkeypatch.setattr(settings, "daily_global_ask_limit", 5)

    class _FakeCompletions:
        async def create(self, **kwargs: Any) -> Any:
            sys_prompt = kwargs["messages"][0]["content"]
            if "claim decomposer" in sys_prompt:
                body = {
                    "claims": [
                        {
                            "id": "c1",
                            "claim_text": "Revenue rose 18% to $4.2 billion.",
                            "claim_type": "numeric",
                            "claimed_value": "18%",
                        }
                    ]
                }
            elif "reverse omission" in sys_prompt:
                body = {"omissions": []}
            elif "precision editor" in sys_prompt:
                body = {
                    "corrected_summary": "Quarterly revenue rose 18% to $4.2 billion in Q3 2026.",
                    "changes_applied": ["Verified exact revenue growth."],
                }
            elif "grounded document analyst" in sys_prompt:
                body = {
                    "answer": "Revenue rose 18% to $4.2 billion.",
                    "found_in_document": True,
                    "citations": [
                        {
                            "page_number": 1,
                            "evidence_quote": "Quarterly revenue rose 18% to $4.2 billion in Q3 2026.",
                        }
                    ],
                }
            else:
                body = {
                    "verdict": "SUPPORTED",
                    "claimed_value": "18%",
                    "source_value": "18%",
                    "page_number": 1,
                    "evidence_quote": "Quarterly revenue rose 18% to $4.2 billion in Q3 2026.",
                    "explanation": "Matches source.",
                }
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(body)))]
            )

    fake_openai = SimpleNamespace(chat=SimpleNamespace(completions=_FakeCompletions()))
    monkeypatch.setattr(LLMClient, "_get_async_client", lambda self: fake_openai)

    pdf = _make_pdf()
    headers = {"X-Forwarded-For": "198.51.100.55"}

    # Slot 1/2: initial live audit
    r1 = sec_client.post(
        "/api/audit",
        files={"file": ("q3.pdf", pdf, "application/pdf")},
        data={"summary_text": "Revenue rose 18% to $4.2 billion."},
        headers=headers,
    )
    assert r1.status_code == 200
    audit_id = r1.json()["audit_id"]

    # Slot 2/2: live /reaudit consumes the 2nd slot
    r2 = sec_client.post(
        f"/api/audit/{audit_id}/reaudit",
        json={"summary_text": "Revenue rose 18% to $4.2 billion in Q3 2026."},
        headers=headers,
    )
    assert r2.status_code == 200

    # Quota exhausted (2/2): another /reaudit AND uncached /rewrite must be rejected with HTTP 429
    r3 = sec_client.post(
        f"/api/audit/{audit_id}/reaudit",
        json={"summary_text": "Another reaudit attempt after limit."},
        headers=headers,
    )
    assert r3.status_code == 429

    r4 = sec_client.post(f"/api/audit/{audit_id}/rewrite", headers=headers)
    assert r4.status_code == 429

    # Dedicated /ask quota (limit=1): 1st succeeds, 2nd returns 429
    a1 = sec_client.post(
        f"/api/audit/{audit_id}/ask",
        json={"question": "What was revenue growth?"},
        headers=headers,
    )
    assert a1.status_code == 200

    a2 = sec_client.post(
        f"/api/audit/{audit_id}/ask",
        json={"question": "Second question exceeds daily ask cap?"},
        headers=headers,
    )
    assert a2.status_code == 429


def test_security_headers_and_tightened_cors(sec_client):
    r_priv = sec_client.get("/privacy", headers={"X-Forwarded-Proto": "https"})
    assert r_priv.status_code == 200
    assert r_priv.headers.get("x-content-type-options") == "nosniff"
    assert r_priv.headers.get("x-frame-options") == "DENY"
    assert r_priv.headers.get("referrer-policy") == "strict-origin-when-cross-origin"
    assert "camera=(self)" in (r_priv.headers.get("permissions-policy") or "")
    assert "max-age=31536000" in (r_priv.headers.get("strict-transport-security") or "")
    csp = r_priv.headers.get("content-security-policy") or ""
    assert "default-src 'self'" in csp
    assert "frame-ancestors 'none'" in csp

    # CORS must NOT expose allow-credentials: true to arbitrary Chrome extensions
    ext_origin = "chrome-extension://abcdefghijklmnopqrstuvwxyzabcdef"
    preflight = sec_client.options(
        "/api/audit",
        headers={
            "Origin": ext_origin,
            "Access-Control-Request-Method": "POST",
        },
    )
    assert preflight.status_code == 200
    assert preflight.headers.get("access-control-allow-credentials") != "true"


def test_summary_length_cap_and_heavy_rate_limit(sec_client, monkeypatch):
    # Oversized summary_text rejected with HTTP 400
    huge = "A" * (MAX_SUMMARY_CHARS + 10)
    r_big = sec_client.post(
        "/api/audit",
        data={"sample_id": "earnings_q3", "summary_text": huge},
    )
    assert r_big.status_code == 400

    # Sliding-window rate limiter blocks bursts
    monkeypatch.setattr(settings, "heavy_op_rate_limit_per_10m", 2)
    h = {"X-Forwarded-For": "198.51.100.99"}
    assert sec_client.post("/api/audit", data={"sample_id": "earnings_q3"}, headers=h).status_code == 200
    assert sec_client.post("/api/audit", data={"sample_id": "earnings_q3"}, headers=h).status_code == 200
    assert sec_client.post("/api/audit", data={"sample_id": "earnings_q3"}, headers=h).status_code == 429


def test_url_ssrf_ports_streaming_cap_and_docx_bomb_and_pillow_cap(monkeypatch):
    # Non-standard port and embedded credentials must be rejected
    with pytest.raises(PDFValidationError):
        validate_public_fetch_url("https://example.com:8443/doc.pdf")
    with pytest.raises(PDFValidationError):
        validate_public_fetch_url("https://user:pass@example.com/doc.pdf")
    with pytest.raises(PDFValidationError):
        validate_public_fetch_url("https://[::ffff:169.254.169.254]/latest")

    # Streaming PDF cap rejects oversized remote PDF before full buffering
    monkeypatch.setattr(
        "backend.app.doc_converters.validate_public_fetch_url",
        lambda u: u,
    )

    def _huge_pdf_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "application/pdf"},
            content=b"%PDF-1.4\n" + b"0" * (2 * 1024 * 1024),
        )

    orig_async_client = httpx.AsyncClient

    def _patched_client(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(_huge_pdf_handler)
        return orig_async_client(*args, **kwargs)

    monkeypatch.setattr("backend.app.doc_converters.httpx.AsyncClient", _patched_client)
    with pytest.raises(PDFValidationError, match="maximum allowed file size"):
        asyncio.run(fetch_url_as_pdf_bytes("https://example.com/big.pdf", max_pdf_bytes=128 * 1024))

    # DOCX decompressed XML bomb (>15 MB) rejected
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", b"<w:document>" + b"A" * (_MAX_DOCX_XML_BYTES + 100) + b"</w:document>")
    with pytest.raises(PDFValidationError, match="too large"):
        docx_to_pdf_bytes(buf.getvalue())

    # Pillow decompression ceiling tightened
    assert Image.MAX_IMAGE_PIXELS == 36_000_000
