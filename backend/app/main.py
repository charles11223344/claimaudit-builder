"""FastAPI entrypoint for ClaimAudit: audit API, SSE stream, safe rewrite, PNG renderer, and SPA mount."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import html as html_lib
import ipaddress
import json
import logging
import re
import socket
import threading
import time
import uuid
from collections import OrderedDict
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, AsyncGenerator, Literal, Optional
from urllib.parse import urlparse

import httpx
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict

from .config import settings
from .doc_converters import (
    build_sample_lease_v2_pdf,
    docx_to_pdf_bytes,
    export_compare_pdf,
    fetch_url_as_pdf_bytes,
    is_docx_filename,
    is_non_public_ip,
    plain_text_to_pdf_bytes,
)
from .feedback import FeedbackStore, build_feedback_record, summarize_feedback
from .llm_client import (
    NEBIUS_DEFAULT_BASE_URL,
    NEBIUS_PREFERRED_MODELS,
    LLMClient,
    LLMClientError,
    LLMConfigurationError,
    detect_provider_name,
    normalize_openai_base_url,
)
from .pdf_engine import (
    MAX_PHOTO_PAGES,
    PDFValidationError,
    RenderedPageResult,
    export_annotated_pdf,
    extract_pdf,
    images_to_pdf_bytes,
    is_ocr_available,
    is_supported_image_filename,
    render_highlighted_page,
    slice_pdf_pages,
)
from .public_reports import PublicReportStore
from .quota import DailyQuotaTracker, SlidingWindowRateLimiter, VISITOR_COOKIE_NAME, extract_client_ip
from .retriever import DocumentRetriever
from .samples import ensure_sample_pdfs, list_sample_metadata, load_sample_pack
from .schemas import (
    TRUST_SCORE_FORMULA_NOTE,
    AgentChatRequest,
    AgentChatRouteResponse,
    AskCitation,
    AskDocumentRequest,
    AskDocumentResponse,
    AuditedClaim,
    AuditLens,
    AuditResponse,
    CorrectedSummaryResponse,
    DocumentCompareResponse,
    DocumentDiffChange,
    ExtractedDocument,
    FeedbackItemType,
    FeedbackRequest,
    FeedbackResponse,
    OmissionSeverity,
    PublicReportResponse,
    ReauditSummaryRequest,
    SamplePackMetadata,
    SearchAuditCandidate,
    SearchAuditPlan,
    SearchAuditRequest,
    SearchAuditResponse,
    ShareReportRequest,
    ShareReportResponse,
    SummaryBattleEntry,
    SummaryBattleResponse,
    VerifiedOmission,
)
from .shared_audit_sessions import SharedAuditSessionError, SharedAuditSessionStore
from .source_search import (
    resolve_source_candidates,
    select_focused_pdf_pages,
)
from .verifier import (
    build_audit_response,
    compute_trust_score,
    tally_claim_counts,
    verify_claim_proposal,
    verify_omission_proposals,
    verify_quote_against_document,
)
from .visitor_stats import AdoptionMetricsSnapshot, VisitorStatsSnapshot, VisitorStatsStore

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Bounded LRU + TTL Audit Session Cache
# ---------------------------------------------------------------------------


@dataclass
class CachedAuditEntry:
    audit_id: str
    pdf_bytes: bytes
    response: AuditResponse
    claims_by_id: dict[str, AuditedClaim]
    omissions_by_id: dict[str, VerifiedOmission]
    created_at: float
    created_at_epoch: float = field(default_factory=time.time)
    document: Optional[ExtractedDocument] = None
    was_zero_cost_demo: bool = False
    source_kind: str = "unknown"
    sample_id: Optional[str] = None
    is_reaudit: bool = False
    preferred_provider: Optional[str] = None
    cached_rewrite: Optional[CorrectedSummaryResponse] = None
    ask_citations_by_id: dict[str, AskCitation] = field(default_factory=dict)
    rendered_pages: dict[tuple[int, Optional[str]], RenderedPageResult] = field(
        default_factory=dict
    )


class AuditCache:
    """Thread-safe local cache with an optional shared, expiring Redis backing store."""

    def __init__(
        self,
        max_size: int = 20,
        ttl_seconds: int = 3600,
        max_bytes: Optional[int] = None,
        shared_store: Optional[SharedAuditSessionStore] = None,
    ) -> None:
        self.max_size = max(1, max_size)
        self.ttl_seconds = max(1, ttl_seconds)
        self.max_bytes = max(1, max_bytes) if max_bytes is not None else None
        self._shared_store = shared_store
        self._store: OrderedDict[str, CachedAuditEntry] = OrderedDict()
        self._lock = threading.Lock()

    @staticmethod
    def _entry_bytes(entry: CachedAuditEntry) -> int:
        return len(entry.pdf_bytes) + sum(
            len(r.png_bytes) for r in entry.rendered_pages.values()
        )

    def _total_bytes_locked(self) -> int:
        return sum(self._entry_bytes(e) for e in self._store.values())

    def _evict_expired_locked(self, now: float) -> None:
        expired_keys = [
            key
            for key, entry in self._store.items()
            if (now - entry.created_at) >= self.ttl_seconds
        ]
        for key in expired_keys:
            self._store.pop(key, None)

    def _evict_over_budget_locked(self) -> None:
        while len(self._store) > self.max_size:
            self._store.popitem(last=False)
        if self.max_bytes is not None:
            while len(self._store) > 1 and self._total_bytes_locked() > self.max_bytes:
                self._store.popitem(last=False)

    def put(
        self,
        audit_id: str,
        pdf_bytes: bytes,
        response: AuditResponse,
        was_zero_cost_demo: bool = False,
        document: Optional[ExtractedDocument] = None,
        source_kind: str = "unknown",
        sample_id: Optional[str] = None,
        is_reaudit: bool = False,
        preferred_provider: Optional[str] = None,
    ) -> CachedAuditEntry:
        now = time.monotonic()
        entry = CachedAuditEntry(
            audit_id=audit_id,
            pdf_bytes=pdf_bytes,
            response=response,
            claims_by_id={c.id: c for c in response.claims},
            omissions_by_id={o.id: o for o in response.omissions},
            created_at=now,
            created_at_epoch=time.time(),
            document=document,
            was_zero_cost_demo=was_zero_cost_demo,
            source_kind=source_kind,
            sample_id=sample_id,
            is_reaudit=is_reaudit,
            preferred_provider=preferred_provider,
        )
        with self._lock:
            self._evict_expired_locked(now)
            self._store[audit_id] = entry
            self._store.move_to_end(audit_id)
            self._evict_over_budget_locked()
        return entry

    @staticmethod
    def _serialize_entry(entry: CachedAuditEntry) -> bytes:
        payload = {
            "response": entry.response.model_dump(mode="json"),
            "document": entry.document.model_dump(mode="json") if entry.document else None,
            "was_zero_cost_demo": entry.was_zero_cost_demo,
            "source_kind": entry.source_kind,
            "sample_id": entry.sample_id,
            "is_reaudit": entry.is_reaudit,
            "preferred_provider": entry.preferred_provider,
            "cached_rewrite": (
                entry.cached_rewrite.model_dump(mode="json")
                if entry.cached_rewrite is not None
                else None
            ),
            "ask_citations_by_id": {
                key: citation.model_dump(mode="json")
                for key, citation in entry.ask_citations_by_id.items()
            },
            "created_at_epoch": entry.created_at_epoch,
        }
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

    @staticmethod
    def _apply_serialized_entry(
        entry: CachedAuditEntry, payload: dict[str, Any]
    ) -> None:
        response = AuditResponse.model_validate(payload["response"])
        if response.audit_id != entry.audit_id:
            raise ValueError("Stored audit ID does not match the cache key.")
        entry.response = response
        entry.claims_by_id = {claim.id: claim for claim in response.claims}
        entry.omissions_by_id = {omission.id: omission for omission in response.omissions}
        document = payload.get("document")
        entry.document = (
            ExtractedDocument.model_validate(document) if document is not None else None
        )
        entry.was_zero_cost_demo = bool(payload["was_zero_cost_demo"])
        entry.source_kind = str(payload["source_kind"])
        entry.sample_id = payload["sample_id"]
        entry.is_reaudit = bool(payload["is_reaudit"])
        raw_provider = payload.get("preferred_provider")
        entry.preferred_provider = str(raw_provider) if raw_provider else None
        cached_rewrite = payload.get("cached_rewrite")
        entry.cached_rewrite = (
            CorrectedSummaryResponse.model_validate(cached_rewrite)
            if cached_rewrite is not None
            else None
        )
        citations = payload.get("ask_citations_by_id", {})
        if not isinstance(citations, dict):
            raise ValueError("Audit session citations are malformed.")
        entry.ask_citations_by_id = {
            str(key): AskCitation.model_validate(value)
            for key, value in citations.items()
        }
        entry.created_at_epoch = float(payload["created_at_epoch"])

    async def persist_entry(
        self, entry: CachedAuditEntry, *, include_pdf: bool = False
    ) -> None:
        if self._shared_store is None or not self._shared_store.enabled:
            return
        metadata = self._serialize_entry(entry)
        try:
            if include_pdf:
                await self._shared_store.put(entry.audit_id, metadata, entry.pdf_bytes)
            else:
                await self._shared_store.update(entry.audit_id, metadata, entry.pdf_bytes)
        except SharedAuditSessionError as exc:
            logger.warning("Shared audit-session persistence failed for %s.", entry.audit_id)
            raise AuditCacheUnavailable from exc

    async def get_shared(self, audit_id: str) -> Optional[CachedAuditEntry]:
        if self._shared_store is None or not self._shared_store.enabled:
            return self.get(audit_id)

        local_entry = self.get(audit_id)
        try:
            stored = await self._shared_store.get(
                audit_id, include_pdf=local_entry is None
            )
        except SharedAuditSessionError as exc:
            if local_entry is not None:
                logger.warning(
                    "Shared audit-session read failed for %s; using the local copy.",
                    audit_id,
                )
                return local_entry
            raise AuditCacheUnavailable from exc
        if stored is None:
            return None

        metadata_bytes, pdf_bytes, created_at_epoch = stored
        try:
            payload = json.loads(metadata_bytes)
            if not isinstance(payload, dict):
                raise ValueError("Stored audit session is malformed.")
            if local_entry is not None:
                self._apply_serialized_entry(local_entry, payload)
                return local_entry
            if pdf_bytes is None:
                raise ValueError("Stored audit PDF is missing.")

            entry = CachedAuditEntry(
                audit_id=audit_id,
                pdf_bytes=pdf_bytes,
                response=AuditResponse.model_validate(payload["response"]),
                claims_by_id={},
                omissions_by_id={},
                created_at=time.monotonic() - max(0.0, time.time() - created_at_epoch),
                created_at_epoch=created_at_epoch,
            )
            self._apply_serialized_entry(entry, payload)
        except (ValueError, TypeError, KeyError) as exc:
            if local_entry is not None:
                logger.warning(
                    "Shared audit-session metadata is invalid for %s; using the local copy.",
                    audit_id,
                )
                return local_entry
            raise AuditCacheUnavailable("Stored audit session is malformed.") from exc

        with self._lock:
            self._evict_expired_locked(time.monotonic())
            self._store[audit_id] = entry
            self._store.move_to_end(audit_id)
            self._evict_over_budget_locked()
        return entry

    def cache_rendered_page(
        self,
        entry: CachedAuditEntry,
        cache_key: tuple[int, Optional[str]],
        rendered: RenderedPageResult,
    ) -> None:
        with self._lock:
            entry.rendered_pages[cache_key] = rendered
            if entry.audit_id in self._store:
                self._store.move_to_end(entry.audit_id)
            self._evict_over_budget_locked()

    def get(self, audit_id: str) -> Optional[CachedAuditEntry]:
        now = time.monotonic()
        with self._lock:
            self._evict_expired_locked(now)
            entry = self._store.get(audit_id)
            if entry is None:
                return None
            self._store.move_to_end(audit_id)
            return entry

    @property
    def total_bytes(self) -> int:
        with self._lock:
            self._evict_expired_locked(time.monotonic())
            return self._total_bytes_locked()

    def clear(self) -> None:
        with self._lock:
            self._store.clear()

    def __len__(self) -> int:
        with self._lock:
            self._evict_expired_locked(time.monotonic())
            return len(self._store)


class AuditCacheUnavailable(RuntimeError):
    """The shared audit-session cache could not be read or written."""


@dataclass
class CachedCompareEntry:
    compare_id: str
    v1_pdf_bytes: bytes
    v2_pdf_bytes: bytes
    response: DocumentCompareResponse
    changes_by_id: dict[str, DocumentDiffChange]
    created_at: float
    rendered_pages: dict[tuple[str, int, Optional[str]], RenderedPageResult] = field(
        default_factory=dict
    )


class CompareCache:
    """Thread-safe bounded LRU cache with TTL & total-byte cap for document diff sessions."""

    def __init__(
        self,
        max_size: int = 10,
        ttl_seconds: int = 3600,
        max_bytes: Optional[int] = None,
    ) -> None:
        self.max_size = max(1, max_size)
        self.ttl_seconds = max(1, ttl_seconds)
        self.max_bytes = max(1, max_bytes) if max_bytes is not None else None
        self._store: OrderedDict[str, CachedCompareEntry] = OrderedDict()
        self._lock = threading.Lock()

    @staticmethod
    def _entry_bytes(entry: CachedCompareEntry) -> int:
        return (
            len(entry.v1_pdf_bytes)
            + len(entry.v2_pdf_bytes)
            + sum(len(r.png_bytes) for r in entry.rendered_pages.values())
        )

    def _total_bytes_locked(self) -> int:
        return sum(self._entry_bytes(e) for e in self._store.values())

    def _evict_expired_locked(self, now: float) -> None:
        expired = [k for k, v in self._store.items() if (now - v.created_at) >= self.ttl_seconds]
        for k in expired:
            self._store.pop(k, None)

    def _evict_over_budget_locked(self) -> None:
        while len(self._store) > self.max_size:
            self._store.popitem(last=False)
        if self.max_bytes is not None:
            while len(self._store) > 1 and self._total_bytes_locked() > self.max_bytes:
                self._store.popitem(last=False)

    def put(
        self,
        compare_id: str,
        v1_pdf_bytes: bytes,
        v2_pdf_bytes: bytes,
        response: DocumentCompareResponse,
    ) -> CachedCompareEntry:
        now = time.monotonic()
        entry = CachedCompareEntry(
            compare_id=compare_id,
            v1_pdf_bytes=v1_pdf_bytes,
            v2_pdf_bytes=v2_pdf_bytes,
            response=response,
            changes_by_id={c.id: c for c in response.changes},
            created_at=now,
        )
        with self._lock:
            self._evict_expired_locked(now)
            self._store[compare_id] = entry
            self._store.move_to_end(compare_id)
            self._evict_over_budget_locked()
        return entry

    def cache_rendered_page(
        self,
        entry: CachedCompareEntry,
        cache_key: tuple[str, int, Optional[str]],
        rendered: RenderedPageResult,
    ) -> None:
        with self._lock:
            entry.rendered_pages[cache_key] = rendered
            if entry.compare_id in self._store:
                self._store.move_to_end(entry.compare_id)
            self._evict_over_budget_locked()

    def get(self, compare_id: str) -> Optional[CachedCompareEntry]:
        now = time.monotonic()
        with self._lock:
            self._evict_expired_locked(now)
            entry = self._store.get(compare_id)
            if entry is None:
                return None
            self._store.move_to_end(compare_id)
            return entry

    @property
    def total_bytes(self) -> int:
        with self._lock:
            self._evict_expired_locked(time.monotonic())
            return self._total_bytes_locked()

    def clear(self) -> None:
        with self._lock:
            self._store.clear()

    def __len__(self) -> int:
        with self._lock:
            self._evict_expired_locked(time.monotonic())
            return len(self._store)


audit_cache = AuditCache(
    max_size=settings.audit_cache_max_size,
    ttl_seconds=settings.audit_cache_ttl_seconds,
    max_bytes=settings.audit_cache_max_bytes,
    shared_store=SharedAuditSessionStore(
        url=("" if settings.offline_privacy_mode else settings.upstash_redis_rest_url),
        token=("" if settings.offline_privacy_mode else settings.upstash_redis_rest_token),
        ttl_seconds=settings.audit_cache_ttl_seconds,
        max_size=settings.audit_cache_max_size,
        max_bytes=settings.audit_cache_max_bytes,
    ),
)
compare_cache = CompareCache(
    max_size=10,
    ttl_seconds=settings.audit_cache_ttl_seconds,
    max_bytes=settings.compare_cache_max_bytes,
)
quota_tracker = DailyQuotaTracker()
ask_quota_tracker = DailyQuotaTracker()
heavy_rate_limiter = SlidingWindowRateLimiter(window_seconds=600.0)
MAX_SUMMARY_CHARS = 20_000
feedback_store = FeedbackStore(
    log_path=Path(settings.feedback_log_path).expanduser()
    if settings.feedback_log_path.strip()
    else None,
    emit_stdout=(False if settings.offline_privacy_mode else settings.feedback_emit_stdout),
    webhook_url=("" if settings.offline_privacy_mode else settings.feedback_webhook_url),
)
visitor_stats = VisitorStatsStore(
    file_path=Path(settings.visitor_stats_path).expanduser()
    if settings.visitor_stats_path.strip()
    else None,
    hash_salt=settings.visitor_hash_salt,
    upstash_url=("" if settings.offline_privacy_mode else settings.upstash_redis_rest_url),
    upstash_token=("" if settings.offline_privacy_mode else settings.upstash_redis_rest_token),
)
public_report_store = PublicReportStore(
    redis_url=("" if settings.offline_privacy_mode else settings.upstash_redis_rest_url),
    redis_token=("" if settings.offline_privacy_mode else settings.upstash_redis_rest_token),
    local_dir=settings.public_reports_dir,
    offline_mode=settings.offline_privacy_mode,
)


# ---------------------------------------------------------------------------
# Utility Response Models, Quota Helpers & BYOK LLM Resolver
# ---------------------------------------------------------------------------


class HealthLimits(BaseModel):
    max_file_mb: int
    max_pages: int
    max_claims: int


class HealthQuota(BaseModel):
    enabled: bool
    per_visitor_limit: int
    used_today: int
    remaining_today: int
    global_exhausted: bool
    owner_unlocked: bool = False
    access_code_configured: bool = False
    upgrade_url: Optional[str] = None


class HealthAgentInfo(BaseModel):
    protocol: str = "uAgents Agent Chat Protocol"
    registered: bool = False
    configured: bool = False
    address: Optional[str] = None
    agentverse_url: Optional[str] = None
    asione_url: Optional[str] = None


class HealthResponse(BaseModel):
    status: str
    model: str
    provider: str = "unknown"
    mock_llm: bool
    ocr_available: bool
    byok_supported: bool = True
    fallback_configured: bool = False
    fallback_provider: Optional[str] = None
    nebius_configured: bool = False
    nebius_model: Optional[str] = None
    nebius_base_url: str = NEBIUS_DEFAULT_BASE_URL
    offline_privacy_mode: bool = False
    shipmas_opt_in_enabled: bool = False
    url_fetch_enabled: bool = True
    agent: Optional[HealthAgentInfo] = None
    limits: HealthLimits
    quota: Optional[HealthQuota] = None


class SampleListResponse(BaseModel):
    samples: list[SamplePackMetadata]


class VisitorStatsResponse(BaseModel):
    enabled: bool
    unique_visitors: int
    total_views: int
    today_visitors: int
    today_views: int
    persistent: bool
    backend: str
    counted: bool = False


class AdoptionMetricsResponse(BaseModel):
    enabled: bool
    unique_visitors: int
    returning_visitors: int
    total_views: int
    audits_completed: int
    live_audits_completed: int
    demo_audits_completed: int
    nebius_audits_completed: int
    reaudits_completed: int
    unique_auditors: int
    returning_auditors: int
    persistent: bool
    backend: str
    funnel_sample_clicked: int = 0
    funnel_evidence_opened: int = 0
    funnel_custom_audit_started: int = 0
    funnel_unique_sample_clickers: int = 0
    funnel_unique_evidence_openers: int = 0
    funnel_unique_custom_auditors: int = 0


class FunnelEventRequest(BaseModel):
    """Strictly action-only funnel ping (forbids filenames, document text, or extra fields)."""

    model_config = ConfigDict(extra="forbid")

    event: Literal["sample_clicked", "evidence_opened", "custom_audit_started"]


class FunnelEventResponse(BaseModel):
    accepted: bool
    recorded: bool


class ShipmasOptInRequest(BaseModel):
    consent: bool


def _to_adoption_metrics_response(snap: AdoptionMetricsSnapshot) -> AdoptionMetricsResponse:
    return AdoptionMetricsResponse(
        enabled=snap.enabled,
        unique_visitors=snap.unique_visitors,
        returning_visitors=snap.returning_visitors,
        total_views=snap.total_views,
        audits_completed=snap.audits_completed,
        live_audits_completed=snap.live_audits_completed,
        demo_audits_completed=snap.demo_audits_completed,
        nebius_audits_completed=snap.nebius_audits_completed,
        reaudits_completed=snap.reaudits_completed,
        unique_auditors=snap.unique_auditors,
        returning_auditors=snap.returning_auditors,
        persistent=snap.persistent,
        backend=snap.backend,
        funnel_sample_clicked=snap.funnel_sample_clicked,
        funnel_evidence_opened=snap.funnel_evidence_opened,
        funnel_custom_audit_started=snap.funnel_custom_audit_started,
        funnel_unique_sample_clickers=snap.funnel_unique_sample_clickers,
        funnel_unique_evidence_openers=snap.funnel_unique_evidence_openers,
        funnel_unique_custom_auditors=snap.funnel_unique_custom_auditors,
    )


def _to_visitor_stats_response(snap: VisitorStatsSnapshot) -> VisitorStatsResponse:
    return VisitorStatsResponse(
        enabled=snap.enabled,
        unique_visitors=snap.unique_visitors,
        total_views=snap.total_views,
        today_visitors=snap.today_visitors,
        today_views=snap.today_views,
        persistent=snap.persistent,
        backend=snap.backend,
        counted=snap.counted,
    )


def _visitor_counter_enabled() -> bool:
    return bool(settings.visitor_counter_enabled and not settings.offline_privacy_mode)


def _effective_concurrency(base_url: str) -> int:
    if "groq.com" in (base_url or "").lower():
        return min(settings.max_concurrent_verifications, 2)
    return settings.max_concurrent_verifications


def _configured_access_codes() -> list[str]:
    codes: list[str] = []
    owner = (settings.owner_access_code or "").strip()
    if owner:
        codes.append(owner)
    raw_multi = (settings.access_codes or "").strip()
    if raw_multi:
        for part in raw_multi.split(","):
            cleaned = part.strip()
            if cleaned and cleaned not in codes:
                codes.append(cleaned)
    return codes


def _safe_https_url(raw_value: str) -> Optional[str]:
    raw = (raw_value or "").strip()
    if not raw:
        return None
    parsed = urlparse(raw)
    if parsed.scheme == "https" and parsed.netloc:
        return raw
    return None


def _safe_upgrade_url() -> Optional[str]:
    return _safe_https_url(settings.upgrade_payment_url)


def _nebius_config_status() -> tuple[bool, Optional[str], str]:
    """Return (configured, model, base_url) for server-side Nebius Token Factory."""
    default_url = normalize_openai_base_url(settings.nebius_base_url or NEBIUS_DEFAULT_BASE_URL)
    if settings.offline_privacy_mode:
        return False, None, default_url
    if settings.nebius_api_key.strip():
        return (
            True,
            (settings.nebius_model or "").strip() or NEBIUS_PREFERRED_MODELS[0],
            default_url,
        )
    if settings.llm_api_key.strip() and detect_provider_name(settings.llm_base_url) == "nebius":
        return True, settings.llm_model, normalize_openai_base_url(settings.llm_base_url)
    if (
        settings.llm_fallback_api_key.strip()
        and detect_provider_name(settings.llm_fallback_base_url) == "nebius"
    ):
        return (
            True,
            settings.llm_fallback_model,
            normalize_openai_base_url(settings.llm_fallback_base_url),
        )
    return False, None, default_url


def _resolve_agent_info() -> HealthAgentInfo:
    address = (settings.fetchai_agent_address or "").strip() or None
    agentverse_url = _safe_https_url(settings.agentverse_agent_url)
    asione_url = _safe_https_url(settings.asione_agent_url)
    is_registered = bool(address or agentverse_url or asione_url)
    return HealthAgentInfo(
        protocol="uAgents Agent Chat Protocol",
        registered=is_registered,
        configured=is_registered,
        address=address,
        agentverse_url=agentverse_url,
        asione_url=asione_url,
    )


def _is_owner_request(
    owner_code: Optional[str], access_code: Optional[str] = None
) -> bool:
    """Validate X-Access-Code or X-Owner-Code in constant time against configured passcodes."""
    supplied = (access_code or owner_code or "").strip()
    if not supplied:
        return False
    valid_codes = _configured_access_codes()
    if not valid_codes:
        return False
    matched = False
    for code in valid_codes:
        if hmac.compare_digest(code, supplied):
            matched = True
    return matched


def _has_any_server_live_key() -> bool:
    return bool(settings.llm_api_key.strip() or settings.nebius_api_key.strip())


def _quota_enabled() -> bool:
    return (
        (not settings.mock_llm)
        and _has_any_server_live_key()
        and (
            settings.daily_live_limit_per_visitor > 0
            or settings.daily_global_live_limit > 0
        )
    )


def _ask_quota_enabled() -> bool:
    return (
        (not settings.mock_llm)
        and _has_any_server_live_key()
        and (
            settings.daily_ask_limit_per_visitor > 0
            or settings.daily_global_ask_limit > 0
        )
    )


def _enforce_heavy_rate_limit(request: Request, is_owner: bool) -> None:
    """Apply per-IP sliding-window rate limit to protect CPU/OCR endpoints against flooding."""
    if is_owner or settings.offline_privacy_mode or settings.heavy_op_rate_limit_per_10m <= 0:
        return
    client_ip = extract_client_ip(request)
    if not heavy_rate_limiter.allow(client_ip, settings.heavy_op_rate_limit_per_10m):
        raise HTTPException(
            status_code=429,
            detail="Too many audit requests in a short window. Please wait a few minutes and try again.",
        )


def _should_use_zero_cost_demo(
    file: Optional[UploadFile],
    sample_id: Optional[str],
    summary_text: Optional[str],
    auto_generate_summary: bool,
    has_byok: bool,
    source_url: Optional[str] = None,
    source_text: Optional[str] = None,
    force_live: bool = False,
    provider: Optional[str] = None,
) -> bool:
    """Keep unmodified 1-click sample packs zero-cost unless live/provider inference is explicitly requested."""
    provider_clean = (provider or "").strip().lower()
    if force_live or provider_clean == "nebius":
        return False
    return (
        settings.demo_samples_use_mock
        and not settings.mock_llm
        and _has_any_server_live_key()
        and not has_byok
        and file is None
        and not (source_url or "").strip()
        and not (source_text or "").strip()
        and bool((sample_id or "").strip())
        and not auto_generate_summary
        and not (summary_text or "").strip()
    )


def _resolve_visitor_cookie(request: Request) -> tuple[str, bool]:
    existing = (request.cookies.get(VISITOR_COOKIE_NAME) or "").strip()
    if existing and 16 <= len(existing) <= 64 and existing.isalnum():
        return existing, False
    return uuid.uuid4().hex, True


def _attach_visitor_cookie(response: Response, visitor_id: str, request: Request) -> None:
    is_https = (
        request.url.scheme == "https"
        or (request.headers.get("x-forwarded-proto") or "").lower() == "https"
    )
    response.set_cookie(
        key=VISITOR_COOKIE_NAME,
        value=visitor_id,
        max_age=365 * 24 * 3600,
        httponly=True,
        samesite="lax",
        secure=is_https,
    )


def _validate_custom_base_url(url: str) -> str:
    """Reject unsafe schemes, private/internal IPs, or cloud metadata endpoints for BYOK base URLs (SSRF guard)."""
    cleaned = url.strip()
    parsed = urlparse(cleaned)
    host = (parsed.hostname or "").lower().strip(".")
    if not host:
        raise HTTPException(status_code=400, detail="Custom X-LLM-Base-Url must include a valid hostname.")
    if parsed.username or parsed.password:
        raise HTTPException(status_code=400, detail="Custom X-LLM-Base-Url must not contain embedded credentials.")

    # Localhost HTTP is permitted ONLY in explicit offline/local privacy mode (e.g. local Ollama)
    if parsed.scheme == "http" and host in {"localhost", "127.0.0.1"}:
        if settings.offline_privacy_mode:
            return cleaned
        raise HTTPException(
            status_code=400,
            detail="Localhost X-LLM-Base-Url is disabled on cloud deployments. Use a public https:// endpoint.",
        )

    if parsed.scheme != "https":
        raise HTTPException(
            status_code=400,
            detail="Custom X-LLM-Base-Url must use https://.",
        )

    if parsed.port is not None and parsed.port != 443:
        raise HTTPException(
            status_code=400,
            detail="Custom X-LLM-Base-Url must use standard HTTPS port 443.",
        )

    blocked_hosts = {
        "localhost",
        "metadata.google.internal",
        "metadata",
        "169.254.169.254",
        "100.100.100.200",
    }
    if (
        host in blocked_hosts
        or host.startswith("169.254.")
        or host.endswith(".local")
        or host.endswith(".internal")
        or host.endswith(".localhost")
        or host.endswith(".home.arpa")
    ):
        raise HTTPException(status_code=400, detail="Disallowed LLM base URL host.")

    # Direct IP literal validation (including IPv4-mapped IPv6)
    try:
        literal_ip = ipaddress.ip_address(host)
    except ValueError:
        literal_ip = None
    if literal_ip is not None:
        if is_non_public_ip(literal_ip):
            raise HTTPException(status_code=400, detail="Disallowed LLM base URL host.")
        return cleaned

    # DNS resolution check: reject any domain resolving to private/loopback/link-local/metadata IPs
    try:
        addr_infos = socket.getaddrinfo(host, 443)
    except socket.gaierror:
        # Unresolvable host cannot reach any internal IP; allow client creation (fails cleanly on connect if offline)
        return cleaned

    for info in addr_infos:
        ip_str = info[4][0]
        try:
            ip_obj = ipaddress.ip_address(ip_str)
        except ValueError:
            continue
        if is_non_public_ip(ip_obj):
            raise HTTPException(status_code=400, detail="Disallowed LLM base URL host.")

    return cleaned


def get_llm_client(
    x_llm_api_key: Optional[str] = Header(default=None, alias="X-LLM-API-Key"),
    x_llm_base_url: Optional[str] = Header(default=None, alias="X-LLM-Base-Url"),
    x_llm_model: Optional[str] = Header(default=None, alias="X-LLM-Model"),
) -> LLMClient:
    """Resolve server-default or per-request BYOK LLM client without storing keys."""
    byok_key = (x_llm_api_key or "").strip()
    if byok_key:
        base_url = (
            _validate_custom_base_url(x_llm_base_url)
            if x_llm_base_url and x_llm_base_url.strip()
            else settings.llm_base_url
        )
        model = (x_llm_model or "").strip() or settings.llm_model
        return LLMClient(
            api_key=byok_key,
            base_url=base_url,
            model=model,
            mock_llm=False,
            max_concurrency=_effective_concurrency(base_url),
            byok_used=True,
        )

    # If dedicated NEBIUS_API_KEY is configured and LLM_API_KEY is unset, use Nebius as primary
    if (
        not settings.mock_llm
        and not settings.llm_api_key.strip()
        and settings.nebius_api_key.strip()
        and not settings.offline_privacy_mode
    ):
        neb_url = normalize_openai_base_url(settings.nebius_base_url or NEBIUS_DEFAULT_BASE_URL)
        neb_model = (settings.nebius_model or "").strip() or NEBIUS_PREFERRED_MODELS[0]
        return LLMClient(
            api_key=settings.nebius_api_key.strip(),
            base_url=neb_url,
            model=neb_model,
            mock_llm=False,
            max_concurrency=_effective_concurrency(neb_url),
            fallback_api_key=settings.llm_fallback_api_key,
            fallback_base_url=settings.llm_fallback_base_url,
            fallback_model=settings.llm_fallback_model,
        )

    # Preserve primary -> fallback architecture; if primary is set and LLM_FALLBACK_API_KEY is unset
    # but NEBIUS_API_KEY is set, Nebius can serve as automatic fallback as well.
    fb_key = settings.llm_fallback_api_key.strip()
    fb_url = settings.llm_fallback_base_url
    fb_model = settings.llm_fallback_model
    if (
        not fb_key
        and settings.nebius_api_key.strip()
        and settings.llm_api_key.strip()
        and detect_provider_name(settings.llm_base_url) != "nebius"
        and not settings.offline_privacy_mode
    ):
        fb_key = settings.nebius_api_key.strip()
        fb_url = settings.nebius_base_url or NEBIUS_DEFAULT_BASE_URL
        fb_model = (settings.nebius_model or "").strip() or NEBIUS_PREFERRED_MODELS[0]

    return LLMClient(
        api_key=settings.llm_api_key,
        base_url=settings.llm_base_url,
        model=settings.llm_model,
        mock_llm=settings.mock_llm,
        max_concurrency=_effective_concurrency(settings.llm_base_url),
        fallback_api_key=fb_key,
        fallback_base_url=fb_url,
        fallback_model=fb_model,
    )


def _build_nebius_server_client() -> LLMClient:
    """Construct a live server-side Nebius Token Factory client while preserving fallback."""
    if settings.offline_privacy_mode:
        raise HTTPException(
            status_code=503,
            detail="Nebius cloud inference is disabled while offline privacy mode is active.",
        )

    if settings.nebius_api_key.strip():
        neb_url = normalize_openai_base_url(settings.nebius_base_url or NEBIUS_DEFAULT_BASE_URL)
        neb_model = (settings.nebius_model or "").strip() or NEBIUS_PREFERRED_MODELS[0]
        # Preserve fallback architecture: fall back to configured fallback or primary server LLM
        if settings.llm_fallback_api_key.strip():
            fb_key = settings.llm_fallback_api_key.strip()
            fb_url = settings.llm_fallback_base_url
            fb_model = settings.llm_fallback_model
        elif settings.llm_api_key.strip() and detect_provider_name(settings.llm_base_url) != "nebius":
            fb_key = settings.llm_api_key.strip()
            fb_url = settings.llm_base_url
            fb_model = settings.llm_model
        else:
            fb_key, fb_url, fb_model = "", settings.llm_fallback_base_url, settings.llm_fallback_model
        return LLMClient(
            api_key=settings.nebius_api_key.strip(),
            base_url=neb_url,
            model=neb_model,
            mock_llm=False,
            max_concurrency=_effective_concurrency(neb_url),
            fallback_api_key=fb_key,
            fallback_base_url=fb_url,
            fallback_model=fb_model,
        )

    if settings.llm_api_key.strip() and detect_provider_name(settings.llm_base_url) == "nebius":
        return LLMClient(
            api_key=settings.llm_api_key.strip(),
            base_url=settings.llm_base_url,
            model=settings.llm_model,
            mock_llm=False,
            max_concurrency=_effective_concurrency(settings.llm_base_url),
            fallback_api_key=settings.llm_fallback_api_key,
            fallback_base_url=settings.llm_fallback_base_url,
            fallback_model=settings.llm_fallback_model,
        )

    if (
        settings.llm_fallback_api_key.strip()
        and detect_provider_name(settings.llm_fallback_base_url) == "nebius"
    ):
        return LLMClient(
            api_key=settings.llm_fallback_api_key.strip(),
            base_url=settings.llm_fallback_base_url,
            model=settings.llm_fallback_model,
            mock_llm=False,
            max_concurrency=_effective_concurrency(settings.llm_fallback_base_url),
            fallback_api_key=settings.llm_api_key,
            fallback_base_url=settings.llm_base_url,
            fallback_model=settings.llm_model,
        )

    raise HTTPException(
        status_code=503,
        detail=(
            "Nebius Token Factory is not configured on this server (NEBIUS_API_KEY is unset). "
            "Configure NEBIUS_API_KEY server-side or pass your own Nebius key via BYOK headers."
        ),
    )


def _resolve_request_llm(
    llm: LLMClient,
    *,
    provider: Optional[str] = None,
    force_live: bool = False,
    zero_cost_demo: bool = False,
    has_byok: bool = False,
) -> tuple[LLMClient, Optional[str]]:
    """Select the effective LLMClient for a request and clearly separate mock vs live inference."""
    provider_clean = (provider or "").strip().lower()
    if provider_clean not in {"", "default", "auto", "nebius", "mock"}:
        raise HTTPException(
            status_code=400,
            detail="Unsupported provider. Use 'default', 'nebius', or 'mock'.",
        )

    if provider_clean == "mock":
        return (
            LLMClient(
                api_key=llm.api_key,
                base_url=llm.base_url,
                model=llm.model,
                mock_llm=True,
                max_concurrency=llm.max_concurrency,
                byok_used=llm.byok_used,
            ),
            "mock",
        )

    if provider_clean == "nebius":
        if has_byok:
            if detect_provider_name(llm.base_url) == "nebius":
                return llm, "nebius"
            return (
                LLMClient(
                    api_key=llm.api_key,
                    base_url=settings.nebius_base_url or NEBIUS_DEFAULT_BASE_URL,
                    model=(
                        llm.model
                        if llm.model and llm.model != settings.llm_model
                        else ((settings.nebius_model or "").strip() or NEBIUS_PREFERRED_MODELS[0])
                    ),
                    mock_llm=False,
                    max_concurrency=_effective_concurrency(
                        settings.nebius_base_url or NEBIUS_DEFAULT_BASE_URL
                    ),
                    byok_used=True,
                ),
                "nebius",
            )
        return _build_nebius_server_client(), "nebius"

    if force_live and not has_byok:
        if llm.mock_llm:
            if settings.nebius_api_key.strip() and not settings.llm_api_key.strip():
                return _build_nebius_server_client(), "nebius"
            if settings.llm_api_key.strip():
                return (
                    LLMClient(
                        api_key=settings.llm_api_key.strip(),
                        base_url=settings.llm_base_url,
                        model=settings.llm_model,
                        mock_llm=False,
                        max_concurrency=_effective_concurrency(settings.llm_base_url),
                        fallback_api_key=settings.llm_fallback_api_key,
                        fallback_base_url=settings.llm_fallback_base_url,
                        fallback_model=settings.llm_fallback_model,
                    ),
                    None,
                )
            raise HTTPException(
                status_code=503,
                detail=(
                    "Live model inference was explicitly requested, but this server is in MOCK_LLM mode "
                    "with no live LLM API key configured."
                ),
            )
        return llm, None

    if zero_cost_demo:
        return (
            LLMClient(
                api_key=llm.api_key,
                base_url=llm.base_url,
                model=llm.model,
                mock_llm=True,
                max_concurrency=llm.max_concurrency,
                byok_used=llm.byok_used,
            ),
            None,
        )

    return llm, None


def _clone_llm_client(source: LLMClient) -> LLMClient:
    """Create an isolated LLMClient clone so concurrent battle runs keep independent telemetry."""
    return LLMClient(
        api_key=source.api_key,
        base_url=source.base_url,
        model=source.model,
        mock_llm=source.mock_llm,
        max_concurrency=source.max_concurrency,
        openai_client=source._client,
        fallback_api_key=source.fallback_api_key,
        fallback_base_url=source.fallback_base_url,
        fallback_model=source.fallback_model,
        fallback_openai_client=source._fallback_client,
        byok_used=source.byok_used,
    )


_sample_doc_cache: dict[tuple[str, str], ExtractedDocument] = {}
_sample_doc_cache_lock = threading.Lock()


def _extract_document_maybe_cached(
    pdf_bytes: bytes,
    fallback_title: Optional[str],
    max_file_bytes: int,
    max_pages: int,
    sample_id: Optional[str] = None,
) -> ExtractedDocument:
    """Reuse pre-parsed ExtractedDocument for immutable built-in sample PDFs to eliminate extraction lag."""
    cache_key: Optional[tuple[str, str]] = None
    if sample_id:
        digest = hashlib.sha256(pdf_bytes).hexdigest()
        cache_key = (sample_id, digest)
        with _sample_doc_cache_lock:
            cached = _sample_doc_cache.get(cache_key)
            if cached is not None:
                return cached

    document = extract_pdf(
        pdf_bytes=pdf_bytes,
        fallback_title=fallback_title,
        max_file_bytes=max_file_bytes,
        max_pages=max_pages,
    )
    if cache_key is not None:
        with _sample_doc_cache_lock:
            _sample_doc_cache[cache_key] = document
    return document


def _warm_sample_document_cache() -> None:
    """Pre-extract the 3 built-in sample PDFs after startup so 1-click demos never pause on PDF parsing."""
    try:
        packs = ensure_sample_pdfs()
        for sid, pack in packs.items():
            pdf_bytes = pack.pdf_path.read_bytes()
            _extract_document_maybe_cached(
                pdf_bytes=pdf_bytes,
                fallback_title=pack.metadata.document_title,
                max_file_bytes=settings.max_file_bytes,
                max_pages=settings.max_pages,
                sample_id=sid,
            )
    except Exception:
        logger.debug("Sample document cache warm-up skipped.", exc_info=True)


@asynccontextmanager
async def lifespan(_: FastAPI):
    ensure_sample_pdfs()
    warm_task = asyncio.create_task(asyncio.to_thread(_warm_sample_document_cache))
    try:
        yield
    finally:
        if not warm_task.done():
            warm_task.cancel()


app = FastAPI(
    title="ClaimAudit API",
    description="Verifiable anti-hallucination claim auditor for PDF, Word, photo, and web documents.",
    version="0.5.0",
    lifespan=lifespan,
)


@app.exception_handler(AuditCacheUnavailable)
async def _audit_cache_unavailable_handler(
    _: Request, __: AuditCacheUnavailable
) -> JSONResponse:
    return JSONResponse(
        status_code=503,
        content={
            "detail": "Shared audit-session storage is temporarily unavailable. Please retry."
        },
    )


CANONICAL_SITE_URL = "https://claimaudit-builder.me"
_CANONICAL_HTML_PATHS = {"/", "/demo", "/benchmark", "/privacy"}


def _extract_request_hostname(headers: list[tuple[bytes, bytes]]) -> str:
    """Read lowercased hostname (without port) from X-Forwarded-Host or Host."""
    xfh = ""
    host = ""
    for raw_k, raw_v in headers:
        key = raw_k.lower()
        if key == b"x-forwarded-host" and not xfh:
            xfh = raw_v.decode("latin-1", errors="ignore")
        elif key == b"host" and not host:
            host = raw_v.decode("latin-1", errors="ignore")
    candidate = (xfh.split(",")[0] if xfh else host).strip().lower()
    if not candidate:
        return ""
    if candidate.startswith("["):
        end = candidate.find("]")
        return candidate[1:end] if end != -1 else candidate
    return candidate.split(":", 1)[0].rstrip(".")


class _MirrorNoindexMiddleware:
    """Pure ASGI middleware preventing search engines from indexing *.onrender.com mirrors."""

    def __init__(self, asgi_app) -> None:
        self.app = asgi_app

    async def __call__(self, scope, receive, send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        hostname = _extract_request_hostname(scope.get("headers") or [])
        if not hostname.endswith(".onrender.com"):
            await self.app(scope, receive, send)
            return

        method = (scope.get("method") or "").upper()
        path = scope.get("path") or "/"

        async def send_with_noindex(message) -> None:
            if message.get("type") == "http.response.start":
                raw_headers = list(message.get("headers") or [])
                existing_keys = {k.lower() for k, _ in raw_headers}
                if b"x-robots-tag" not in existing_keys:
                    raw_headers.append((b"x-robots-tag", b"noindex, nofollow"))
                if (
                    method in {"GET", "HEAD"}
                    and path in _CANONICAL_HTML_PATHS
                    and b"link" not in existing_keys
                ):
                    canonical_val = f'<{CANONICAL_SITE_URL}{path}>; rel="canonical"'.encode("ascii")
                    raw_headers.append((b"link", canonical_val))
                message = {**message, "headers": raw_headers}
            await send(message)

        await self.app(scope, receive, send_with_noindex)


_HTML_CSP_POLICY = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
    "font-src 'self' https://fonts.gstatic.com data:; "
    "img-src 'self' blob: data:; "
    "connect-src 'self'; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self'; "
    "object-src 'none'"
)


class _SecurityHeadersMiddleware:
    """Pure ASGI middleware attaching standard HTTP security headers and HTML CSP."""

    def __init__(self, asgi_app) -> None:
        self.app = asgi_app

    async def __call__(self, scope, receive, send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        req_headers = scope.get("headers") or []
        xfp = ""
        for raw_k, raw_v in req_headers:
            if raw_k.lower() == b"x-forwarded-proto":
                xfp = raw_v.decode("latin-1", errors="ignore").split(",")[0].strip().lower()
                break
        is_https = scope.get("scheme") == "https" or xfp == "https"

        async def send_with_security_headers(message) -> None:
            if message.get("type") == "http.response.start":
                raw_headers = list(message.get("headers") or [])
                existing_keys = {k.lower() for k, _ in raw_headers}
                content_type = ""
                for k, v in raw_headers:
                    if k.lower() == b"content-type":
                        content_type = v.decode("latin-1", errors="ignore").lower()
                        break

                if b"x-content-type-options" not in existing_keys:
                    raw_headers.append((b"x-content-type-options", b"nosniff"))
                if b"x-frame-options" not in existing_keys:
                    raw_headers.append((b"x-frame-options", b"DENY"))
                if b"referrer-policy" not in existing_keys:
                    raw_headers.append((b"referrer-policy", b"strict-origin-when-cross-origin"))
                if b"permissions-policy" not in existing_keys:
                    raw_headers.append(
                        (b"permissions-policy", b"camera=(self), microphone=(self), geolocation=()")
                    )
                if is_https and b"strict-transport-security" not in existing_keys:
                    raw_headers.append(
                        (b"strict-transport-security", b"max-age=31536000; includeSubDomains")
                    )
                if "text/html" in content_type and b"content-security-policy" not in existing_keys:
                    raw_headers.append(
                        (b"content-security-policy", _HTML_CSP_POLICY.encode("ascii"))
                    )
                message = {**message, "headers": raw_headers}
            await send(message)

        await self.app(scope, receive, send_with_security_headers)


def _build_extension_origin_regex() -> str:
    raw = (settings.allowed_chrome_extension_ids or "").strip()
    if raw:
        valid_ids = [
            re.escape(part.strip().lower())
            for part in raw.split(",")
            if re.fullmatch(r"[a-z]{32}", part.strip().lower())
        ]
        if valid_ids:
            return r"^chrome-extension://(?:" + "|".join(valid_ids) + r")$"
    return r"^chrome-extension://[a-z]{32}$"


app.add_middleware(_SecurityHeadersMiddleware)
app.add_middleware(_MirrorNoindexMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:4173",
        "http://127.0.0.1:4173",
        "https://claimaudit-builder.me",
        "https://www.claimaudit-builder.me",
        "https://claimaudit-builder.onrender.com",
        "https://ca-claimaudit-dev-5423.purpleground-cd7a74e4.centralus.azurecontainerapps.io",
    ],
    allow_origin_regex=_build_extension_origin_regex(),
    allow_credentials=False,
    allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
    allow_headers=[
        "Content-Type",
        "X-LLM-API-Key",
        "X-LLM-Base-Url",
        "X-LLM-Model",
        "X-Access-Code",
        "X-Owner-Code",
        "X-Revoke-Token",
    ],
    expose_headers=[
        "X-Highlight-Applied",
        "X-Highlight-Method",
        "X-Highlight-Rects",
        "Content-Disposition",
    ],
)


# ---------------------------------------------------------------------------
# Shared Input Ingestion Helper
# ---------------------------------------------------------------------------


async def _read_upload_with_limit(
    upload: UploadFile, max_bytes: int, total_limit_mb: Optional[int] = None
) -> bytes:
    """Read UploadFile in chunks, rejecting oversized payloads before exhausting RAM."""
    chunks: list[bytes] = []
    total = 0
    chunk_size = 256 * 1024
    while True:
        chunk = await upload.read(chunk_size)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            limit_mb = total_limit_mb if total_limit_mb is not None else settings.max_file_mb
            raise HTTPException(
                status_code=413,
                detail=f"Uploaded file(s) exceed maximum allowed size of {limit_mb:.0f} MB.",
            )
        chunks.append(chunk)
    return b"".join(chunks)


def _is_image_upload(upload: UploadFile) -> bool:
    filename = (upload.filename or "").strip()
    if filename:
        if filename.lower().endswith(".pdf"):
            return False
        if is_supported_image_filename(filename):
            return True
        return False
    ctype = (upload.content_type or "").lower()
    return ctype.startswith("image/")


def _is_docx_upload(upload: UploadFile) -> bool:
    filename = (upload.filename or "").strip()
    if filename:
        return is_docx_filename(filename)
    ctype = (upload.content_type or "").lower()
    return "wordprocessingml.document" in ctype


async def _single_upload_to_pdf(upload: UploadFile, label: str = "file") -> tuple[bytes, Optional[str], bool]:
    """Convert one uploaded .pdf, .docx, or image file into (pdf_bytes, fallback_title, is_photo)."""
    filename = (upload.filename or "").strip()
    if _is_image_upload(upload):
        raw_img = await _read_upload_with_limit(upload, settings.max_file_bytes)
        if not raw_img:
            raise HTTPException(status_code=400, detail=f"Uploaded {label} image is empty.")
        try:
            pdf_bytes = await asyncio.to_thread(images_to_pdf_bytes, [raw_img], 1)
        except PDFValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        title = Path(filename).stem.replace("_", " ").strip() if filename else "Captured Document Photo"
        return pdf_bytes, title, True

    if _is_docx_upload(upload):
        raw_docx = await _read_upload_with_limit(upload, settings.max_file_bytes)
        if not raw_docx:
            raise HTTPException(status_code=400, detail=f"Uploaded {label} .docx is empty.")
        stem = Path(filename).stem.replace("_", " ").strip() if filename else "Word Document"
        try:
            pdf_bytes, doc_title = await asyncio.to_thread(docx_to_pdf_bytes, raw_docx, stem)
        except PDFValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return pdf_bytes, doc_title, False

    if filename and not filename.lower().endswith(".pdf"):
        raise HTTPException(
            status_code=400,
            detail="Only PDF (.pdf), Word (.docx), and photo images (.jpg, .png, .webp) are supported.",
        )
    pdf_bytes = await _read_upload_with_limit(upload, settings.max_file_bytes)
    if not pdf_bytes:
        raise HTTPException(status_code=400, detail=f"Uploaded PDF {label} is empty.")
    if not pdf_bytes.lstrip().startswith(b"%PDF-"):
        raise HTTPException(
            status_code=400,
            detail=f"Uploaded {label} is not a valid PDF document.",
        )
    title = Path(filename).stem.replace("_", " ").strip() if filename else None
    return pdf_bytes, title, False


def _safe_filename_slug(text: str, fallback: str = "claimaudit-report") -> str:
    slug = re.sub(r"[^a-zA-Z0-9._-]+", "-", (text or "").strip()).strip("-._").lower()
    return (slug[:64] or fallback)


def _infer_source_kind(
    *,
    file: Optional[UploadFile],
    files: Optional[list[UploadFile]],
    source_url: Optional[str],
    sample_id: Optional[str],
    source_is_photo: bool,
    source_text: Optional[str] = None,
) -> tuple[str, Optional[str]]:
    """Return coarse input type and (if built-in sample) sample_id without recording filenames/URLs."""
    if source_is_photo:
        return "photo", None
    uploads: list[UploadFile] = []
    if file is not None:
        uploads.append(file)
    if files:
        uploads.extend(f for f in files if f is not None)
    if uploads:
        return ("docx" if _is_docx_upload(uploads[0]) else "pdf"), None
    if (source_url or "").strip():
        return "url", None
    if (source_text or "").strip():
        return "text", None
    cleaned_sample = (sample_id or "").strip() or None
    if cleaned_sample:
        return "sample", cleaned_sample
    return "unknown", None


async def _resolve_audit_inputs(
    file: Optional[UploadFile],
    files: Optional[list[UploadFile]],
    sample_id: Optional[str],
    summary_text: Optional[str],
    auto_generate_summary: bool,
    source_url: Optional[str] = None,
    source_text: Optional[str] = None,
    source_title: Optional[str] = None,
) -> tuple[bytes, Optional[str], Optional[str], bool]:
    """Validate and resolve (pdf_bytes, fallback_title, summary_text, source_is_photo)."""
    sample_id_clean = (sample_id or "").strip() or None
    source_url_clean = (source_url or "").strip() or None
    source_text_clean = (source_text or "").strip() or None
    source_title_clean = (source_title or "").strip() or None
    summary_clean = (summary_text or "").strip() or None

    uploads: list[UploadFile] = []
    if file is not None:
        uploads.append(file)
    if files:
        uploads.extend(f for f in files if f is not None)

    if (
        not uploads
        and sample_id_clean is None
        and source_url_clean is None
        and source_text_clean is None
    ):
        raise HTTPException(
            status_code=400,
            detail="Provide a PDF/.docx/photo upload, pasted 'source_text', a public 'source_url', or a 'sample_id'.",
        )

    fallback_title: Optional[str] = None
    source_is_photo = False
    if uploads:
        image_flags = [_is_image_upload(u) for u in uploads]
        if all(image_flags):
            if len(uploads) > MAX_PHOTO_PAGES:
                raise HTTPException(
                    status_code=400,
                    detail=f"Too many photos ({len(uploads)}). Maximum allowed is {MAX_PHOTO_PAGES} pages per audit.",
                )
            image_payloads: list[bytes] = []
            consumed_bytes = 0
            for idx, up in enumerate(uploads, start=1):
                remaining = settings.max_file_bytes - consumed_bytes
                raw_img = await _read_upload_with_limit(
                    up, max(0, remaining), total_limit_mb=settings.max_file_mb
                )
                if not raw_img:
                    raise HTTPException(status_code=400, detail=f"Uploaded photo {idx} is empty.")
                consumed_bytes += len(raw_img)
                image_payloads.append(raw_img)
            try:
                pdf_bytes = await asyncio.to_thread(
                    images_to_pdf_bytes,
                    image_payloads,
                    MAX_PHOTO_PAGES,
                )
            except PDFValidationError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            source_is_photo = True
            fallback_title = (
                "Captured Document Photo"
                if len(image_payloads) == 1
                else "Captured Document Photos"
            )
        elif any(image_flags):
            raise HTTPException(
                status_code=400,
                detail="Please upload either a single PDF/.docx or photo image(s), not both together.",
            )
        else:
            if len(uploads) > 1:
                raise HTTPException(
                    status_code=400,
                    detail="Please upload one PDF or .docx file at a time (or multiple JPG/PNG/WebP photos).",
                )
            pdf_bytes, fallback_title, source_is_photo = await _single_upload_to_pdf(uploads[0])
    elif source_url_clean is not None:
        if settings.offline_privacy_mode or settings.disable_url_fetch:
            raise HTTPException(
                status_code=403,
                detail="Outbound URL fetching is disabled in Local Privacy / Offline mode.",
            )
        try:
            pdf_bytes, fallback_title = await fetch_url_as_pdf_bytes(
                source_url_clean, max_pdf_bytes=settings.max_file_bytes
            )
        except PDFValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    elif source_text_clean is not None:
        try:
            pdf_bytes, fallback_title = await asyncio.to_thread(
                plain_text_to_pdf_bytes,
                source_text_clean,
                source_title_clean,
                settings.max_pages,
            )
        except PDFValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    else:
        assert sample_id_clean is not None
        try:
            sample_meta, pdf_bytes = load_sample_pack(sample_id_clean)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        fallback_title = sample_meta.document_title
        if not summary_clean and not auto_generate_summary:
            summary_clean = sample_meta.summary_text

    if not auto_generate_summary and not summary_clean:
        raise HTTPException(
            status_code=400,
            detail="Provide 'summary_text' to audit or set 'auto_generate_summary=true'.",
        )
    if summary_clean and len(summary_clean) > MAX_SUMMARY_CHARS:
        raise HTTPException(
            status_code=400,
            detail=f"Summary text exceeds the {MAX_SUMMARY_CHARS:,}-character limit.",
        )

    return pdf_bytes, fallback_title, summary_clean, source_is_photo


def _format_sse(event_name: str, payload: dict) -> str:
    return f"event: {event_name}\ndata: {json.dumps(payload)}\n\n"


# ---------------------------------------------------------------------------
# API Routes
# ---------------------------------------------------------------------------


@app.get("/api/health", response_model=HealthResponse)
async def health_check(
    request: Request,
    response: Response,
    x_owner_code: Optional[str] = Header(default=None, alias="X-Owner-Code"),
    x_access_code: Optional[str] = Header(default=None, alias="X-Access-Code"),
) -> HealthResponse:
    """Return service health, capabilities, quota status, and active model name (never exposes secrets)."""
    visitor_id, is_new_cookie = _resolve_visitor_cookie(request)
    if is_new_cookie:
        _attach_visitor_cookie(response, visitor_id, request)

    owner_unlocked = _is_owner_request(x_owner_code, x_access_code)
    quota_on = _quota_enabled()
    client_ip = extract_client_ip(request)
    q = quota_tracker.get_status(
        ip=client_ip,
        visitor_id=visitor_id,
        per_visitor_limit=settings.daily_live_limit_per_visitor,
        global_limit=settings.daily_global_live_limit,
        enabled=quota_on,
    )

    nebius_configured, nebius_model, nebius_base_url = _nebius_config_status()
    if settings.mock_llm:
        active_provider = "mock"
        active_model = settings.llm_model
    elif settings.llm_api_key.strip():
        active_provider = detect_provider_name(settings.llm_base_url)
        active_model = settings.llm_model
    elif nebius_configured and nebius_model:
        active_provider = "nebius"
        active_model = nebius_model
    else:
        active_provider = detect_provider_name(settings.llm_base_url)
        active_model = settings.llm_model

    fallback_configured = bool(
        settings.llm_fallback_api_key.strip()
        or (
            settings.nebius_api_key.strip()
            and settings.llm_api_key.strip()
            and detect_provider_name(settings.llm_base_url) != "nebius"
            and not settings.offline_privacy_mode
        )
    )
    fallback_provider: Optional[str] = None
    if settings.llm_fallback_api_key.strip():
        fallback_provider = detect_provider_name(settings.llm_fallback_base_url)
    elif fallback_configured:
        fallback_provider = "nebius"

    return HealthResponse(
        status="ok",
        model=active_model,
        provider=active_provider,
        mock_llm=settings.mock_llm,
        ocr_available=is_ocr_available(),
        byok_supported=True,
        fallback_configured=fallback_configured,
        fallback_provider=fallback_provider,
        nebius_configured=nebius_configured,
        nebius_model=nebius_model,
        nebius_base_url=nebius_base_url,
        offline_privacy_mode=settings.offline_privacy_mode,
        shipmas_opt_in_enabled=bool(
            settings.shipmas_tracking_enabled
            and settings.ms_ingest_key.strip()
            and not settings.offline_privacy_mode
        ),
        url_fetch_enabled=not (settings.offline_privacy_mode or settings.disable_url_fetch),
        agent=_resolve_agent_info(),
        limits=HealthLimits(
            max_file_mb=settings.max_file_mb,
            max_pages=settings.max_pages,
            max_claims=settings.max_claims,
        ),
        quota=HealthQuota(
            enabled=q.enabled,
            per_visitor_limit=q.per_visitor_limit,
            used_today=q.used_today,
            remaining_today=q.per_visitor_limit if owner_unlocked else q.remaining_today,
            global_exhausted=False if owner_unlocked else q.global_exhausted,
            owner_unlocked=owner_unlocked,
            access_code_configured=bool(_configured_access_codes()),
            upgrade_url=_safe_upgrade_url(),
        ),
    )


@app.get("/api/metrics", response_model=AdoptionMetricsResponse)
async def get_adoption_metrics(response: Response) -> AdoptionMetricsResponse:
    """Return privacy-preserving aggregate visitor, returning-user, and audit completion counts."""
    response.headers["Cache-Control"] = "no-store"
    snap = await visitor_stats.get_adoption_metrics(enabled=_visitor_counter_enabled())
    return _to_adoption_metrics_response(snap)


@app.post("/api/funnel", response_model=FunnelEventResponse)
async def record_funnel_action(
    payload: FunnelEventRequest,
    request: Request,
    response: Response,
) -> FunnelEventResponse:
    """Record one anonymous action-only funnel step (sample_clicked -> evidence_opened -> custom_audit_started)."""
    response.headers["Cache-Control"] = "no-store"
    enabled = _visitor_counter_enabled()
    if not enabled:
        return FunnelEventResponse(accepted=True, recorded=False)
    visitor_id, is_new_cookie = _resolve_visitor_cookie(request)
    if is_new_cookie:
        _attach_visitor_cookie(response, visitor_id, request)
    recorded = await visitor_stats.record_funnel_event(
        event=payload.event,
        visitor_id=visitor_id,
        user_agent=request.headers.get("user-agent"),
        enabled=True,
    )
    return FunnelEventResponse(accepted=True, recorded=recorded)


@app.get("/api/benchmarks")
async def get_benchmark_results(response: Response) -> dict[str, Any]:
    """Return reproducible deterministic verifier benchmark artifacts with explicit evaluation scope."""
    repo_root = Path(__file__).resolve().parents[2]
    bench_file = repo_root / "eval" / "datasets" / "benchmark_results.json"
    manifest_file = repo_root / "eval" / "datasets" / "manifest.json"
    if not bench_file.is_file():
        raise HTTPException(
            status_code=404,
            detail="Benchmark results artifact not found. Run 'python eval/run_benchmark.py --dataset eval/datasets/public_benchmark.jsonl' to generate it.",
        )
    results = json.loads(bench_file.read_text(encoding="utf-8"))
    manifest = (
        json.loads(manifest_file.read_text(encoding="utf-8"))
        if manifest_file.is_file()
        else None
    )
    response.headers["Cache-Control"] = "public, max-age=300"
    return {
        "evaluation_scope": {
            "kind": "deterministic_verifier_gate",
            "title": "Deterministic Verifier & Anti-Hallucination Gate Benchmark",
            "description": (
                "Measures the Python deterministic citation anchor, numeric-tampering guard, "
                "cross-page re-anchoring, and omission filter across 23 public documents (390 test cases). "
                "This suite evaluates the deterministic verifier layer and does NOT measure live LLM "
                "end-to-end claim extraction or judgment accuracy."
            ),
            "reproduce_commands": [
                "python eval/run_benchmark.py",
                "python eval/run_benchmark.py --dataset eval/datasets/public_benchmark.jsonl",
                "python scripts/smoke_nebius.py",
            ],
            "contains_user_uploads": False,
        },
        "deterministic_benchmark": results,
        "manifest": (
            {
                "generated_at": manifest.get("generated_at"),
                "seed": manifest.get("seed"),
                "documents_count": manifest.get("documents_count"),
                "total_pages": manifest.get("total_pages"),
                "cases_count": manifest.get("cases_count"),
                "cases_by_source": manifest.get("cases_by_source"),
                "cases_by_task": manifest.get("cases_by_task"),
                "cases_by_split": manifest.get("cases_by_split"),
            }
            if isinstance(manifest, dict)
            else None
        ),
    }


@app.get("/api/samples", response_model=SampleListResponse)
async def get_samples() -> SampleListResponse:
    """List the 3 prebuilt synthetic demo packs with metadata and pre-filled summaries."""
    return SampleListResponse(samples=list_sample_metadata())


@app.get("/api/visits", response_model=VisitorStatsResponse)
async def get_visit_stats(response: Response) -> VisitorStatsResponse:
    """Return aggregate anonymous visitor & page-view counts without incrementing."""
    response.headers["Cache-Control"] = "no-store"
    snap = await visitor_stats.get_snapshot(enabled=_visitor_counter_enabled())
    return _to_visitor_stats_response(snap)


@app.post("/api/visits", response_model=VisitorStatsResponse)
async def record_visit_stat(
    request: Request,
    response: Response,
) -> VisitorStatsResponse:
    """Record one anonymous browser session visit (bot-filtered, no raw IP/cookie stored)."""
    response.headers["Cache-Control"] = "no-store"
    enabled = _visitor_counter_enabled()
    if not enabled:
        snap = await visitor_stats.get_snapshot(enabled=False)
        return _to_visitor_stats_response(snap)

    visitor_id, is_new_cookie = _resolve_visitor_cookie(request)
    if is_new_cookie:
        _attach_visitor_cookie(response, visitor_id, request)

    snap = await visitor_stats.record_visit(
        visitor_id=visitor_id,
        client_ip=extract_client_ip(request),
        user_agent=request.headers.get("user-agent"),
        is_new_cookie=is_new_cookie,
        enabled=True,
    )
    return _to_visitor_stats_response(snap)


@app.post("/api/shipmas/opt-in", status_code=204)
async def opt_in_shipmas(
    payload: ShipmasOptInRequest,
    request: Request,
    http_response: Response,
) -> Response:
    if not payload.consent:
        raise HTTPException(
            status_code=400,
            detail="Explicit consent is required to join MerryShipmas.",
        )
    if settings.offline_privacy_mode:
        raise HTTPException(
            status_code=503,
            detail="MerryShipmas registration is unavailable in offline privacy mode.",
        )
    if not settings.shipmas_tracking_enabled:
        raise HTTPException(
            status_code=503,
            detail="MerryShipmas registration is disabled on this server.",
        )

    ingest_key = settings.ms_ingest_key.strip()
    if not ingest_key:
        logger.warning("MerryShipmas opt-in requested but MS_INGEST_KEY is not configured.")
        raise HTTPException(
            status_code=503,
            detail="MerryShipmas registration is not configured on this server.",
        )

    visitor_id, is_new_cookie = _resolve_visitor_cookie(request)
    if is_new_cookie:
        _attach_visitor_cookie(http_response, visitor_id, request)

    shipmas_project_id = (settings.shipmas_project_id or "").strip() or "claimaudit-builder-c9cdf8"
    shipmas_channel = (settings.shipmas_channel or "").strip() or "linq"

    digest = hmac.new(
        ingest_key.encode("utf-8"),
        f"{shipmas_project_id}:{shipmas_channel}:{visitor_id}".encode("utf-8"),
        "sha256",
    ).hexdigest()

    try:
        async with httpx.AsyncClient(timeout=3.0, follow_redirects=False) as client:
            upstream = await client.post(
                "https://app.merryshipmas.com/api/v1/public/users",
                headers={
                    "Content-Type": "application/json",
                    "X-MS-Ingest-Key": ingest_key,
                },
                json={
                    "project_id": shipmas_project_id,
                    "channel": shipmas_channel,
                    "hashed_person_id": f"u_{digest[:24]}",
                },
            )
    except httpx.RequestError as exc:
        logger.warning("MerryShipmas opt-in request failed due to a network error.")
        raise HTTPException(
            status_code=502,
            detail="Could not reach MerryShipmas. Please try again later.",
        ) from exc

    if not upstream.is_success:
        logger.warning(
            "MerryShipmas opt-in request failed with HTTP status %s.",
            upstream.status_code,
        )
        raise HTTPException(
            status_code=502,
            detail="MerryShipmas could not register this opt-in. Please try again later.",
        )

    http_response.headers["Cache-Control"] = "no-store"
    http_response.status_code = 204
    return http_response


@app.post("/api/audit", response_model=AuditResponse)
async def run_audit(
    request: Request,
    http_response: Response,
    file: Optional[UploadFile] = File(default=None),
    files: Optional[list[UploadFile]] = File(default=None),
    sample_id: Optional[str] = Form(default=None),
    source_url: Optional[str] = Form(default=None),
    source_text: Optional[str] = Form(default=None),
    source_title: Optional[str] = Form(default=None),
    page_range: Optional[str] = Form(default=None),
    summary_text: Optional[str] = Form(default=None),
    auto_generate_summary: bool = Form(default=False),
    lens: str = Form(default="general"),
    provider: Optional[str] = Form(default=None),
    force_live: bool = Form(default=False),
    x_llm_api_key: Optional[str] = Header(default=None, alias="X-LLM-API-Key"),
    x_owner_code: Optional[str] = Header(default=None, alias="X-Owner-Code"),
    x_access_code: Optional[str] = Header(default=None, alias="X-Access-Code"),
    llm: LLMClient = Depends(get_llm_client),
) -> AuditResponse:
    """Run the full verifiable claim-audit pipeline and cache PDF bytes for PNG rendering."""
    audit_t0 = time.perf_counter()
    visitor_id, is_new_cookie = _resolve_visitor_cookie(request)
    if is_new_cookie:
        _attach_visitor_cookie(http_response, visitor_id, request)

    active_lens = AuditLens.coerce(lens).value
    has_byok = bool((x_llm_api_key or "").strip())
    is_owner = _is_owner_request(x_owner_code, x_access_code)
    _enforce_heavy_rate_limit(request, is_owner)
    has_files = bool(files)
    zero_cost_demo = (not has_files) and _should_use_zero_cost_demo(
        file=file,
        sample_id=sample_id,
        summary_text=summary_text,
        auto_generate_summary=auto_generate_summary,
        has_byok=has_byok,
        source_url=source_url,
        source_text=source_text,
        force_live=force_live,
        provider=provider,
    )
    active_llm, resolved_provider = _resolve_request_llm(
        llm,
        provider=provider,
        force_live=force_live,
        zero_cost_demo=zero_cost_demo,
        has_byok=has_byok,
    )
    active_llm.reset_telemetry()

    client_ip = extract_client_ip(request)
    charge_quota = (
        (not active_llm.mock_llm)
        and (not has_byok)
        and (not is_owner)
        and _quota_enabled()
    )
    if charge_quota:
        # Reject already-exhausted callers BEFORE running expensive OCR or outbound URL fetches
        available, reason, _ = quota_tracker.check_available(
            ip=client_ip,
            visitor_id=visitor_id,
            per_visitor_limit=settings.daily_live_limit_per_visitor,
            global_limit=settings.daily_global_live_limit,
        )
        if not available:
            raise HTTPException(status_code=429, detail=reason)

    pdf_bytes, fallback_title, summary_clean, source_is_photo = await _resolve_audit_inputs(
        file=file,
        files=files,
        sample_id=sample_id,
        summary_text=summary_text,
        auto_generate_summary=auto_generate_summary,
        source_url=source_url,
        source_text=source_text,
        source_title=source_title,
    )

    # Optional page range slicing + PDF validation (BEFORE consuming any free-tier quota)
    try:
        pdf_bytes, original_page_count, applied_page_range = await asyncio.to_thread(
            slice_pdf_pages,
            pdf_bytes,
            page_range,
            settings.max_pages,
            settings.max_file_bytes,
        )
        cache_sample_id = (
            (sample_id or "").strip() or None
            if (not has_files and not (source_url or "").strip() and not (source_text or "").strip() and not applied_page_range)
            else None
        )
        document = await asyncio.to_thread(
            _extract_document_maybe_cached,
            pdf_bytes,
            fallback_title,
            settings.max_file_bytes,
            settings.max_pages,
            cache_sample_id,
        )
    except PDFValidationError as exc:
        msg = str(exc)
        status_code = 413 if "maximum allowed size" in msg.lower() else 400
        raise HTTPException(status_code=status_code, detail=msg) from exc

    if charge_quota:
        allowed, reason, _ = quota_tracker.check_and_consume(
            ip=client_ip,
            visitor_id=visitor_id,
            per_visitor_limit=settings.daily_live_limit_per_visitor,
            global_limit=settings.daily_global_live_limit,
        )
        if not allowed:
            raise HTTPException(status_code=429, detail=reason)

    try:
        document, _ = await active_llm.enhance_document_with_vision_ocr(
            document=document,
            pdf_bytes=pdf_bytes,
            force_image_pages=source_is_photo,
        )
        retriever = DocumentRetriever(document, full_doc_page_limit=5)
        active_summary = (
            await active_llm.generate_summary(document, lens=active_lens)
            if auto_generate_summary
            else (summary_clean or "")
        )
        decomposed_claims = await active_llm.decompose_claims(
            active_summary,
            max_claims=settings.max_claims,
        )
        proposals, omission_proposals = await asyncio.gather(
            active_llm.verify_claims(
                claims=decomposed_claims,
                document=document,
                retriever=retriever,
            ),
            active_llm.detect_omissions(
                summary_text=active_summary,
                document=document,
                retriever=retriever,
                max_omissions=5,
                lens=active_lens,
            ),
        )
    except LLMConfigurationError as exc:
        if charge_quota:
            quota_tracker.refund(client_ip, visitor_id)
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except LLMClientError as exc:
        if charge_quota:
            quota_tracker.refund(client_ip, visitor_id)
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    audit_id = str(uuid.uuid4())
    inference_meta = active_llm.build_inference_metadata(
        total_elapsed_ms=(time.perf_counter() - audit_t0) * 1000.0
    )
    response = build_audit_response(
        audit_id=audit_id,
        document=document,
        proposals=proposals,
        omission_proposals=omission_proposals,
        summary_text=active_summary,
        generated_summary=auto_generate_summary,
        model_used=active_llm.active_model_label,
        lens=active_lens,
        inference=inference_meta,
    )
    response.source_page_range = applied_page_range
    response.original_page_count = original_page_count

    source_kind, resolved_sample_id = _infer_source_kind(
        file=file,
        files=files,
        source_url=source_url,
        sample_id=sample_id,
        source_is_photo=source_is_photo,
        source_text=source_text,
    )
    entry = audit_cache.put(
        audit_id=audit_id,
        pdf_bytes=pdf_bytes,
        response=response,
        was_zero_cost_demo=zero_cost_demo,
        document=document,
        source_kind=source_kind,
        sample_id=resolved_sample_id,
        preferred_provider=resolved_provider,
    )
    await audit_cache.persist_entry(entry, include_pdf=True)
    await visitor_stats.record_audit_completion(
        visitor_id=visitor_id,
        mode=inference_meta.mode,
        provider=inference_meta.provider,
        is_reaudit=False,
        enabled=_visitor_counter_enabled(),
    )
    return response


@app.post("/api/audit/stream")
async def run_audit_stream(
    request: Request,
    file: Optional[UploadFile] = File(default=None),
    files: Optional[list[UploadFile]] = File(default=None),
    sample_id: Optional[str] = Form(default=None),
    source_url: Optional[str] = Form(default=None),
    source_text: Optional[str] = Form(default=None),
    source_title: Optional[str] = Form(default=None),
    page_range: Optional[str] = Form(default=None),
    summary_text: Optional[str] = Form(default=None),
    auto_generate_summary: bool = Form(default=False),
    lens: str = Form(default="general"),
    provider: Optional[str] = Form(default=None),
    force_live: bool = Form(default=False),
    x_llm_api_key: Optional[str] = Header(default=None, alias="X-LLM-API-Key"),
    x_owner_code: Optional[str] = Header(default=None, alias="X-Owner-Code"),
    x_access_code: Optional[str] = Header(default=None, alias="X-Access-Code"),
    llm: LLMClient = Depends(get_llm_client),
) -> StreamingResponse:
    """Real-time SSE streaming audit endpoint pushing stage progress and verified claims live."""
    stream_t0 = time.perf_counter()
    visitor_id, is_new_cookie = _resolve_visitor_cookie(request)
    active_lens = AuditLens.coerce(lens).value
    has_byok = bool((x_llm_api_key or "").strip())
    is_owner = _is_owner_request(x_owner_code, x_access_code)
    _enforce_heavy_rate_limit(request, is_owner)
    has_files = bool(files)
    zero_cost_demo = (not has_files) and _should_use_zero_cost_demo(
        file=file,
        sample_id=sample_id,
        summary_text=summary_text,
        auto_generate_summary=auto_generate_summary,
        has_byok=has_byok,
        source_url=source_url,
        source_text=source_text,
        force_live=force_live,
        provider=provider,
    )
    active_llm, resolved_provider = _resolve_request_llm(
        llm,
        provider=provider,
        force_live=force_live,
        zero_cost_demo=zero_cost_demo,
        has_byok=has_byok,
    )
    active_llm.reset_telemetry()

    client_ip = extract_client_ip(request)
    charge_quota = (
        (not active_llm.mock_llm)
        and (not has_byok)
        and (not is_owner)
        and _quota_enabled()
    )
    if charge_quota:
        available, reason, _ = quota_tracker.check_available(
            ip=client_ip,
            visitor_id=visitor_id,
            per_visitor_limit=settings.daily_live_limit_per_visitor,
            global_limit=settings.daily_global_live_limit,
        )
        if not available:
            raise HTTPException(status_code=429, detail=reason)

    pdf_bytes, fallback_title, summary_clean, source_is_photo = await _resolve_audit_inputs(
        file=file,
        files=files,
        sample_id=sample_id,
        summary_text=summary_text,
        auto_generate_summary=auto_generate_summary,
        source_url=source_url,
        source_text=source_text,
        source_title=source_title,
    )

    try:
        pdf_bytes, original_page_count, applied_page_range = await asyncio.to_thread(
            slice_pdf_pages,
            pdf_bytes,
            page_range,
            settings.max_pages,
            settings.max_file_bytes,
        )
    except PDFValidationError as exc:
        msg = str(exc)
        status_code = 413 if "maximum allowed size" in msg.lower() else 400
        raise HTTPException(status_code=status_code, detail=msg) from exc

    if charge_quota:
        allowed, reason, _ = quota_tracker.check_and_consume(
            ip=client_ip,
            visitor_id=visitor_id,
            per_visitor_limit=settings.daily_live_limit_per_visitor,
            global_limit=settings.daily_global_live_limit,
        )
        if not allowed:
            raise HTTPException(status_code=429, detail=reason)

    async def event_stream() -> AsyncGenerator[str, None]:
        quota_refunded = False

        def _refund_once() -> None:
            nonlocal quota_refunded
            if charge_quota and not quota_refunded:
                quota_tracker.refund(client_ip, visitor_id)
                quota_refunded = True

        try:
            cache_sample_id = (
                (sample_id or "").strip() or None
                if (not has_files and not (source_url or "").strip() and not (source_text or "").strip() and not applied_page_range)
                else None
            )
            yield _format_sse(
                "stage",
                {
                    "percent": 12,
                    "stage": "extracting",
                    "message": (
                        "Loading built-in sample & tables…"
                        if cache_sample_id
                        else "Extracting PDF text & tables…"
                    ),
                },
            )

            try:
                document = await asyncio.to_thread(
                    _extract_document_maybe_cached,
                    pdf_bytes,
                    fallback_title,
                    settings.max_file_bytes,
                    settings.max_pages,
                    cache_sample_id,
                )
            except PDFValidationError as exc:
                _refund_once()
                msg = str(exc)
                status = 413 if "maximum allowed size" in msg.lower() else 400
                yield _format_sse("error", {"status": status, "detail": msg})
                return

            if not active_llm.mock_llm and (
                source_is_photo
                or any(p.char_count < 15 and not p.tables for p in document.pages)
                or any(p.ocr_applied for p in document.pages)
            ):
                yield _format_sse(
                    "stage",
                    {
                        "percent": 20,
                        "stage": "vision_ocr",
                        "message": "Reading photo/scan text with Vision OCR…",
                    },
                )
                document, _ = await active_llm.enhance_document_with_vision_ocr(
                    document=document,
                    pdf_bytes=pdf_bytes,
                    force_image_pages=source_is_photo,
                )

            table_count = sum(len(p.tables) for p in document.pages)
            ocr_note = (
                " (Vision OCR applied)"
                if document.vision_ocr_used
                else (" (OCR applied)" if document.ocr_used else "")
            )
            yield _format_sse(
                "stage",
                {
                    "percent": 26,
                    "stage": "extracted",
                    "message": (
                        f"Parsed {document.page_count} page(s) & {table_count} table(s){ocr_note} · "
                        + ("Generating summary…" if auto_generate_summary else "Decomposing claims…")
                    ),
                    "page_count": document.page_count,
                    "ocr_used": document.ocr_used,
                    "vision_ocr_used": document.vision_ocr_used,
                },
            )

            retriever = DocumentRetriever(document, full_doc_page_limit=5)
            audit_id = str(uuid.uuid4())

            active_summary = (
                await active_llm.generate_summary(document, lens=active_lens)
                if auto_generate_summary
                else (summary_clean or "")
            )
            decomposed_claims = await active_llm.decompose_claims(
                active_summary,
                max_claims=settings.max_claims,
            )
            total_claims = max(len(decomposed_claims), 1)
            claim_order = {c.id: idx for idx, c in enumerate(decomposed_claims)}

            yield _format_sse(
                "stage",
                {
                    "percent": 38,
                    "stage": "verifying",
                    "message": f"Verifying {len(decomposed_claims)} claims & scanning omitted risks…",
                    "total_claims": len(decomposed_claims),
                },
            )

            semaphore = asyncio.Semaphore(max(1, active_llm.max_concurrency))

            async def _verify_and_gate(claim_item) -> AuditedClaim:
                proposal = await active_llm.verify_single_claim(
                    claim=claim_item,
                    document=document,
                    retriever=retriever,
                    semaphore=semaphore,
                )
                return verify_claim_proposal(
                    proposal=proposal,
                    document=document,
                    audit_id=audit_id,
                )

            omission_task = asyncio.create_task(
                active_llm.detect_omissions(
                    summary_text=active_summary,
                    document=document,
                    retriever=retriever,
                    max_omissions=5,
                    lens=active_lens,
                )
            )
            claim_tasks = [asyncio.create_task(_verify_and_gate(c)) for c in decomposed_claims]

            verified_claims: list[AuditedClaim] = []
            completed_count = 0

            for fut in asyncio.as_completed(claim_tasks):
                audited_claim = await fut
                verified_claims.append(audited_claim)
                completed_count += 1
                pct = 38 + int((completed_count / total_claims) * 48)
                yield _format_sse(
                    "claim",
                    {
                        "completed": completed_count,
                        "total": len(decomposed_claims),
                        "percent": min(88, pct),
                        "message": f"Verified {completed_count} of {len(decomposed_claims)} claims…",
                        "claim": audited_claim.model_dump(mode="json"),
                    },
                )

            verified_claims.sort(key=lambda c: claim_order.get(c.id, 999))

            raw_omissions = await omission_task
            verified_omissions = verify_omission_proposals(
                proposals=raw_omissions,
                document=document,
                summary_text=active_summary,
                audit_id=audit_id,
            )

            yield _format_sse(
                "omissions",
                {
                    "percent": 95,
                    "message": f"Checked omitted risks ({len(verified_omissions)} found) · Finalizing score…",
                    "omissions": [o.model_dump(mode="json") for o in verified_omissions],
                },
            )

            counts = tally_claim_counts(verified_claims)
            trust_score = compute_trust_score(counts)
            inference_meta = active_llm.build_inference_metadata(
                total_elapsed_ms=(time.perf_counter() - stream_t0) * 1000.0
            )
            response = AuditResponse(
                audit_id=audit_id,
                document_title=document.title,
                page_count=document.page_count,
                trust_score=trust_score,
                formula_note=TRUST_SCORE_FORMULA_NOTE,
                counts=counts,
                claims=verified_claims,
                omissions=verified_omissions,
                summary_text=active_summary,
                generated_summary=auto_generate_summary,
                model_used=active_llm.active_model_label,
                inference=inference_meta,
                scanned_pdf_warning=document.is_scanned_warning,
                ocr_used=document.ocr_used,
                vision_ocr_used=document.vision_ocr_used,
                lens=active_lens,
                source_page_range=applied_page_range,
                original_page_count=original_page_count,
            )
            stream_source_kind, stream_sample_id = _infer_source_kind(
                file=file,
                files=files,
                source_url=source_url,
                sample_id=sample_id,
                source_is_photo=source_is_photo,
                source_text=source_text,
            )
            entry = audit_cache.put(
                audit_id=audit_id,
                pdf_bytes=pdf_bytes,
                response=response,
                was_zero_cost_demo=zero_cost_demo,
                document=document,
                source_kind=stream_source_kind,
                sample_id=stream_sample_id,
                preferred_provider=resolved_provider,
            )
            await audit_cache.persist_entry(entry, include_pdf=True)
            await visitor_stats.record_audit_completion(
                visitor_id=visitor_id,
                mode=inference_meta.mode,
                provider=inference_meta.provider,
                is_reaudit=False,
                enabled=_visitor_counter_enabled(),
            )

            yield _format_sse("complete", response.model_dump(mode="json"))

        except LLMConfigurationError as exc:
            _refund_once()
            yield _format_sse("error", {"status": 503, "detail": str(exc)})
        except LLMClientError as exc:
            _refund_once()
            yield _format_sse("error", {"status": 502, "detail": str(exc)})
        except AuditCacheUnavailable:
            _refund_once()
            yield _format_sse(
                "error",
                {
                    "status": 503,
                    "detail": "Shared audit-session storage is temporarily unavailable. Please retry.",
                },
            )
        except Exception:
            _refund_once()
            logger.exception("Unexpected error during audit SSE stream.")
            yield _format_sse(
                "error",
                {"status": 500, "detail": "An unexpected internal error occurred during audit. Please retry."},
            )

    streaming_resp = StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
    if is_new_cookie:
        _attach_visitor_cookie(streaming_resp, visitor_id, request)
    return streaming_resp


@app.post("/api/audit/{audit_id}/rewrite", response_model=CorrectedSummaryResponse)
async def rewrite_corrected_summary(
    audit_id: str,
    request: Request,
    http_response: Response,
    provider: Optional[str] = Query(default=None),
    force_live: bool = Query(default=False),
    x_llm_api_key: Optional[str] = Header(default=None, alias="X-LLM-API-Key"),
    x_owner_code: Optional[str] = Header(default=None, alias="X-Owner-Code"),
    x_access_code: Optional[str] = Header(default=None, alias="X-Access-Code"),
    llm: LLMClient = Depends(get_llm_client),
) -> CorrectedSummaryResponse:
    """Generate a verified corrected brief fixing contradictions, removing unsupported claims, and adding omissions."""
    rewrite_t0 = time.perf_counter()
    visitor_id, is_new_cookie = _resolve_visitor_cookie(request)
    if is_new_cookie:
        _attach_visitor_cookie(http_response, visitor_id, request)

    is_owner = _is_owner_request(x_owner_code, x_access_code)
    _enforce_heavy_rate_limit(request, is_owner)

    entry = await audit_cache.get_shared(audit_id)
    if entry is None:
        raise HTTPException(
            status_code=404,
            detail="Audit session not found or expired from the shared cache. Please re-run the audit.",
        )

    has_byok = bool((x_llm_api_key or "").strip())
    explicit_override = bool((provider or "").strip()) or force_live
    if not has_byok and not explicit_override and entry.cached_rewrite is not None:
        return entry.cached_rewrite

    effective_provider = (provider or "").strip() or entry.preferred_provider
    use_zero_cost_demo = (
        entry.was_zero_cost_demo
        and not has_byok
        and not force_live
        and not bool((provider or "").strip())
    )
    active_llm, _ = _resolve_request_llm(
        llm,
        provider=effective_provider,
        force_live=force_live,
        zero_cost_demo=use_zero_cost_demo,
        has_byok=has_byok,
    )
    active_llm.reset_telemetry()

    client_ip = extract_client_ip(request)
    charge_quota = (
        (not active_llm.mock_llm)
        and (not has_byok)
        and (not is_owner)
        and _quota_enabled()
    )
    if charge_quota:
        allowed, reason, _ = quota_tracker.check_and_consume(
            ip=client_ip,
            visitor_id=visitor_id,
            per_visitor_limit=settings.daily_live_limit_per_visitor,
            global_limit=settings.daily_global_live_limit,
        )
        if not allowed:
            raise HTTPException(status_code=429, detail=reason)

    try:
        result = await active_llm.generate_corrected_summary(entry.response)
    except LLMConfigurationError as exc:
        if charge_quota:
            quota_tracker.refund(client_ip, visitor_id)
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except LLMClientError as exc:
        if charge_quota:
            quota_tracker.refund(client_ip, visitor_id)
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    result.inference = active_llm.build_inference_metadata(
        total_elapsed_ms=(time.perf_counter() - rewrite_t0) * 1000.0
    )

    if not has_byok and not explicit_override:
        entry.cached_rewrite = result
        await audit_cache.persist_entry(entry)
    return result


@app.get("/api/audit/{audit_id}/export/pdf")
async def export_audit_annotated_pdf(audit_id: str) -> Response:
    """Export the original PDF with an Apple-style Trust Score cover page and native highlights/comments."""
    entry = await audit_cache.get_shared(audit_id)
    if entry is None:
        raise HTTPException(
            status_code=404,
            detail="Audit session not found or expired from the shared cache. Please re-run the audit.",
        )
    try:
        annotated_bytes = await asyncio.to_thread(
            export_annotated_pdf, entry.pdf_bytes, entry.response
        )
    except PDFValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    slug = _safe_filename_slug(entry.response.document_title, "claimaudit-report")
    return Response(
        content=annotated_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{slug}-audited.pdf"',
            "Cache-Control": "private, no-store",
        },
    )


def _get_or_extract_document(entry: CachedAuditEntry) -> ExtractedDocument:
    if entry.document is not None:
        return entry.document
    doc = extract_pdf(
        pdf_bytes=entry.pdf_bytes,
        fallback_title=entry.response.document_title,
        max_file_bytes=settings.max_file_bytes,
        max_pages=settings.max_pages,
    )
    entry.document = doc
    return doc


@app.post("/api/audit/{audit_id}/reaudit", response_model=AuditResponse)
async def reaudit_cached_document(
    audit_id: str,
    payload: ReauditSummaryRequest,
    request: Request,
    http_response: Response,
    x_llm_api_key: Optional[str] = Header(default=None, alias="X-LLM-API-Key"),
    x_owner_code: Optional[str] = Header(default=None, alias="X-Owner-Code"),
    x_access_code: Optional[str] = Header(default=None, alias="X-Access-Code"),
    llm: LLMClient = Depends(get_llm_client),
) -> AuditResponse:
    """Re-verify an edited or corrected brief against the same cached source PDF (closed loop)."""
    reaudit_t0 = time.perf_counter()
    visitor_id, is_new_cookie = _resolve_visitor_cookie(request)
    if is_new_cookie:
        _attach_visitor_cookie(http_response, visitor_id, request)

    is_owner = _is_owner_request(x_owner_code, x_access_code)
    _enforce_heavy_rate_limit(request, is_owner)

    entry = await audit_cache.get_shared(audit_id)
    if entry is None:
        raise HTTPException(
            status_code=404,
            detail="Audit session not found or expired from the shared cache. Please re-run the audit.",
        )

    summary_clean = payload.summary_text.strip()
    if len(summary_clean) < 10:
        raise HTTPException(status_code=400, detail="Summary text is too short to re-audit.")

    active_lens = AuditLens.coerce(payload.lens or entry.response.lens).value
    has_byok = bool((x_llm_api_key or "").strip())
    effective_provider = (payload.provider or "").strip() or entry.preferred_provider
    use_zero_cost_demo = (
        entry.was_zero_cost_demo
        and not has_byok
        and not payload.force_live
        and not bool((payload.provider or "").strip())
    )
    active_llm, resolved_provider = _resolve_request_llm(
        llm,
        provider=effective_provider,
        force_live=payload.force_live,
        zero_cost_demo=use_zero_cost_demo,
        has_byok=has_byok,
    )
    active_llm.reset_telemetry()

    client_ip = extract_client_ip(request)
    charge_quota = (
        (not active_llm.mock_llm)
        and (not has_byok)
        and (not is_owner)
        and _quota_enabled()
    )
    if charge_quota:
        allowed, reason, _ = quota_tracker.check_and_consume(
            ip=client_ip,
            visitor_id=visitor_id,
            per_visitor_limit=settings.daily_live_limit_per_visitor,
            global_limit=settings.daily_global_live_limit,
        )
        if not allowed:
            raise HTTPException(status_code=429, detail=reason)

    document = await asyncio.to_thread(_get_or_extract_document, entry)
    retriever = DocumentRetriever(document, full_doc_page_limit=5)

    try:
        decomposed_claims = await active_llm.decompose_claims(
            summary_clean,
            max_claims=settings.max_claims,
        )
        proposals, omission_proposals = await asyncio.gather(
            active_llm.verify_claims(
                claims=decomposed_claims,
                document=document,
                retriever=retriever,
            ),
            active_llm.detect_omissions(
                summary_text=summary_clean,
                document=document,
                retriever=retriever,
                max_omissions=5,
                lens=active_lens,
            ),
        )
    except LLMConfigurationError as exc:
        if charge_quota:
            quota_tracker.refund(client_ip, visitor_id)
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except LLMClientError as exc:
        if charge_quota:
            quota_tracker.refund(client_ip, visitor_id)
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    new_audit_id = str(uuid.uuid4())
    inference_meta = active_llm.build_inference_metadata(
        total_elapsed_ms=(time.perf_counter() - reaudit_t0) * 1000.0
    )
    response = build_audit_response(
        audit_id=new_audit_id,
        document=document,
        proposals=proposals,
        omission_proposals=omission_proposals,
        summary_text=summary_clean,
        generated_summary=False,
        model_used=active_llm.active_model_label,
        lens=active_lens,
        inference=inference_meta,
    )
    response.source_page_range = entry.response.source_page_range
    response.original_page_count = entry.response.original_page_count
    new_entry = audit_cache.put(
        audit_id=new_audit_id,
        pdf_bytes=entry.pdf_bytes,
        response=response,
        was_zero_cost_demo=use_zero_cost_demo,
        document=document,
        source_kind=entry.source_kind,
        sample_id=entry.sample_id,
        is_reaudit=True,
        preferred_provider=resolved_provider or entry.preferred_provider,
    )
    await audit_cache.persist_entry(new_entry, include_pdf=True)
    await visitor_stats.record_audit_completion(
        visitor_id=visitor_id,
        mode=inference_meta.mode,
        provider=inference_meta.provider,
        is_reaudit=True,
        enabled=_visitor_counter_enabled(),
    )
    return response


@app.post("/api/audit/{audit_id}/ask", response_model=AskDocumentResponse)
async def ask_cached_document(
    audit_id: str,
    payload: AskDocumentRequest,
    request: Request,
    http_response: Response,
    x_llm_api_key: Optional[str] = Header(default=None, alias="X-LLM-API-Key"),
    x_owner_code: Optional[str] = Header(default=None, alias="X-Owner-Code"),
    x_access_code: Optional[str] = Header(default=None, alias="X-Access-Code"),
    llm: LLMClient = Depends(get_llm_client),
) -> AskDocumentResponse:
    """Answer a document question with deterministically verified, highlightable PDF citations."""
    ask_t0 = time.perf_counter()
    visitor_id, is_new_cookie = _resolve_visitor_cookie(request)
    if is_new_cookie:
        _attach_visitor_cookie(http_response, visitor_id, request)

    is_owner = _is_owner_request(x_owner_code, x_access_code)
    _enforce_heavy_rate_limit(request, is_owner)

    entry = await audit_cache.get_shared(audit_id)
    if entry is None:
        raise HTTPException(
            status_code=404,
            detail="Audit session not found or expired from the shared cache. Please re-run the audit.",
        )

    question = payload.question.strip()
    if len(question) < 2:
        raise HTTPException(status_code=400, detail="Please enter a question.")

    has_byok = bool((x_llm_api_key or "").strip())
    effective_provider = (payload.provider or "").strip() or entry.preferred_provider
    use_zero_cost_demo = (
        entry.was_zero_cost_demo
        and not has_byok
        and not payload.force_live
        and not bool((payload.provider or "").strip())
    )
    active_llm, _ = _resolve_request_llm(
        llm,
        provider=effective_provider,
        force_live=payload.force_live,
        zero_cost_demo=use_zero_cost_demo,
        has_byok=has_byok,
    )
    active_llm.reset_telemetry()

    client_ip = extract_client_ip(request)
    charge_ask_quota = (
        (not active_llm.mock_llm)
        and (not has_byok)
        and (not is_owner)
        and _ask_quota_enabled()
    )
    if charge_ask_quota:
        allowed, reason, _ = ask_quota_tracker.check_and_consume(
            ip=client_ip,
            visitor_id=visitor_id,
            per_visitor_limit=settings.daily_ask_limit_per_visitor,
            global_limit=settings.daily_global_ask_limit,
            action_label="live AI document questions",
        )
        if not allowed:
            raise HTTPException(status_code=429, detail=reason)

    document = await asyncio.to_thread(_get_or_extract_document, entry)
    retriever = DocumentRetriever(document, full_doc_page_limit=5)

    try:
        answer_text, found_flag, raw_citations = await active_llm.answer_document_question(
            question=question,
            document=document,
            retriever=retriever,
        )
    except LLMConfigurationError as exc:
        if charge_ask_quota:
            ask_quota_tracker.refund(client_ip, visitor_id)
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except LLMClientError as exc:
        if charge_ask_quota:
            ask_quota_tracker.refund(client_ip, visitor_id)
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    verified_citations: list[AskCitation] = []
    unverified_dropped = 0
    seen_keys: set[tuple[int, str]] = set()

    for raw in raw_citations:
        quote = str(raw.get("evidence_quote") or "").strip()
        raw_page = raw.get("page_number")
        anchor = verify_quote_against_document(
            quote=quote,
            claimed_page=raw_page if isinstance(raw_page, int) else None,
            document=document,
        )
        if not anchor.verified or anchor.matched_page is None or not anchor.matched_text:
            unverified_dropped += 1
            continue
        dedupe_key = (anchor.matched_page, anchor.matched_text[:60].lower())
        if dedupe_key in seen_keys:
            continue
        seen_keys.add(dedupe_key)

        cid = f"q{len(entry.ask_citations_by_id) + 1}"
        cite = AskCitation(
            id=cid,
            page_number=anchor.matched_page,
            evidence_quote=anchor.matched_text,
            match_confidence=round(anchor.match_confidence, 3),
            reanchored_from_page=(anchor.original_page if anchor.reanchored else None),
            highlight_image_url=f"/api/audit/{audit_id}/page/{anchor.matched_page}?citation_id={cid}",
            source_snippet=anchor.source_snippet,
        )
        entry.ask_citations_by_id[cid] = cite
        verified_citations.append(cite)

    if verified_citations:
        await audit_cache.persist_entry(entry)

    inference_meta = active_llm.build_inference_metadata(
        total_elapsed_ms=(time.perf_counter() - ask_t0) * 1000.0
    )
    return AskDocumentResponse(
        audit_id=audit_id,
        question=question,
        answer=answer_text,
        found_in_document=found_flag and (bool(verified_citations) or not raw_citations),
        citations=verified_citations,
        unverified_dropped=unverified_dropped,
        mode="deterministic" if active_llm.mock_llm else "live",
        inference=inference_meta,
    )


_SAMPLE_BATTLE_GROUNDED_LEASE_SUMMARY = (
    "Monthly rent at Cedar Grove Student Residences is $1,350, due on the 1st of each month "
    "for a 12-month term starting August 15, 2026. "
    "The $1,350 security deposit is returned within 30 days after move-out. "
    "Water and trash collection are included, while tenants pay separately for electricity and internet. "
    "Starting on the 4th day, tenants incur a $75 initial late fee plus $15 per day up to a $225 monthly cap. "
    "Returned electronic payments carry an additional $35 NSF fee. "
    "Subletting requires landlord consent, 60 days advance written notice, and a $250 transfer fee. "
    "Early lease termination carries a buyout equal to 2 months' rent ($2,700) with 60 days notice. "
    "Pets require prior approval, a $300 non-refundable fee, and $35/month pet rent, and lost key fob replacement is $65."
)


def _decide_battle_winner(
    label_a: str,
    audit_a: AuditResponse,
    label_b: str,
    audit_b: AuditResponse,
) -> tuple[str, int, str]:
    gap = abs(audit_a.trust_score - audit_b.trust_score)
    if audit_a.trust_score > audit_b.trust_score:
        return (
            "A",
            gap,
            f"{label_a} scored {gap} points higher ({audit_a.trust_score} vs. {audit_b.trust_score}) with {audit_a.counts.contradicted} contradiction(s) and {len(audit_a.omissions)} omitted risk(s).",
        )
    if audit_b.trust_score > audit_a.trust_score:
        return (
            "B",
            gap,
            f"{label_b} scored {gap} points higher ({audit_b.trust_score} vs. {audit_a.trust_score}) with {audit_b.counts.contradicted} contradiction(s) and {len(audit_b.omissions)} omitted risk(s).",
        )
    om_a, om_b = len(audit_a.omissions), len(audit_b.omissions)
    if om_a < om_b:
        return (
            "A",
            0,
            f"Tied on Trust Score ({audit_a.trust_score}/100); {label_a} missed fewer material risks ({om_a} vs. {om_b}).",
        )
    if om_b < om_a:
        return (
            "B",
            0,
            f"Tied on Trust Score ({audit_b.trust_score}/100); {label_b} missed fewer material risks ({om_b} vs. {om_a}).",
        )
    if audit_a.counts.contradicted < audit_b.counts.contradicted:
        return (
            "A",
            0,
            f"Tied on Trust Score ({audit_a.trust_score}/100); {label_a} had fewer contradictions ({audit_a.counts.contradicted} vs. {audit_b.counts.contradicted}).",
        )
    if audit_b.counts.contradicted < audit_a.counts.contradicted:
        return (
            "B",
            0,
            f"Tied on Trust Score ({audit_b.trust_score}/100); {label_b} had fewer contradictions ({audit_b.counts.contradicted} vs. {audit_a.counts.contradicted}).",
        )
    return (
        "TIE",
        0,
        f"Exact tie at Trust Score {audit_a.trust_score}/100 with {om_a} omitted risk(s) each.",
    )


async def _audit_single_summary(
    *,
    llm_client: LLMClient,
    document: ExtractedDocument,
    retriever: DocumentRetriever,
    summary_text: str,
    lens: str,
    audit_id: str,
    pdf_bytes: bytes,
    was_zero_cost_demo: bool,
    source_kind: str,
    sample_id: Optional[str],
    applied_page_range: Optional[str],
    original_page_count: Optional[int],
    preferred_provider: Optional[str] = None,
) -> AuditResponse:
    t0 = time.perf_counter()
    isolated_llm = _clone_llm_client(llm_client)
    isolated_llm.reset_telemetry()
    decomposed = await isolated_llm.decompose_claims(
        summary_text, max_claims=settings.max_claims
    )
    proposals, omission_proposals = await asyncio.gather(
        isolated_llm.verify_claims(
            claims=decomposed,
            document=document,
            retriever=retriever,
        ),
        isolated_llm.detect_omissions(
            summary_text=summary_text,
            document=document,
            retriever=retriever,
            max_omissions=5,
            lens=lens,
        ),
    )
    inference_meta = isolated_llm.build_inference_metadata(
        total_elapsed_ms=(time.perf_counter() - t0) * 1000.0
    )
    res = build_audit_response(
        audit_id=audit_id,
        document=document,
        proposals=proposals,
        omission_proposals=omission_proposals,
        summary_text=summary_text,
        generated_summary=False,
        model_used=isolated_llm.active_model_label,
        lens=lens,
        inference=inference_meta,
    )
    res.source_page_range = applied_page_range
    res.original_page_count = original_page_count
    entry = audit_cache.put(
        audit_id=audit_id,
        pdf_bytes=pdf_bytes,
        response=res,
        was_zero_cost_demo=was_zero_cost_demo,
        document=document,
        source_kind=source_kind,
        sample_id=sample_id,
        preferred_provider=preferred_provider,
    )
    await audit_cache.persist_entry(entry, include_pdf=True)
    return res


@app.post("/api/battle", response_model=SummaryBattleResponse)
async def battle_two_summaries(
    request: Request,
    http_response: Response,
    file: Optional[UploadFile] = File(default=None),
    files: Optional[list[UploadFile]] = File(default=None),
    sample_id: Optional[str] = Form(default=None),
    source_url: Optional[str] = Form(default=None),
    source_text: Optional[str] = Form(default=None),
    source_title: Optional[str] = Form(default=None),
    page_range: Optional[str] = Form(default=None),
    label_a: str = Form(default="Model A"),
    summary_a: Optional[str] = Form(default=None),
    label_b: str = Form(default="Model B"),
    summary_b: Optional[str] = Form(default=None),
    lens: str = Form(default="general"),
    sample_battle: bool = Form(default=False),
    provider: Optional[str] = Form(default=None),
    force_live: bool = Form(default=False),
    x_llm_api_key: Optional[str] = Header(default=None, alias="X-LLM-API-Key"),
    x_owner_code: Optional[str] = Header(default=None, alias="X-Owner-Code"),
    x_access_code: Optional[str] = Header(default=None, alias="X-Access-Code"),
    llm: LLMClient = Depends(get_llm_client),
) -> SummaryBattleResponse:
    """Head-to-head battle: verify two AI summaries against the exact same source document."""
    visitor_id, is_new_cookie = _resolve_visitor_cookie(request)
    if is_new_cookie:
        _attach_visitor_cookie(http_response, visitor_id, request)

    active_lens = AuditLens.coerce(lens).value
    has_byok = bool((x_llm_api_key or "").strip())
    is_owner = _is_owner_request(x_owner_code, x_access_code)
    _enforce_heavy_rate_limit(request, is_owner)

    use_sample_demo = bool(
        sample_battle
        and file is None
        and not files
        and not (source_url or "").strip()
        and not (source_text or "").strip()
    )
    zero_cost_demo = (
        use_sample_demo
        and settings.demo_samples_use_mock
        and not settings.mock_llm
        and bool(settings.llm_api_key.strip() or settings.nebius_api_key.strip())
        and not has_byok
        and not force_live
        and not bool((provider or "").strip())
    )
    active_llm, resolved_provider = _resolve_request_llm(
        llm,
        provider=provider,
        force_live=force_live,
        zero_cost_demo=zero_cost_demo,
        has_byok=has_byok,
    )
    active_llm.reset_telemetry()
    client_ip = extract_client_ip(request)
    charge_quota = (
        (not active_llm.mock_llm)
        and (not has_byok)
        and (not is_owner)
        and _quota_enabled()
    )
    if charge_quota:
        available, reason, _ = quota_tracker.check_available(
            ip=client_ip,
            visitor_id=visitor_id,
            per_visitor_limit=settings.daily_live_limit_per_visitor,
            global_limit=settings.daily_global_live_limit,
        )
        if not available:
            raise HTTPException(status_code=429, detail=reason)

    if use_sample_demo:
        meta, pdf_bytes = load_sample_pack("student_lease")
        fallback_title: Optional[str] = meta.document_title
        source_is_photo = False
        clean_label_a = (label_a or "").strip() if label_a != "Model A" else "Loose AI (Unverified)"
        clean_label_b = (label_b or "").strip() if label_b != "Model B" else "Strict AI (Grounded)"
        clean_sum_a = meta.summary_text
        clean_sum_b = _SAMPLE_BATTLE_GROUNDED_LEASE_SUMMARY
        active_lens = "legal"
        source_kind, resolved_sample_id = "sample", "student_lease"
    else:
        clean_sum_a = (summary_a or "").strip()
        clean_sum_b = (summary_b or "").strip()
        if len(clean_sum_a) < 10 or len(clean_sum_b) < 10:
            raise HTTPException(
                status_code=400,
                detail="Provide both 'summary_a' and 'summary_b' (at least 10 characters each), or set 'sample_battle=true'.",
            )
        if len(clean_sum_a) > MAX_SUMMARY_CHARS or len(clean_sum_b) > MAX_SUMMARY_CHARS:
            raise HTTPException(
                status_code=400,
                detail=f"Each battle summary must be at most {MAX_SUMMARY_CHARS:,} characters.",
            )
        clean_label_a = (label_a or "Model A").strip()[:48] or "Model A"
        clean_label_b = (label_b or "Model B").strip()[:48] or "Model B"
        pdf_bytes, fallback_title, _, source_is_photo = await _resolve_audit_inputs(
            file=file,
            files=files,
            sample_id=sample_id,
            summary_text=clean_sum_a,
            auto_generate_summary=False,
            source_url=source_url,
            source_text=source_text,
            source_title=source_title,
        )
        source_kind, resolved_sample_id = _infer_source_kind(
            file=file,
            files=files,
            source_url=source_url,
            sample_id=sample_id,
            source_is_photo=source_is_photo,
            source_text=source_text,
        )

    try:
        pdf_bytes, original_page_count, applied_page_range = await asyncio.to_thread(
            slice_pdf_pages,
            pdf_bytes,
            page_range,
            settings.max_pages,
            settings.max_file_bytes,
        )
        document = await asyncio.to_thread(
            extract_pdf,
            pdf_bytes,
            fallback_title,
            settings.max_file_bytes,
            settings.max_pages,
        )
    except PDFValidationError as exc:
        msg = str(exc)
        status_code = 413 if "maximum allowed size" in msg.lower() else 400
        raise HTTPException(status_code=status_code, detail=msg) from exc

    if charge_quota:
        allowed, reason, _ = quota_tracker.check_and_consume(
            ip=client_ip,
            visitor_id=visitor_id,
            per_visitor_limit=settings.daily_live_limit_per_visitor,
            global_limit=settings.daily_global_live_limit,
        )
        if not allowed:
            raise HTTPException(status_code=429, detail=reason)

    try:
        document, _ = await active_llm.enhance_document_with_vision_ocr(
            document=document,
            pdf_bytes=pdf_bytes,
            force_image_pages=source_is_photo,
        )
        retriever = DocumentRetriever(document, full_doc_page_limit=5)
        audit_a, audit_b = await asyncio.gather(
            _audit_single_summary(
                llm_client=active_llm,
                document=document,
                retriever=retriever,
                summary_text=clean_sum_a,
                lens=active_lens,
                audit_id=str(uuid.uuid4()),
                pdf_bytes=pdf_bytes,
                was_zero_cost_demo=zero_cost_demo,
                source_kind=source_kind,
                sample_id=resolved_sample_id,
                applied_page_range=applied_page_range,
                original_page_count=original_page_count,
                preferred_provider=resolved_provider,
            ),
            _audit_single_summary(
                llm_client=active_llm,
                document=document,
                retriever=retriever,
                summary_text=clean_sum_b,
                lens=active_lens,
                audit_id=str(uuid.uuid4()),
                pdf_bytes=pdf_bytes,
                was_zero_cost_demo=zero_cost_demo,
                source_kind=source_kind,
                sample_id=resolved_sample_id,
                applied_page_range=applied_page_range,
                original_page_count=original_page_count,
                preferred_provider=resolved_provider,
            ),
        )
    except LLMConfigurationError as exc:
        if charge_quota:
            quota_tracker.refund(client_ip, visitor_id)
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except LLMClientError as exc:
        if charge_quota:
            quota_tracker.refund(client_ip, visitor_id)
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    battle_inf = audit_a.inference or audit_b.inference
    if battle_inf is not None:
        await visitor_stats.record_audit_completion(
            visitor_id=visitor_id,
            mode=battle_inf.mode,
            provider=battle_inf.provider,
            is_reaudit=False,
            enabled=_visitor_counter_enabled(),
        )

    winner, score_gap, verdict_reason = _decide_battle_winner(
        clean_label_a, audit_a, clean_label_b, audit_b
    )
    return SummaryBattleResponse(
        battle_id=str(uuid.uuid4()),
        document_title=document.title,
        page_count=document.page_count,
        source_page_range=applied_page_range,
        original_page_count=original_page_count,
        lens=active_lens,
        winner=winner,
        score_gap=score_gap,
        verdict_reason=verdict_reason,
        entry_a=SummaryBattleEntry(label=clean_label_a, audit=audit_a),
        entry_b=SummaryBattleEntry(label=clean_label_b, audit=audit_b),
    )


@app.post("/api/compare", response_model=DocumentCompareResponse)
async def compare_two_documents(
    request: Request,
    http_response: Response,
    file_v1: Optional[UploadFile] = File(default=None),
    file_v2: Optional[UploadFile] = File(default=None),
    text_v1: Optional[str] = Form(default=None),
    text_v2: Optional[str] = Form(default=None),
    url_v1: Optional[str] = Form(default=None),
    url_v2: Optional[str] = Form(default=None),
    title_v1: Optional[str] = Form(default=None),
    title_v2: Optional[str] = Form(default=None),
    v1_page_range: Optional[str] = Form(default=None),
    v2_page_range: Optional[str] = Form(default=None),
    sample_compare: bool = Form(default=False),
    provider: Optional[str] = Form(default=None),
    force_live: bool = Form(default=False),
    x_llm_api_key: Optional[str] = Header(default=None, alias="X-LLM-API-Key"),
    x_owner_code: Optional[str] = Header(default=None, alias="X-Owner-Code"),
    x_access_code: Optional[str] = Header(default=None, alias="X-Access-Code"),
    llm: LLMClient = Depends(get_llm_client),
) -> DocumentCompareResponse:
    """Compare two document versions (v1 vs v2) and deterministically verify quotes on both sides."""
    compare_t0 = time.perf_counter()
    visitor_id, is_new_cookie = _resolve_visitor_cookie(request)
    if is_new_cookie:
        _attach_visitor_cookie(http_response, visitor_id, request)

    has_byok = bool((x_llm_api_key or "").strip())
    is_owner = _is_owner_request(x_owner_code, x_access_code)
    _enforce_heavy_rate_limit(request, is_owner)
    has_text_pair = bool((text_v1 or "").strip() and (text_v2 or "").strip())
    has_url_pair = bool((url_v1 or "").strip() and (url_v2 or "").strip())
    use_sample_demo = bool(
        sample_compare
        and file_v1 is None
        and file_v2 is None
        and not has_text_pair
        and not has_url_pair
    )
    zero_cost_demo = (
        use_sample_demo
        and settings.demo_samples_use_mock
        and not settings.mock_llm
        and bool(settings.llm_api_key.strip() or settings.nebius_api_key.strip())
        and not has_byok
        and not force_live
        and not bool((provider or "").strip())
    )
    active_llm, _ = _resolve_request_llm(
        llm,
        provider=provider,
        force_live=force_live,
        zero_cost_demo=zero_cost_demo,
        has_byok=has_byok,
    )
    active_llm.reset_telemetry()
    client_ip = extract_client_ip(request)
    charge_quota = (
        (not active_llm.mock_llm)
        and (not has_byok)
        and (not is_owner)
        and _quota_enabled()
    )
    if charge_quota:
        available, reason, _ = quota_tracker.check_available(
            ip=client_ip,
            visitor_id=visitor_id,
            per_visitor_limit=settings.daily_live_limit_per_visitor,
            global_limit=settings.daily_global_live_limit,
        )
        if not available:
            raise HTTPException(status_code=429, detail=reason)

    if use_sample_demo:
        sample_meta, v1_bytes = load_sample_pack("student_lease")
        v1_title: Optional[str] = sample_meta.document_title
        v1_is_photo = False
        v2_bytes = await asyncio.to_thread(build_sample_lease_v2_pdf)
        v2_title: Optional[str] = "Cedar Grove Student Residences — 2027 Renewal Lease (v2)"
        v2_is_photo = False
    elif file_v1 is not None and file_v2 is not None:
        v1_bytes, v1_title, v1_is_photo = await _single_upload_to_pdf(file_v1, label="v1")
        v2_bytes, v2_title, v2_is_photo = await _single_upload_to_pdf(file_v2, label="v2")
    elif has_url_pair:
        if settings.offline_privacy_mode or settings.disable_url_fetch:
            raise HTTPException(
                status_code=403,
                detail="Outbound URL fetching is disabled in Local Privacy / Offline mode.",
            )
        try:
            v1_bytes, v1_title = await fetch_url_as_pdf_bytes(
                (url_v1 or "").strip(), max_pdf_bytes=settings.max_file_bytes
            )
            v2_bytes, v2_title = await fetch_url_as_pdf_bytes(
                (url_v2 or "").strip(), max_pdf_bytes=settings.max_file_bytes
            )
        except PDFValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        v1_is_photo = False
        v2_is_photo = False
    elif has_text_pair:
        try:
            v1_bytes, v1_title = await asyncio.to_thread(
                plain_text_to_pdf_bytes,
                (text_v1 or "").strip(),
                (title_v1 or "Document v1").strip(),
                settings.max_pages,
            )
            v2_bytes, v2_title = await asyncio.to_thread(
                plain_text_to_pdf_bytes,
                (text_v2 or "").strip(),
                (title_v2 or "Document v2").strip(),
                settings.max_pages,
            )
        except PDFValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        v1_is_photo = False
        v2_is_photo = False
    else:
        raise HTTPException(
            status_code=400,
            detail=(
                "Provide both 'file_v1' & 'file_v2', 'text_v1' & 'text_v2', "
                "'url_v1' & 'url_v2', or set 'sample_compare=true'."
            ),
        )

    try:
        if not use_sample_demo:
            v1_bytes, _, _ = await asyncio.to_thread(
                slice_pdf_pages, v1_bytes, v1_page_range, settings.max_pages, settings.max_file_bytes
            )
            v2_bytes, _, _ = await asyncio.to_thread(
                slice_pdf_pages, v2_bytes, v2_page_range, settings.max_pages, settings.max_file_bytes
            )
        doc_v1 = await asyncio.to_thread(
            extract_pdf, v1_bytes, v1_title, settings.max_file_bytes, settings.max_pages
        )
        doc_v2 = await asyncio.to_thread(
            extract_pdf, v2_bytes, v2_title, settings.max_file_bytes, settings.max_pages
        )
    except PDFValidationError as exc:
        msg = str(exc)
        status_code = 413 if "maximum allowed size" in msg.lower() else 400
        raise HTTPException(status_code=status_code, detail=msg) from exc

    if charge_quota:
        allowed, reason, _ = quota_tracker.check_and_consume(
            ip=client_ip,
            visitor_id=visitor_id,
            per_visitor_limit=settings.daily_live_limit_per_visitor,
            global_limit=settings.daily_global_live_limit,
        )
        if not allowed:
            raise HTTPException(status_code=429, detail=reason)

    try:
        if v1_is_photo:
            doc_v1, _ = await active_llm.enhance_document_with_vision_ocr(doc_v1, v1_bytes, force_image_pages=True)
        if v2_is_photo:
            doc_v2, _ = await active_llm.enhance_document_with_vision_ocr(doc_v2, v2_bytes, force_image_pages=True)
        summary_text, raw_changes = await active_llm.compare_documents(doc_v1, doc_v2)
    except LLMConfigurationError as exc:
        if charge_quota:
            quota_tracker.refund(client_ip, visitor_id)
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except LLMClientError as exc:
        if charge_quota:
            quota_tracker.refund(client_ip, visitor_id)
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    compare_id = str(uuid.uuid4())
    verified_changes: list[DocumentDiffChange] = []
    for idx, item in enumerate(raw_changes, start=1):
        cid = str(item.get("id") or f"d{idx}")
        a1 = verify_quote_against_document(item.get("v1_quote"), item.get("v1_page"), doc_v1)
        a2 = verify_quote_against_document(item.get("v2_quote"), item.get("v2_page"), doc_v2)

        v1_page = a1.matched_page if a1.verified else item.get("v1_page")
        v2_page = a2.matched_page if a2.verified else item.get("v2_page")
        v1_quote = a1.matched_text if a1.verified else item.get("v1_quote")
        v2_quote = a2.matched_text if a2.verified else item.get("v2_quote")

        sev = item.get("severity")
        if not isinstance(sev, OmissionSeverity):
            sev = OmissionSeverity.coerce(str(sev) if sev else None)

        verified_changes.append(
            DocumentDiffChange(
                id=cid,
                title=str(item.get("title") or f"Change {idx}"),
                change_type=str(item.get("change_type") or "modified"),
                severity=sev,
                v1_value=item.get("v1_value"),
                v2_value=item.get("v2_value"),
                v1_page=v1_page,
                v2_page=v2_page,
                v1_quote=v1_quote,
                v2_quote=v2_quote,
                v1_verified=a1.verified,
                v2_verified=a2.verified,
                v1_highlight_url=(
                    f"/api/compare/{compare_id}/v1/page/{a1.matched_page}?change_id={cid}"
                    if a1.verified and a1.matched_page
                    else None
                ),
                v2_highlight_url=(
                    f"/api/compare/{compare_id}/v2/page/{a2.matched_page}?change_id={cid}"
                    if a2.verified and a2.matched_page
                    else None
                ),
                impact=str(item.get("impact") or ""),
            )
        )

    inference_meta = active_llm.build_inference_metadata(
        total_elapsed_ms=(time.perf_counter() - compare_t0) * 1000.0
    )
    response = DocumentCompareResponse(
        compare_id=compare_id,
        v1_title=doc_v1.title,
        v2_title=doc_v2.title,
        v1_page_count=doc_v1.page_count,
        v2_page_count=doc_v2.page_count,
        summary=summary_text,
        high_risk_count=sum(1 for c in verified_changes if c.severity == OmissionSeverity.HIGH),
        numeric_change_count=sum(1 for c in verified_changes if c.change_type == "numeric_change"),
        added_count=sum(1 for c in verified_changes if c.change_type == "added"),
        removed_count=sum(1 for c in verified_changes if c.change_type == "removed"),
        modified_count=sum(1 for c in verified_changes if c.change_type == "modified"),
        changes=verified_changes,
        model_used=active_llm.active_model_label,
        inference=inference_meta,
    )
    compare_cache.put(compare_id, v1_bytes, v2_bytes, response)
    await visitor_stats.record_audit_completion(
        visitor_id=visitor_id,
        mode=inference_meta.mode,
        provider=inference_meta.provider,
        is_reaudit=False,
        enabled=_visitor_counter_enabled(),
    )
    return response


@app.get("/api/compare/{compare_id}/export/pdf")
async def export_compare_diff_pdf(compare_id: str) -> Response:
    """Export a clean PDF Version Diff report for a cached v1 vs v2 comparison."""
    entry = compare_cache.get(compare_id)
    if entry is None:
        raise HTTPException(
            status_code=404,
            detail="Comparison session not found or expired from cache. Please compare again.",
        )
    try:
        pdf_bytes = await asyncio.to_thread(export_compare_pdf, entry.response)
    except Exception as exc:
        logger.exception("Failed to generate comparison PDF report for %s.", compare_id)
        raise HTTPException(
            status_code=500, detail="Failed to generate comparison PDF report. Please retry."
        ) from exc

    slug = _safe_filename_slug(
        f"{entry.response.v1_title}-vs-{entry.response.v2_title}",
        fallback="claimaudit-diff",
    )
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{slug}-diff.pdf"',
            "Cache-Control": "private, max-age=300",
        },
    )


@app.get("/api/compare/{compare_id}/{side}/page/{page_num}")
async def get_compare_highlighted_page(
    compare_id: str,
    side: str,
    page_num: int,
    change_id: Optional[str] = Query(default=None),
) -> Response:
    """Render a highlighted 150 DPI page PNG for either v1 (Original) or v2 (Revised)."""
    side_clean = side.strip().lower()
    if side_clean not in {"v1", "v2"}:
        raise HTTPException(status_code=400, detail="Side must be 'v1' or 'v2'.")
    entry = compare_cache.get(compare_id)
    if entry is None:
        raise HTTPException(
            status_code=404,
            detail="Comparison session not found or expired from cache. Please compare again.",
        )

    pdf_bytes = entry.v1_pdf_bytes if side_clean == "v1" else entry.v2_pdf_bytes
    max_pages = entry.response.v1_page_count if side_clean == "v1" else entry.response.v2_page_count
    if page_num < 1 or page_num > max_pages:
        raise HTTPException(
            status_code=400,
            detail=f"Page {page_num} is out of range (1..{max_pages}).",
        )

    cid = (change_id or "").strip() or None
    quote: Optional[str] = None
    color_tag: Optional[str] = None
    if cid is not None:
        change = entry.changes_by_id.get(cid)
        if change is None:
            raise HTTPException(status_code=404, detail=f"Change '{cid}' not found.")
        if side_clean == "v1" and change.v1_verified and change.v1_quote and change.v1_page == page_num:
            quote = change.v1_quote
            color_tag = "DIFF_V1"
        elif side_clean == "v2" and change.v2_verified and change.v2_quote and change.v2_page == page_num:
            quote = change.v2_quote
            color_tag = "DIFF_V2"

    cache_key = (side_clean, page_num, cid if quote else None)
    rendered = entry.rendered_pages.get(cache_key)
    if rendered is None:
        try:
            rendered = render_highlighted_page(
                pdf_bytes=pdf_bytes,
                page_number=page_num,
                quote=quote,
                verdict=color_tag,
                dpi=settings.render_dpi,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        compare_cache.cache_rendered_page(entry, cache_key, rendered)

    return Response(
        content=rendered.png_bytes,
        media_type="image/png",
        headers={
            "X-Highlight-Applied": str(rendered.highlight_applied).lower(),
            "X-Highlight-Method": rendered.highlight_method,
            "X-Highlight-Rects": str(rendered.highlight_rect_count),
            "Cache-Control": "private, max-age=600",
        },
    )


@app.get("/api/audit/{audit_id}/page/{page_num}")
async def get_highlighted_page(
    audit_id: str,
    page_num: int,
    claim_id: Optional[str] = Query(default=None),
    omission_id: Optional[str] = Query(default=None),
    citation_id: Optional[str] = Query(default=None),
) -> Response:
    """Render a 1-indexed PDF page PNG with color-coded PyMuPDF highlight annotations."""
    entry = await audit_cache.get_shared(audit_id)
    if entry is None:
        raise HTTPException(
            status_code=404,
            detail="Audit session not found or expired from the shared cache. Please re-run the audit.",
        )

    if page_num < 1 or page_num > entry.response.page_count:
        raise HTTPException(
            status_code=400,
            detail=f"Page {page_num} is out of range (1..{entry.response.page_count}).",
        )

    claim_id_clean = (claim_id or "").strip() or None
    omission_id_clean = (omission_id or "").strip() or None
    citation_id_clean = (citation_id or "").strip() or None
    quote_to_highlight: Optional[str] = None
    verdict_for_color: Optional[object] = None
    highlight_cache_tag: Optional[str] = None

    if citation_id_clean is not None:
        cite = entry.ask_citations_by_id.get(citation_id_clean)
        if cite is None:
            raise HTTPException(
                status_code=404,
                detail=f"Citation '{citation_id_clean}' was not found in audit '{audit_id}'.",
            )
        if cite.page_number == page_num:
            quote_to_highlight = cite.evidence_quote
            verdict_for_color = "ASK"
            highlight_cache_tag = f"citation:{citation_id_clean}"
    elif omission_id_clean is not None:
        omission = entry.omissions_by_id.get(omission_id_clean)
        if omission is None:
            raise HTTPException(
                status_code=404,
                detail=f"Omission '{omission_id_clean}' was not found in audit '{audit_id}'.",
            )
        if omission.citation_verified and omission.page_number == page_num:
            quote_to_highlight = omission.evidence_quote
            verdict_for_color = "OMISSION"
            highlight_cache_tag = f"omission:{omission_id_clean}"
    elif claim_id_clean is not None:
        claim = entry.claims_by_id.get(claim_id_clean)
        if claim is None:
            raise HTTPException(
                status_code=404,
                detail=f"Claim '{claim_id_clean}' was not found in audit '{audit_id}'.",
            )
        if (
            claim.citation_verified
            and claim.evidence_quote
            and claim.page_number == page_num
        ):
            quote_to_highlight = claim.evidence_quote
            verdict_for_color = claim.verdict
            highlight_cache_tag = f"claim:{claim_id_clean}"

    cache_key = (page_num, highlight_cache_tag)
    rendered = entry.rendered_pages.get(cache_key)
    if rendered is None:
        try:
            rendered = render_highlighted_page(
                pdf_bytes=entry.pdf_bytes,
                page_number=page_num,
                quote=quote_to_highlight,
                verdict=verdict_for_color,  # type: ignore[arg-type]
                dpi=settings.render_dpi,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        audit_cache.cache_rendered_page(entry, cache_key, rendered)

    return Response(
        content=rendered.png_bytes,
        media_type="image/png",
        headers={
            "X-Highlight-Applied": str(rendered.highlight_applied).lower(),
            "X-Highlight-Method": rendered.highlight_method,
            "X-Highlight-Rects": str(rendered.highlight_rect_count),
            "Cache-Control": "private, max-age=600",
        },
    )


@app.post("/api/audit/{audit_id}/feedback", response_model=FeedbackResponse)
async def submit_audit_feedback(
    audit_id: str,
    payload: FeedbackRequest,
    request: Request,
    http_response: Response,
) -> FeedbackResponse:
    """Record an anonymous, text-free 👍/👎 label for an audited claim or omission.

    No document content, summary text, quotes, filenames, URLs, IP addresses, or free-form
    comments are stored — only fixed enum labels and deterministic verifier signals.
    """
    entry = await audit_cache.get_shared(audit_id)
    if entry is None:
        raise HTTPException(
            status_code=404,
            detail="Audit session not found or expired (sessions are cached for up to 60 minutes).",
        )

    claim: Optional[AuditedClaim] = None
    omission: Optional[VerifiedOmission] = None
    if payload.item_type == FeedbackItemType.CLAIM:
        claim = entry.claims_by_id.get(payload.item_id)
        if claim is None:
            raise HTTPException(status_code=404, detail="Claim ID not found in this audit.")
    else:
        omission = entry.omissions_by_id.get(payload.item_id)
        if omission is None:
            raise HTTPException(status_code=404, detail="Omission ID not found in this audit.")

    visitor_id, is_new_cookie = _resolve_visitor_cookie(request)
    if is_new_cookie:
        _attach_visitor_cookie(http_response, visitor_id, request)
    visitor_key = f"{extract_client_ip(request)}:{visitor_id}"

    record = build_feedback_record(
        payload=payload,
        audit=entry.response,
        audit_ref=feedback_store.audit_ref(audit_id),
        claim=claim,
        omission=omission,
        source_kind=entry.source_kind,
        sample_id=entry.sample_id,
        is_reaudit=entry.is_reaudit,
        demo_mode=entry.was_zero_cost_demo or settings.mock_llm,
    )
    signature = (record["vote"], record["reason"], record["expected_verdict"])

    if feedback_store.is_duplicate(
        visitor_key, audit_id, payload.item_type.value, payload.item_id, signature
    ):
        return FeedbackResponse(accepted=True, duplicate=True, event_id=None)

    if not feedback_store.check_rate_limit(visitor_key):
        raise HTTPException(
            status_code=429,
            detail="Daily anonymous feedback limit reached. Thank you for helping test ClaimAudit!",
        )

    feedback_store.record(record, visitor_key=visitor_key, audit_id=audit_id, signature=signature)
    return FeedbackResponse(accepted=True, duplicate=False, event_id=record["event_id"])


@app.get("/api/feedback/summary")
async def get_feedback_summary(
    x_owner_code: Optional[str] = Header(default=None, alias="X-Owner-Code"),
    x_access_code: Optional[str] = Header(default=None, alias="X-Access-Code"),
) -> dict:
    """Return aggregated anonymous feedback metrics (requires configured owner/access code)."""
    if not _is_owner_request(x_owner_code, x_access_code):
        raise HTTPException(status_code=403, detail="Valid access code required.")
    return summarize_feedback(feedback_store.load_persisted())


@app.get("/api/feedback/export")
async def export_feedback_jsonl(
    x_owner_code: Optional[str] = Header(default=None, alias="X-Owner-Code"),
    x_access_code: Optional[str] = Header(default=None, alias="X-Access-Code"),
) -> Response:
    """Download recorded anonymous, text-free feedback records as JSONL (requires access code)."""
    if not _is_owner_request(x_owner_code, x_access_code):
        raise HTTPException(status_code=403, detail="Valid access code required.")
    rows = feedback_store.load_persisted()
    body = "".join(json.dumps(r, separators=(",", ":"), ensure_ascii=True) + "\n" for r in rows)
    return Response(
        content=body,
        media_type="application/x-ndjson",
        headers={"Content-Disposition": 'attachment; filename="claimaudit-feedback.jsonl"'},
    )


_PRIVACY_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Privacy Policy — ClaimAudit</title>
  <meta name="description" content="ClaimAudit Privacy Policy: zero-login PDF and AI summary verification with short-lived audit-session caching and no permanent document archive." />
  <link rel="canonical" href="https://claimaudit-builder.me/privacy" />
  <style>
    :root { color-scheme: light; }
    body {
      margin: 0;
      background: #f5f5f7;
      color: #1d1d1f;
      font-family: -apple-system, BlinkMacSystemFont, "SF Pro Text", "Inter", system-ui, sans-serif;
      line-height: 1.65;
      -webkit-font-smoothing: antialiased;
    }
    .wrap {
      max-width: 720px;
      margin: 0 auto;
      padding: 48px 24px 72px;
    }
    .card {
      background: #ffffff;
      border-radius: 22px;
      padding: 36px 32px;
      box-shadow: 0 1px 3px rgba(0,0,0,0.04), 0 12px 32px rgba(0,0,0,0.04);
      border: 1px solid rgba(0,0,0,0.06);
    }
    a { color: #0071e3; text-decoration: none; }
    a:hover { text-decoration: underline; }
    .eyebrow {
      font-size: 12px;
      font-weight: 600;
      letter-spacing: 0.06em;
      text-transform: uppercase;
      color: #6e6e73;
      margin: 0 0 8px;
    }
    h1 { font-size: 28px; letter-spacing: -0.02em; margin: 0 0 8px; }
    .updated { font-size: 13px; color: #6e6e73; margin: 0 0 28px; }
    h2 { font-size: 16px; margin: 26px 0 8px; letter-spacing: -0.01em; }
    p, li { font-size: 14.5px; color: #3a3a3c; }
    ul { padding-left: 20px; }
    li { margin-bottom: 6px; }
    .back { display: inline-block; margin-bottom: 18px; font-size: 14px; font-weight: 500; }
  </style>
</head>
<body>
  <div class="wrap">
    <a class="back" href="/">← Back to ClaimAudit</a>
    <div class="card">
      <p class="eyebrow">ClaimAudit Web App &amp; Chrome Extension</p>
      <h1>Privacy Policy</h1>
      <p class="updated">Last updated: December 2026</p>

      <p>
        ClaimAudit is a zero-login document verification tool designed to minimize data collection.
        This policy applies to both the ClaimAudit web application (<code>claimaudit-builder.me</code>) and the
        ClaimAudit Chrome extension.
      </p>

      <h2>1. Zero Accounts &amp; No Permanent Document Archive</h2>
      <ul>
        <li>ClaimAudit does not require user registration, login, names, or email addresses.</li>
        <li>Uploaded PDFs, Word (.docx) files, document photos, fetched webpage text, and submitted summaries are <strong>never</strong> written to a permanent database or disk archive. When shared session caching is configured, audit PDFs, extracted document data, and audit results are temporarily stored in an access-controlled Upstash Redis cache so follow-up requests can reach the same session across service restarts and instances.</li>
        <li>Shared audit sessions expire within 60 minutes and may be evicted sooner when the bounded cache reaches its size or byte limit. If shared caching is not configured or offline privacy mode is enabled, sessions remain in server RAM and are lost on process restart. A Redis outage may temporarily interrupt new audits or follow-up requests. Comparison sessions are held in server RAM and expire within 60 minutes.</li>
      </ul>

      <h2>2. Local Browser Storage</h2>
      <ul>
        <li>Your recent audit summary history (web app) and optional personal settings in the Chrome extension (such as an access code or optional BYOK API key) are stored strictly in your own browser (<code>localStorage</code> or <code>chrome.storage.local</code>). You can clear them at any time.</li>
        <li>A random anonymous <code>HttpOnly</code> cookie (<code>claimaudit_vid</code>) is used alongside request IP to enforce fair daily free-tier audit quotas and compute aggregate, de-duplicated footer visitor counts (using truncated one-way keyed hashes / HyperLogLog sketches; raw IPs and raw cookies are never persisted). It is disabled in offline privacy mode and is never used for advertising or cross-site tracking.</li>
      </ul>

      <h2>3. Optional MerryShipmas Participation</h2>
      <p>
        Only if you click <strong>Join Shipmas</strong> in the app footer, ClaimAudit sends a one-time registration
        request to MerryShipmas. The server derives a pseudonymous identifier from your random browser cookie using
        HMAC-SHA-256 and sends the truncated hash, project/channel identifiers, and the MerryShipmas ingest key
        (in an HTTPS request header). Your raw cookie, document content, summaries, and audit results are not sent
        by this feature. The identifier is not sent on every audit. No request is made without your opt-in, when
        offline privacy mode is enabled, or when the server feature is disabled or not configured. MerryShipmas handles the received
        information under its own privacy and retention practices; contact MerryShipmas about access or deletion.
      </p>

      <h2>4. Optional Bring-Your-Own-Key (BYOK) Headers</h2>
      <p>
        If you supply your own OpenAI-compatible API key, it is transmitted only in HTTPS request headers (<code>X-LLM-API-Key</code>) for that specific request and is never logged or persisted on ClaimAudit servers.
      </p>

      <h2>5. Third-Party AI Inference Processing</h2>
      <p>
        When running live AI audits, Ask &amp; Verify queries, rewrites, or document comparisons, extracted text snippets (and low-quality scanned page images when Vision OCR is needed) are sent over HTTPS to the configured LLM inference provider (or your chosen BYOK provider) solely to return structured verification results. Built-in sample demos run locally in deterministic mock mode without calling external AI APIs.
      </p>

      <h2>6. Optional Anonymous Feedback Labels (👍 / 👎)</h2>
      <ul>
        <li>When you voluntarily click a thumbs-up or thumbs-down button on a claim or omission card, ClaimAudit records only a strictly text-free feedback label to help calibrate and improve verification accuracy.</li>
        <li>Recorded fields are limited to fixed category codes and numeric verifier signals: vote (<code>up</code>/<code>down</code>), optional preset reason code (e.g., <code>wrong_verdict</code>, <code>wrong_page</code>, <code>numbers_misread</code>, <code>not_omitted</code>), optional expected verdict enum, model label, audit lens, coarse input type (<code>pdf</code>/<code>docx</code>/<code>photo</code>/<code>url</code>/<code>text</code>/<code>sample</code>), page count, OCR flags, match confidence, and a salted one-way session hash that resets on server restart.</li>
        <li>No document text, summary text, claim text, evidence quotes, filenames, URLs, free-form comments, IP addresses, or cookies are ever included in feedback logs.</li>
      </ul>

      <h2>7. Chrome Extension Permissions</h2>
      <ul>
        <li><code>sidePanel</code>: Opens the ClaimAudit workspace alongside the page you are reading.</li>
        <li><code>contextMenus</code>: Adds a right-click action (“Audit selected text with ClaimAudit”) for text you explicitly highlight.</li>
        <li><code>activeTab</code>: Reads the current tab URL only when you explicitly click “Use current page URL” to audit that webpage or online PDF. ClaimAudit does not passively read browsing history or inject tracking scripts.</li>
        <li><code>storage</code>: Saves optional extension preferences (access code, BYOK settings, lens choice) locally in Chrome.</li>
      </ul>

      <h2>8. No Sale of Data &amp; No Ads</h2>
      <p>
        ClaimAudit does not sell or rent user data or use it for advertising. Optional transfers to MerryShipmas
        and configured AI providers are described above.
      </p>

      <h2>9. Contact</h2>
      <p>
        Questions, feedback, or deletion/privacy inquiries? Contact <a href="mailto:charlesdataaws@gmail.com">charlesdataaws@gmail.com</a>.
      </p>
    </div>
  </div>
</body>
</html>
"""


