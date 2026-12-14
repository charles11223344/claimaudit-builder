#!/usr/bin/env python3
"""Reproducible live-inference smoke test for Nebius Token Factory on ClaimAudit.

Usage:
    NEBIUS_API_KEY=... python scripts/smoke_nebius.py
    NEBIUS_API_KEY=... python scripts/smoke_nebius.py --model meta-llama/Llama-3.3-70B-Instruct --json
    python scripts/smoke_nebius.py --api-url https://claimaudit-builder.me

Exit codes:
    0 — Genuine live Nebius inference succeeded and deterministic checks passed.
    1 — Live request failed or verification assertions did not pass.
    2 — NEBIUS_API_KEY is not configured (skipped honestly without mocking).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

# Allow running directly from repository root without editable install
REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from dotenv import load_dotenv

from backend.app.doc_converters import plain_text_to_pdf_bytes
from backend.app.llm_client import (
    NEBIUS_DEFAULT_BASE_URL,
    LLMClient,
    LLMClientError,
    LLMConfigurationError,
    detect_provider_name,
    list_available_models,
    normalize_openai_base_url,
    select_supported_model,
)
from backend.app.pdf_engine import extract_pdf
from backend.app.retriever import DocumentRetriever
from backend.app.schemas import Verdict
from backend.app.verifier import build_audit_response

SMOKE_SOURCE_TITLE = "Nebius Live Verification — Q3 Earnings Excerpt"
SMOKE_SOURCE_TEXT = (
    "Aurora Cloud Systems — Q3 2026 Financial Highlights\n\n"
    "1. Revenue Performance: Total quarterly revenue reached $4.2 billion, "
    "representing 18% year-over-year growth driven by enterprise subscriptions.\n"
    "2. Profitability: GAAP gross margin was 64.2% in Q3 2026.\n"
    "3. Customer Contracts: Enterprise agreements include an early termination buyout "
    "fee equal to $2,700 per seat and a 60-day written notice requirement.\n"
)
SMOKE_SUMMARY_TEXT = (
    "Aurora Cloud Systems reported $4.2 billion in Q3 2026 revenue, "
    "with revenue growth accelerating to 28% year-over-year and GAAP gross margin of 64.2%."
)


async def run_direct_nebius_smoke(
    *,
    api_key: str,
    base_url: str,
    preferred_model: str | None,
) -> dict:
    normalized_url = normalize_openai_base_url(base_url)
    if detect_provider_name(normalized_url) != "nebius":
        raise LLMConfigurationError(
            f"Base URL {normalized_url!r} does not point to a Nebius Token Factory host."
        )

    catalog_t0 = time.perf_counter()
    available_models = await list_available_models(normalized_url, api_key)
    catalog_ms = round((time.perf_counter() - catalog_t0) * 1000.0, 1)
    selected_model = select_supported_model(available_models, preferred=preferred_model)

    pdf_bytes, fallback_title = plain_text_to_pdf_bytes(
        SMOKE_SOURCE_TEXT, title=SMOKE_SOURCE_TITLE
    )
    document = extract_pdf(pdf_bytes, fallback_title=fallback_title)
    retriever = DocumentRetriever(document, full_doc_page_limit=5)

    client = LLMClient(
        api_key=api_key,
        base_url=normalized_url,
        model=selected_model,
        mock_llm=False,
    )
    client.reset_telemetry()

    audit_t0 = time.perf_counter()
    decomposed = await client.decompose_claims(SMOKE_SUMMARY_TEXT, max_claims=10)
    proposals, omission_proposals = await asyncio.gather(
        client.verify_claims(claims=decomposed, document=document, retriever=retriever),
        client.detect_omissions(
            summary_text=SMOKE_SUMMARY_TEXT,
            document=document,
            retriever=retriever,
            max_omissions=5,
            lens="financial",
        ),
    )
    total_ms = (time.perf_counter() - audit_t0) * 1000.0
    inference = client.build_inference_metadata(total_elapsed_ms=total_ms)
    audit = build_audit_response(
        audit_id="nebius-smoke-test",
        document=document,
        proposals=proposals,
        omission_proposals=omission_proposals,
        summary_text=SMOKE_SUMMARY_TEXT,
        generated_summary=False,
        model_used=client.active_model_label,
        lens="financial",
        inference=inference,
    )

    contradictions = [c for c in audit.claims if c.verdict == Verdict.CONTRADICTED]
    supported = [c for c in audit.claims if c.verdict == Verdict.SUPPORTED]
    caught_28_vs_18 = any(
        ("28" in (c.claim_text or "") or "28" in (c.claimed_value or ""))
        and c.verdict == Verdict.CONTRADICTED
        for c in audit.claims
    )

    checks = {
        "live_mode": inference.mode == "live",
        "provider_is_nebius": inference.provider == "nebius",
        "fallback_not_used": inference.fallback_used is False,
        "llm_calls_positive": inference.llm_calls > 0,
        "caught_seeded_28_vs_18_contradiction": caught_28_vs_18,
        "verified_at_least_one_supported_claim": len(supported) >= 1,
    }
    passed = all(checks.values())

    return {
        "passed": passed,
        "target": "direct_nebius_token_factory",
        "base_url": normalized_url,
        "catalog_models_count": len(available_models),
        "catalog_latency_ms": catalog_ms,
        "requested_model": preferred_model,
        "selected_model": selected_model,
        "trust_score": audit.trust_score,
        "counts": audit.counts.model_dump(mode="json"),
        "omissions_found": len(audit.omissions),
        "inference": inference.model_dump(mode="json"),
        "checks": checks,
        "contradicted_claims": [
            {
                "id": c.id,
                "claim_text": c.claim_text,
                "claimed_value": c.claimed_value,
                "source_value": c.source_value,
                "page_number": c.page_number,
                "citation_verified": c.citation_verified,
            }
            for c in contradictions
        ],
    }


async def run_http_server_smoke(*, api_url: str, access_code: str | None) -> dict:
    import httpx

    base = api_url.rstrip("/")
    headers: dict[str, str] = {}
    if access_code:
        headers["X-Access-Code"] = access_code

    async with httpx.AsyncClient(timeout=120.0, follow_redirects=False) as http:
        health_resp = await http.get(f"{base}/api/health", headers=headers)
        health_resp.raise_for_status()
        health = health_resp.json()
        if not health.get("nebius_configured"):
            raise LLMConfigurationError(
                f"Server {base} reports nebius_configured=false (NEBIUS_API_KEY is unset on server)."
            )

        t0 = time.perf_counter()
        audit_resp = await http.post(
            f"{base}/api/audit",
            headers=headers,
            data={
                "source_text": SMOKE_SOURCE_TEXT,
                "source_title": SMOKE_SOURCE_TITLE,
                "summary_text": SMOKE_SUMMARY_TEXT,
                "lens": "financial",
                "provider": "nebius",
                "force_live": "true",
                "auto_generate_summary": "false",
            },
        )
        roundtrip_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        if not audit_resp.is_success:
            raise LLMClientError(
                f"POST {base}/api/audit failed with HTTP {audit_resp.status_code}: {audit_resp.text[:300]}"
            )
        audit = audit_resp.json()

    inference = audit.get("inference") or {}
    claims = audit.get("claims") or []
    caught_28_vs_18 = any(
        ("28" in (c.get("claim_text") or "") or "28" in (c.get("claimed_value") or ""))
        and c.get("verdict") == "CONTRADICTED"
        for c in claims
    )
    supported_count = sum(1 for c in claims if c.get("verdict") == "SUPPORTED")
    checks = {
        "live_mode": inference.get("mode") == "live",
        "provider_is_nebius": inference.get("provider") == "nebius",
        "fallback_not_used": inference.get("fallback_used") is False,
        "llm_calls_positive": int(inference.get("llm_calls") or 0) > 0,
        "caught_seeded_28_vs_18_contradiction": caught_28_vs_18,
        "verified_at_least_one_supported_claim": supported_count >= 1,
    }
    return {
        "passed": all(checks.values()),
        "target": base,
        "http_roundtrip_ms": roundtrip_ms,
        "selected_model": inference.get("model"),
        "trust_score": audit.get("trust_score"),
        "counts": audit.get("counts"),
        "omissions_found": len(audit.get("omissions") or []),
        "inference": inference,
        "checks": checks,
    }


def _print_human_report(report: dict) -> None:
    status = "PASS" if report["passed"] else "FAIL"
    inf = report.get("inference") or {}
    print(f"\n=== ClaimAudit Nebius Token Factory Smoke Test: {status} ===")
    print(f"Target:         {report.get('target')}")
    print(f"Selected model: {report.get('selected_model')}")
    if "catalog_models_count" in report:
        print(
            f"Model catalog:  {report['catalog_models_count']} models "
            f"(fetched in {report['catalog_latency_ms']} ms)"
        )
    print(
        f"Inference:      mode={inf.get('mode')} | provider={inf.get('provider')} | "
        f"fallback_used={inf.get('fallback_used')} | llm_calls={inf.get('llm_calls')} | "
        f"latency_ms={inf.get('latency_ms')} (llm={inf.get('llm_latency_ms')} ms)"
    )
    print(
        f"Audit verdict:  Trust Score={report.get('trust_score')}/100 | "
        f"counts={report.get('counts')} | omissions={report.get('omissions_found')}"
    )
    print("Checks:")
    for key, ok in (report.get("checks") or {}).items():
        print(f"  [{'OK' if ok else 'FAIL'}] {key}")


def main() -> int:
    load_dotenv(REPO_ROOT / ".env", override=False)

    parser = argparse.ArgumentParser(
        description="Reproducible live Nebius Token Factory inference smoke test for ClaimAudit."
    )
    parser.add_argument(
        "--base-url",
        default=os.getenv("NEBIUS_BASE_URL", NEBIUS_DEFAULT_BASE_URL),
        help="Nebius Token Factory OpenAI-compatible base URL.",
    )
    parser.add_argument(
        "--model",
        default=os.getenv("NEBIUS_MODEL") or None,
        help="Preferred Nebius model ID (validated dynamically against GET /v1/models).",
    )
    parser.add_argument(
        "--api-url",
        default=None,
        help="Optional deployed ClaimAudit base URL to verify via POST /api/audit (provider=nebius).",
    )
    parser.add_argument(
        "--access-code",
        default=os.getenv("OWNER_ACCESS_CODE") or None,
        help="Optional X-Access-Code when testing a rate-limited server via --api-url.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON output.",
    )
    args = parser.parse_args()

    try:
        if args.api_url:
            report = asyncio.run(
                run_http_server_smoke(api_url=args.api_url, access_code=args.access_code)
            )
        else:
            api_key = (os.getenv("NEBIUS_API_KEY") or "").strip()
            if not api_key:
                msg = (
                    "NEBIUS_API_KEY is not set in the environment or .env. "
                    "Skipping live Nebius smoke test without mocking. "
                    "Set NEBIUS_API_KEY (or pass --api-url against a server configured with NEBIUS_API_KEY) to run."
                )
                if args.json:
                    print(json.dumps({"passed": False, "skipped": True, "reason": msg}, indent=2))
                else:
                    print(f"[SKIPPED] {msg}", file=sys.stderr)
                return 2
            report = asyncio.run(
                run_direct_nebius_smoke(
                    api_key=api_key,
                    base_url=args.base_url,
                    preferred_model=args.model,
                )
            )
    except (LLMConfigurationError, LLMClientError) as exc:
        if args.json:
            print(json.dumps({"passed": False, "error": str(exc)}, indent=2))
        else:
            print(f"[ERROR] {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        if args.json:
            print(json.dumps({"passed": False, "error": f"{type(exc).__name__}: {exc}"}, indent=2))
        else:
            print(f"[ERROR] {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        _print_human_report(report)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
