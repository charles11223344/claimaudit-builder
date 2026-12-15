# ClaimAudit v3 Changelog — Merry Shipmas 2026 Hackathon Integration

Branch: `feat/merry-shipmas-v3` (targeting `main` via reviewable PR; **not** auto-merged or deployed to production).

## Summary of Changes

### 1. Nebius Token Factory Open-Model Integration (Phase 3)
- Added server-side Nebius configuration in `backend/app/config.py` (`NEBIUS_API_KEY`, `NEBIUS_BASE_URL`, `NEBIUS_MODEL`) while keeping all API keys strictly server-side.
- Extended `backend/app/llm_client.py` with:
  - `detect_provider_name()` & `normalize_openai_base_url()` for `https://api.tokenfactory.nebius.com/v1/` (and legacy `api.studio.nebius.com`).
  - `list_available_models()` (`GET /v1/models`) and `select_supported_model()` to validate and choose supported open-weight models from the live provider catalog.
  - Per-request telemetry (`InferenceMetadata`: `mode`, `provider`, `configured_provider`, `model`, `fallback_used`, `fallback_provider`, `fallback_reason`, `latency_ms`, `llm_latency_ms`, `llm_calls`, `byok_used`).
- Extended `backend/app/main.py` across `/api/audit`, `/api/audit/stream`, `/api/audit/{id}/rewrite`, `/api/audit/{id}/reaudit`, `/api/audit/{id}/ask`, `/api/battle`, and `/api/compare`:
  - Preserved primary → fallback failover architecture (and automatic quota refund when both providers fail).
  - Strictly separated mock demos (`mode="mock"`) from live inference (`mode="live"`): `provider=nebius` or `force_live=true` returns HTTP `503` if no live key is available instead of silently falling back to mock.
  - Isolated per-side cloned LLM clients in `/api/battle` so side A and side B record independent telemetry.
  - Exposed provider/Nebius/agent discovery status in `GET /api/health` without exposing any secret keys.
- Added reproducible live smoke test `scripts/smoke_nebius.py` (exits honestly with code `2` when `NEBIUS_API_KEY` is unset; never fabricates results) and documented judge verification in `docs/NEBIUS_INTEGRATION.md`.

### 2. Fetch.ai uAgents & Agent Chat Protocol Integration (Phase 2)
- Added `fetchai_agent/` package:
  - `fetchai_agent/service.py`: Reuses ClaimAudit's existing `/api/audit`, `/api/audit/{id}/ask`, `/api/audit/{id}/rewrite`, `/api/audit/{id}/reaudit`, and `/api/compare` endpoints (supporting public URLs, pasted `Source: ... Claims: ...`, built-in demos, `[nebius]`, and `[lens:...]`).
  - Returns complete verification reports (Trust Score, numeric mismatches, contradictions, verbatim page-anchored quotes, missing obligations, inference provenance) directly in ASI:One Markdown without needing the web UI.
  - Enforces strict per-sender isolated LRU+TTL sessions, per-sender sliding-window rate limits, input validation, timeouts, and sanitized error responses.
  - `fetchai_agent/agent.py`: Official `uagents` + `uagents_core.contrib.protocols.chat` (`chat_protocol_spec`, immediate `ChatAcknowledgement`, `StartSessionContent`, `EndSessionContent`, `publish_manifest=True`).
  - `fetchai_agent/AGENTVERSE_README.md` and `fetchai_agent/requirements.txt`, plus `[fetchai]` optional extra in `pyproject.toml`.
- Added optional `text_v1`/`text_v2` and `url_v1`/`url_v2` form inputs to `POST /api/compare` so chat agents and API callers can compare two versions without file uploads.
- Documented deployment and Agentverse registration in `docs/FETCHAI_INTEGRATION.md`.

### 3. Judge Experience & Reproducible Benchmarks (Phase 4)
- Created lightweight `/demo` page (`frontend/src/components/JudgeDemoView.tsx`):
  - No mandatory login.
  - One-click synthetic demo (`provider=mock`) and explicit live Nebius open-model audit (`provider=nebius, force_live=true`) with optional header-only judge BYOK fallback.
  - Explicit inference provenance banner (`mode`, `provider`, `model`, `fallback_used`, `latency_ms`, `llm_calls`).
  - One-click **Before vs. After** closed-loop comparison (`rewrite` → `reaudit` showing Trust Score delta and corrected brief side-by-side).
  - Verified evidence list, numeric mismatch visualization (`claimed → source`), and live highlighted PDF page preview.
  - Benchmark summary with explicit evaluation scope + honest Fetch.ai Agentverse/ASI:One registration status.
