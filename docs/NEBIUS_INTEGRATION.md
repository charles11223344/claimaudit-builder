# Nebius Token Factory Integration Guide (ClaimAudit v3)

ClaimAudit integrates [Nebius Token Factory](https://tokenfactory.nebius.com/) through its existing OpenAI-compatible `LLMClient` (`backend/app/llm_client.py`) so open-weight models can power claim decomposition, citation-anchored verification, omission detection, grounded Q&A, safe rewrites, and contract diffs without altering ClaimAudit's deterministic Python verification gate.

## Architecture & Provider Routing

- **OpenAI-Compatible Endpoint**: `https://api.tokenfactory.nebius.com/v1/` (normalized automatically by `normalize_openai_base_url()`).
- **Server-Side Keys Only**: `NEBIUS_API_KEY` stays strictly in server environment variables / Azure Key Vault and is never exposed in `/api/health`, audit responses, or frontend bundles.
- **Dynamic Catalog Verification**: `list_available_models()` queries `GET /v1/models` with `Authorization: Bearer <NEBIUS_API_KEY>`, and `select_supported_model()` selects a supported instruction model present in the live catalog (default preference order in `NEBIUS_PREFERRED_MODELS`, starting with `meta-llama/Llama-3.3-70B-Instruct`, filtering out non-chat embedding/audio/image models).
- **Fallback Architecture Preserved**:
  - When `provider=nebius` is requested, ClaimAudit uses Nebius Token Factory as primary and falls back automatically to `LLM_FALLBACK_*` (or the configured server primary `LLM_*`) on rate limits, timeouts, or upstream 5xx errors.
  - When `LLM_API_KEY` is unset and `NEBIUS_API_KEY` is set (with `MOCK_LLM=false`), Nebius automatically acts as the default primary provider.
  - When `LLM_API_KEY` is set and `LLM_FALLBACK_API_KEY` is unset, `NEBIUS_API_KEY` automatically acts as the fallback provider.
- **Strict Mock vs. Live Separation**:
  - Requests specifying `provider=nebius` or `force_live=true` **never silently degrade to mock mode**. If no live key is configured, the API returns HTTP `503` with an explicit explanation.
  - Synthetic demo runs (`provider=mock` or zero-cost sample demos) explicitly set `inference.mode = "mock"` and `inference.llm_calls = 0`.

## Per-Audit Inference Telemetry (`InferenceMetadata`)

Every audit (`POST /api/audit`, `POST /api/audit/stream`, `POST /api/audit/{id}/reaudit`, `POST /api/audit/{id}/rewrite`, `POST /api/audit/{id}/ask`, `POST /api/battle`, `POST /api/compare`) returns an `inference` object:

```json
{
  "mode": "live",
  "provider": "nebius",
  "configured_provider": "nebius",
  "model": "meta-llama/Llama-3.3-70B-Instruct",
  "fallback_used": false,
  "fallback_provider": null,
  "fallback_reason": null,
  "latency_ms": 2840.4,
  "llm_latency_ms": 2715.1,
  "llm_calls": 4,
  "byok_used": false
}
```

Judges can verify genuine Nebius execution by checking:
1. `inference.mode == "live"`
2. `inference.provider == "nebius"`
3. `inference.fallback_used == false`
4. `inference.llm_calls > 0`
5. `inference.latency_ms > 0`

## Environment Variables

```bash
NEBIUS_BASE_URL=https://api.tokenfactory.nebius.com/v1/
NEBIUS_API_KEY=<server-side-secret>
NEBIUS_MODEL=meta-llama/Llama-3.3-70B-Instruct
```

## How Judges Can Verify Genuine Nebius Inference

### Option 1 — Reproducible CLI Smoke Test (`scripts/smoke_nebius.py`)

Run directly against Nebius Token Factory (queries live `GET /v1/models`, selects a supported model from the live catalog, runs a full ClaimAudit verification on a seeded `28% vs 18%` numeric contradiction, and verifies `inference.mode == "live"` and `inference.provider == "nebius"`):

```bash
NEBIUS_API_KEY="your-nebius-key" python scripts/smoke_nebius.py
```

Machine-readable JSON output:

```bash
NEBIUS_API_KEY="your-nebius-key" python scripts/smoke_nebius.py --json
```

> **Honest Exit Behavior**: If `NEBIUS_API_KEY` is not set, `scripts/smoke_nebius.py` exits with code `2` (`skipped: true`) instead of mocking or fabricating results.

### Option 2 — Smoke Test Against a Deployed ClaimAudit Server

```bash
python scripts/smoke_nebius.py --api-url https://claimaudit-builder.me
```

### Option 3 — Lightweight Judge Demo Page (`/demo`)

1. Open `/demo` (no login required).
2. Inspect the **Server Inference Status** panel (`Nebius Token Factory: Configured (...)` or `Server key unset (BYOK ok)`).
3. Click **Run Live Nebius Open-Model Audit** (using either the server-side `NEBIUS_API_KEY` or an optional header-only judge BYOK Nebius key).
4. Inspect the **Inference Provenance Banner** (`Genuine Live Inference`, `provider=nebius`, model ID, measured latency, and LLM call count), then click **Run Before vs. After Rewrite & Re-Audit** to inspect the closed-loop verification improvement.

## Current Verification Status

- Automated unit & integration tests in `backend/tests/test_merry_shipmas_v3.py` verify Nebius URL normalization, `GET /v1/models` catalog resolution, `provider=nebius` routing, `force_live=true` 503 guards, `InferenceMetadata` telemetry, automatic primary→fallback failover, quota refunds on dual outage, and honest exit-code-2 skip behavior in `scripts/smoke_nebius.py`.
- **Verified Live Nebius Inference (Production + Direct)**:
  - Live `GET https://api.tokenfactory.nebius.com/v1/models` returned 24 models; `select_supported_model()` resolved **`Qwen/Qwen3-30B-A3B-Instruct-2507`**.
  - `python scripts/smoke_nebius.py --api-url https://claimaudit-builder.me --json` passed `6/6` checks (`mode: "live"`, `provider: "nebius"`, `model: "Qwen/Qwen3-30B-A3B-Instruct-2507"`, `fallback_used: false`, `llm_calls: 5`, `caught_seeded_28_vs_18_contradiction: true`, `trust_score: 50`).
  - `NEBIUS_API_KEY` is stored server-side in Azure Key Vault (`kv-claimaudit-dev-5423/nebius-api-key`) and bound to `ca-claimaudit-prod-5423` via Managed Identity.