_DEFAULT_ROBOTS_TXT = (
    "User-agent: *\n"
    "Allow: /\n"
    "Disallow: /api/\n"
    "Disallow: /r/\n\n"
    f"Sitemap: {CANONICAL_SITE_URL}/sitemap.xml\n"
)

_DEFAULT_SITEMAP_XML = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
    "  <url>\n"
    f"    <loc>{CANONICAL_SITE_URL}/</loc>\n"
    "    <lastmod>2026-12-07</lastmod>\n"
    "    <changefreq>weekly</changefreq>\n"
    "    <priority>1.0</priority>\n"
    "  </url>\n"
    "  <url>\n"
    f"    <loc>{CANONICAL_SITE_URL}/privacy</loc>\n"
    "    <lastmod>2026-12-07</lastmod>\n"
    "    <changefreq>monthly</changefreq>\n"
    "    <priority>0.3</priority>\n"
    "  </url>\n"
    "</urlset>\n"
)

FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"
FRONTEND_DIST_DIR = FRONTEND_DIR / "dist"
FRONTEND_PUBLIC_DIR = FRONTEND_DIR / "public"
FRONTEND_INDEX_FILE = FRONTEND_DIST_DIR / "index.html"


@app.api_route("/robots.txt", methods=["GET", "HEAD"], include_in_schema=False)
async def robots_txt() -> Response:
    """Serve robots.txt with exact text/plain MIME type (never SPA HTML fallback)."""
    for candidate in (FRONTEND_DIST_DIR / "robots.txt", FRONTEND_PUBLIC_DIR / "robots.txt"):
        if candidate.is_file():
            return FileResponse(
                str(candidate),
                media_type="text/plain; charset=utf-8",
                headers={"Cache-Control": "public, max-age=3600"},
            )
    return Response(
        content=_DEFAULT_ROBOTS_TXT,
        media_type="text/plain; charset=utf-8",
        headers={"Cache-Control": "public, max-age=3600"},
    )


