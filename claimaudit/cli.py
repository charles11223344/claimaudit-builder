"""Command-line interface for deterministic ClaimAudit verification and MCP server launch."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import (
    __version__,
    compare_numbers,
    export_annotated_pdf_file,
    load_document,
    verify_claims,
    verify_quote,
)
from .mcp_server import main as run_mcp_main


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="claimaudit",
        description="Deterministic anti-hallucination verifier & MCP server for PDF/DOCX/text.",
    )
    parser.add_argument("--version", action="version", version=f"claimaudit {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_ext = sub.add_parser("extract", help="Extract page text & tables from a document")
    p_ext.add_argument("file", help="Path to PDF, .docx, image, or .txt/.md")
    p_ext.add_argument("--pages", default=None, help="Optional 1-based page range, e.g. 1-15")

    p_vq = sub.add_parser("verify-quote", help="Verify a single verbatim quote against a document")
    p_vq.add_argument("file", help="Path to source document")
    p_vq.add_argument("quote", help="Quote text to verify")
    p_vq.add_argument("--page", type=int, default=None, help="Optional claimed 1-based page number")
    p_vq.add_argument("--pages", default=None, help="Optional page range slice")
    p_vq.add_argument("--threshold", type=float, default=85.0)

    p_vc = sub.add_parser(
        "verify-claims",
        help="Batch-verify claims from a JSON file (exit code 2 if any claim needs rewrite)",
    )
    p_vc.add_argument("file", help="Path to source document")
    p_vc.add_argument("claims_json", help="Path to JSON array of claim dicts")
    p_vc.add_argument("--pages", default=None, help="Optional page range slice")
    p_vc.add_argument("--annotate-out", default=None, help="Optional output annotated .pdf path")
    p_vc.add_argument("--strict", action="store_true", help="Exit 2 when score < 100 or unverified")

    p_cn = sub.add_parser("compare-numbers", help="Check numeric discrepancies between two snippets")
    p_cn.add_argument("claim_text")
    p_cn.add_argument("source_text")

    sub.add_parser("mcp", help="Start the MCP stdio server (same as `claimaudit-mcp`)")

    args = parser.parse_args(argv)

    if args.command == "mcp":
        run_mcp_main()
        return

    if args.command == "extract":
        doc, _ = load_document(args.file, page_range=args.pages)
        print(json.dumps(doc.model_dump(mode="json"), indent=2, ensure_ascii=False))
        return

    if args.command == "verify-quote":
        doc, _ = load_document(args.file, page_range=args.pages)
        anchor = verify_quote(doc, args.quote, claimed_page=args.page, threshold=args.threshold)
        print(json.dumps(anchor.model_dump(mode="json"), indent=2, ensure_ascii=False))
        if not anchor.verified:
            sys.exit(2)
        return

    if args.command == "verify-claims":
        raw_claims = json.loads(Path(args.claims_json).read_text(encoding="utf-8"))
        doc, pdf_bytes = load_document(args.file, page_range=args.pages)
        audit = verify_claims(doc, raw_claims)
        if args.annotate_out:
            export_annotated_pdf_file(pdf_bytes, audit, args.annotate_out)
        print(json.dumps(audit.model_dump(mode="json"), indent=2, ensure_ascii=False))
        if args.strict and (
            audit.trust_score < 100 or any(c.unverified_citation for c in audit.claims)
        ):
            sys.exit(2)
        return

    if args.command == "compare-numbers":
        diff = compare_numbers(args.claim_text, args.source_text)
        print(json.dumps(diff.model_dump(mode="json"), indent=2, ensure_ascii=False))
        if diff.discrepancy_detected:
            sys.exit(2)
        return


if __name__ == "__main__":
    main()
