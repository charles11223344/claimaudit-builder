"""Core ClaimAudit orchestration for the Fetch.ai Agent Chat Protocol (ASI:One).

Designed to be framework-agnostic so it can run inside Fetch.ai `uagents`
(`fetchai_agent/agent.py`) and be thoroughly integration-tested via ASGI without
duplicating ClaimAudit's verification logic. All document fetching, PDF extraction,
LLM inference, deterministic citation anchoring, numeric diffing, rewriting, Q&A,
and comparison are delegated directly to ClaimAudit's existing HTTP API.
"""

from __future__ import annotations

import logging
import os
import re
import time
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from typing import Any, Literal, Optional
from urllib.parse import urlparse

import httpx

logger = logging.getLogger(__name__)

MAX_MESSAGE_CHARS = 24_000
MAX_URL_LENGTH = 2048
MAX_RESPONSE_ITEMS = 12
_URL_RE = re.compile(r"https?://[^\s<>\"'\)\]]+", flags=re.IGNORECASE)

_SAMPLE_ALIASES: dict[str, str] = {
    "earnings": "earnings_q3",
    "earnings_q3": "earnings_q3",
    "tech": "earnings_q3",
    "financial": "earnings_q3",
    "clinical": "clinical_ml",
    "clinical_ml": "clinical_ml",
    "medical": "clinical_ml",
    "research": "clinical_ml",
    "lease": "student_lease",
    "student_lease": "student_lease",
    "rental": "student_lease",
    "contract": "student_lease",
}

CommandAction = Literal[
    "help",
    "reset",
    "search_audit",
    "audit_url",
    "audit_text",
    "audit_demo",
    "ask",
    "rewrite",
    "reaudit",
    "compare_demo",
    "compare_urls",
    "compare_text",
]


@dataclass(frozen=True)
class AgentConfig:
    """Runtime configuration for the ClaimAudit Fetch.ai agent client."""

    api_base_url: str = "http://127.0.0.1:8000"
    access_code: str = ""
    default_provider: Optional[str] = None
    force_live: bool = False
    request_timeout_seconds: float = 95.0
    connect_timeout_seconds: float = 10.0
    rate_limit_requests: int = 8
    rate_limit_window_seconds: int = 60
    session_ttl_seconds: int = 3600
    max_sessions: int = 256
    public_web_url: str = "https://claimaudit-builder.me"

    @classmethod
    def from_env(cls) -> "AgentConfig":
        return cls(
            api_base_url=(
                os.getenv("CLAIMAUDIT_API_BASE_URL") or "http://127.0.0.1:8000"
            ).rstrip("/"),
            access_code=(os.getenv("CLAIMAUDIT_ACCESS_CODE") or "").strip(),
            default_provider=(os.getenv("CLAIMAUDIT_AGENT_PROVIDER") or "").strip() or None,
            force_live=(os.getenv("CLAIMAUDIT_AGENT_FORCE_LIVE") or "").strip().lower()
            in {"1", "true", "yes"},
            request_timeout_seconds=float(
                os.getenv("CLAIMAUDIT_AGENT_TIMEOUT_SECONDS") or "95"
            ),
            connect_timeout_seconds=float(
                os.getenv("CLAIMAUDIT_AGENT_CONNECT_TIMEOUT_SECONDS") or "10"
            ),
            rate_limit_requests=int(
                os.getenv("CLAIMAUDIT_AGENT_RATE_LIMIT") or "8"
            ),
            rate_limit_window_seconds=int(
                os.getenv("CLAIMAUDIT_AGENT_RATE_WINDOW_SECONDS") or "60"
            ),
            session_ttl_seconds=int(
                os.getenv("CLAIMAUDIT_AGENT_SESSION_TTL_SECONDS") or "3600"
            ),
            public_web_url=(
                os.getenv("CLAIMAUDIT_PUBLIC_WEB_URL") or "https://claimaudit-builder.me"
            ).rstrip("/"),
        )


@dataclass
class SenderSession:
    """Per-sender isolated session state (never shared across different ASI:One users)."""

    sender_id: str
    last_audit_id: Optional[str] = None
    last_document_title: Optional[str] = None
    last_trust_score: Optional[int] = None
    last_lens: str = "general"
    last_provider: Optional[str] = None
    last_corrected_summary: Optional[str] = None
    chat_history: list[dict[str, str]] = field(default_factory=list)
    updated_at: float = field(default_factory=time.monotonic)


@dataclass
class ParsedCommand:
    """Structured command parsed from a natural-language ASI:One chat message."""

    action: CommandAction
    explicit_help: bool = False
    source_url: Optional[str] = None
    source_text: Optional[str] = None
    summary_text: Optional[str] = None
    question: Optional[str] = None
    search_query: Optional[str] = None
    source_hint: Optional[str] = None
    sample_id: Optional[str] = None
    lens: str = "general"
    provider: Optional[str] = None
    force_live: bool = False
    v1_url: Optional[str] = None
    v2_url: Optional[str] = None
    v1_text: Optional[str] = None
    v2_text: Optional[str] = None


@dataclass
class AgentResponse:
    """Structured reply returned to the Fetch.ai Chat Protocol adapter."""

    markdown: str
    ok: bool = True
    action: str = "help"
    audit_id: Optional[str] = None
    trust_score: Optional[int] = None
    error_code: Optional[str] = None