- Created `/benchmark` page (`frontend/src/components/BenchmarkView.tsx`) powered by `GET /api/benchmarks` and `GET /api/metrics`:
  - Transparently displays deterministic verifier gate results (`389/390 = 99.7%` across 23 public documents, `68/68` subtle numeric tampers caught vs `0/68` naive RapidFuzz `>=85%`, and the 1 documented failure case) while explicitly stating this evaluates the deterministic verifier layer and **not** live end-to-end LLM accuracy.
  - Displays privacy-preserving aggregate usage metrics and exact local reproduction commands.
- Added subtle `Demo` and `Benchmarks` links in the main app footer and inference provenance pills in `ScoreHeader.tsx`.

### 4. Privacy-Preserving Adoption Metrics & Shipmas Audit (Phase 5)
- Extended `backend/app/visitor_stats.py` and added `GET /api/metrics` to track aggregate `returning_visitors`, `audits_completed`, `live_audits_completed`, `demo_audits_completed`, `nebius_audits_completed`, `reaudits_completed`, `unique_auditors`, and `returning_auditors` without storing or transmitting any document content, summaries, raw identifiers, or API keys.
- Audited `/api/shipmas/opt-in`: made `SHIPMAS_PROJECT_ID` and `SHIPMAS_CHANNEL` env-configurable while **preserving defaults** (`claimaudit-builder-c9cdf8` and `linq`) pending owner verification inside `app.merryshipmas.com` (documented in `docs/MERRY_SHIPMAS_AUDIT.md`).

### 5. Validation & Security Tests (Phase 6)
- Added `backend/tests/test_merry_shipmas_v3.py` covering Nebius catalog/routing/failover/quota refund, Fetch.ai end-to-end ASGI flows & strict per-sender session isolation, rate limits & timeouts, `/demo` & `/benchmark` & `/api/metrics` & `/api/shipmas/opt-in`, document prompt injection resilience, citation mismatch downgrades, and numeric tampering rejection.

## Deployment & Verification Status

1. **Production Web App (`https://claimaudit-builder.me`)**: Live on Azure Container Apps Standard Consumption (`ca-claimaudit-prod-5423`, `minReplicas: 1`, managed HTTPS on root + `www`, Upstash Redis persistent visitor/adoption counters and shareable reports).
2. **Live Nebius Token Factory Verification**: Verified end-to-end against `https://claimaudit-builder.me` via `python scripts/smoke_nebius.py --api-url https://claimaudit-builder.me --json` (`passed: true`, `mode: "live"`, `provider: "nebius"`, `model: "Qwen/Qwen3-30B-A3B-Instruct-2507"`, `fallback_used: false`, `llm_calls: 5`). Server-side `NEBIUS_API_KEY` is bound via Azure Key Vault Managed Identity.
3. **Live Fetch.ai Agentverse & ASI:One Registration**: Registered on Agentverse Mailbox (`agent1qwlaxhwr4jqxt5fc9pfkg65njtferhuye5svpg88hnf5zvh4lj235m3pjn2`, `AgentChatProtocol` manifest published) and deployed as a 24/7 Azure Container App (`ca-claimaudit-agent-5423`, `fetchai_agent/Dockerfile`) targeting `https://claimaudit-builder.me`. Live links are active on `https://claimaudit-builder.me/demo`.
4. **Remaining Non-Code / Owner Items**:
   - **Merry Shipmas `channel` & `project_id`**: Confirm permitted `channel` value (`linq` vs web channel) inside `app.merryshipmas.com` before enabling `SHIPMAS_TRACKING_ENABLED=true`.
   - **Shelled AI Track**: Complete a genuine build task inside Shelled AI and attach authentic proof + private feedback note before claiming the Shelled AI challenge, or deselect it before submission.

## Testing & Deployment Instructions

```bash
# 1. Backend tests (existing + v3 integration & security tests)
python -m pytest backend/tests/ -v

# 2. Frontend type-check & production build
npm --prefix frontend run build

# 3. Deterministic verifier benchmarks
python eval/run_benchmark.py
python eval/run_benchmark.py --dataset eval/datasets/public_benchmark.jsonl

# 4. Live Nebius smoke test (requires real NEBIUS_API_KEY)
NEBIUS_API_KEY="..." python scripts/smoke_nebius.py

# 5. Fetch.ai uAgent worker (Python 3.11-3.13 recommended)
pip install -r fetchai_agent/requirements.txt
CLAIMAUDIT_API_BASE_URL=https://claimaudit-builder.me FETCHAI_AGENT_SEED="..." python -m fetchai_agent.agent
```
