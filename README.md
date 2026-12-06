# ClaimAudit

[![Live Demo](https://img.shields.io/badge/Live%20App-claimaudit--builder.me-10b981?style=flat)](https://claimaudit-builder.me)
[![CI](https://github.com/charles11223344/claimaudit-builder/actions/workflows/ci.yml/badge.svg)](https://github.com/charles11223344/claimaudit-builder/actions/workflows/ci.yml)
[![License: Apache 2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB.svg)](backend/requirements.txt)
[![React + TypeScript](https://img.shields.io/badge/Frontend-React%20%2B%20TypeScript-61DAFB.svg)](frontend/package.json)
[![Docker Ready](https://img.shields.io/badge/Docker-Single%20Service-2496ED.svg)](Dockerfile)

**Verifiable Anti-Hallucination Claim Auditor for PDF Reports, Research Papers, and Policies.**

> **Live App:** **[https://claimaudit-builder.me](https://claimaudit-builder.me)** · Render mirror: **[https://claimaudit-builder.onrender.com](https://claimaudit-builder.onrender.com)**  
> *(Hosted on Render Free Tier — first load after idle may take ~30s to wake up. Built-in sample demos are instant and free; custom PDF uploads include free daily live AI audits or unlimited audits with your own API key.)*

ClaimAudit is a stateless web application that audits an AI-generated summary, memo, or executive brief against a source PDF. It decomposes the summary into atomic factual and numeric claims, verifies every cited quote deterministically against the PDF text, highlights numeric discrepancies (`Claimed` vs. `Source`), renders color-coded evidence highlights directly on the PDF page, and computes a transparent Trust Score in Python.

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
   Every cited quote must pass a Python verifier (`rapidfuzz` normalized substring alignment >= 85% or exact normalized match **plus** a numeric-integrity check that rejects altered numbers like `18%` -> `28%`). Wrong page citations are automatically re-anchored across all pages; unverified quotes are flagged and downgraded to `UNSUPPORTED`.
2. **Reverse Omission Detection (Source → Summary)**  
   Runs in parallel with claim verification to scan the source PDF for material clauses silently left out of the summary—such as early termination buyouts, hidden fees, debt obligations, or non-significant secondary endpoints. Every flagged omission is deterministically verified against the PDF, filtered against the summary to avoid false alarms, and highlighted in violet on the rendered page.
3. **One-Click Safe Rewrite (`Fix Summary`)**  
   Closes the loop from auditing to fixing: generates a verified corrected brief that updates contradicted numbers to source values, removes unsupported statements, and discloses omitted high-risk clauses—with an itemized change log and 1-click copy.
4. **Side-by-Side Numeric Diff & Deterministic Trust Score**  
   Currencies, percentages, sample sizes (`N=`), `p`-values, dates, and notice periods are extracted into explicit **Claimed vs. Source** diffs, while the Trust Score is computed strictly in Python (excluding `OPINION` statements):
   ```text
   score = clamp(0..100, round(((supported * 1.0 + partial * 0.5 - contradicted * 0.5) / total_verifiable) * 100))
   ```
5. **Real-Time SSE Streaming, Backend PDF Highlighting, Camera Photos & Hybrid OCR**  
   Streams live stage progress and verified claims over Server-Sent Events (`POST /api/audit/stream`), accepts both PDFs and **multi-page phone camera photos** (`.jpg`, `.png`, `.webp` with client-side compression and automatic EXIF rotation), renders 150 DPI PyMuPDF highlighted PNGs (emerald = `SUPPORTED`, crimson = `CONTRADICTED`, amber = `PARTIAL`, violet = `OMISSION`), and combines **Tesseract OCR** (bounding-box highlights) with automatic **Vision LLM OCR fallback** for dim, angled, tabular, or bilingual photographed pages.
6. **Stateless, Zero-Login, Quota Guardrails & Optional BYOK**  
   No database, no login, and no external vector DB. Uses an in-memory LRU/TTL cache (`max=20` audits, `60 min` TTL), strict upload limits (`MAX_FILE_MB=10`, `MAX_PAGES=30`, `MAX_CLAIMS=25`), per-visitor and global daily live-AI rate limits (`DAILY_LIVE_LIMIT_PER_VISITOR=3`, `DAILY_GLOBAL_LIVE_LIMIT=50`, with zero-cost built-in demos), and optional **Bring Your Own API Key (BYOK)** headers (`X-LLM-API-Key`) for unlimited live audits without storing keys on the server.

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
├── backend/
│   ├── app/
│   │   ├── main.py          # FastAPI routes, CORS, LRU/TTL cache & conditional SPA mount
│   │   ├── config.py        # Env settings & upload limits (10 MB, 30 pages, 25 claims)
│   │   ├── schemas.py       # Strict Pydantic v2 API & verification contracts
│   │   ├── pdf_engine.py    # PyMuPDF text/table extraction & 150 DPI PNG highlighter
│   │   ├── retriever.py     # Table-safe full-doc (<=5p) / BM25 top-3 (>5p) retriever
│   │   ├── llm_client.py    # AsyncOpenAI structured JSON calls, retry, Semaphore(5) & mock mode
│   │   ├── verifier.py      # Deterministic quote anchoring, numeric diff & Trust Score
│   │   └── samples.py       # Deterministic generator for 3 synthetic PDF demo packs
│   ├── tests/               # 44 pytest unit & end-to-end API tests
│   └── requirements.txt
├── frontend/
│   └── src/
│       ├── App.tsx          # Split-screen workspace, live progress & limitations modal
│       ├── api.ts           # Typed API client & highlight header parser
│       ├── types.ts         # Strict TypeScript data models
│       ├── utils/           # Markdown (.md) & JSON (.json) report exporter
│       └── components/      # SampleSelector, UploadPanel, ScoreHeader, ClaimCard, OmissionCard, EvidenceViewer
├── Dockerfile               # Multi-stage build (Node 20 -> Python 3.12 single service)
├── docker-compose.yml       # 1-command local Docker startup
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
| `GET /api/health` | Returns service status, active model name (never exposes API keys), OCR availability, BYOK support, and upload limits |
| `GET /api/samples` | Lists the 3 prebuilt synthetic demo packs with metadata and pre-filled summaries |
| `POST /api/audit` | Multipart form (`file` or `sample_id`, `summary_text` or `auto_generate_summary=true`, optional `X-LLM-API-Key` / `X-LLM-Base-Url` / `X-LLM-Model` BYOK headers). Runs extraction, retrieval, parallel verification & omission check, caches bytes, and returns `AuditResponse` |
| `POST /api/audit/stream` | Real-time Server-Sent Events (`text/event-stream`) version of `/api/audit`, streaming `stage`, `claim`, `omissions`, and `complete` events live |
| `POST /api/audit/{audit_id}/rewrite` | Generates a verified corrected summary fixing contradictions, removing unsupported claims, and disclosing omitted material risks |
| `GET /api/audit/{audit_id}/page/{page_num}?claim_id={id}` (or `?omission_id={id}`) | Returns a 150 DPI `image/png` of the PDF page with verdict- or omission-colored PyMuPDF highlights and `X-Highlight-Applied` / `X-Highlight-Method` headers |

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

---

## Running Tests

```bash
# Backend unit & end-to-end API tests (44 tests)
pytest -v

# Frontend TypeScript check & production build
npm --prefix frontend run build
```

---

## Current Limitations

- **OCR Speed & Complex Scans**: Scanned image-only PDFs automatically fall back to Tesseract OCR when installed (pre-installed in `Dockerfile`), though degraded photos or skewed multi-column tables can reduce extraction accuracy compared with native digital PDFs.
- **Complex Cross-Page / Multi-Table Arithmetic**: Single-page factual, tabular, and numeric discrepancies are caught reliably, but derived multi-step calculations combining footnotes and distant appendices may still require human review.
- **Citation Grounding vs. Semantic Judgment**: The Python verifier guarantees that every verified quote appears on the displayed page (>= 85% normalized match + numeric integrity). Subtle semantic entailment and causal nuance still depend on the configured LLM.
- **Ephemeral In-Memory Cache**: Audits are stored in an in-memory LRU cache (`max 20` sessions, `60 min` TTL) with upload limits (`10 MB`, `30 pages`, `25 claims`) and no persistent database. BYOK keys passed in request headers are never stored or logged.

---

## Tech Stack

- **Backend**: [FastAPI](https://fastapi.tiangolo.com/), [Uvicorn](https://www.uvicorn.org/), [Pydantic v2](https://docs.pydantic.dev/), [PyMuPDF](https://pymupdf.readthedocs.io/), [RapidFuzz](https://github.com/rapidfuzz/RapidFuzz), [rank-bm25](https://github.com/dorianbrown/rank_bm25), [OpenAI Python SDK](https://github.com/openai/openai-python), [Pillow](https://python-pillow.org/), [pytest](https://docs.pytest.org/).
- **Frontend**: [React](https://react.dev/), [Vite](https://vite.dev/), [TypeScript](https://www.typescriptlang.org/), [Tailwind CSS](https://tailwindcss.com/), [Lucide Icons](https://lucide.dev/).

---

## License

Released under the [Apache License 2.0](LICENSE).