@app.api_route("/sitemap.xml", methods=["GET", "HEAD"], include_in_schema=False)
async def sitemap_xml() -> Response:
    """Serve XML sitemap with exact application/xml MIME type for Google Search Console."""
    for candidate in (FRONTEND_DIST_DIR / "sitemap.xml", FRONTEND_PUBLIC_DIR / "sitemap.xml"):
        if candidate.is_file():
            return FileResponse(
                str(candidate),
                media_type="application/xml; charset=utf-8",
                headers={"Cache-Control": "public, max-age=3600"},
            )
    return Response(
        content=_DEFAULT_SITEMAP_XML,
        media_type="application/xml; charset=utf-8",
        headers={"Cache-Control": "public, max-age=3600"},
    )


def _resolve_public_origin(request: Request) -> str:
    """Resolve safe public origin for generated share links."""
    xf_proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    scheme = "https" if xf_proto == "https" else (request.url.scheme or "https")
    host = (
        (request.headers.get("x-forwarded-host") or "").split(",")[0].strip()
        or (request.headers.get("host") or "").strip()
        or (request.url.netloc or "").strip()
    )
    if host and re.fullmatch(r"[A-Za-z0-9.\-:]+", host):
        return f"{scheme}://{host}"
    return CANONICAL_SITE_URL