class _SenderSessionStore:
    """Bounded LRU + TTL store strictly isolated by sender address."""

    def __init__(self, *, max_sessions: int = 256, ttl_seconds: int = 3600) -> None:
        self._max_sessions = max(1, max_sessions)
        self._ttl_seconds = max(60, ttl_seconds)
        self._sessions: OrderedDict[str, SenderSession] = OrderedDict()

    def _evict_expired(self, now: float) -> None:
        expired = [
            key
            for key, sess in self._sessions.items()
            if (now - sess.updated_at) >= self._ttl_seconds
        ]
        for key in expired:
            self._sessions.pop(key, None)

    def get(self, sender_id: str) -> Optional[SenderSession]:
        now = time.monotonic()
        self._evict_expired(now)
        sess = self._sessions.get(sender_id)
        if sess is None:
            return None
        sess.updated_at = now
        self._sessions.move_to_end(sender_id)
        return sess

    def upsert(self, sender_id: str, **updates: Any) -> SenderSession:
        now = time.monotonic()
        self._evict_expired(now)
        sess = self._sessions.get(sender_id)
        if sess is None:
            sess = SenderSession(sender_id=sender_id, updated_at=now)
            self._sessions[sender_id] = sess
        for key, value in updates.items():
            setattr(sess, key, value)
        sess.updated_at = now
        self._sessions.move_to_end(sender_id)
        while len(self._sessions) > self._max_sessions:
            self._sessions.popitem(last=False)
        return sess

    def clear(self, sender_id: str) -> bool:
        return self._sessions.pop(sender_id, None) is not None


class _SenderRateLimiter:
    """Sliding-window per-sender rate limiter to protect upstream inference quotas."""

    def __init__(self, *, max_requests: int = 8, window_seconds: int = 60) -> None:
        self._max_requests = max(1, max_requests)
        self._window_seconds = max(1, window_seconds)
        self._buckets: dict[str, deque[float]] = {}

    def check_and_record(self, sender_id: str) -> tuple[bool, int]:
        now = time.monotonic()
        cutoff = now - self._window_seconds
        bucket = self._buckets.setdefault(sender_id, deque())
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= self._max_requests:
            retry_after = max(1, int(self._window_seconds - (now - bucket[0])) + 1)
            return False, retry_after
        bucket.append(now)
        return True, 0


def _normalize_sender_id(sender: str) -> str:
    cleaned = (sender or "").strip()
    if not cleaned:
        return "anonymous"
    return cleaned[:160]


def _extract_flags(text: str) -> tuple[str, Optional[str], bool, str]:
    """Extract optional provider / lens directives without corrupting document prose."""
    working = text
    provider: Optional[str] = None
    force_live = False
    lens = "general"

    prov_match = re.search(
        r"(?:\[(nebius|mock|default)\]|(?:^|\n)\s*provider\s*:\s*(nebius|mock|default)\b)",
        working,
        flags=re.IGNORECASE,
    )
    if prov_match:
        provider = (prov_match.group(1) or prov_match.group(2) or "").strip().lower()
        if provider == "nebius":
            force_live = True
        working = working[: prov_match.start()] + working[prov_match.end() :]

    if re.search(r"\[live\]|(?:^|\n)\s*force_live\s*:\s*true\b", working, flags=re.IGNORECASE):
        force_live = True
        working = re.sub(
            r"\[live\]|(?:^|\n)\s*force_live\s*:\s*true\b",
            "",
            working,
            flags=re.IGNORECASE,
        )

    lens_match = re.search(
        r"(?:\[lens:(general|legal|financial|research)\]|(?:^|\n)\s*lens\s*:\s*(general|legal|financial|research)\b)",
        working,
        flags=re.IGNORECASE,
    )
    if lens_match:
        lens = (lens_match.group(1) or lens_match.group(2) or "general").strip().lower()
        working = working[: lens_match.start()] + working[lens_match.end() :]

    return working.strip(), provider, force_live, lens


def _is_valid_public_url(url: str) -> bool:
    if not url or len(url) > MAX_URL_LENGTH:
        return False
    parsed = urlparse(url)
    return parsed.scheme.lower() in {"http", "https"} and bool(parsed.netloc)


