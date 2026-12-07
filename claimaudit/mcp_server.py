"""Zero-dependency Model Context Protocol (MCP) stdio server for ClaimAudit.

Exposes ClaimAudit's deterministic Python verifier and PyMuPDF highlighter directly
to Claude Desktop, Cursor, Antigravity, VS Code, and any MCP-compatible AI Agent.

No external LLM API key is required — the host Agent extracts or summarizes, then
calls `verify_quote`, `verify_claims`, `verify_omissions`, `compare_numbers`, or
`export_annotated_pdf` as a deterministic anti-hallucination gate.

Run directly:
    claimaudit-mcp
    python -m claimaudit.mcp_server

Optional path sandbox:
    CLAIMAUDIT_MCP_ALLOWED_DIRS="/path/to/docs;/another/dir"  (OS path separator)
"""

from __future__ import annotations

import contextlib
import json
import os
import sys
from pathlib import Path
from typing import Any, Optional, TextIO

from . import (
    __version__,
    compare_numbers,
    export_annotated_pdf_file,
    load_document,
    verify_claims,
    verify_omissions,
    verify_quote,
)

SUPPORTED_PROTOCOL_VERSIONS = ("2025-03-26", "2024-11-05")
SERVER_INFO = {
    "name": "claimaudit-mcp",
    "version": __version__,
}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "extract_document_pages",
        "description": (
            "Extract searchable text and Markdown tables page-by-page from a local PDF, "
            "Word (.docx), text/Markdown (.txt/.md), or image file (with OCR fallback). "
            "Supports optional page ranges (e.g. '1-30' or '5-12, 18') for large PDFs."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "file_path": {
                    "type": "string",
                    "description": "Absolute or workspace-relative path to the source document.",
                },
                "page_range": {
                    "type": "string",
                    "description": "Optional 1-based page range, e.g. '1-15' or '2, 5-8'.",
                },
                "max_pages": {
                    "type": "integer",
                    "default": 30,
                    "minimum": 1,
                    "maximum": 100,
                },
                "max_chars_per_page": {
                    "type": "integer",
                    "default": 6000,
                    "minimum": 200,
                    "maximum": 40000,
                },
            },
            "required": ["file_path"],
        },
    },
    {
        "name": "verify_quote",
        "description": (
            "Deterministically check whether an evidence quote appears verbatim in a source "
            "document (>=85% normalized alignment PLUS strict numeric-integrity check that "
            "rejects altered numbers like 18% -> 28%). Automatically re-anchors wrong page numbers."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "file_path": {"type": "string", "description": "Path to the source document."},
                "quote": {"type": "string", "description": "Exact evidence quote to verify."},
                "claimed_page": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Optional 1-based page number cited by the agent.",
                },
                "page_range": {
                    "type": "string",
                    "description": "Optional page range if auditing a slice of a large PDF.",
                },
                "threshold": {
                    "type": "number",
                    "default": 85.0,
                    "minimum": 50.0,
                    "maximum": 100.0,
                },
            },
            "required": ["file_path", "quote"],
        },
    },
    {
        "name": "verify_claims",
        "description": (
            "Anti-hallucination guardrail: batch-verify an agent's proposed claims and citations "
            "against a source document. Rejects tampered numbers and fabricated quotes (downgrading "
            "them to UNSUPPORTED), computes the deterministic 0-100 Trust Score, and returns "
            "`needs_rewrite: true` with concrete `rewrite_reasons` whenever any claim fails."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "file_path": {"type": "string", "description": "Path to the source document."},
                "claims": {
                    "type": "array",
                    "minItems": 1,
                    "description": "Proposed atomic claims with cited quotes.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "string"},
                            "claim_text": {"type": "string"},
                            "claim_type": {
                                "type": "string",
                                "enum": ["numeric", "factual", "causal", "policy", "date", "opinion"],
                            },
                            "verdict": {
                                "type": "string",
                                "enum": ["SUPPORTED", "PARTIAL", "CONTRADICTED", "UNSUPPORTED", "OPINION"],
                            },
                            "page_number": {"type": ["integer", "null"]},
                            "evidence_quote": {"type": ["string", "null"]},
                            "claimed_value": {"type": ["string", "null"]},
                            "source_value": {"type": ["string", "null"]},
                            "explanation": {"type": "string"},
                        },
                        "required": ["claim_text"],
                    },
                },
                "omissions": {
                    "type": "array",
                    "description": "Optional proposed omitted high-risk clauses to ground.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "string"},
                            "title": {"type": "string"},
                            "category": {"type": "string"},
                            "severity": {"type": "string", "enum": ["HIGH", "MEDIUM"]},
                            "omitted_detail": {"type": "string"},
                            "key_value": {"type": ["string", "null"]},
                            "page_number": {"type": ["integer", "null"]},
                            "evidence_quote": {"type": "string"},
                            "why_it_matters": {"type": "string"},
                        },
                        "required": ["title", "evidence_quote"],
                    },
                },
                "summary_text": {
                    "type": "string",
                    "description": "Optional summary being audited (used to suppress false-alarm omissions).",
                },
                "page_range": {"type": "string"},
                "threshold": {"type": "number", "default": 85.0},
            },
            "required": ["file_path", "claims"],
        },
    },
    {
        "name": "verify_omissions",
        "description": (
            "Deterministically ground proposed omitted high-risk clauses (fees, buyouts, debt, "
            "study limitations) against a source document, rejecting fabricated quotes and "
            "suppressing false alarms already covered in `summary_text`."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "file_path": {"type": "string"},
                "summary_text": {
                    "type": "string",
                    "description": "The summary to check against for false-alarm suppression.",
                },
                "omissions": {
                    "type": "array",
                    "minItems": 1,
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "string"},
                            "title": {"type": "string"},
                            "category": {"type": "string"},
                            "severity": {"type": "string", "enum": ["HIGH", "MEDIUM"]},
                            "omitted_detail": {"type": "string"},
                            "key_value": {"type": ["string", "null"]},
                            "page_number": {"type": ["integer", "null"]},
                            "evidence_quote": {"type": "string"},
                            "why_it_matters": {"type": "string"},
                        },
                        "required": ["title", "evidence_quote"],
                    },
                },
                "page_range": {"type": "string"},
                "threshold": {"type": "number", "default": 85.0},
            },
            "required": ["file_path", "omissions"],
        },
    },
    {
        "name": "compare_numbers",
        "description": (
            "Deterministically extract and compare numeric expressions (currencies, percentages, "
            "sample sizes N=, p-values, dates, notice durations) between a claim and source text."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "claim_text": {"type": "string"},
                "source_text": {"type": "string"},
            },
            "required": ["claim_text", "source_text"],
        },
    },
    {
        "name": "export_annotated_pdf",
        "description": (
            "Verify proposed claims against a source document and write an annotated PDF containing "
            "a Trust Score executive cover sheet plus native PyMuPDF highlight and hover comment annotations."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "file_path": {"type": "string", "description": "Input document path."},
                "output_path": {"type": "string", "description": "Destination .pdf file path."},
                "claims": {
                    "type": "array",
                    "minItems": 1,
                    "items": {"type": "object"},
                },
                "omissions": {
                    "type": "array",
                    "items": {"type": "object"},
                },
                "summary_text": {"type": "string"},
                "page_range": {"type": "string"},
                "threshold": {"type": "number", "default": 85.0},
            },
            "required": ["file_path", "output_path", "claims"],
        },
    },
]


