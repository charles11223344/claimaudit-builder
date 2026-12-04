"""FastAPI entrypoint for ClaimAudit: audit API, highlighted PNG server, and optional SPA mount."""

from __future__ import annotations

import asyncio
import threading
import time
import uuid
from collections import OrderedDict
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .config import settings
from .llm_client import LLMClient, LLMClientError, LLMConfigurationError
from .pdf_engine import (
    PDFValidationError,
    RenderedPageResult,
    extract_pdf,
    render_highlighted_page,
)
from .retriever import DocumentRetriever
from .samples import ensure_sample_pdfs, list_sample_metadata, load_sample_pack
from .schemas import AuditedClaim, AuditResponse, SamplePackMetadata, VerifiedOmission
from .verifier import build_audit_response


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

    def put(self, audit_id: str, pdf_bytes: bytes, response: AuditResponse) -> CachedAuditEntry:
        now = time.monotonic()
        entry = CachedAuditEntry(
            audit_id=audit_id,
            pdf_bytes=pdf_bytes,
            response=response,
            claims_by_id={c.id: c for c in response.claims},
            omissions_by_id={o.id: o for o in response.omissions},
            created_at=now,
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


# ---------------------------------------------------------------------------
# Response Models for Utility Endpoints
# ---------------------------------------------------------------------------


class HealthLimits(BaseModel):
    max_file_mb: int
    max_pages: int
    max_claims: int


class HealthResponse(BaseModel):
    status: str
    model: str
    mock_llm: bool
    limits: HealthLimits


class SampleListResponse(BaseModel):
    samples: list[SamplePackMetadata]


# ---------------------------------------------------------------------------
# Dependencies & Application Setup
# ---------------------------------------------------------------------------


def get_llm_client() -> LLMClient:
    return LLMClient(
        api_key=settings.llm_api_key,
        base_url=settings.llm_base_url,
        model=settings.llm_model,
        mock_llm=settings.mock_llm,
        max_concurrency=settings.max_concurrent_verifications,
    )


@asynccontextmanager
async def lifespan(_: FastAPI):
    ensure_sample_pdfs()
    yield


app = FastAPI(
    title="ClaimAudit API",
    description="Verifiable anti-hallucination claim auditor for PDF reports and papers.",
    version="0.2.0",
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
# API Routes
# ---------------------------------------------------------------------------


@app.get("/api/health", response_model=HealthResponse)
async def health_check() -> HealthResponse:
    """Return service health and active model name without ever exposing secrets."""
    return HealthResponse(
        status="ok",
        model=settings.llm_model,
        mock_llm=settings.mock_llm,
        limits=HealthLimits(
            max_file_mb=settings.max_file_mb,
            max_pages=settings.max_pages,
            max_claims=settings.max_claims,
        ),
    )


@app.get("/api/samples", response_model=SampleListResponse)
async def get_samples() -> SampleListResponse:
    """List the 3 prebuilt synthetic demo packs with metadata and pre-filled summaries."""
    return SampleListResponse(samples=list_sample_metadata())


async def _read_upload_with_limit(upload: UploadFile, max_bytes: int) -> bytes:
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
            limit_mb = max_bytes / (1024 * 1024)
            raise HTTPException(
                status_code=413,
                detail=f"Uploaded PDF exceeds maximum allowed size of {limit_mb:.0f} MB.",
            )
        chunks.append(chunk)
    return b"".join(chunks)


@app.post("/api/audit", response_model=AuditResponse)
async def run_audit(
    file: Optional[UploadFile] = File(default=None),
    sample_id: Optional[str] = Form(default=None),
    summary_text: Optional[str] = Form(default=None),
    auto_generate_summary: bool = Form(default=False),
    llm: LLMClient = Depends(get_llm_client),
) -> AuditResponse:
    """Run the full verifiable claim-audit pipeline and cache PDF bytes for PNG rendering."""
    sample_id_clean = (sample_id or "").strip() or None
    summary_clean = (summary_text or "").strip() or None

    if file is None and sample_id_clean is None:
        raise HTTPException(
            status_code=400,
            detail="Either a PDF 'file' upload or a 'sample_id' must be provided.",
        )

    fallback_title: Optional[str] = None
    if file is not None:
        filename = (file.filename or "").strip()
        if filename and not filename.lower().endswith(".pdf"):
            raise HTTPException(
                status_code=400,
                detail="Only PDF files (.pdf) are supported.",
            )
        pdf_bytes = await _read_upload_with_limit(file, settings.max_file_bytes)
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

    # PDF text/table extraction and size/page validation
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

    retriever = DocumentRetriever(document, full_doc_page_limit=5)

    # LLM summary (optional) + atomic claim decomposition + parallel claim verification
    try:
        active_summary = (
            await llm.generate_summary(document)
            if auto_generate_summary
            else (summary_clean or "")
        )
        decomposed_claims = await llm.decompose_claims(
            active_summary,
            max_claims=settings.max_claims,
        )
        # Run forward claim verification and reverse omission detection in parallel
        proposals, omission_proposals = await asyncio.gather(
            llm.verify_claims(
                claims=decomposed_claims,
                document=document,
                retriever=retriever,
            ),
            llm.detect_omissions(
                summary_text=active_summary,
                document=document,
                retriever=retriever,
                max_omissions=5,
            ),
        )
    except LLMConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except LLMClientError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    # Deterministic verification: quote re-anchoring, numeric diff, omission filter, and Trust Score
    audit_id = str(uuid.uuid4())
    response = build_audit_response(
        audit_id=audit_id,
        document=document,
        proposals=proposals,
        omission_proposals=omission_proposals,
        summary_text=active_summary,
        generated_summary=auto_generate_summary,
        model_used=llm.active_model_label,
    )

    audit_cache.put(audit_id=audit_id, pdf_bytes=pdf_bytes, response=response)
    return response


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
            return FileResponse(str(candidate))
        return FileResponse(str(FRONTEND_INDEX_FILE))
