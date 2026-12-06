"""FastAPI entrypoint for ClaimAudit: audit API, SSE stream, safe rewrite, PNG renderer, and SPA mount."""

from __future__ import annotations

import asyncio
import hmac
import json
import threading
import time
import uuid
from collections import OrderedDict
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import AsyncGenerator, Optional
from urllib.parse import urlparse

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .config import settings
from .llm_client import LLMClient, LLMClientError, LLMConfigurationError
from .pdf_engine import (
    MAX_PHOTO_PAGES,
    PDFValidationError,
    RenderedPageResult,
    extract_pdf,
    images_to_pdf_bytes,
    is_ocr_available,
    is_supported_image_filename,
    render_highlighted_page,
)
from .quota import DailyQuotaTracker, VISITOR_COOKIE_NAME, extract_client_ip
from .retriever import DocumentRetriever
from .samples import ensure_sample_pdfs, list_sample_metadata, load_sample_pack
from .schemas import (
    TRUST_SCORE_FORMULA_NOTE,
    AuditedClaim,
    AuditResponse,
    CorrectedSummaryResponse,
    SamplePackMetadata,
    VerifiedOmission,
)
from .verifier import (
    build_audit_response,
    compute_trust_score,
    tally_claim_counts,
    verify_claim_proposal,
    verify_omission_proposals,
)


# ---------------------------------------------------------------------------
# Ephemeral Bounded LRU + TTL In-Memory Audit Cache (Stateless MVP)
# ---------------------------------------------------------------------------


@dataclass
class CachedAuditEntry:
    audit_id: str
    pdf_bytes: bytes
    response: AuditResponse
    claims_by_id: dict[str, AuditedClaim]
    omissions_by_id: dict[str, VerifiedOmission]
    created_at: float
    was_zero_cost_demo: bool = False
    cached_rewrite: Optional[CorrectedSummaryResponse] = None
    rendered_pages: dict[tuple[int, Optional[str]], RenderedPageResult] = field(
        default_factory=dict
    )


class AuditCache:
    """Thread-safe bounded LRU cache with TTL expiration for ephemeral audit sessions."""

    def __init__(self, max_size: int = 20, ttl_seconds: int = 3600) -> None:
        self.max_size = max(1, max_size)
        self.ttl_seconds = max(1, ttl_seconds)
        self._store: OrderedDict[str, CachedAuditEntry] = OrderedDict()
        self._lock = threading.Lock()

    def _evict_expired_locked(self, now: float) -> None:
        expired_keys = [
            key
            for key, entry in self._store.items()
            if (now - entry.created_at) >= self.ttl_seconds
        ]
        for key in expired_keys:
            self._store.pop(key, None)

    def put(
        self,
        audit_id: str,
        pdf_bytes: bytes,
        response: AuditResponse,
        was_zero_cost_demo: bool = False,
    ) -> CachedAuditEntry:
        now = time.monotonic()
        entry = CachedAuditEntry(
            audit_id=audit_id,
            pdf_bytes=pdf_bytes,
            response=response,
            claims_by_id={c.id: c for c in response.claims},
            omissions_by_id={o.id: o for o in response.omissions},
            created_at=now,
            was_zero_cost_demo=was_zero_cost_demo,
        )
        with self._lock:
            self._evict_expired_locked(now)
            self._store[audit_id] = entry
            self._store.move_to_end(audit_id)
            while len(self._store) > self.max_size:
                self._store.popitem(last=False)
        return entry

    def get(self, audit_id: str) -> Optional[CachedAuditEntry]:
        now = time.monotonic()
        with self._lock:
            self._evict_expired_locked(now)
            entry = self._store.get(audit_id)
            if entry is None:
                return None
            self._store.move_to_end(audit_id)
            return entry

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
)
quota_tracker = DailyQuotaTracker()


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


class HealthResponse(BaseModel):
    status: str
    model: str
    mock_llm: bool
    ocr_available: bool
    byok_supported: bool = True
    fallback_configured: bool = False
    limits: HealthLimits
    quota: Optional[HealthQuota] = None


class SampleListResponse(BaseModel):
    samples: list[SamplePackMetadata]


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


def _safe_upgrade_url() -> Optional[str]:
    raw = (settings.upgrade_payment_url or "").strip()
    if not raw:
        return None
    parsed = urlparse(raw)
    if parsed.scheme == "https" and parsed.netloc:
        return raw
    return None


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