def _allowed_dirs() -> list[Path]:
    raw = (os.environ.get("CLAIMAUDIT_MCP_ALLOWED_DIRS") or "").strip()
    if not raw:
        return []
    dirs: list[Path] = []
    for part in raw.split(os.pathsep):
        cleaned = part.strip()
        if cleaned:
            dirs.append(Path(cleaned).expanduser().resolve())
    return dirs


def _validate_path(raw_path: str, *, label: str = "file_path") -> Path:
    if not raw_path or not isinstance(raw_path, str):
        raise ValueError(f"'{label}' must be a non-empty path string.")
    resolved = Path(raw_path).expanduser().resolve()
    allowed = _allowed_dirs()
    if allowed:
        if not any(resolved == root or root in resolved.parents for root in allowed):
            raise PermissionError(
                f"Access denied: '{resolved}' is outside CLAIMAUDIT_MCP_ALLOWED_DIRS."
            )
    return resolved


def dispatch_tool(name: str, arguments: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """Execute one ClaimAudit MCP tool synchronously and return a JSON-serializable dict."""
    args = arguments or {}

    if name == "extract_document_pages":
        path = _validate_path(args.get("file_path", ""))
        max_pages = max(1, min(100, int(args.get("max_pages", 30))))
        max_chars = max(200, min(40000, int(args.get("max_chars_per_page", 6000))))
        doc, _ = load_document(path, page_range=args.get("page_range"), max_pages=max_pages)
        return {
            "title": doc.title,
            "page_count": doc.page_count,
            "total_chars": doc.total_chars,
            "ocr_used": doc.ocr_used,
            "is_scanned_warning": doc.is_scanned_warning,
            "pages": [
                {
                    "page_number": p.page_number,
                    "char_count": p.char_count,
                    "table_count": len(p.tables),
                    "text": p.combined_text[:max_chars],
                    "truncated": len(p.combined_text) > max_chars,
                }
                for p in doc.pages
            ],
        }

    if name == "verify_quote":
        path = _validate_path(args.get("file_path", ""))
        quote = str(args.get("quote") or "").strip()
        if not quote:
            raise ValueError("'quote' must be non-empty.")
        doc, _ = load_document(path, page_range=args.get("page_range"))
        anchor = verify_quote(
            doc,
            quote,
            claimed_page=args.get("claimed_page"),
            threshold=float(args.get("threshold", 85.0)),
        )
        return anchor.model_dump(mode="json")

    if name == "verify_claims":
        path = _validate_path(args.get("file_path", ""))
        raw_claims = args.get("claims")
        if not isinstance(raw_claims, list) or not raw_claims:
            raise ValueError("'claims' must be a non-empty array of claim objects.")
        doc, _ = load_document(path, page_range=args.get("page_range"))
        audit = verify_claims(
            doc,
            raw_claims,
            omissions=args.get("omissions"),
            summary_text=args.get("summary_text"),
            threshold=float(args.get("threshold", 85.0)),
        )
        rewrite_reasons: list[dict[str, Any]] = []
        for c in audit.claims:
            if c.unverified_citation:
                rewrite_reasons.append({
                    "claim_id": c.id,
                    "issue": "unverified_or_tampered_citation",
                    "verdict": c.verdict.value,
                    "claim_text": c.claim_text,
                    "explanation": c.explanation,
                })
            elif c.verdict.value in ("CONTRADICTED", "PARTIAL", "UNSUPPORTED"):
                rewrite_reasons.append({
                    "claim_id": c.id,
                    "issue": c.verdict.value.lower(),
                    "verdict": c.verdict.value,
                    "claim_text": c.claim_text,
                    "claimed_value": c.claimed_value,
                    "source_value": c.source_value,
                    "page_number": c.page_number,
                })
            elif c.reanchored_from_page is not None:
                rewrite_reasons.append({
                    "claim_id": c.id,
                    "issue": "wrong_page_reanchored",
                    "original_page": c.reanchored_from_page,
                    "true_page": c.page_number,
                    "claim_text": c.claim_text,
                })

        payload = audit.model_dump(mode="json")
        payload["needs_rewrite"] = bool(rewrite_reasons) or bool(audit.omissions)
        payload["rewrite_reasons"] = rewrite_reasons
        return payload

    if name == "verify_omissions":
        path = _validate_path(args.get("file_path", ""))
        raw_omissions = args.get("omissions")
        if not isinstance(raw_omissions, list) or not raw_omissions:
            raise ValueError("'omissions' must be a non-empty array.")
        doc, _ = load_document(path, page_range=args.get("page_range"))
        verified = verify_omissions(
            doc,
            raw_omissions,
            summary_text=str(args.get("summary_text") or ""),
            threshold=float(args.get("threshold", 85.0)),
        )
        return {
            "submitted_count": len(raw_omissions),
            "verified_count": len(verified),
            "dropped_count": len(raw_omissions) - len(verified),
            "omissions": [o.model_dump(mode="json") for o in verified],
        }

    if name == "compare_numbers":
        claim_text = str(args.get("claim_text") or "")
        source_text = str(args.get("source_text") or "")
        diff = compare_numbers(claim_text, source_text)
        return diff.model_dump(mode="json")

    if name == "export_annotated_pdf":
        in_path = _validate_path(args.get("file_path", ""), label="file_path")
        out_path = _validate_path(args.get("output_path", ""), label="output_path")
        if out_path.suffix.lower() != ".pdf":
            raise ValueError("'output_path' must end with '.pdf'.")
        raw_claims = args.get("claims")
        if not isinstance(raw_claims, list) or not raw_claims:
            raise ValueError("'claims' must be a non-empty array.")
        doc, pdf_bytes = load_document(in_path, page_range=args.get("page_range"))
        audit = verify_claims(
            doc,
            raw_claims,
            omissions=args.get("omissions"),
            summary_text=args.get("summary_text"),
            threshold=float(args.get("threshold", 85.0)),
        )
        written = export_annotated_pdf_file(pdf_bytes, audit, out_path)
        return {
            "output_path": str(written),
            "bytes_written": written.stat().st_size,
            "trust_score": audit.trust_score,
            "counts": audit.counts.model_dump(mode="json"),
            "verified_omissions": len(audit.omissions),
        }

    raise KeyError(f"Unknown tool: {name}")


def handle_jsonrpc_message(msg: dict[str, Any]) -> Optional[dict[str, Any]]:
    """Process one JSON-RPC 2.0 MCP message; returns None for notifications."""
    method = msg.get("method")
    msg_id = msg.get("id")
    params = msg.get("params") or {}

    if msg.get("jsonrpc") != "2.0" or not isinstance(method, str):
        if msg_id is None:
            return None
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "error": {"code": -32600, "message": "Invalid JSON-RPC 2.0 request."},
        }

    # Notifications carry no id and expect no response
    if method.startswith("notifications/") or (method == "initialized" and msg_id is None):
        return None

    if method == "initialize":
        requested = str(params.get("protocolVersion") or "")
        negotiated = (
            requested if requested in SUPPORTED_PROTOCOL_VERSIONS else SUPPORTED_PROTOCOL_VERSIONS[0]
        )
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "protocolVersion": negotiated,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": SERVER_INFO,
                "instructions": (
                    "Use ClaimAudit tools to deterministically verify every quote, page number, "
                    "and numeric value against the source document before presenting a summary. "
                    "If verify_claims returns needs_rewrite=true, revise the summary to remove "
                    "unverified claims, fix altered numbers, and disclose verified omissions."
                ),
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": TOOLS}}

    if method == "tools/call":
        tool_name = params.get("name")
        tool_args = params.get("arguments") or {}
        if not isinstance(tool_name, str):
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "error": {"code": -32602, "message": "Missing tool 'name'."},
            }
        try:
            # Guard protocol stdout against noisy library prints (e.g. PyMuPDF hints)
            with contextlib.redirect_stdout(sys.stderr):
                result = dispatch_tool(tool_name, tool_args)
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(result, ensure_ascii=False, indent=2),
                        }
                    ],
                    "structuredContent": result,
                    "isError": False,
                },
            }
        except KeyError as exc:
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "error": {"code": -32601, "message": str(exc)},
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "content": [{"type": "text", "text": f"Error: {exc}"}],
                    "isError": True,
                },
            }

    return {
        "jsonrpc": "2.0",
        "id": msg_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def serve_stdio(
    stdin: Optional[TextIO] = None,
    stdout: Optional[TextIO] = None,
) -> None:
    """Run the newline-delimited JSON-RPC 2.0 MCP loop on stdio."""
    in_stream = stdin or sys.stdin
    out_stream = stdout or sys.stdout

    for raw_line in in_stream:
        line = raw_line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError as exc:
            err_frame = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {exc}"},
            }
            out_stream.write(json.dumps(err_frame, ensure_ascii=False) + "\n")
            out_stream.flush()
            continue

        if not isinstance(msg, dict):
            continue
        response = handle_jsonrpc_message(msg)
        if response is not None:
            out_stream.write(json.dumps(response, ensure_ascii=False) + "\n")
            out_stream.flush()


def main() -> None:
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    serve_stdio()


if __name__ == "__main__":
    main()
