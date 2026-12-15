# Fetch.ai uAgents & ASI:One Integration Guide (ClaimAudit v3)

ClaimAudit v3 adds a Fetch.ai-compatible autonomous verification agent using `uAgents` and the official **Agent Chat Protocol** (`uagents_core.contrib.protocols.chat`) so users and other agents can hire ClaimAudit directly inside **ASI:One** without opening the ClaimAudit web frontend.

## Architecture (Zero Duplication)

```
ASI:One / Agentverse User
        │  (Agent Chat Protocol: ChatMessage / ChatAcknowledgement)
        ▼
fetchai_agent/agent.py         # uAgents runtime + chat_protocol_spec (publish_manifest=True)
        │
        ▼
fetchai_agent/service.py       # Parser, per-sender isolated sessions, rate limits, timeouts, Markdown formatter
        │  (HTTP calls over httpx.AsyncClient)
        ▼
ClaimAudit FastAPI Backend     # Reuses /api/audit, /api/audit/{id}/ask, /rewrite, /reaudit, /api/compare
```

### Files

- `fetchai_agent/service.py` — Command parser, strict per-sender isolated session store (LRU + TTL), per-sender sliding-window rate limiter, input validation (24,000-char limit, URL scheme check), timeouts, sanitized error handling, and self-contained ASI:One Markdown formatter.
- `fetchai_agent/agent.py` — Official `uAgents` wrapper implementing `chat_protocol_spec` (`StartSessionContent`, `EndSessionContent`, `TextContent`, immediate `ChatAcknowledgement`) and `agent.include(chat_proto, publish_manifest=True)`.
- `fetchai_agent/AGENTVERSE_README.md` — Agentverse discovery card & ASI:One capability description (`innovationlab` + `chatprotocol` badges).
- `fetchai_agent/requirements.txt` — Dedicated worker dependencies (`uagents`, `uagents-core`, `httpx`, `python-dotenv`).

## Supported Chat Capabilities (Complete Task Flow in ASI:One)

| User Prompt in ASI:One | ClaimAudit Endpoint Reused | Returned in Chat |
| --- | --- | --- |
| `https://arxiv.org/abs/1706.03762 Claims: ...` | `POST /api/audit` (`source_url`) | Trust Score, contradictions, numeric diffs, verbatim page-anchored quotes, omissions, inference provenance |
| `Source: ...\nClaims: ...` | `POST /api/audit` (`source_text`) | Full evidence verification report without file upload |
| `demo earnings` / `demo lease` / `demo clinical` | `POST /api/audit` (`sample_id`) | Built-in synthetic demo report |
| `ask: What is the buyout fee?` | `POST /api/audit/{id}/ask` | Grounded answer + deterministically verified citations (unverified quotes dropped) |
| `rewrite` | `POST /api/audit/{id}/rewrite` | Corrected summary fixing contradictions & adding omitted obligations |
| `reaudit` (or `reaudit: <text>`) | `POST /api/audit/{id}/reaudit` | Closed-loop Before → After Trust Score comparison |
| `compare` / `compare <url1> <url2>` / `compare\nV1: ...\nV2: ...` | `POST /api/compare` | Side-by-side verified v1 vs v2 document diff |
| Add `[nebius]` or `[lens:legal\|financial\|research]` | Passed as `provider=nebius&force_live=true` / `lens` | Live Nebius open-model inference or domain lens |
| `reset` | Local per-sender session clear | Immediately clears that sender's active `audit_id` |

## Safety & Session Isolation Controls