def _inject_report_og_meta(html_text: str, report: PublicReportResponse) -> str:
    """Inject HTML-escaped OpenGraph / Twitter preview metadata and noindex for /r/{share_id}."""
    a = report.audit
    title_raw = f"Trust Score {a.trust_score}/100 — {a.document_title[:70]} | ClaimAudit Report"
    desc_raw = (
        f"Verified read-only audit report: {a.counts.supported} supported, "
        f"{a.counts.contradicted} contradicted, {len(a.omissions)} omitted risks. "
        f"Inspect page-anchored evidence on ClaimAudit."
    )
    safe_title = html_lib.escape(title_raw, quote=True)
    safe_desc = html_lib.escape(desc_raw, quote=True)

    meta_block = (
        f'<meta name="robots" content="noindex, nofollow" />\n'
        f'    <meta property="og:title" content="{safe_title}" />\n'
        f'    <meta property="og:description" content="{safe_desc}" />\n'
        f'    <meta name="twitter:title" content="{safe_title}" />\n'
        f'    <meta name="twitter:description" content="{safe_desc}" />\n'
    )
    out = re.sub(r"<title>.*?</title>", f"<title>{safe_title}</title>", html_text, count=1, flags=re.S | re.I)
    out = re.sub(r'<meta\s+property="og:(?:title|description)"[^>]*>\s*', "", out, flags=re.I)
    out = re.sub(r'<meta\s+name="twitter:(?:title|description)"[^>]*>\s*', "", out, flags=re.I)
    out = re.sub(r'<meta\s+name="robots"[^>]*>\s*', "", out, flags=re.I)
    if "</head>" in out:
        return out.replace("</head>", f"    {meta_block}  </head>", 1)
    return out