def _quota_enabled() -> bool:
    return (
        (not settings.mock_llm)
        and bool(settings.llm_api_key.strip())
        and (
            settings.daily_live_limit_per_visitor > 0
            or settings.daily_global_live_limit > 0
        )
    )


def _should_use_zero_cost_demo(
    file: Optional[UploadFile],
    sample_id: Optional[str],
    summary_text: Optional[str],
    auto_generate_summary: bool,
    has_byok: bool,
) -> bool:
    """Keep unmodified 1-click sample packs zero-cost so they don't burn server LLM quota."""
    return (
        settings.demo_samples_use_mock
        and not settings.mock_llm
        and bool(settings.llm_api_key.strip())
        and not has_byok
        and file is None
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
    """Reject unsafe schemes or cloud metadata endpoints for BYOK base URLs."""
    cleaned = url.strip()
    parsed = urlparse(cleaned)
    host = (parsed.hostname or "").lower()
    if parsed.scheme == "https" and host:
        if host.startswith("169.254.") or host in {"metadata.google.internal", "100.100.100.200"}:
            raise HTTPException(status_code=400, detail="Disallowed LLM base URL host.")
        return cleaned
    if parsed.scheme == "http" and host in {"localhost", "127.0.0.1"}:
        return cleaned
    raise HTTPException(
        status_code=400,
        detail="Custom X-LLM-Base-Url must use https:// (or http://localhost for local models).",
    )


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
        )

    return LLMClient(
        api_key=settings.llm_api_key,
        base_url=settings.llm_base_url,
        model=settings.llm_model,
        mock_llm=settings.mock_llm,
        max_concurrency=_effective_concurrency(settings.llm_base_url),
        fallback_api_key=settings.llm_fallback_api_key,
        fallback_base_url=settings.llm_fallback_base_url,
        fallback_model=settings.llm_fallback_model,
    )


@asynccontextmanager
async def lifespan(_: FastAPI):
    ensure_sample_pdfs()
    yield