- **Per-Sender Session Isolation**: Sessions are keyed strictly by normalized Fetch.ai sender address. Sender B cannot call `ask:`, `rewrite`, or `reaudit` on Sender A's audited document.
- **Per-Sender Rate Limiting**: Sliding-window limit (`CLAIMAUDIT_AGENT_RATE_LIMIT`, default 8 req / 60s) protects live API quotas.
- **Strict Validation & SSRF Protection**: Rejects inputs over 24,000 characters and invalid URL schemes; downstream `fetch_url_as_pdf_bytes` enforces DNS-rebinding/private-IP SSRF checks.
- **Timeouts & Sanitized Errors**: Configurable connect/read timeouts (`CLAIMAUDIT_AGENT_CONNECT_TIMEOUT_SECONDS=10`, `CLAIMAUDIT_AGENT_TIMEOUT_SECONDS=95`) return clean user-facing explanations without leaking stack traces or secrets.

## Running & Registering on Agentverse (ASI:One Discovery)

> **Python Compatibility Note**: `uagents` binary dependencies track Python `3.11–3.13`. Run the Fetch.ai agent worker in a dedicated Python 3.11–3.13 virtualenv or container pointing to your ClaimAudit HTTP API (`CLAIMAUDIT_API_BASE_URL`).

1. Install worker dependencies:

```bash
python3.12 -m venv .venv-fetchai
source .venv-fetchai/bin/activate   # Windows: .venv-fetchai\Scripts\Activate.ps1
pip install -r fetchai_agent/requirements.txt
python -m fetchai_agent.agent --check-imports
```

2. Configure environment variables:

```bash
export CLAIMAUDIT_API_BASE_URL="https://claimaudit-builder.me"
export CLAIMAUDIT_PUBLIC_WEB_URL="https://claimaudit-builder.me"
export FETCHAI_AGENT_NAME="claimaudit-verifier"
export FETCHAI_AGENT_SEED="<your-strong-secret-seed-phrase>"
export FETCHAI_USE_MAILBOX="true"
# Optional:
export CLAIMAUDIT_ACCESS_CODE="<optional-access-code>"
export CLAIMAUDIT_AGENT_PROVIDER="nebius"
```

3. Start the agent and complete Agentverse Mailbox registration:

```bash
python -m fetchai_agent.agent
```

4. Open the **Agent Inspector** link printed in the startup logs → click **Connect → Mailbox** in [Agentverse](https://agentverse.ai/) → confirm the Chat Protocol manifest and `AGENTVERSE_README.md` are published → verify discovery inside [ASI:One](https://asi1.ai/).
5. **Only after genuine registration succeeds**, configure these backend env vars so `/api/health` and `/demo` display live verified links:

```bash
FETCHAI_AGENT_ADDRESS="agent1q..."
AGENTVERSE_AGENT_URL="https://agentverse.ai/agents/details/agent1q.../profile"
ASIONE_AGENT_URL="https://asi1.ai/..."
```

## Current Registration Status (Verified Live)

- **Agent Address**: `agent1qwlaxhwr4jqxt5fc9pfkg65njtferhuye5svpg88hnf5zvh4lj235m3pjn2`
- **Public Agentverse Profile**: https://agentverse.ai/agents/details/agent1qwlaxhwr4jqxt5fc9pfkg65njtferhuye5svpg88hnf5zvh4lj235m3pjn2/profile
- **ASI:One Direct Chat**: https://asi1.ai/ai/agent1qwlaxhwr4jqxt5fc9pfkg65njtferhuye5svpg88hnf5zvh4lj235m3pjn2
- **Protocol & Mailbox**: `AgentChatProtocol` manifest published (`publish_manifest=True`), Almanac API registered (`https://agentverse.ai/v2/agents/mailbox/submit`), and Mailbox connected (`Successfully registered as mailbox agent in Agentverse`).
- **24/7 Cloud Worker**: Containerized via `fetchai_agent/Dockerfile` and deployed on Azure Container Apps (`ca-claimaudit-agent-5423`, `minReplicas: 1`) targeting `https://claimaudit-builder.me` with `FETCHAI_AGENT_SEED` stored in Azure Key Vault.
- **Judge Demo Integration**: `/api/health` and `https://claimaudit-builder.me/demo` expose `agent.registered: true` with direct links to Agentverse and ASI:One.
