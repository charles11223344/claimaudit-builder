"""Tests for claimaudit Python SDK, MCP stdio server, AI Summary Battle API,
offline privacy mode, and LoRA SFT split loader."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import fitz
import pytest
from fastapi.testclient import TestClient

import claimaudit
from backend.app import main as main_mod
from backend.app.config import settings
from backend.app.samples import ensure_sample_pdfs, load_sample_pack
from claimaudit.mcp_server import handle_jsonrpc_message
from eval.build_dataset import (
    build_sft_examples,
    fetch_builtin_docs,
    generate_cases_for_document,
    write_jsonl,
)
from training.finetune_lora import load_sft_splits


@pytest.fixture()
def lease_pdf_path(tmp_path: Path) -> Path:
    ensure_sample_pdfs()
    _, raw = load_sample_pack("student_lease")
    out = tmp_path / "lease.pdf"
    out.write_bytes(raw)
    return out


def test_python_sdk_deterministic_verification_and_annotation(
    lease_pdf_path: Path, tmp_path: Path
):
    doc, pdf_bytes = claimaudit.load_document(lease_pdf_path)
    assert doc.page_count == 2

    # Valid verbatim quote cited on WRONG page -> re-anchored from p.1 to p.2
    ok_anchor = claimaudit.verify_quote(
        doc,
        "Returned electronic payments carry an additional $35 NSF fee.",
        claimed_page=1,
    )
    assert ok_anchor.verified is True
    assert ok_anchor.matched_page == 2
    assert ok_anchor.reanchored is True

    # Subtle numeric tampering ($75 -> $25) must be REJECTED despite ~98% fuzzy match
    bad_anchor = claimaudit.verify_quote(
        doc,
        "Starting on the 4th day of the month, Tenant incurs an immediate $25 initial late fee plus an additional $15 per day.",
        claimed_page=2,
    )
    assert bad_anchor.verified is False

    diff = claimaudit.compare_numbers(
        "Revenue grew 28% year-over-year.",
        "Revenue grew 18% year-over-year.",
    )
    assert diff.has_numeric is True
    assert diff.discrepancy_detected is True

    audit = claimaudit.verify_claims(
        doc,
        claims=[
            {
                "id": "c1",
                "claim_text": "Monthly rent is $1,350.",
                "verdict": "SUPPORTED",
                "page_number": 1,
                "evidence_quote": "Base monthly rent is $1,350, due in full on the 1st day of each calendar month",
            },
            {
                "id": "c2",
                "claim_text": "Initial late fee is $25.",
                "verdict": "SUPPORTED",
                "page_number": 2,
                "evidence_quote": "Starting on the 4th day of the month, Tenant incurs an immediate $25 initial late fee plus an additional $15 per day.",
            },
        ],
    )
    assert audit.claims[0].citation_verified is True
    assert audit.claims[1].citation_verified is False
    assert audit.claims[1].verdict.value == "NEEDS_REVIEW"

    # False-alarm omission suppression
    verified_om = claimaudit.verify_omissions(
        doc,
        omissions=[
            {
                "id": "o1",
                "title": "NSF Fee ($35)",
                "page_number": 2,
                "evidence_quote": "Returned electronic payments carry an additional $35 NSF fee.",
            },
            {
                "id": "o2",
                "title": "Early Termination Buyout ($2,700)",
                "page_number": 2,
                "evidence_quote": "Early Lease Termination Buyout equal to 2 months' rent ($2,700) 60 days advance written notice",
            },
        ],
        summary_text="Returned electronic payments carry an additional $35 NSF fee.",
    )
    assert [o.id for o in verified_om] == ["o2"]

    annotated_path = tmp_path / "lease-annotated.pdf"
    written = claimaudit.export_annotated_pdf_file(pdf_bytes, audit, annotated_path)
    assert written.is_file()
    with fitz.open(written) as pdf_doc:
        assert pdf_doc.page_count == 3  # cover sheet + 2 original pages

    # Plain-text loading also works seamlessly
    txt_file = tmp_path / "policy.txt"
    txt_file.write_text("Refund window is 14 days from delivery with a $20 restocking fee.", encoding="utf-8")
    txt_doc, _ = claimaudit.load_document(txt_file)
    assert txt_doc.page_count == 1
    assert claimaudit.verify_quote(txt_doc, "14 days from delivery").verified is True


def test_mcp_stdio_server_end_to_end_and_sandbox(
    lease_pdf_path: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    # Real subprocess stdio round-trip ensures zero stdout pollution from library warnings
    frames = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "ping"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "verify_claims",
                "arguments": {
                    "file_path": str(lease_pdf_path),
                    "claims": [
                        {
                            "id": "c1",
                            "claim_text": "Monthly rent is $1,350.",
                            "verdict": "SUPPORTED",
                            "page_number": 1,
                            "evidence_quote": "Base monthly rent is $1,350, due in full on the 1st day of each calendar month",
                        },
                        {
                            "id": "c2",
                            "claim_text": "Late fee is $25.",
                            "verdict": "SUPPORTED",
                            "page_number": 2,
                            "evidence_quote": "Starting on the 4th day of the month, Tenant incurs an immediate $25 initial late fee plus an additional $15 per day.",
                        },
                    ],
                },
            },
        },
        {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {
                "name": "export_annotated_pdf",
                "arguments": {
                    "file_path": str(lease_pdf_path),
                    "output_path": str(tmp_path / "mcp-out.pdf"),
                    "claims": [
                        {
                            "id": "c1",
                            "claim_text": "Monthly rent is $1,350.",
                            "verdict": "SUPPORTED",
                            "page_number": 1,
                            "evidence_quote": "Base monthly rent is $1,350, due in full on the 1st day of each calendar month",
                        }
                    ],
                },
            },
        },
    ]
    payload = "\n".join(json.dumps(f) for f in frames) + "\n"
    proc = subprocess.run(
        [sys.executable, "-m", "claimaudit.mcp_server"],
        input=payload,
        text=True,
        encoding="utf-8",
        capture_output=True,
        timeout=30,
        check=True,
    )
    out_lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
    assert len(out_lines) == 5  # notification produced no output frame
    responses = [json.loads(ln) for ln in out_lines]

    assert responses[0]["result"]["serverInfo"]["name"] == "claimaudit-mcp"
    assert responses[0]["result"]["protocolVersion"] == "2025-03-26"
    assert responses[1]["result"] == {}
    tool_names = {t["name"] for t in responses[2]["result"]["tools"]}
    assert {
        "extract_document_pages",
        "verify_quote",
        "verify_claims",
        "verify_omissions",
        "compare_numbers",
        "export_annotated_pdf",
    } == tool_names

    vc_res = responses[3]["result"]
    assert vc_res["isError"] is False
    vc_data = vc_res["structuredContent"]
    assert vc_data["needs_rewrite"] is True
    assert any(r["issue"] == "unverified_or_tampered_citation" for r in vc_data["rewrite_reasons"])

    exp_data = responses[4]["result"]["structuredContent"]
    assert Path(exp_data["output_path"]).is_file()
    assert exp_data["trust_score"] == 100

    # Directory sandbox blocks reads outside CLAIMAUDIT_MCP_ALLOWED_DIRS
    sandbox_dir = tmp_path / "allowed_only"
    sandbox_dir.mkdir()
    monkeypatch.setenv("CLAIMAUDIT_MCP_ALLOWED_DIRS", str(sandbox_dir))
    blocked = handle_jsonrpc_message({
        "jsonrpc": "2.0",
        "id": 9,
        "method": "tools/call",
        "params": {"name": "extract_document_pages", "arguments": {"file_path": str(lease_pdf_path)}},
    })
    assert blocked is not None
    assert blocked["result"]["isError"] is True
    assert "Access denied" in blocked["result"]["content"][0]["text"]


def test_summary_battle_api_and_offline_privacy_mode(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(main_mod.audit_cache, "_shared_store", None)
    monkeypatch.setattr(settings, "mock_llm", True)
    main_mod.audit_cache.clear()
    with TestClient(main_mod.app) as client:
        # 1. Built-in demo battle: Loose AI (25) vs Strict AI (100)
        res = client.post("/api/battle", data={"sample_battle": "true"})
        assert res.status_code == 200
        data = res.json()
        assert data["winner"] == "B"
        assert data["entry_a"]["audit"]["trust_score"] == 25
        assert data["entry_b"]["audit"]["trust_score"] == 100
        assert data["score_gap"] == 75
        # Both audits cached for full PDF highlight inspection
        for side in ("entry_a", "entry_b"):
            aid = data[side]["audit"]["audit_id"]
            pg = client.get(f"/api/audit/{aid}/page/1")
            assert pg.status_code == 200
            assert pg.headers["content-type"] == "image/png"

        # 2. Custom battle on pasted source text
        custom = client.post(
            "/api/battle",
            data={
                "source_text": "Annual subscription costs $120 per year with a 14-day refund window and 30 days cancellation notice.",
                "label_a": "GPT",
                "summary_a": "Annual subscription costs $120 per year with a 14-day refund window.",
                "label_b": "Claude",
                "summary_b": "Annual subscription costs $120 per year with 30 days cancellation notice.",
            },
        )
        assert custom.status_code == 200
        assert custom.json()["entry_a"]["label"] == "GPT"
        assert custom.json()["entry_b"]["label"] == "Claude"

        # Missing summary_b returns 400
        bad = client.post(
            "/api/battle",
            data={"sample_id": "student_lease", "summary_a": "Valid summary A text."},
        )
        assert bad.status_code == 400

        # 3. Offline Privacy Mode disables outbound URL fetching
        monkeypatch.setattr(settings, "offline_privacy_mode", True)
        h = client.get("/api/health").json()
        assert h["offline_privacy_mode"] is True
        assert h["url_fetch_enabled"] is False

        url_res = client.post(
            "/api/audit",
            data={
                "source_url": "https://example.com/terms",
                "summary_text": "Example summary text for test.",
            },
        )
        assert url_res.status_code == 403
        assert "offline" in url_res.json()["detail"].lower()


def test_omission_sft_examples_and_lora_split_loader(tmp_path: Path):
    docs = fetch_builtin_docs()
    cases = []
    for d in docs:
        cases.extend(generate_cases_for_document(d, seed=2026))
    sft = build_sft_examples({d.doc_id: d for d in docs}, cases)
    sft_tasks = {row["meta"]["task_type"] for row in sft}
    assert {"supported_exact", "tampered_number", "fabricated_citation"}.issubset(sft_tasks)
    assert "omission_true" in sft_tasks
    assert "omission_false_alarm" in sft_tasks

    out_path = tmp_path / "sft_train.jsonl"
    write_jsonl(out_path, sft)
    train_rows, val_rows, stats = load_sft_splits(out_path)
    assert stats["total_examples"] == len(sft)
    assert stats["doc_leakage"] is False
    assert len(train_rows) + len(val_rows) + stats["held_out_test_examples"] == len(sft)