@app.post("/api/audit/{audit_id}/share", response_model=ShareReportResponse)
async def create_shareable_report(
    audit_id: str,
    payload: ShareReportRequest,
    request: Request,
    http_response: Response,
    x_owner_code: Optional[str] = Header(default=None, alias="X-Owner-Code"),
    x_access_code: Optional[str] = Header(default=None, alias="X-Access-Code"),
) -> ShareReportResponse:
    """Explicitly publish a read-only shareable Audit Report link (/r/{share_id})."""
    visitor_id, is_new_cookie = _resolve_visitor_cookie(request)
    if is_new_cookie:
        _attach_visitor_cookie(http_response, visitor_id, request)

    is_owner = _is_owner_request(x_owner_code, x_access_code)
    _enforce_heavy_rate_limit(request, is_owner)

    entry = await audit_cache.get_shared(audit_id)
    if entry is None:
        raise HTTPException(
            status_code=404,
            detail="Audit session not found or expired. Please re-run the audit to generate a shareable report.",
        )

    record, revoke_token, backend_name = await public_report_store.save_report(
        audit=entry.response,
        pdf_bytes=entry.pdf_bytes,
        include_evidence_images=payload.include_evidence_images,
        corrected_summary=payload.corrected_summary,
        ttl_days=payload.ttl_days,
    )
    share_id = record["share_id"]
    share_path = f"/r/{share_id}"
    origin = _resolve_public_origin(request)
    return ShareReportResponse(
        share_id=share_id,
        share_path=share_path,
        share_url=f"{origin}{share_path}",
        revoke_token=revoke_token,
        created_at=record["created_at"],
        expires_at=record["expires_at"],
        include_evidence_images=bool(record.get("include_evidence_images")),
        evidence_image_count=int(record.get("evidence_image_count", 0)),
        storage_backend=backend_name,
    )


