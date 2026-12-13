# ClaimAudit

[![Live Demo](https://img.shields.io/badge/Live%20App-claimaudit--builder.me-10b981?style=flat)](https://claimaudit-builder.me)
[![CI](https://github.com/charles11223344/claimaudit-builder/actions/workflows/ci.yml/badge.svg)](https://github.com/charles11223344/claimaudit-builder/actions/workflows/ci.yml)
[![License: Apache 2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB.svg)](backend/requirements.txt)
[![React + TypeScript](https://img.shields.io/badge/Frontend-React%20%2B%20TypeScript-61DAFB.svg)](frontend/package.json)
[![Chrome Extension MV3](https://img.shields.io/badge/Chrome%20Extension-Manifest%20V3-4285F4.svg)](chrome-extension/)
[![Docker Ready](https://img.shields.io/badge/Docker-Single%20Service-2496ED.svg)](Dockerfile)

**Verifiable Anti-Hallucination Claim Auditor for PDFs, Word Docs, Photos, and Web Policies.**

> **Live App:** **[https://claimaudit-builder.me](https://claimaudit-builder.me)** · Render mirror: **[https://claimaudit-builder.onrender.com](https://claimaudit-builder.onrender.com)**  
> *(Hosted on Render Free Tier — after inactivity, the first response can take 30–60 seconds while the service wakes up. Built-in sample audits are free and use synthetic source documents with intentionally flawed summaries; custom uploads include free daily live AI audits or unlimited audits via access code / optional own API key.)*

ClaimAudit is a zero-login web app, PWA, and Chrome Side Panel extension that verifies summaries against source documents (`.pdf`, `.docx`, multi-page camera photos, or public webpage URLs). It decomposes summaries into atomic claims, checks every cited quote deterministically in Python, highlights numeric mismatches (`Claimed` vs. `Source`), reverse-scans for omitted high-risk clauses, compares two document versions side by side, answers grounded follow-up questions with verified page citations, and exports the original PDF with native highlight annotations, hover comments, and a Trust Score cover page.

![ClaimAudit Split-Screen Verification Demo](docs/screenshot.png)

---

## Try It in 60 Seconds

### Option A: One-Command Docker Launch (Recommended)

Works out of the box with **zero API key required** (defaults to `MOCK_LLM=true` using the real PDF parser, verifier, and highlighter):

```bash
git clone https://github.com/charles11223344/claimaudit-builder.git
cd claimaudit-builder
docker compose up --build
```

Open **http://localhost:8000** and click any of the **3 built-in 1-click sample audits**.

To connect a real LLM with Docker Compose, copy `.env.example` to `.env`, set `MOCK_LLM=false` and `LLM_API_KEY=...`, then run `docker compose up --build`.

### Option B: Run Locally Without Docker (Python 3.11+ & Node 20+)

```bash
git clone https://github.com/charles11223344/claimaudit-builder.git
cd claimaudit-builder
cp .env.example .env
```

**macOS / Linux:**
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r backend/requirements.txt

npm --prefix frontend ci
npm --prefix frontend run build

# Demo mode (no API key needed) — or set LLM_API_KEY in .env and omit MOCK_LLM=true
MOCK_LLM=true uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
```

**Windows (PowerShell):**
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r backend\requirements.txt

npm --prefix frontend ci
npm --prefix frontend run build

# Demo mode (no API key needed) — or set LLM_API_KEY in .env
$env:MOCK_LLM="true"; uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
```

Then open **http://127.0.0.1:8000** in your browser.

### Install as Mobile App (iOS & Android PWA)

ClaimAudit is an installable Progressive Web App with standalone full-screen mode, home-screen icons, and safe-area support:

- **iPhone / iPad (Safari)**: Open **[https://claimaudit-builder.me](https://claimaudit-builder.me)** (or [https://claimaudit-builder.onrender.com](https://claimaudit-builder.onrender.com)) -> tap **Share** -> **Add to Home Screen**.
- **Android (Chrome / Edge)**: Open the site -> tap **Install app** in the browser menu or footer.

### Install Chrome Side Panel Extension (Manifest V3)

Audit highlighted summaries directly alongside ChatGPT, Claude, online PDFs, or Terms of Service pages:

1. Open `chrome://extensions` and enable **Developer mode**.
2. Click **Load unpacked** and choose [`chrome-extension/`](chrome-extension/).
3. Pin **ClaimAudit** to the toolbar, or select any text on a webpage -> right-click -> **Audit selected text with ClaimAudit**.

A Chrome Web Store–ready package is prebuilt at [`docs/claimaudit-chrome-extension.zip`](docs/claimaudit-chrome-extension.zip), with listing copy and permission justifications in [`chrome-extension/STORE_LISTING.md`](chrome-extension/STORE_LISTING.md) and a 1280×800 store screenshot at [`docs/chrome-store-screenshot-1280x800.png`](docs/chrome-store-screenshot-1280x800.png). The extension connects to `https://claimaudit-builder.me` and fails over automatically to `https://claimaudit-builder.onrender.com` if the primary domain is unreachable.

---

## Configure Any OpenAI-Compatible LLM Provider

ClaimAudit is **not locked to any single model**. Edit `.env` (never commit `.env`) with any OpenAI-compatible provider:

| Provider | `LLM_BASE_URL` | Example `LLM_MODEL` |
| --- | --- | --- |
| **Azure AI Foundry / Azure OpenAI** | `https://<resource>.openai.azure.com/openai/v1/` *(or full Target URI)* | `gpt-4o-mini` *(your deployment name)* |
| **OpenAI** | `https://api.openai.com/v1` | `gpt-4o-mini` |
| **Groq** (fast inference) | `https://api.groq.com/openai/v1` | `llama-3.3-70b-versatile` |
| **Google Gemini** | `https://generativelanguage.googleapis.com/v1beta/openai/` | `gemini-2.5-flash` |
| **DeepSeek** | `https://api.deepseek.com/v1` | `deepseek-chat` |
| **OpenRouter** | `https://openrouter.ai/api/v1` | `openai/gpt-4o-mini` |
| **Local Ollama** | `http://localhost:11434/v1` | `llama3.1:8b` (`LLM_API_KEY=ollama`) |

Example `.env` for live audits (with optional automatic fallback provider):
```env
MOCK_LLM=false
LLM_BASE_URL=https://api.groq.com/openai/v1
LLM_API_KEY=your_primary_api_key_here
LLM_MODEL=llama-3.3-70b-versatile

# Optional automatic failover if the primary provider hits rate or quota limits
LLM_FALLBACK_BASE_URL=https://openrouter.ai/api/v1
LLM_FALLBACK_API_KEY=your_fallback_api_key_here
LLM_FALLBACK_MODEL=openai/gpt-4o-mini
```

---

## Key Features

1. **Deterministic Quote Verification**  
   Every cited quote must pass a Python verifier (`rapidfuzz` normalized substring alignment >= 85% or exact normalized match **plus** a numeric-integrity check that rejects altered numbers like `18%` -> `28%`). Wrong page citations are automatically re-anchored across all pages. A failed citation gets one quote-only repair attempt; the repaired quote must pass the same deterministic verifier or the claim is downgraded to `UNSUPPORTED`.
2. **Reverse Omission Detection & Domain Audit Lenses**  
   Runs in parallel with claim verification to scan the source document for material clauses silently omitted from the summary—early termination buyouts, hidden fees, debt obligations, or non-significant secondary endpoints. Select a lens (**General**, **Legal & Lease**, **Financial**, or **Research**) to focus omission scanning. Every flagged omission is deterministically verified and highlighted in violet on the rendered page.
3. **Annotated PDF Export (Native Highlights + Comments + Cover Page)**  
   Export `.pdf` alongside `.md` and `.json` (`GET /api/audit/{audit_id}/export/pdf`). Prepends a Trust Score executive cover sheet and attaches native PyMuPDF highlight annotations and hover popup comments directly onto the original PDF pages—readable in macOS Preview, Chrome, and Adobe Acrobat.
4. **Word-Level Rewrite Diff (`Clean | Diff`) & One-Click Re-Audit Loop**  
   Clicking **Fix summary** generates a verified brief fixing contradicted values, removing unsupported claims, and adding omitted high-risk clauses. Toggle **Clean | Diff** for inline red strikethrough / green addition comparisons, then click **Re-audit brief** (`POST /api/audit/{audit_id}/reaudit`) to verify the updated summary and inspect the live Trust Score jump.
5. **Grounded Document Q&A (`Ask & Verify`)**  
   Ask follow-up questions about any audited document (`POST /api/audit/{audit_id}/ask`). Every citation passes through the same deterministic Python quote verifier—unverified quotes are automatically dropped (`unverified_dropped`), and verified citations jump straight to the blue-highlighted source line.
6. **Two-Document Version Comparison (`Contract Diff: v1 vs v2`)**  
   Upload two versions of a lease, contract, policy, or earnings report (`POST /api/compare`)—or launch the built-in 1-click **Lease 2026 → 2027 Renewal** comparison—to catch rent/fee hikes, shortened grace periods, removed benefits, and newly added clauses with verified red (v1) and green (v2) page highlights.
7. **Multi-Format Inputs, Bilingual OCR & Camera Capture**  
   Accepts **PDF** (`.pdf`), **Word** (`.docx` via pure-stdlib OOXML conversion), **public webpage or remote PDF URLs** (with strict SSRF IP/redirect protection), and **multi-page phone camera photos** (`.jpg`, `.png`, `.webp` with client-side compression and EXIF rotation). Combines **English + Simplified Chinese Tesseract OCR** (`eng+chi_sim` in `Dockerfile`) with automatic **Vision LLM OCR** fallback. Summary text is optional—leaving it blank automatically generates and audits a summary.
8. **Short-Lived Sessions, Zero-Login Privacy & Client-Side History**
   No login or permanent document archive. Active audit sessions use the configured shared Upstash Redis cache (`60 min` TTL) so follow-up requests survive service restarts; without Redis or in offline privacy mode, they stay in bounded server memory. Comparison sessions remain in memory. The 10 most recent audit summaries are saved locally in your browser (`localStorage`). Includes per-visitor and global daily live-AI quotas, constant-time access passcodes (`X-Access-Code` / `/?code=...`), optional header-only BYOK (`X-LLM-API-Key`), and a hosted privacy policy at `/privacy`.
9. **Side-by-Side Numeric Diff & Deterministic Trust Score**  
   Currencies, percentages, sample sizes (`N=`), `p`-values, dates, and notice periods are extracted into explicit **Claimed vs. Source** diffs, while the Trust Score is computed strictly in Python (excluding `OPINION` statements):
   ```text
   score = clamp(0..100, round(((supported * 1.0 + partial * 0.5 - contradicted * 0.5) / total_verifiable) * 100))
   ```

---

## System Architecture

```mermaid
flowchart LR
    UI["React + Vite + Tailwind UI (Split-Screen Audit & Evidence Viewer)"]
    API["FastAPI Backend (Stateless API + LRU/TTL Cache)"]
    PDF["PyMuPDF Engine (Text + find_tables + 150 DPI PNG Highlights)"]
    RET["Table-Safe Retriever (Full Doc <=5p / BM25 Top-3 >5p)"]
    LLM["AsyncOpenAI Client (JSON Mode + Retry + Semaphore 5)"]
    VER["Deterministic Python Verifier (RapidFuzz >=85% + Re-Anchor + Numeric Diff + Trust Score)"]

    UI -->|"POST /api/audit"| API
    API --> PDF
    PDF -->|"Intact Pages + Markdown Tables"| RET
    API -->|"Decompose Summary"| LLM
    RET -->|"Per-Claim Context"| LLM
    LLM -->|"Unverified Proposals"| VER
    PDF -->|"Extracted Page Text"| VER
    VER -->|"Verified AuditResponse + Trust Score"| API
    API -->|"JSON Response"| UI
    UI -->|"GET /api/audit/{id}/page/{n}"| API
    API -->|"Color-Coded Highlight PNG"| PDF
    PDF -->|"image/png + Fallback Metadata"| UI
```

---

## Project Structure

```text
claimaudit-builder/
├── claimaudit/              # Installable Python SDK, CLI & zero-dep MCP stdio server (`claimaudit-mcp`)
├── mcp/                     # MCP integration guide (Claude Desktop, Cursor, Antigravity, VS Code)
├── training/                # LoRA/QLoRA fine-tuning pipeline & Ollama Modelfile template
├── scripts/                 # 1-click 100% local private Ollama launchers (.ps1 / .sh)
├── backend/
│   ├── app/
│   │   ├── main.py          # FastAPI routes, CORS, LRU/TTL caches, /privacy & SPA mount
│   │   ├── config.py        # Env settings, access codes & upload limits (30 MB, 30p, 25 claims)
│   │   ├── schemas.py       # Strict Pydantic v2 contracts (audit, battle, lens, ask, compare)
│   │   ├── pdf_engine.py    # PyMuPDF extraction, page slicing, OCR, PNG & annotated PDF export
│   │   ├── doc_converters.py # .docx/text/URL -> PDF, compare PDF export & v2 lease demo
│   │   ├── retriever.py     # Table-safe full-doc (<=5p) / BM25 top-3 (>5p) retriever
│   │   ├── llm_client.py    # AsyncOpenAI/Azure/Ollama client, failover, Vision OCR & mock
│   │   ├── verifier.py      # Deterministic quote anchoring, numeric diff & Trust Score
│   │   ├── feedback.py      # Anonymous text-free 👍/👎 label sink & error-analysis aggregator
│   │   ├── quota.py         # Thread-safe daily per-visitor and global live-AI quota tracker
│   │   └── samples.py       # Deterministic generator for 3 synthetic PDF demo packs
│   ├── tests/               # 64 pytest unit, API & MCP stdio tests
│   └── requirements.txt
├── eval/
│   ├── build_dataset.py     # Public-source (SEC EDGAR, arXiv, PubMed, HUD lease, ToS) dataset builder
│   ├── run_benchmark.py     # Deterministic, --dataset, and --live LLM benchmark runner
│   ├── analyze_feedback.py  # Summarizes JSONL or stdout CLAIMAUDIT_FEEDBACK logs
│   └── datasets/            # Committed manifest.json & benchmark_results.json (JSONL gitignored)
├── frontend/
│   └── src/
│       ├── App.tsx          # Split-screen workspace, CompareView & local history
│       ├── api.ts           # Typed API client, SSE parser & annotated PDF downloader
│       ├── types.ts         # Strict TypeScript data models
│       ├── utils/           # wordDiff, emailDraft, shareCard, auditHistory, imageCompress, exportReport
│       ├── i18n.tsx         # Lightweight EN / 中文 bilingual UI context
│       └── components/      # UploadPanel, ScoreHeader, ClaimCard, OmissionCard, FeedbackBar,
│                            # EmailDraftModal, BattleView, EvidenceViewer, CorrectedSummaryModal,
│                            # AskDocumentPanel, CompareView
├── chrome-extension/        # Manifest V3 Side Panel extension + STORE_LISTING.md
├── docs/                    # Screenshots, 3:2 Devpost cover, Web Store screenshot & extension .zip
├── pyproject.toml           # Pip-installable `claimaudit` SDK, CLI & `claimaudit-mcp` entrypoints
├── Dockerfile               # Multi-stage build (Node 20 -> Python 3.12 + eng/chi_sim Tesseract)
├── docker-compose.yml       # 1-command local Docker startup
├── docker-compose.offline.yml # 100% air-gapped local privacy stack (ClaimAudit + Ollama)
├── .env.example             # Secret-free configuration template
└── .github/workflows/ci.yml # Automated pytest + TypeScript/Vite build CI
```

---

## Preloaded 1-Click Synthetic Demo Packs

All three built-in PDFs are generated deterministically via [backend/app/samples.py](backend/app/samples.py) with **zero real personal data or copyrighted material**:

| Pack | Category | Pages | Built-in Verification Traps |
| --- | --- | ---: | --- |
| **Tech Earnings Report** (`earnings_q3`) | Financial | 3 | `28%` vs. `18%` YoY revenue growth, `72.4%` vs. `64.2%` Non-GAAP gross margin table contradiction, hallucinated FY 2027 guidance, cross-page re-anchoring (`p.1 -> p.3`), and an excluded `OPINION` sentence |
| **ML / Clinical Study** (`clinical_ml`) | Academic | 3 | Overstated sample size (`N=1,200` vs. `N=420`), misstated DeLong `p`-value (`p < 0.0001` vs. `p = 0.018`), causal mortality overclaim contradicting observational limits, and an unsupported FDA smartwatch clearance claim |
| **Student Housing Lease** (`student_lease`) | Everyday / Legal | 2 | Hidden late-fee trap (`3-day` grace + `$75 + $15/day` vs. claimed `10-day` grace & flat `$25`), misstated subletting notice (`60 days` + `$250` fee vs. `14 days`), and a false free-parking claim |

The upload drawer also includes a **"Generate AI Summary & Self-Audit"** toggle (`auto_generate_summary=true`) that generates a summary of any uploaded PDF and immediately audits it live.

---

## Hot-Reload Development Mode

Run FastAPI and Vite side by side (CORS and `/api` proxy are pre-configured for `http://localhost:5173`):

```bash
# Terminal 1: FastAPI backend
MOCK_LLM=true uvicorn backend.app.main:app --reload --port 8000

# Terminal 2: Vite React frontend
npm --prefix frontend run dev
```

---

## API Reference

| Method & Route | Description |
| --- | --- |
| `GET /api/health` | Returns service status, OCR availability, BYOK support, daily quota state, and upload limits |
| `GET /api/samples` | Lists the 3 prebuilt synthetic demo packs with metadata and pre-filled summaries |
| `POST /api/shipmas/opt-in` | Registers the current browser with MerryShipmas only when the server feature flag is enabled and the user explicitly consents; sends a truncated HMAC identifier, never the raw visitor cookie |
| `POST /api/audit` | Multipart form (`file`, `files`, `source_text` + optional `source_title`, `source_url`, or `sample_id`; optional `page_range` e.g. `1-30, 45`, `summary_text`, `auto_generate_summary`, `lens` = `general` \| `legal` \| `financial` \| `research`, optional `X-Access-Code` / BYOK headers). Returns `AuditResponse` |
| `POST /api/audit/stream` | Real-time Server-Sent Events (`text/event-stream`) version of `/api/audit`, streaming `stage`, `claim`, `omissions`, and `complete` events live |
| `POST /api/audit/{audit_id}/rewrite` | Generates a verified corrected summary fixing contradictions, removing unsupported claims, and disclosing omitted material risks |
| `POST /api/audit/{audit_id}/reaudit` | Re-verifies an edited or rewritten summary against the cached source document and caches the new `audit_id` |
| `POST /api/audit/{audit_id}/ask` | Grounded follow-up Q&A; deterministically verifies every citation against the cached document and drops unverified quotes |
| `POST /api/audit/{audit_id}/feedback` | Records an optional, strictly text-free 👍/👎 label and numeric verifier signal (rejects free-form extra fields) |
| `GET /api/feedback/summary` | Owner-only (`X-Access-Code`) aggregated error-analysis breakdown by verdict, reason, confidence bucket, lens, and source type |
| `GET /api/feedback/export` | Owner-only (`X-Access-Code`) NDJSON export of recorded anonymous feedback labels |
| `GET /api/audit/{audit_id}/export/pdf` | Downloads the original PDF with a Trust Score cover page plus native highlight and hover comment annotations |
| `GET /api/audit/{audit_id}/page/{page_num}` | Supports `?claim_id=`, `?omission_id=`, or `?citation_id=`. Returns a 150 DPI highlighted `image/png` with `X-Highlight-Applied` / `X-Highlight-Method` headers |
| `POST /api/battle` | Head-to-head AI Summary Battle: verifies two summaries (`summary_a` vs. `summary_b`) against the same source document (or `sample_battle=true` 25 vs. 100 demo) |
| `POST /api/compare` | Compares two uploaded documents (`file_v1`, `file_v2` in PDF/`.docx`/image, optional `v1_page_range` / `v2_page_range`) or `sample_compare=true` (Lease 2026 v1 vs. 2027 Renewal v2) with verified quotes in both versions |
| `GET /api/compare/{compare_id}/export/pdf` | Downloads a CJK-safe executive PDF Version Diff report summarizing all verified v1 vs. v2 changes |
| `GET /api/compare/{compare_id}/{side}/page/{page_num}?change_id={id}` | Renders highlighted 150 DPI `image/png` for `v1` (crimson) or `v2` (emerald) |
| `GET /privacy` | Hosted privacy policy covering the web app and Chrome extension |

---

## Verification Benchmark

Reproduce locally with `python eval/run_benchmark.py` (or `python eval/run_benchmark.py --live` with your configured `LLM_API_KEY`):

| Benchmark Suite | Naive Fuzzy (>=85%) | ClaimAudit Verifier | Notes |
| --- | ---: | ---: | --- |
| Subtle Number Tampering (`18%->28%`, `420->1,200`, etc.) | 0/6 (0%) | **6/6 (100%)** | Avg raw RapidFuzz score was 98.2% |
| Fabricated Quote Rejection | — | **6/6 (100%)** | All downgraded to `UNSUPPORTED` |
| Cross-Page Citation Re-Anchoring | — | **6/6 (100%)** | Recovered exact true page across docs |
| True Omission Grounding | — | **3/3 (100%)** | Includes wrong-page re-anchoring |
| False-Alarm Omission Suppression | — | **2/2 (100%)** | Dropped clauses already in summary |
| Hallucinated Omission Rejection | — | **1/1 (100%)** | Unverified omission quotes dropped |

Measured local median latencies (deterministic engine): **309.8 ms** PDF text/table extraction · **11.0 ms** verification & omission gate · **58.6 ms** 150 DPI highlighted PNG render.

### Expanded Public-Document Synthetic Benchmark (23 Docs, 104 Pages, 390 Cases)

Zero user-uploaded documents are ever used. Regenerate locally from public sources (**SEC EDGAR** 10-K/10-Q filings, **arXiv** PDFs, **PubMed** clinical trials, **U.S. HUD-90105a** government model lease PDF, public Terms of Service, and built-in packs) plus optional chat-format SFT data (`sft_train.jsonl`, grouped by `doc_id` with zero leakage):

```bash
python eval/build_dataset.py --sources sec,arxiv,pubmed,tos,builtin --max-per-source 5 --max-pages 6 --export-sft
python eval/run_benchmark.py --dataset eval/datasets/public_benchmark.jsonl
# Summarize anonymous 👍/👎 labels exported from Render stdout logs or /api/feedback/export
python eval/analyze_feedback.py path/to/feedback.jsonl
```

Recorded results ([manifest.json](eval/datasets/manifest.json) · [benchmark_results.json](eval/datasets/benchmark_results.json)) — **389/390 (99.7%)** in **839.7 ms** (**2.15 ms/case**):

| Task | Naive Fuzzy (>=85%) | ClaimAudit Verifier |
| --- | ---: | ---: |
| Subtle Numeric Tampering Rejection | 0/68 (avg 98.6%) | **68/68 (100.0%)** |
| Verbatim Supported Grounding | — | **92/92 (100.0%)** |
| Cross-Page Citation Re-Anchoring | — | **92/92 (100.0%)** |
| Fabricated Citation Rejection | — | **46/46 (100.0%)** |
| True Omission Grounding | — | **40/41 (97.6%)** *(1 overlapping MSFT 10-Q impairment clause)* |
| False-Alarm Omission Suppression | — | **33/33 (100.0%)** |
| Hallucinated Omission Rejection | — | **18/18 (100.0%)** |

Per-source accuracy: `arxiv` **89/89 (100%)** · `lease_tos` **80/80 (100%)** · `pubmed` **68/68 (100%)** · `builtin` **57/57 (100%)** · `sec_edgar` **95/96 (99.0%)**. *(Third-party `.jsonl` document bodies are `.gitignore`d to respect upstream licenses; only provenance metadata and aggregate scores are committed.)*

---

### Use as MCP Server (`claimaudit-mcp`) & Python SDK

Give Claude Desktop, Cursor, Antigravity, or custom AI Agents deterministic anti-hallucination tools (`verify_quote`, `verify_claims`, `verify_omissions`, `compare_numbers`, `extract_document_pages`, `export_annotated_pdf`) with **zero LLM API key required**:

```bash
pip install -e .
claimaudit-mcp   # or: python -m claimaudit.mcp_server
```

Full client JSON configs and SDK examples: [`mcp/README.md`](mcp/README.md).

### 100% Offline Local Privacy Mode (Ollama) & Dedicated LoRA Model

For confidential legal, medical, or financial PDFs that must never leave your machine (`OFFLINE_PRIVACY_MODE=true`, outbound URL fetch disabled):

```bash
# Docker Compose (ClaimAudit + local Ollama bound strictly to 127.0.0.1)
docker compose -f docker-compose.offline.yml up -d ollama
docker compose -f docker-compose.offline.yml exec ollama ollama pull qwen2.5:7b
docker compose -f docker-compose.offline.yml up --build -d claimaudit

# Or native 1-click launchers:
# Windows: .\scripts\start-local-private.ps1
# macOS/Linux: ./scripts/start-local-private.sh
```

Want to fine-tune your own 3B–7B verifier on compliant public data (20 SEC EDGAR companies, arXiv, PubMed, HUD-90105a lease, public ToS)? See [`training/README.md`](training/README.md) (`python training/finetune_lora.py --dry-run`).

---

## Running Tests

```bash
# Backend unit, API & MCP stdio tests (64 tests)
pytest -v

# Frontend TypeScript check & production build
npm --prefix frontend run build
```

---

## Current Limitations

- **OCR Speed & Complex Scans**: Scanned image-only PDFs automatically fall back to Tesseract OCR when installed (pre-installed in `Dockerfile`), though degraded photos or skewed multi-column tables can reduce extraction accuracy compared with native digital PDFs.
- **Complex Cross-Page / Multi-Table Arithmetic**: Single-page factual, tabular, and numeric discrepancies are caught reliably, but derived multi-step calculations combining footnotes and distant appendices may still require human review.
- **Citation Grounding vs. Semantic Judgment**: The Python verifier guarantees that every verified quote appears on the displayed page (>= 85% normalized match + numeric integrity). Subtle semantic entailment and causal nuance still depend on the configured LLM.
- **Short-Lived Session Cache**: Audits use the configured shared Upstash Redis cache (`max 20` sessions, `120 MB` encoded-data cap, `60 min` TTL) or a bounded in-memory fallback; comparison sessions use an in-memory cache (`60 MB` cap). Upload limits are `30 MB`, `30 pages`, and `25 claims`. BYOK keys passed in request headers are never stored or logged.

---

## Tech Stack

- **Backend**: [FastAPI](https://fastapi.tiangolo.com/), [Uvicorn](https://www.uvicorn.org/), [Pydantic v2](https://docs.pydantic.dev/), [PyMuPDF](https://pymupdf.readthedocs.io/), [RapidFuzz](https://github.com/rapidfuzz/RapidFuzz), [rank-bm25](https://github.com/dorianbrown/rank_bm25), [OpenAI Python SDK](https://github.com/openai/openai-python), [Pillow](https://python-pillow.org/), [pytest](https://docs.pytest.org/).
- **Frontend**: [React](https://react.dev/), [Vite](https://vite.dev/), [TypeScript](https://www.typescriptlang.org/), [Tailwind CSS](https://tailwindcss.com/), [Lucide Icons](https://lucide.dev/).

---

## License

Released under the [Apache License 2.0](LICENSE).
