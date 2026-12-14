# ClaimAudit — Deterministic Evidence & Anti-Hallucination Verifier Agent

![tag:innovationlab](https://img.shields.io/badge/innovationlab-3D8BD3)
![tag:chatprotocol](https://img.shields.io/badge/chatprotocol-2E8B57)

## What ClaimAudit Does

ClaimAudit verifies factual claims, numbers, citations, and omitted obligations against primary source documents (public PDFs, arXiv papers, SEC EDGAR filings, or pasted text). Every citation and numeric discrepancy passes through a deterministic Python verification gate before being returned directly inside ASI:One.

## Capabilities

- **Audit public document URLs + claims**: Submit a public PDF/arXiv/SEC URL plus an AI summary or list of claims to receive a 0–100 Trust Score, verbatim page-anchored quotes, numeric diffs, contradictions, and missing obligations.
- **Audit pasted source text + claims**: Paste `Source: ...` and `Claims: ...` directly in chat without needing to upload files or leave ASI:One.
- **Grounded follow-up Q&A (`ask: ...`)**: Ask follow-up questions against your active audited document; unverified quotes are automatically dropped.
- **Closed-loop safe rewrite & re-audit (`rewrite` → `reaudit`)**: Generate a corrected brief fixing contradictions and adding omitted risks, then re-verify it against the original document to inspect the before-vs-after Trust Score jump.
- **Document version comparison (`compare`)**: Compare two contract or policy versions (`v1` vs `v2`) with verified quotes on both sides.
- **Open-model inference option (`[nebius]`)**: Request live open-weight inference via Nebius Token Factory when configured on the ClaimAudit backend.

## Example Prompts

- `demo earnings`
- `https://arxiv.org/abs/1706.03762 Claims: The Transformer achieves 28.4 BLEU on WMT14 English-to-German.`
- ```
  Source: Q3 revenue reached $4.2B (18% YoY growth). Early termination fee is $2,700 with 60 days notice.
  Claims: Q3 revenue grew 28% YoY to $4.2B with no termination fees.
  ```
- `ask: What is the early termination buyout fee?`
- `rewrite`
- `reaudit`
- `compare`

## Privacy & Limits

- Per-sender isolated sessions expire automatically after 60 minutes (or immediately via `reset`).
- Rate-limited per sender to protect live model quotas; oversized payloads and non-public/SSRF URLs are rejected.
- No login required for public demos.