@app.get("/api/reports/{share_id}", response_model=PublicReportResponse)
async def get_shareable_report(share_id: str, http_response: Response) -> PublicReportResponse:
    """Return a published read-only Audit Report snapshot by share_id."""
    report = await public_report_store.get_public_report(share_id)
    if report is None:
        raise HTTPException(
            status_code=404,
            detail="This shared audit report was not found, has expired, or was revoked by its author.",
        )
    http_response.headers["X-Robots-Tag"] = "noindex, nofollow"
    http_response.headers["Cache-Control"] = "public, max-age=60"
    return report


@app.get("/api/reports/{share_id}/evidence/{evidence_key}")
async def get_shareable_report_evidence(share_id: str, evidence_key: str) -> Response:
    """Serve a pre-rendered highlighted evidence screenshot belonging to a published report."""
    img = await public_report_store.get_evidence_image(share_id, evidence_key)
    if img is None:
        raise HTTPException(status_code=404, detail="Evidence screenshot not found or expired.")
    return Response(
        content=img.data,
        media_type=img.media_type,
        headers={
            "Cache-Control": "public, max-age=3600",
            "X-Robots-Tag": "noindex, nofollow",
        },
    )


@app.delete("/api/reports/{share_id}")
async def revoke_shareable_report(
    share_id: str,
    x_revoke_token: Optional[str] = Header(default=None, alias="X-Revoke-Token"),
) -> dict[str, Any]:
    """Revoke and delete a shared report using its one-time creator revoke token."""
    if not (x_revoke_token or "").strip():
        raise HTTPException(status_code=403, detail="Missing X-Revoke-Token header.")
    ok, status = await public_report_store.revoke_report(share_id, x_revoke_token or "")
    if not ok:
        if status == "forbidden":
            raise HTTPException(status_code=403, detail="Invalid revoke token.")
        raise HTTPException(status_code=404, detail="Shared report not found or already deleted.")
    return {"revoked": True, "share_id": share_id}


