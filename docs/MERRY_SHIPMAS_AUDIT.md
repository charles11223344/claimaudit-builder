# Merry Shipmas User Adoption, Tracking & Sponsor Audit (Phase 5)

This document audits ClaimAudit's visitor analytics, Merry Shipmas registration integration, and sponsor challenge status on branch `feat/merry-shipmas-v3`.

## 1. Review of `/api/shipmas/opt-in`

- **Location**: `backend/app/main.py` (`opt_in_shipmas`) and `backend/app/config.py`.
- **Current Defaults (Preserved Unchanged)**:
  - Endpoint: `https://app.merryshipmas.com/api/v1/public/users`
  - `project_id`: `claimaudit-builder-c9cdf8` (now configurable via `SHIPMAS_PROJECT_ID`)
  - `channel`: `linq` (now configurable via `SHIPMAS_CHANNEL`)
  - Identifier: `u_<first 24 hex chars of HMAC-SHA256(MS_INGEST_KEY, f"{project_id}:{channel}:{visitor_id}")>`
- **Official Documentation Verification Finding**:
  - Public web search confirmed that the exact Merry Shipmas builder API reference (authoritative project ID format and permitted `channel` enum values for web apps vs messaging channels) lives inside the authenticated builder portal (`app.merryshipmas.com`) and is **not publicly indexed**.
  - Per Phase 5 instructions ("Do not assume that the existing hardcoded `linq` channel is correct or change it without verification"), we **did NOT blindly change `linq`**, kept both `SHIPMAS_PROJECT_ID` and `SHIPMAS_CHANNEL` env-configurable with the existing defaults preserved, and flagged this for owner confirmation in `app.merryshipmas.com` before production enablement.
- **Privacy & Safety Protections Verified**:
  - Disabled by default (`SHIPMAS_TRACKING_ENABLED=false`) and always disabled in `OFFLINE_PRIVACY_MODE=true`.
  - Requires explicit user click (`{"consent": true}`) — never fires automatically on page load.
  - Strictly sends only `{project_id, channel, hashed_person_id}` — never sends raw cookies, IP addresses, emails, document text, summaries, or LLM API keys.
  - Uses `follow_redirects=False` and a 3.0s timeout.

## 2. Review of `/api/visits` and New Privacy-Preserving `/api/metrics`

- **Location**: `backend/app/visitor_stats.py` and `backend/app/main.py`.
- **What Changed in v3**:
  - Preserved full backward compatibility for `GET /api/visits` and `POST /api/visits` (`unique_visitors`, `total_views`, `today_visitors`, `today_views`, `persistent`, `backend`, `counted`).
  - Added `GET /api/metrics` (`AdoptionMetricsResponse`) tracking meaningful product adoption alongside visits:
    - `returning_visitors` (visitors seen on a subsequent visit/day)
    - `audits_completed`
    - `live_audits_completed` vs `demo_audits_completed`
    - `nebius_audits_completed`
    - `reaudits_completed` (closed-loop verify → fix → re-audit completions)
    - `unique_auditors` and `returning_auditors`
- **Privacy Guarantees**:
  - All visitor/auditor set keys use a one-way truncated HMAC-SHA256 digest (`VISITOR_HASH_SALT`) stored in Redis HyperLogLog / bounded sets — never raw cookies, raw IPs, filenames, URLs, document content, summaries, or API keys.
  - Zero third-party analytics scripts or ad trackers.
  - Automatically returns `enabled: false` and records nothing when `OFFLINE_PRIVACY_MODE=true` or `VISITOR_COUNTER_ENABLED=false`.

## 3. Sponsor Challenge Honesty Audit

| Challenge | Code Status on `feat/merry-shipmas-v3` | Remaining Owner Action Before Submission |
| --- | --- | --- |
| **Nebius — Run it on open models** | Integrated via `LLMClient`, dynamic `GET /v1/models` selection, `provider=nebius`, `InferenceMetadata` telemetry, `/demo` live toggle, `scripts/smoke_nebius.py`, full unit/integration tests. | Add live `NEBIUS_API_KEY` (e.g. Azure Key Vault) and execute `scripts/smoke_nebius.py` to capture live open-model proof. |
| **Fetch.ai — Get your agent hired** | Implemented `fetchai_agent/` (`uAgents` + official `uagents_core.contrib.protocols.chat`), `AGENTVERSE_README.md`, per-sender session isolation, rate limits, timeouts, ASGI integration tests. | Deploy worker on Python 3.11–3.13 host with `FETCHAI_AGENT_SEED`, register Mailbox on Agentverse, verify ASI:One discovery, and populate `FETCHAI_AGENT_ADDRESS` / `AGENTVERSE_AGENT_URL` / `ASIONE_AGENT_URL`. |
| **Shelled AI — Build with Shelled** | **Not yet used in this branch.** No Shelled AI claims or fabricated proof have been added anywhere in code or UI. | Complete a genuine build task using Shelled AI and submit authentic build proof + feedback note per Merry Shipmas rules, or deselect Shelled AI before final submission. |