def parse_user_message(raw_text: str) -> ParsedCommand:
    """Parse natural-language or structured ASI:One chat input into a ClaimAudit command."""
    cleaned_full = (raw_text or "").strip()
    if not cleaned_full:
        return ParsedCommand(action="help", explicit_help=True)

    text, provider, force_live, lens = _extract_flags(cleaned_full)
    lowered = text.lower().strip()

    if not text or lowered in {"help", "/help", "menu", "commands", "capabilities", "帮助", "菜单"}:
        return ParsedCommand(
            action="help",
            explicit_help=True,
            provider=provider,
            force_live=force_live,
            lens=lens,
        )

    if lowered in {"hi", "hello", "hey", "start"}:
        return ParsedCommand(
            action="help",
            explicit_help=False,
            provider=provider,
            force_live=force_live,
            lens=lens,
        )

    if lowered in {"reset", "/reset", "clear", "new session", "end", "end session"}:
        return ParsedCommand(action="reset")

    # 1. Explicit follow-up commands on active session
    ask_match = re.match(
        r"^(?:ask|question|q)\s*[:\-]?\s+(.+)$", text, flags=re.IGNORECASE | re.DOTALL
    )
    if ask_match:
        return ParsedCommand(
            action="ask",
            question=ask_match.group(1).strip(),
            provider=provider,
            force_live=force_live,
            lens=lens,
        )

    if re.fullmatch(r"(?:rewrite|fix|correct(?:\s+summary)?|safe\s+rewrite)", lowered):
        return ParsedCommand(
            action="rewrite", provider=provider, force_live=force_live, lens=lens
        )

    reaudit_match = re.match(
        r"^(?:re-?audit|verify\s+rewrite)(?:\s*[:\-]?\s*(.*))?$",
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if reaudit_match:
        supplied_summary = (reaudit_match.group(1) or "").strip() or None
        return ParsedCommand(
            action="reaudit",
            summary_text=supplied_summary,
            provider=provider,
            force_live=force_live,
            lens=lens,
        )

    # 2. Built-in demo shortcuts
    demo_match = re.match(
        r"^(?:demo|sample|example|try)(?:\s+([a-z0-9_\-]+))?$",
        lowered,
    )
    if demo_match:
        alias = (demo_match.group(1) or "earnings").strip().lower()
        sample_id = _SAMPLE_ALIASES.get(alias, "earnings_q3")
        return ParsedCommand(
            action="audit_demo",
            sample_id=sample_id,
            provider=provider,
            force_live=force_live,
            lens=lens,
        )

    # 3. Document compare (v1 vs v2)
    if re.match(r"^compare\b", lowered):
        urls = _URL_RE.findall(text)
        if len(urls) >= 2:
            return ParsedCommand(
                action="compare_urls",
                v1_url=urls[0].rstrip(".,;)"),
                v2_url=urls[1].rstrip(".,;)"),
                provider=provider,
                force_live=force_live,
                lens=lens,
            )
        v_match = re.search(
            r"(?:v1|original)\s*:\s*(.+?)\n+\s*(?:v2|revised|new)\s*:\s*(.+)$",
            text,
            flags=re.IGNORECASE | re.DOTALL,
        )
        if v_match:
            return ParsedCommand(
                action="compare_text",
                v1_text=v_match.group(1).strip(),
                v2_text=v_match.group(2).strip(),
                provider=provider,
                force_live=force_live,
                lens=lens,
            )
        return ParsedCommand(
            action="compare_demo", provider=provider, force_live=force_live, lens=lens
        )

    # 4. Structured pasted Source + Claims/Summary (multiline or single-line, EN/ZH)
    structured_match = re.search(
        r"(?:^|[\n\s])(?:source|document|doc|original|text)\s*:\s*(.+?)\s+(?:claims?|summary|brief|verify)\s*:\s*(.+)$",
        text,
        flags=re.IGNORECASE | re.DOTALL,
    ) or re.search(
        r"(?:^|[\n\s])(?:原文|原文件|来源|文档)\s*[:：]\s*(.+?)(?:[\s]+|(?<=[。！？；.!?;]))(?:摘要|声明|总结|结论|核验)\s*[:：]\s*(.+)$",
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if structured_match:
        src = structured_match.group(1).strip()
        clm = structured_match.group(2).strip()
        src_urls = _URL_RE.findall(src)
        if len(src_urls) == 1 and src.strip() == src_urls[0]:
            return ParsedCommand(
                action="audit_url",
                source_url=src_urls[0].rstrip(".,;)"),
                summary_text=clm,
                provider=provider,
                force_live=force_live,
                lens=lens,
            )
        return ParsedCommand(
            action="audit_text",
            source_text=src,
            summary_text=clm,
            provider=provider,
            force_live=force_live,
            lens=lens,
        )

    # 5. Public URL (+ optional claims/summary in remainder of message)
    urls = _URL_RE.findall(text)
    if urls:
        first_url = urls[0].rstrip(".,;)")
        remainder = text.replace(urls[0], " ", 1).strip()
        remainder = re.sub(
            r"^(?:audit|verify|check|url|source)\s*[:\-]?\s*",
            "",
            remainder,
            flags=re.IGNORECASE,
        ).strip()
        remainder = re.sub(
            r"^(?:claims?|summary|brief)\s*[:\-]\s*",
            "",
            remainder,
            flags=re.IGNORECASE,
        ).strip()
        summary = remainder if len(remainder) >= 12 else None
        return ParsedCommand(
            action="audit_url",
            source_url=first_url,
            summary_text=summary,
            provider=provider,
            force_live=force_live,
            lens=lens,
        )

    # 6. Divider-separated Source --- Claims
    if "\n---\n" in text:
        src_part, claims_part = text.split("\n---\n", 1)
        if src_part.strip() and claims_part.strip():
            return ParsedCommand(
                action="audit_text",
                source_text=src_part.strip(),
                summary_text=claims_part.strip(),
                provider=provider,
                force_live=force_live,
                lens=lens,
            )

    # 7. Plain-text source fallback (auto-generate & audit if sufficiently substantive)
    if len(text) >= 120:
        return ParsedCommand(
            action="audit_text",
            source_text=text,
            summary_text=None,
            provider=provider,
            force_live=force_live,
            lens=lens,
        )

    return ParsedCommand(action="help", provider=provider, force_live=force_live, lens=lens)


def _format_inference_line(inference: Optional[dict[str, Any]], model_used: Optional[str]) -> str:
    if not inference:
        return "Mode: `ClaimAudit Verified`"
    mode = inference.get("mode", "unknown")
    provider = inference.get("provider", "unknown")
    if mode == "mock":
        return "Mode: `mock` (synthetic demo)"
    if provider == "nebius":
        return "Mode: `live` · Provider: `nebius`"
    return "Mode: `live` · ClaimAudit Verified"


def format_audit_markdown(
    audit: dict[str, Any],
    *,
    previous_score: Optional[int] = None,
    web_url: str = "https://claimaudit-builder.me",
) -> str:
    """Render a complete, self-contained evidence audit report for ASI:One chat."""
    title = audit.get("document_title") or "Audited Document"
    score = int(audit.get("trust_score") or 0)
    pages = int(audit.get("page_count") or 0)
    counts = audit.get("counts") or {}
    claims = audit.get("claims") or []
    omissions = audit.get("omissions") or []
    inference = audit.get("inference")

    score_banner = f"**Trust Score: {score}/100**"
    if previous_score is not None:
        delta = score - previous_score
        sign = "+" if delta >= 0 else ""
        score_banner = f"**Trust Score: {previous_score} → {score}/100 ({sign}{delta})**"

    lines = [
        f"### ClaimAudit Verification Report — {title}",
        f"{score_banner} · Pages: `{pages}` · "
        f"Supported: `{counts.get('supported', 0)}` · "
        f"Contradicted: `{counts.get('contradicted', 0)}` · "
        f"Partial: `{counts.get('partial', 0)}` · "
        f"Unsupported: `{counts.get('unsupported', 0)}` · "
        f"Needs review: `{counts.get('needs_review', 0)}` · "
        f"Omissions: `{len(omissions)}`",
        _format_inference_line(inference, audit.get("model_used")),
        "",
    ]

    contradictions = [c for c in claims if c.get("verdict") == "CONTRADICTED"]
    other_issues = [
        c for c in claims if c.get("verdict") in {"UNSUPPORTED", "PARTIAL", "NEEDS_REVIEW"}
    ]
    supported = [c for c in claims if c.get("verdict") == "SUPPORTED"]

    if contradictions:
        lines.append("#### Contradictions & Numeric Mismatches")
        for c in contradictions[:MAX_RESPONSE_ITEMS]:
            diff_str = ""
            nd = c.get("numeric_diff") or {}
            if nd.get("discrepancy_detected") and (nd.get("claimed_value") or nd.get("source_value")):
                diff_str = f" (**{nd.get('claimed_value')} → {nd.get('source_value')}**)"
            elif c.get("claimed_value") or c.get("source_value"):
                diff_str = f" (**{c.get('claimed_value')} vs {c.get('source_value')}**)"
            page_tag = f"p.{c['page_number']}" if c.get("page_number") else "page n/a"
            verified_tag = "verified quote" if c.get("citation_verified") else "unverified quote"
            lines.append(f"- **{c.get('id')} [CONTRADICTED]**{diff_str}: {c.get('claim_text')}")
            if c.get("evidence_quote"):
                lines.append(f'  > "{c["evidence_quote"]}" ({page_tag}, {verified_tag})')
            if c.get("explanation"):
                lines.append(f"  - Reason: {c['explanation']}")
        lines.append("")

    if other_issues:
        lines.append("#### Other Flagged Claims")
        for c in other_issues[:MAX_RESPONSE_ITEMS]:
            page_tag = f"p.{c['page_number']}" if c.get("page_number") else "no page anchor"
            lines.append(
                f"- **{c.get('id')} [{c.get('verdict')}]** ({page_tag}): {c.get('claim_text')} — {c.get('explanation') or ''}"
            )
        lines.append("")

    if supported:
        lines.append("#### Verified Supported Claims")
        for c in supported[:MAX_RESPONSE_ITEMS]:
            page_tag = f"p.{c['page_number']}" if c.get("page_number") else "p.?"
            lines.append(f"- **{c.get('id')} [SUPPORTED]** ({page_tag}): {c.get('claim_text')}")
        lines.append("")

    if omissions:
        lines.append("#### Missing Material Obligations / Omitted Risks")
        for o in omissions[:MAX_RESPONSE_ITEMS]:
            val = f" (`{o['key_value']}`)" if o.get("key_value") else ""
            lines.append(
                f"- **[{o.get('severity', 'MEDIUM')}] {o.get('title')}**{val} (p.{o.get('page_number')}): {o.get('omitted_detail')}"
            )
            if o.get("evidence_quote"):
                lines.append(f'  > "{o["evidence_quote"]}"')
        lines.append("")

    lines.append(
        "**Next actions in this chat:** reply `ask: <your question>`, `rewrite` (generate corrected brief), "
        "`reaudit` (verify corrected brief), or `reset` to clear this session."
    )
    lines.append(f"_Audit ID: `{audit.get('audit_id')}` · Web app: {web_url}_")
    return "\n".join(lines).strip()


def format_help_markdown(web_url: str = "https://claimaudit-builder.me") -> str:
    return "\n".join(
        [
            "### ClaimAudit — Verifiable Evidence & Anti-Hallucination Agent",
            "I verify factual claims, numbers, citations, and hidden obligations against source documents using deterministic Python quote anchoring and numeric diffing.",
            "",
            "**How to hire / use me right here in ASI:One:**",
            "1. **Audit a public URL (arXiv, SEC EDGAR, public PDF/web page):**",
            "   `https://arxiv.org/abs/1706.03762 Claims: The Transformer achieves 28.4 BLEU on WMT14 EN-DE.`",
            "2. **Audit pasted source text + AI summary:**",
            "   ```",
            "   Source: Revenue grew 18% YoY to $4.2B; early termination fee is $2,700.",
            "   Claims: Revenue grew 28% YoY to $4.2B.",
            "   ```",
            "3. **Try a built-in synthetic demo:** `demo earnings`, `demo lease`, or `demo clinical`",
            "4. **Follow-up in your isolated session:** `ask: What is the late fee?` · `rewrite` · `reaudit`",
            "5. **Compare two document versions (v1 vs v2):** `compare` (demo), `compare <url1> <url2>`, or `compare\\nV1: ...\\nV2: ...`",
            "6. **Optional directives:** add `[nebius]` to request live Nebius open-model inference or `[lens:legal|financial|research]`.",
            "7. **Natural conversation:** you can also chat naturally in English or Chinese — ask questions, paste links, or say what you want checked.",
            "",
            f"_No login required · Session data stays isolated per sender · Web UI: {web_url}_",
        ]
    )


class ClaimAuditAgentService:
    """Async agent service routing ASI:One chat commands to ClaimAudit endpoints."""

    def __init__(
        self,
        config: Optional[AgentConfig] = None,
        *,
        transport: Optional[httpx.AsyncBaseTransport] = None,
    ) -> None:
        self.config = config or AgentConfig.from_env()
        self._transport = transport
        self._sessions = _SenderSessionStore(
            max_sessions=self.config.max_sessions,
            ttl_seconds=self.config.session_ttl_seconds,
        )
        self._rate_limiter = _SenderRateLimiter(
            max_requests=self.config.rate_limit_requests,
            window_seconds=self.config.rate_limit_window_seconds,
        )

    def _build_client(self) -> httpx.AsyncClient:
        timeout = httpx.Timeout(
            timeout=self.config.request_timeout_seconds,
            connect=self.config.connect_timeout_seconds,
        )
        kwargs: dict[str, Any] = {
            "base_url": self.config.api_base_url,
            "timeout": timeout,
            "follow_redirects": False,
        }
        if self._transport is not None:
            kwargs["transport"] = self._transport
        return httpx.AsyncClient(**kwargs)

    def _headers(self) -> dict[str, str]:
        headers: dict[str, str] = {"User-Agent": "ClaimAudit-FetchAI-Agent/3.0"}
        if self.config.access_code:
            headers["X-Access-Code"] = self.config.access_code
        return headers

    def clear_session(self, sender: str) -> None:
        self._sessions.clear(_normalize_sender_id(sender))

    def get_session(self, sender: str) -> Optional[SenderSession]:
        return self._sessions.get(_normalize_sender_id(sender))

    @staticmethod
    def _extract_error_detail(resp: httpx.Response) -> str:
        try:
            payload = resp.json()
            detail = payload.get("detail")
            if isinstance(detail, str) and detail.strip():
                return detail.strip()[:300]
        except Exception:
            pass
        return f"ClaimAudit API returned HTTP {resp.status_code}."

    def _record_chat_turn(self, sender_id: str, user_text: str, assistant_text: str) -> None:
        sess = self._sessions.get(sender_id)
        if sess is None:
            sess = self._sessions.upsert(sender_id)
        history = list(sess.chat_history)
        history.append({"role": "user", "content": user_text.strip()[:900]})
        history.append({"role": "assistant", "content": assistant_text.strip()[:900]})
        sess.chat_history = history[-6:]

    async def _dispatch_command(
        self,
        client: httpx.AsyncClient,
        *,
        sender_id: str,
        cmd: ParsedCommand,
        effective_provider: Optional[str],
        effective_force_live: bool,
    ) -> AgentResponse:
        if cmd.action == "reset":
            existed = self._sessions.clear(sender_id)
            msg = (
                "Cleared your active ClaimAudit session. Submit a new URL, pasted text, or `demo earnings` anytime."
                if existed
                else "No active ClaimAudit session to clear. Submit a URL, pasted text, or `demo earnings` to begin."
            )
            return AgentResponse(markdown=msg, ok=True, action="reset")

        if cmd.action == "search_audit":
            return await self._run_search_audit(
                client,
                sender_id=sender_id,
                cmd=cmd,
                provider=effective_provider,
                force_live=effective_force_live,
            )
        if cmd.action in {"audit_url", "audit_text", "audit_demo"}:
            return await self._run_audit(
                client,
                sender_id=sender_id,
                cmd=cmd,
                provider=effective_provider,
                force_live=effective_force_live,
            )
        if cmd.action == "ask":
            return await self._run_ask(
                client,
                sender_id=sender_id,
                cmd=cmd,
                provider=effective_provider,
                force_live=effective_force_live,
            )
        if cmd.action == "rewrite":
            return await self._run_rewrite(
                client,
                sender_id=sender_id,
                provider=effective_provider,
                force_live=effective_force_live,
            )
        if cmd.action == "reaudit":
            return await self._run_reaudit(
                client,
                sender_id=sender_id,
                cmd=cmd,
                provider=effective_provider,
                force_live=effective_force_live,
            )
        if cmd.action in {"compare_demo", "compare_urls", "compare_text"}:
            return await self._run_compare(
                client,
                cmd=cmd,
                provider=effective_provider,
                force_live=effective_force_live,
            )
        return AgentResponse(
            markdown=format_help_markdown(self.config.public_web_url),
            ok=True,
            action="help",
        )

    async def handle_message(self, sender: str, text: str) -> AgentResponse:
        sender_id = _normalize_sender_id(sender)
        raw_text = (text or "").strip()

        if len(raw_text) > MAX_MESSAGE_CHARS:
            return AgentResponse(
                markdown=(
                    f"Message exceeds the {MAX_MESSAGE_CHARS:,}-character safety limit. "
                    "Please shorten the pasted text or submit a public document URL instead."
                ),
                ok=False,
                action="validation_error",
                error_code="input_too_long",
            )

        cmd = parse_user_message(raw_text)

        if cmd.action == "help" and cmd.explicit_help:
            return AgentResponse(
                markdown=format_help_markdown(self.config.public_web_url),
                ok=True,
                action="help",
            )

        if cmd.action == "reset":
            existed = self._sessions.clear(sender_id)
            msg = (
                "Cleared your active ClaimAudit session. Submit a new URL, pasted text, or `demo earnings` anytime."
                if existed
                else "No active ClaimAudit session to clear. Submit a URL, pasted text, or `demo earnings` to begin."
            )
            return AgentResponse(markdown=msg, ok=True, action="reset")

        allowed, retry_after = self._rate_limiter.check_and_record(sender_id)
        if not allowed:
            return AgentResponse(
                markdown=(
                    f"Rate limit reached ({self.config.rate_limit_requests} requests per "
                    f"{self.config.rate_limit_window_seconds}s). Please wait ~{retry_after}s and try again."
                ),
                ok=False,
                action=cmd.action,
                error_code="rate_limited",
            )

        effective_provider = cmd.provider or self.config.default_provider
        effective_force_live = cmd.force_live or self.config.force_live

        try:
            async with self._build_client() as client:
                if cmd.action == "help":
                    sess = self._sessions.get(sender_id)
                    clean_msg, _, _, _ = _extract_flags(raw_text)
                    chat_payload: dict[str, Any] = {
                        "message": clean_msg or raw_text,
                        "has_active_audit": bool(sess and sess.last_audit_id),
                        "document_title": sess.last_document_title if sess else None,
                        "trust_score": sess.last_trust_score if sess else None,
                        "has_rewritten_summary": bool(sess and sess.last_corrected_summary),
                        "recent_history": (sess.chat_history[-6:] if sess else []),
                    }
                    if effective_provider:
                        chat_payload["provider"] = effective_provider
                    if effective_force_live:
                        chat_payload["force_live"] = True

                    chat_resp = await client.post(
                        "/api/agent/chat",
                        json=chat_payload,
                        headers=self._headers(),
                    )
                    if chat_resp.status_code == 404:
                        return AgentResponse(
                            markdown=format_help_markdown(self.config.public_web_url),
                            ok=True,
                            action="help",
                        )
                    if not chat_resp.is_success:
                        return AgentResponse(
                            markdown=(
                                f"**Could not process chat request ({chat_resp.status_code}):** "
                                f"{self._extract_error_detail(chat_resp)}"
                            ),
                            ok=False,
                            action="reply",
                            error_code=f"http_{chat_resp.status_code}",
                        )

                    route = chat_resp.json()
                    routed_action = str(route.get("action") or "reply").strip().lower()
                    if routed_action == "reply":
                        reply_md = str(route.get("reply_markdown") or "").strip() or format_help_markdown(
                            self.config.public_web_url
                        )
                        self._record_chat_turn(sender_id, raw_text, reply_md)
                        return AgentResponse(
                            markdown=reply_md,
                            ok=True,
                            action="reply",
                            audit_id=sess.last_audit_id if sess else None,
                            trust_score=sess.last_trust_score if sess else None,
                        )

                    routed_cmd = ParsedCommand(
                        action=routed_action,  # type: ignore[arg-type]
                        sample_id=route.get("sample_id"),
                        source_url=route.get("source_url"),
                        source_text=route.get("source_text"),
                        summary_text=route.get("summary_text"),
                        question=route.get("question"),
                        search_query=route.get("search_query"),
                        source_hint=route.get("source_hint"),
                        lens=route.get("lens") or cmd.lens,
                        provider=effective_provider,
                        force_live=effective_force_live,
                        v1_url=route.get("v1_url"),
                        v2_url=route.get("v2_url"),
                        v1_text=route.get("v1_text"),
                        v2_text=route.get("v2_text"),
                    )
                    res = await self._dispatch_command(
                        client,
                        sender_id=sender_id,
                        cmd=routed_cmd,
                        effective_provider=effective_provider,
                        effective_force_live=effective_force_live,
                    )
                    if res.ok and res.action != "reset":
                        self._record_chat_turn(sender_id, raw_text, res.markdown)
                    return res

                res = await self._dispatch_command(
                    client,
                    sender_id=sender_id,
                    cmd=cmd,
                    effective_provider=effective_provider,
                    effective_force_live=effective_force_live,
                )
                if res.ok and res.action != "reset":
                    self._record_chat_turn(sender_id, raw_text, res.markdown)
                return res
        except httpx.TimeoutException:
            logger.warning("ClaimAudit agent request timed out for action=%s.", cmd.action)
            return AgentResponse(
                markdown=(
                    "The ClaimAudit verification backend timed out before completing the request. "
                    "Please retry with a shorter document or a narrower page range."
                ),
                ok=False,
                action=cmd.action,
                error_code="upstream_timeout",
            )
        except httpx.RequestError:
            logger.warning("ClaimAudit agent could not reach backend for action=%s.", cmd.action)
            return AgentResponse(
                markdown=(
                    "Could not reach the ClaimAudit verification service right now. "
                    "Please try again shortly."
                ),
                ok=False,
                action=cmd.action,
                error_code="upstream_unreachable",
            )

    async def _run_search_audit(
        self,
        client: httpx.AsyncClient,
        *,
        sender_id: str,
        cmd: ParsedCommand,
        provider: Optional[str],
        force_live: bool,
    ) -> AgentResponse:
        query = (cmd.search_query or cmd.summary_text or "").strip()
        if len(query) < 3:
            return AgentResponse(
                markdown="Please include a company name, paper title, or claim to search and verify.",
                ok=False,
                action="search_audit",
                error_code="query_too_short",
            )
        payload: dict[str, Any] = {"query": query}
        if cmd.lens and cmd.lens != "general":
            payload["lens"] = cmd.lens
        if provider:
            payload["provider"] = provider
        if force_live:
            payload["force_live"] = True

        resp = await client.post("/api/search-audit", json=payload, headers=self._headers())
        if not resp.is_success:
            return AgentResponse(
                markdown=f"**Search & audit failed ({resp.status_code}):** {self._extract_error_detail(resp)}",
                ok=False,
                action="search_audit",
                error_code=f"http_{resp.status_code}",
            )

        data = resp.json()
        audit = data.get("audit") or {}
        self._sessions.upsert(
            sender_id,
            last_audit_id=audit.get("audit_id"),
            last_document_title=data.get("resolved_title") or audit.get("document_title"),
            last_trust_score=audit.get("trust_score"),
            last_lens=audit.get("lens") or cmd.lens,
            last_provider=provider,
            last_corrected_summary=None,
        )
        source_banner = (
            f"_Resolved authoritative source ({data.get('search_provider') or 'search'}): "
            f"[{data.get('resolved_title')}]({data.get('resolved_url')})_"
        )
        report = format_audit_markdown(audit, web_url=self.config.public_web_url)
        return AgentResponse(
            markdown=f"{source_banner}\n\n{report}",
            ok=True,
            action="search_audit",
            audit_id=audit.get("audit_id"),
            trust_score=audit.get("trust_score"),
        )

    async def _run_audit(
        self,
        client: httpx.AsyncClient,
        *,
        sender_id: str,
        cmd: ParsedCommand,
        provider: Optional[str],
        force_live: bool,
    ) -> AgentResponse:
        form: dict[str, str] = {"lens": cmd.lens}
        if provider:
            form["provider"] = provider
        if force_live:
            form["force_live"] = "true"

        if cmd.action == "audit_url":
            if not _is_valid_public_url(cmd.source_url or ""):
                return AgentResponse(
                    markdown="Please provide a valid `http://` or `https://` public document URL.",
                    ok=False,
                    action=cmd.action,
                    error_code="invalid_url",
                )
            form["source_url"] = cmd.source_url or ""
            if cmd.summary_text:
                form["summary_text"] = cmd.summary_text
                form["auto_generate_summary"] = "false"
            else:
                form["auto_generate_summary"] = "true"
        elif cmd.action == "audit_text":
            if not cmd.source_text or len(cmd.source_text.strip()) < 20:
                return AgentResponse(
                    markdown="Source text must be at least 20 characters long to verify.",
                    ok=False,
                    action=cmd.action,
                    error_code="source_too_short",
                )
            form["source_text"] = cmd.source_text
            form["source_title"] = "ASI:One Submitted Source"
            if cmd.summary_text:
                form["summary_text"] = cmd.summary_text
                form["auto_generate_summary"] = "false"
            else:
                form["auto_generate_summary"] = "true"
        else:
            form["sample_id"] = cmd.sample_id or "earnings_q3"
            form["auto_generate_summary"] = "false"

        resp = await client.post("/api/audit", data=form, headers=self._headers())
        if not resp.is_success:
            return AgentResponse(
                markdown=f"**Audit failed ({resp.status_code}):** {self._extract_error_detail(resp)}",
                ok=False,
                action=cmd.action,
                error_code=f"http_{resp.status_code}",
            )

        audit = resp.json()
        self._sessions.upsert(
            sender_id,
            last_audit_id=audit.get("audit_id"),
            last_document_title=audit.get("document_title"),
            last_trust_score=audit.get("trust_score"),
            last_lens=audit.get("lens") or cmd.lens,
            last_provider=provider,
            last_corrected_summary=None,
        )
        return AgentResponse(
            markdown=format_audit_markdown(audit, web_url=self.config.public_web_url),
            ok=True,
            action=cmd.action,
            audit_id=audit.get("audit_id"),
            trust_score=audit.get("trust_score"),
        )

    async def _run_ask(
        self,
        client: httpx.AsyncClient,
        *,
        sender_id: str,
        cmd: ParsedCommand,
        provider: Optional[str],
        force_live: bool,
    ) -> AgentResponse:
        sess = self._sessions.get(sender_id)
        if sess is None or not sess.last_audit_id:
            return AgentResponse(
                markdown=(
                    "You do not have an active audited document in this session yet. "
                    "First send a document URL, `Source: ... Claims: ...`, or `demo earnings`."
                ),
                ok=False,
                action="ask",
                error_code="no_active_session",
            )
        question = (cmd.question or "").strip()
        if len(question) < 2:
            return AgentResponse(
                markdown="Please include a question after `ask:`, e.g. `ask: What is the buyout fee?`",
                ok=False,
                action="ask",
                error_code="invalid_question",
            )

        payload: dict[str, Any] = {"question": question}
        if provider:
            payload["provider"] = provider
        if force_live:
            payload["force_live"] = True

        resp = await client.post(
            f"/api/audit/{sess.last_audit_id}/ask",
            json=payload,
            headers=self._headers(),
        )
        if not resp.is_success:
            return AgentResponse(
                markdown=f"**Ask failed ({resp.status_code}):** {self._extract_error_detail(resp)}",
                ok=False,
                action="ask",
                error_code=f"http_{resp.status_code}",
            )

        data = resp.json()
        citations = data.get("citations") or []
        lines = [
            f"### Grounded Answer — {sess.last_document_title or 'Active Document'}",
            f"**Question:** {data.get('question')}",
            "",
            str(data.get("answer") or ""),
            "",
        ]
        if citations:
            lines.append("#### Verified Citations")
            for c in citations[:6]:
                lines.append(f'- **p.{c.get("page_number")}**: "{c.get("evidence_quote")}"')
            lines.append("")
        dropped = int(data.get("unverified_dropped") or 0)
        if dropped > 0:
            lines.append(f"_{dropped} unverified quote(s) were automatically dropped by the deterministic anchor._")
        lines.append(_format_inference_line(data.get("inference"), data.get("mode")))
        return AgentResponse(
            markdown="\n".join(lines).strip(),
            ok=True,
            action="ask",
            audit_id=sess.last_audit_id,
            trust_score=sess.last_trust_score,
        )

    async def _run_rewrite(
        self,
        client: httpx.AsyncClient,
        *,
        sender_id: str,
        provider: Optional[str],
        force_live: bool,
    ) -> AgentResponse:
        sess = self._sessions.get(sender_id)
        if sess is None or not sess.last_audit_id:
            return AgentResponse(
                markdown="No active audit to rewrite. First audit a document or run `demo earnings`.",
                ok=False,
                action="rewrite",
                error_code="no_active_session",
            )
        params: dict[str, str] = {}
        if provider:
            params["provider"] = provider
        if force_live:
            params["force_live"] = "true"

        resp = await client.post(
            f"/api/audit/{sess.last_audit_id}/rewrite",
            params=params,
            headers=self._headers(),
        )
        if not resp.is_success:
            return AgentResponse(
                markdown=f"**Rewrite failed ({resp.status_code}):** {self._extract_error_detail(resp)}",
                ok=False,
                action="rewrite",
                error_code=f"http_{resp.status_code}",
            )
        data = resp.json()
        corrected = str(data.get("corrected_summary") or "").strip()
        self._sessions.upsert(sender_id, last_corrected_summary=corrected)

        changes = data.get("changes_applied") or []
        lines = [
            f"### Safe Rewritten Brief — {sess.last_document_title or 'Active Document'}",
            f"Contradictions fixed: `{data.get('contradictions_fixed', 0)}` · "
            f"Unsupported removed: `{data.get('unsupported_removed', 0)}` · "
            f"Omissions added: `{data.get('omissions_added', 0)}`",
            _format_inference_line(data.get("inference"), data.get("mode")),
            "",
            corrected,
            "",
        ]
        if changes:
            lines.append("#### Changes Applied")
            for ch in changes[:8]:
                lines.append(f"- {ch}")
            lines.append("")
        lines.append("Reply `reaudit` to verify this corrected brief against the original source document.")
        return AgentResponse(
            markdown="\n".join(lines).strip(),
            ok=True,
            action="rewrite",
            audit_id=sess.last_audit_id,
            trust_score=sess.last_trust_score,
        )

    async def _run_reaudit(
        self,
        client: httpx.AsyncClient,
        *,
        sender_id: str,
        cmd: ParsedCommand,
        provider: Optional[str],
        force_live: bool,
    ) -> AgentResponse:
        sess = self._sessions.get(sender_id)
        if sess is None or not sess.last_audit_id:
            return AgentResponse(
                markdown="No active audit session to re-audit. First audit a document or run `demo earnings`.",
                ok=False,
                action="reaudit",
                error_code="no_active_session",
            )
        summary_to_verify = (cmd.summary_text or sess.last_corrected_summary or "").strip()
        if len(summary_to_verify) < 10:
            return AgentResponse(
                markdown=(
                    "No rewritten summary cached yet. Reply `rewrite` first, or send "
                    "`reaudit: <your revised summary>`."
                ),
                ok=False,
                action="reaudit",
                error_code="missing_summary",
            )

        payload: dict[str, Any] = {
            "summary_text": summary_to_verify,
            "lens": cmd.lens if cmd.lens != "general" else sess.last_lens,
        }
        if provider:
            payload["provider"] = provider
        if force_live:
            payload["force_live"] = True

        resp = await client.post(
            f"/api/audit/{sess.last_audit_id}/reaudit",
            json=payload,
            headers=self._headers(),
        )
        if not resp.is_success:
            return AgentResponse(
                markdown=f"**Re-audit failed ({resp.status_code}):** {self._extract_error_detail(resp)}",
                ok=False,
                action="reaudit",
                error_code=f"http_{resp.status_code}",
            )

        previous_score = sess.last_trust_score
        audit = resp.json()
        self._sessions.upsert(
            sender_id,
            last_audit_id=audit.get("audit_id"),
            last_document_title=audit.get("document_title"),
            last_trust_score=audit.get("trust_score"),
            last_corrected_summary=None,
        )
        return AgentResponse(
            markdown=format_audit_markdown(
                audit,
                previous_score=previous_score,
                web_url=self.config.public_web_url,
            ),
            ok=True,
            action="reaudit",
            audit_id=audit.get("audit_id"),
            trust_score=audit.get("trust_score"),
        )

    async def _run_compare(
        self,
        client: httpx.AsyncClient,
        *,
        cmd: ParsedCommand,
        provider: Optional[str],
        force_live: bool,
    ) -> AgentResponse:
        form: dict[str, str] = {}
        if provider:
            form["provider"] = provider
        if force_live:
            form["force_live"] = "true"

        if cmd.action == "compare_demo":
            form["sample_compare"] = "true"
        elif cmd.action == "compare_urls":
            if not _is_valid_public_url(cmd.v1_url or "") or not _is_valid_public_url(
                cmd.v2_url or ""
            ):
                return AgentResponse(
                    markdown="Please supply two valid `http://` or `https://` URLs after `compare`.",
                    ok=False,
                    action=cmd.action,
                    error_code="invalid_url",
                )
            form["url_v1"] = cmd.v1_url or ""
            form["url_v2"] = cmd.v2_url or ""
        else:
            form["text_v1"] = cmd.v1_text or ""
            form["text_v2"] = cmd.v2_text or ""
            form["title_v1"] = "Document v1"
            form["title_v2"] = "Document v2"

        resp = await client.post("/api/compare", data=form, headers=self._headers())
        if not resp.is_success:
            return AgentResponse(
                markdown=f"**Compare failed ({resp.status_code}):** {self._extract_error_detail(resp)}",
                ok=False,
                action=cmd.action,
                error_code=f"http_{resp.status_code}",
            )

        data = resp.json()
        changes = data.get("changes") or []
        lines = [
            f"### Document Version Diff — {data.get('v1_title')} vs {data.get('v2_title')}",
            f"High-risk changes: `{data.get('high_risk_count', 0)}` · "
            f"Numeric changes: `{data.get('numeric_change_count', 0)}` · "
            f"Added: `{data.get('added_count', 0)}` · "
            f"Removed: `{data.get('removed_count', 0)}` · "
            f"Modified: `{data.get('modified_count', 0)}`",
            _format_inference_line(data.get("inference"), data.get("model_used")),
            "",
            str(data.get("summary") or ""),
            "",
        ]
        for ch in changes[:MAX_RESPONSE_ITEMS]:
            vals = (
                f" (`{ch.get('v1_value')}` → `{ch.get('v2_value')}`)"
                if (ch.get("v1_value") or ch.get("v2_value"))
                else ""
            )
            lines.append(
                f"- **[{ch.get('severity')}] {ch.get('title')}**{vals}: {ch.get('impact')}"
            )
            if ch.get("v1_quote"):
                lines.append(
                    f'  - v1 (p.{ch.get("v1_page")}): "{ch["v1_quote"]}"'
                )
            if ch.get("v2_quote"):
                lines.append(
                    f'  - v2 (p.{ch.get("v2_page")}): "{ch["v2_quote"]}"'
                )
        return AgentResponse(
            markdown="\n".join(lines).strip(),
            ok=True,
            action=cmd.action,
        )