@app.post("/api/agent/chat", response_model=AgentChatRouteResponse)
async def agent_chat_route(
    payload: AgentChatRequest,
    request: Request,
    http_response: Response,
    x_llm_api_key: Optional[str] = Header(default=None, alias="X-LLM-API-Key"),
    x_owner_code: Optional[str] = Header(default=None, alias="X-Owner-Code"),
    x_access_code: Optional[str] = Header(default=None, alias="X-Access-Code"),
    llm: LLMClient = Depends(get_llm_client),
) -> AgentChatRouteResponse:
    """Conversational AI router & responder for the Fetch.ai / ASI:One chat agent."""
    visitor_id, is_new_cookie = _resolve_visitor_cookie(request)
    if is_new_cookie:
        _attach_visitor_cookie(http_response, visitor_id, request)

    is_owner = _is_owner_request(x_owner_code, x_access_code)
    _enforce_heavy_rate_limit(request, is_owner)

    has_byok = bool((x_llm_api_key or "").strip())
    active_llm, _ = _resolve_request_llm(
        llm,
        provider=payload.provider,
        force_live=payload.force_live,
        zero_cost_demo=False,
        has_byok=has_byok,
    )
    active_llm.reset_telemetry()

    client_ip = extract_client_ip(request)
    charge_quota = (
        (not active_llm.mock_llm)
        and (not has_byok)
        and (not is_owner)
        and _ask_quota_enabled()
    )
    if charge_quota:
        allowed, reason, _ = ask_quota_tracker.check_and_consume(
            ip=client_ip,
            visitor_id=visitor_id,
            per_visitor_limit=settings.daily_ask_limit_per_visitor,
            global_limit=settings.daily_global_ask_limit,
            action_label="live AI agent conversations",
        )
        if not allowed:
            raise HTTPException(status_code=429, detail=reason)

    try:
        return await active_llm.route_agent_chat(
            message=payload.message,
            has_active_audit=payload.has_active_audit,
            document_title=payload.document_title,
            trust_score=payload.trust_score,
            has_rewritten_summary=payload.has_rewritten_summary,
            recent_history=payload.recent_history,
            web_url=CANONICAL_SITE_URL,
        )
    except LLMConfigurationError as exc:
        if charge_quota:
            ask_quota_tracker.refund(client_ip, visitor_id)
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except LLMClientError as exc:
        if charge_quota:
            ask_quota_tracker.refund(client_ip, visitor_id)
        raise HTTPException(status_code=502, detail=str(exc)) from exc