app = FastAPI(
    title="ClaimAudit API",
    description="Verifiable anti-hallucination claim auditor for PDF reports and papers.",
    version="0.4.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:4173",
        "http://127.0.0.1:4173",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Highlight-Applied", "X-Highlight-Method", "X-Highlight-Rects"],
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


async def _resolve_audit_inputs(
    file: Optional[UploadFile],
    files: Optional[list[UploadFile]],
    sample_id: Optional[str],
    summary_text: Optional[str],
    auto_generate_summary: bool,
) -> tuple[bytes, Optional[str], Optional[str], bool]:
    """Validate and resolve (pdf_bytes, fallback_title, summary_text, source_is_photo)."""
    sample_id_clean = (sample_id or "").strip() or None
    summary_clean = (summary_text or "").strip() or None

    uploads: list[UploadFile] = []
    if file is not None:
        uploads.append(file)
    if files:
        uploads.extend(f for f in files if f is not None)

    if not uploads and sample_id_clean is None:
        raise HTTPException(
            status_code=400,
            detail="Either a PDF/photo upload or a 'sample_id' must be provided.",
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
                detail="Please upload either a single PDF or photo image(s), not both together.",
            )
        else:
            if len(uploads) > 1:
                raise HTTPException(
                    status_code=400,
                    detail="Please upload one PDF file at a time (or multiple JPG/PNG/WebP photos).",
                )
            single = uploads[0]
            filename = (single.filename or "").strip()
            if filename and not filename.lower().endswith(".pdf"):
                raise HTTPException(
                    status_code=400,
                    detail="Only PDF (.pdf) and photo images (.jpg, .png, .webp) are supported.",
                )
            pdf_bytes = await _read_upload_with_limit(single, settings.max_file_bytes)
            if not pdf_bytes:
                raise HTTPException(status_code=400, detail="Uploaded PDF file is empty.")
            if not pdf_bytes.lstrip().startswith(b"%PDF-"):
                raise HTTPException(
                    status_code=400,
                    detail="Uploaded file is not a valid PDF document.",
                )
            fallback_title = Path(filename).stem.replace("_", " ").strip() if filename else None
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

    return HealthResponse(
        status="ok",
        model=settings.llm_model,
        mock_llm=settings.mock_llm,
        ocr_available=is_ocr_available(),
        byok_supported=True,
        fallback_configured=bool(settings.llm_fallback_api_key.strip()),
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


@app.get("/api/samples", response_model=SampleListResponse)
async def get_samples() -> SampleListResponse:
    """List the 3 prebuilt synthetic demo packs with metadata and pre-filled summaries."""
    return SampleListResponse(samples=list_sample_metadata())


@app.post("/api/audit", response_model=AuditResponse)
async def run_audit(
    request: Request,
    http_response: Response,
    file: Optional[UploadFile] = File(default=None),
    files: Optional[list[UploadFile]] = File(default=None),
    sample_id: Optional[str] = Form(default=None),
    summary_text: Optional[str] = Form(default=None),
    auto_generate_summary: bool = Form(default=False),
    x_llm_api_key: Optional[str] = Header(default=None, alias="X-LLM-API-Key"),
    x_owner_code: Optional[str] = Header(default=None, alias="X-Owner-Code"),
    x_access_code: Optional[str] = Header(default=None, alias="X-Access-Code"),
    llm: LLMClient = Depends(get_llm_client),
) -> AuditResponse:
    """Run the full verifiable claim-audit pipeline and cache PDF bytes for PNG rendering."""
    visitor_id, is_new_cookie = _resolve_visitor_cookie(request)
    if is_new_cookie:
        _attach_visitor_cookie(http_response, visitor_id, request)

    has_byok = bool((x_llm_api_key or "").strip())
    is_owner = _is_owner_request(x_owner_code, x_access_code)
    has_files = bool(files)
    zero_cost_demo = (not has_files) and _should_use_zero_cost_demo(
        file=file,
        sample_id=sample_id,
        summary_text=summary_text,
        auto_generate_summary=auto_generate_summary,
        has_byok=has_byok,
    )
    active_llm = (
        LLMClient(
            api_key=llm.api_key,
            base_url=llm.base_url,
            model=llm.model,
            mock_llm=True,
            max_concurrency=llm.max_concurrency,
        )
        if zero_cost_demo
        else llm
    )

    pdf_bytes, fallback_title, summary_clean, source_is_photo = await _resolve_audit_inputs(
        file=file,
        files=files,
        sample_id=sample_id,
        summary_text=summary_text,
        auto_generate_summary=auto_generate_summary,
    )

    # PDF text/table extraction (validate BEFORE consuming any free-tier quota)
    try:
        document = extract_pdf(
            pdf_bytes=pdf_bytes,
            fallback_title=fallback_title,
            max_file_bytes=settings.max_file_bytes,
            max_pages=settings.max_pages,
        )
    except PDFValidationError as exc:
        msg = str(exc)
        status_code = 413 if "maximum allowed size" in msg.lower() else 400
        raise HTTPException(status_code=status_code, detail=msg) from exc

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
        document, _ = await active_llm.enhance_document_with_vision_ocr(
            document=document,
            pdf_bytes=pdf_bytes,
            force_image_pages=source_is_photo,
        )
        retriever = DocumentRetriever(document, full_doc_page_limit=5)
        active_summary = (
            await active_llm.generate_summary(document)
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
    response = build_audit_response(
        audit_id=audit_id,
        document=document,
        proposals=proposals,
        omission_proposals=omission_proposals,
        summary_text=active_summary,
        generated_summary=auto_generate_summary,
        model_used=active_llm.active_model_label,
    )

    audit_cache.put(
        audit_id=audit_id,
        pdf_bytes=pdf_bytes,
        response=response,
        was_zero_cost_demo=zero_cost_demo,
    )
    return response


@app.post("/api/audit/stream")
async def run_audit_stream(
    request: Request,
    file: Optional[UploadFile] = File(default=None),
    files: Optional[list[UploadFile]] = File(default=None),
    sample_id: Optional[str] = Form(default=None),
    summary_text: Optional[str] = Form(default=None),
    auto_generate_summary: bool = Form(default=False),
    x_llm_api_key: Optional[str] = Header(default=None, alias="X-LLM-API-Key"),
    x_owner_code: Optional[str] = Header(default=None, alias="X-Owner-Code"),
    x_access_code: Optional[str] = Header(default=None, alias="X-Access-Code"),
    llm: LLMClient = Depends(get_llm_client),
) -> StreamingResponse:
    """Real-time SSE streaming audit endpoint pushing stage progress and verified claims live."""
    visitor_id, is_new_cookie = _resolve_visitor_cookie(request)
    has_byok = bool((x_llm_api_key or "").strip())
    is_owner = _is_owner_request(x_owner_code, x_access_code)
    has_files = bool(files)
    zero_cost_demo = (not has_files) and _should_use_zero_cost_demo(
        file=file,
        sample_id=sample_id,
        summary_text=summary_text,
        auto_generate_summary=auto_generate_summary,
        has_byok=has_byok,
    )
    active_llm = (
        LLMClient(
            api_key=llm.api_key,
            base_url=llm.base_url,
            model=llm.model,
            mock_llm=True,
            max_concurrency=llm.max_concurrency,
        )
        if zero_cost_demo
        else llm
    )

    pdf_bytes, fallback_title, summary_clean, source_is_photo = await _resolve_audit_inputs(
        file=file,
        files=files,
        sample_id=sample_id,
        summary_text=summary_text,
        auto_generate_summary=auto_generate_summary,
    )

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

    async def event_stream() -> AsyncGenerator[str, None]:
        quota_refunded = False

        def _refund_once() -> None:
            nonlocal quota_refunded
            if charge_quota and not quota_refunded:
                quota_tracker.refund(client_ip, visitor_id)
                quota_refunded = True

        try:
            yield _format_sse(
                "stage",
                {"percent": 12, "stage": "extracting", "message": "Extracting PDF text & tables…"},
            )

            try:
                document = await asyncio.to_thread(
                    extract_pdf,
                    pdf_bytes,
                    fallback_title,
                    settings.max_file_bytes,
                    settings.max_pages,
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
                await active_llm.generate_summary(document)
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
                scanned_pdf_warning=document.is_scanned_warning,
                ocr_used=document.ocr_used,
                vision_ocr_used=document.vision_ocr_used,
            )
            audit_cache.put(
                audit_id=audit_id,
                pdf_bytes=pdf_bytes,
                response=response,
                was_zero_cost_demo=zero_cost_demo,
            )

            yield _format_sse("complete", response.model_dump(mode="json"))

        except LLMConfigurationError as exc:
            _refund_once()
            yield _format_sse("error", {"status": 503, "detail": str(exc)})
        except LLMClientError as exc:
            _refund_once()
            yield _format_sse("error", {"status": 502, "detail": str(exc)})
        except Exception as exc:
            _refund_once()
            yield _format_sse("error", {"status": 500, "detail": f"Audit stream error: {exc}"})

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
    x_llm_api_key: Optional[str] = Header(default=None, alias="X-LLM-API-Key"),
    llm: LLMClient = Depends(get_llm_client),
) -> CorrectedSummaryResponse:
    """Generate a verified corrected brief fixing contradictions, removing unsupported claims, and adding omissions."""
    entry = audit_cache.get(audit_id)
    if entry is None:
        raise HTTPException(
            status_code=404,
            detail="Audit session not found or expired from in-memory cache. Please re-run the audit.",
        )

    has_byok = bool((x_llm_api_key or "").strip())
    if not has_byok and entry.cached_rewrite is not None:
        return entry.cached_rewrite

    active_llm = (
        LLMClient(
            api_key=llm.api_key,
            base_url=llm.base_url,
            model=llm.model,
            mock_llm=True,
            max_concurrency=llm.max_concurrency,
        )
        if (entry.was_zero_cost_demo and not has_byok)
        else llm
    )

    try:
        result = await active_llm.generate_corrected_summary(entry.response)
    except LLMConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except LLMClientError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    if not has_byok:
        entry.cached_rewrite = result
    return result


@app.get("/api/audit/{audit_id}/page/{page_num}")
async def get_highlighted_page(
    audit_id: str,
    page_num: int,
    claim_id: Optional[str] = Query(default=None),
    omission_id: Optional[str] = Query(default=None),
) -> Response:
    """Render a 1-indexed PDF page PNG with color-coded PyMuPDF highlight annotations."""
    entry = audit_cache.get(audit_id)
    if entry is None:
        raise HTTPException(
            status_code=404,
            detail="Audit session not found or expired from in-memory cache. Please re-run the audit.",
        )

    if page_num < 1 or page_num > entry.response.page_count:
        raise HTTPException(
            status_code=400,
            detail=f"Page {page_num} is out of range (1..{entry.response.page_count}).",
        )

    claim_id_clean = (claim_id or "").strip() or None
    omission_id_clean = (omission_id or "").strip() or None
    quote_to_highlight: Optional[str] = None
    verdict_for_color: Optional[object] = None
    highlight_cache_tag: Optional[str] = None

    if omission_id_clean is not None:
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
        entry.rendered_pages[cache_key] = rendered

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


# ---------------------------------------------------------------------------
# Conditional Static Frontend Mount (Single-Service Production Deployment)
# ---------------------------------------------------------------------------


FRONTEND_DIST_DIR = Path(__file__).resolve().parents[2] / "frontend" / "dist"
FRONTEND_INDEX_FILE = FRONTEND_DIST_DIR / "index.html"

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
