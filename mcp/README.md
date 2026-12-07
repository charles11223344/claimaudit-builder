# ClaimAudit MCP Server (`claimaudit-mcp`) & Python SDK

Zero-API-key, deterministic anti-hallucination guardrail for **Claude Desktop**, **Cursor**, **Antigravity**, **VS Code**, and custom AI Agents.

Your Agent writes the summary → calls `verify_claims` / `verify_quote` → any tampered number (`18%` → `28%`), wrong page citation, or fabricated quote is deterministically caught in Python (`needs_rewrite: true`) so the Agent fixes itself before answering the user.

---

## 1. Install

```bash
# Editable local install (from repo root)
pip install -e .

# Include FastAPI web server extras
pip install -e ".[server]"
```

Verify installation:

```bash
claimaudit --version
claimaudit verify-quote backend/app/sample_pdfs/meridian_q3_2026_earnings.pdf "representing 18% year-over-year growth"
```

---

## 2. Connect to Your AI Client

### Claude Desktop (`claude_desktop_config.json`)

```json
{
  "mcpServers": {
    "claimaudit": {
      "command": "claimaudit-mcp",
      "env": {
        "CLAIMAUDIT_MCP_ALLOWED_DIRS": "/Users/you/Documents"
      }
    }
  }
}
```

### Cursor / Antigravity / VS Code (`.cursor/mcp.json` or MCP config)

```json
{
  "mcpServers": {
    "claimaudit": {
      "command": "python",
      "args": ["-m", "claimaudit.mcp_server"],
      "cwd": "d:/claimaudit-builder"
    }
  }
}
```

> **Security Tip:** Set `CLAIMAUDIT_MCP_ALLOWED_DIRS` (colon-separated on macOS/Linux, semicolon-separated on Windows) to confine MCP file access strictly to approved document folders.

---

## 3. Exposed MCP Tools

| Tool | Purpose |
| --- | --- |
| `extract_document_pages` | Extract text & Markdown tables from local `.pdf`, `.docx`, `.txt`/`.md`, or images (supports `page_range`, e.g. `"1-30"`). |
| `verify_quote` | Check if a quote appears verbatim (≥ 85% normalized fuzzy **+ strict numeric integrity**). Re-anchors wrong page numbers automatically. |
| `verify_claims` | Batch-verify claims & citations; returns `trust_score`, `numeric_diff`, `needs_rewrite`, and `rewrite_reasons`. |
| `verify_omissions` | Verify omitted risk clauses against the source PDF and suppress false alarms already in `summary_text`. |
| `compare_numbers` | Deterministic numeric diff checker for `$`, `%`, `N=`, `p=`, dates, and notice periods. |
| `export_annotated_pdf` | Write the original PDF with a Trust Score cover page + native highlight and hover popup annotations. |

---

## 4. Python SDK Quickstart

```python
import claimaudit

doc, pdf_bytes = claimaudit.load_document("lease.pdf", page_range="1-10")

# 1. Verify a single quote (catches subtle numeric tampering like $75 -> $25)
anchor = claimaudit.verify_quote(
    doc,
    "Starting on the 4th day of the month, Tenant incurs an immediate $25 initial late fee",
    claimed_page=2,
)
assert not anchor.verified  # Rejected by numeric integrity check!

# 2. Batch-verify Agent claims & export an annotated PDF
audit = claimaudit.verify_claims(
    doc,
    claims=[
        {
            "id": "c1",
            "claim_text": "Base monthly rent is $1,350.",
            "verdict": "SUPPORTED",
            "page_number": 1,
            "evidence_quote": "Base monthly rent is $1,350, due in full on the 1st day",
        }
    ],
)
print(f"Trust Score: {audit.trust_score}/100")
claimaudit.export_annotated_pdf_file(pdf_bytes, audit, "lease-audited.pdf")
```