def _url_fetch_enabled() -> bool:
    return not (settings.offline_privacy_mode or settings.disable_url_fetch)


async def _run_search_and_audit_core(
    *,
    query: str,
    active_llm: LLMClient,
    resolved_provider: Optional[str],
    requested_lens: Optional[str] = None,
    was_zero_cost_demo: bool = False,
) -> SearchAuditResponse:
    """Resolve an authoritative URL via SEC EDGAR/arXiv/Keenable, trim long PDFs, and run ClaimAudit."""
    if not _url_fetch_enabled():
        raise HTTPException(
            status_code=403,
            detail="Outbound web search & URL fetching is disabled in Local Privacy / Offline mode.",
        )

    search_t0 = time.perf_counter()
    plan = await active_llm.plan_search_audit(query)
    active_lens = AuditLens.coerce(requested_lens or plan.lens).value

    candidates = await resolve_source_candidates(
        source_hint=plan.source_hint,
        company_or_topic=plan.company_or_topic,
        search_query=plan.search_query or query,
        preferred_forms=tuple(plan.preferred_forms or ("10-Q", "10-K", "20-F", "8-K")),
        objective=query[:300],
    )
    if not candidates:
        raise HTTPException(
            status_code=404,
            detail=(
                "Could not locate a matching public SEC filing, arXiv paper, or webpage for that query. "
                "Try including the company name/ticker or pasting a direct URL."
            ),
        )

    chosen = None
    pdf_bytes = b""
    fetched_title = ""
    last_fetch_err = "Could not fetch any candidate document."

    for cand in candidates[:3]:
        try:
            pdf_bytes, fetched_title = await fetch_url_as_pdf_bytes(
                cand.url,
                max_pdf_bytes=settings.max_file_bytes,
                focus_query=plan.focus_query or query,
            )
            chosen = cand
            break
        except PDFValidationError as exc:
            last_fetch_err = str(exc)
            continue

    if chosen is None or not pdf_bytes:
        raise HTTPException(status_code=400, detail=last_fetch_err)

    try:
        pdf_bytes, original_page_count, applied_page_range = await asyncio.to_thread(
            select_focused_pdf_pages,
            pdf_bytes,
            focus_query=plan.focus_query or plan.claim_to_verify or query,
            max_pages=min(15, settings.max_pages),
            max_file_bytes=settings.max_file_bytes,
        )
        document = await asyncio.to_thread(
            extract_pdf,
            pdf_bytes,
            fallback_title=fetched_title or chosen.title,
            max_file_bytes=settings.max_file_bytes,
            max_pages=settings.max_pages,
        )
    except PDFValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    retriever = DocumentRetriever(document, full_doc_page_limit=5)
    auto_summary = not bool((plan.claim_to_verify or "").strip())
    active_summary = (
        await active_llm.generate_summary(document, lens=active_lens)
        if auto_summary
        else str(plan.claim_to_verify).strip()
    )
    decomposed_claims = await active_llm.decompose_claims(
        active_summary,
        max_claims=settings.max_claims,
    )
    proposals, omission_proposals = await asyncio.gather(
        active_llm.verify_claims(
            claims=decomposed_claims,
            document=document,
            retriever=retriever,
        ),
        active_llm.detect_omissions(
            summary_text=active_summary,
            document=document,
            retriever=retriever,
            max_omissions=5,
            lens=active_lens,
        ),
    )

    audit_id = str(uuid.uuid4())
    inference_meta = active_llm.build_inference_metadata(
        total_elapsed_ms=(time.perf_counter() - search_t0) * 1000.0
    )
    audit_resp = build_audit_response(
        audit_id=audit_id,
        document=document,
        proposals=proposals,
        omission_proposals=omission_proposals,
        summary_text=active_summary,
        generated_summary=auto_summary,
        model_used=active_llm.active_model_label,
        lens=active_lens,
        inference=inference_meta,
    )
    audit_resp.source_page_range = applied_page_range
    audit_resp.original_page_count = original_page_count

    entry = audit_cache.put(
        audit_id=audit_id,
        pdf_bytes=pdf_bytes,
        response=audit_resp,
        was_zero_cost_demo=was_zero_cost_demo,
        document=document,
        source_kind=chosen.source_kind,
        sample_id=None,
        preferred_provider=resolved_provider,
    )
    await audit_cache.persist_entry(entry, include_pdf=True)

    return SearchAuditResponse(
        query=query,
        resolved_url=chosen.url,
        resolved_title=chosen.title or audit_resp.document_title,
        source_kind=chosen.source_kind,
        search_provider=chosen.search_provider,
        extracted_claim=plan.claim_to_verify,
        focus_query=plan.focus_query,
        alternatives=[
            SearchAuditCandidate(
                title=c.title,
                url=c.url,
                source_kind=c.source_kind,
                search_provider=c.search_provider,
                snippet=c.snippet,
                filing_date=c.filing_date,
                form_type=c.form_type,
            )
            for c in candidates[1:4]
        ],
        audit=audit_resp,
    )


@app.post("/api/search-audit", response_model=SearchAuditResponse)
async def search_and_audit(
    payload: SearchAuditRequest,
    request: Request,
    http_response: Response,
    x_llm_api_key: Optional[str] = Header(default=None, alias="X-LLM-API-Key"),
    x_llm_base_url: Optional[str] = Header(default=None, alias="X-LLM-Base-Url"),
    x_llm_model: Optional[str] = Header(default=None, alias="X-LLM-Model"),
    x_owner_code: Optional[str] = Header(default=None, alias="X-Owner-Code"),
    x_access_code: Optional[str] = Header(default=None, alias="X-Access-Code"),
    llm: LLMClient = Depends(get_llm_client),
) -> SearchAuditResponse:
    """Search SEC EDGAR, arXiv, or Keenable for an authoritative document and verify a spoken/text claim."""
    visitor_id, is_new_cookie = _resolve_visitor_cookie(request)
    if is_new_cookie:
        _attach_visitor_cookie(http_response, visitor_id, request)

    if not _url_fetch_enabled():
        raise HTTPException(
            status_code=403,
            detail="Outbound web search & URL fetching is disabled in Local Privacy / Offline mode.",
        )

    is_owner = _is_owner_request(x_owner_code, x_access_code)
    _enforce_heavy_rate_limit(request, is_owner)
    has_byok = bool((x_llm_api_key or "").strip())
    active_llm, resolved_provider = _resolve_request_llm(
        llm,
        provider=payload.provider,
        force_live=payload.force_live,
        zero_cost_demo=False,
        has_byok=has_byok,
    )
    active_llm.reset_telemetry()

    client_ip = extract_client_ip(request)
    charge_quota = (
        (not active_llm.mock_llm)
        and (not has_byok)
        and (not is_owner)
        and _quota_enabled()
    )
    if charge_quota:
        allowed, reason, _ = quota_tracker.check_and_consume(
            ip=client_ip,
            visitor_id=visitor_id,
            per_visitor_limit=settings.daily_live_limit_per_visitor,
            global_limit=settings.daily_global_live_limit,
        )
        if not allowed:
            raise HTTPException(status_code=429, detail=reason)

    try:
        res = await _run_search_and_audit_core(
            query=payload.query.strip(),
            active_llm=active_llm,
            resolved_provider=resolved_provider,
            requested_lens=payload.lens,
            was_zero_cost_demo=False,
        )
    except HTTPException:
        if charge_quota:
            quota_tracker.refund(client_ip, visitor_id)
        raise
    except LLMConfigurationError as exc:
        if charge_quota:
            quota_tracker.refund(client_ip, visitor_id)
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except LLMClientError as exc:
        if charge_quota:
            quota_tracker.refund(client_ip, visitor_id)
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    await visitor_stats.record_audit_completion(
        visitor_id=visitor_id,
        mode=res.audit.inference.mode if res.audit.inference else "live",
        provider=res.audit.inference.provider if res.audit.inference else None,
        is_reaudit=False,
        enabled=_visitor_counter_enabled(),
    )
    return res


@app.api_route("/r/{share_id}", methods=["GET", "HEAD"], response_class=HTMLResponse, include_in_schema=False)
async def serve_public_report_page(share_id: str) -> HTMLResponse:
    """Serve the SPA entry for /r/{share_id} with dynamic OG/Twitter meta preview tags and noindex."""
    report = await public_report_store.get_public_report(share_id)
    if FRONTEND_INDEX_FILE.is_file():
        html_content = FRONTEND_INDEX_FILE.read_text(encoding="utf-8")
        if report is not None:
            html_content = _inject_report_og_meta(html_content, report)
        elif "</head>" in html_content:
            html_content = html_content.replace(
                "</head>",
                '    <meta name="robots" content="noindex, nofollow" />\n  </head>',
                1,
            )
    else:
        base_html = (
            "<!doctype html><html><head><meta charset='utf-8'>"
            "<title>ClaimAudit Verified Report</title></head>"
            "<body><div id='root'></div></body></html>"
        )
        html_content = _inject_report_og_meta(base_html, report) if report is not None else base_html
    return HTMLResponse(
        content=html_content,
        headers={
            "Cache-Control": "no-cache",
            "X-Robots-Tag": "noindex, nofollow",
        },
    )


@app.api_route("/privacy", methods=["GET", "HEAD"], response_class=HTMLResponse, include_in_schema=False)
async def privacy_policy_page() -> HTMLResponse:
    """Serve the hosted Privacy Policy page required by the web app and Chrome Web Store."""
    return HTMLResponse(content=_PRIVACY_HTML, headers={"Cache-Control": "public, max-age=3600"})


def _serve_spa_route_html(fallback_title: str) -> Response:
    if FRONTEND_INDEX_FILE.is_file():
        return FileResponse(
            str(FRONTEND_INDEX_FILE),
            headers={"Cache-Control": "no-cache"},
        )
    return HTMLResponse(
        content=(
            "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            f"<title>{html_lib.escape(fallback_title)}</title></head>"
            "<body><div id='root'></div></body></html>"
        ),
        headers={"Cache-Control": "no-cache"},
    )


@app.api_route("/demo", methods=["GET", "HEAD"], include_in_schema=False)
async def serve_judge_demo_page() -> Response:
    """Serve the SPA entry for the lightweight /demo judge verification experience."""
    return _serve_spa_route_html("ClaimAudit — Judge Demo & Live Verification")


@app.api_route("/benchmark", methods=["GET", "HEAD"], include_in_schema=False)
async def serve_benchmark_page() -> Response:
    """Serve the SPA entry for the reproducible /benchmark evaluation dashboard."""
    return _serve_spa_route_html("ClaimAudit — Reproducible Verification Benchmarks")


# ---------------------------------------------------------------------------
# Conditional Static Frontend Mount (Single-Service Production Deployment)
# ---------------------------------------------------------------------------


if FRONTEND_DIST_DIR.is_dir() and FRONTEND_INDEX_FILE.is_file():
    assets_dir = FRONTEND_DIST_DIR / "assets"
    if assets_dir.is_dir():
        app.mount(
            "/assets",
            StaticFiles(directory=str(assets_dir)),
            name="frontend-assets",
        )

    @app.api_route("/{full_path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    async def serve_spa(full_path: str) -> Response:
        if full_path.startswith("api/") or full_path == "api":
            raise HTTPException(status_code=404, detail="API endpoint not found.")
        candidate = (FRONTEND_DIST_DIR / full_path).resolve()
        if (
            full_path
            and candidate.is_file()
            and FRONTEND_DIST_DIR.resolve() in candidate.parents
        ):
            if candidate.suffix == ".webmanifest":
                return FileResponse(
                    str(candidate),
                    media_type="application/manifest+json",
                    headers={"Cache-Control": "public, max-age=3600"},
                )
            if candidate.name == "sw.js":
                return FileResponse(
                    str(candidate),
                    media_type="application/javascript",
                    headers={"Cache-Control": "no-cache"},
                )
            return FileResponse(str(candidate))
        return FileResponse(
            str(FRONTEND_INDEX_FILE),
            headers={"Cache-Control": "no-cache"},
        )
