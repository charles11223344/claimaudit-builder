"""Opt-in shareable read-only Audit Report snapshots (/r/{share_id}).

Privacy & security guarantees:
- Nothing is published unless the user explicitly invokes POST /api/audit/{audit_id}/share.
- Full raw source PDFs are NEVER stored or exposed in public reports.
- Optional evidence screenshots only include pre-rendered, compressed highlights for
  verified claims/omissions (bounded to MAX_EVIDENCE_IMAGES).
- High-entropy share IDs + one-time SHA-256-hashed revoke tokens enable instant deletion.
- Uses Upstash Redis REST when configured (with exact EXAT TTL); otherwise persists to a
  bounded local directory so links work smoothly locally and on single-replica deployments.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

import httpx
from PIL import Image

from .pdf_engine import render_highlighted_page
from .schemas import AuditResponse, PublicReportResponse, Verdict

_SHARE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,32}$")
_EVIDENCE_KEY_RE = re.compile(r"^(?:claim|omission)_[A-Za-z0-9_-]{1,32}$")
_MAX_EVIDENCE_IMAGES = 12
_EVIDENCE_RENDER_DPI = 110
_MAX_REPORTS_LOCAL = 200
_REDIS_CHUNK_BYTES = 700_000  # Keep individual Upstash REST JSON payloads comfortably under 1 MB
_REQUEST_TIMEOUT_SECONDS = 12.0


def _iso_from_epoch(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _hash_revoke_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _compress_evidence_image(png_bytes: bytes) -> tuple[bytes, str]:
    """Keep crisp PNG if compact, otherwise convert to high-quality RGB JPEG for fast sharing."""
    if len(png_bytes) <= 130_000:
        return png_bytes, "image/png"
    try:
        with Image.open(BytesIO(png_bytes)) as img:
            rgb = img.convert("RGB")
            out = BytesIO()
            rgb.save(out, format="JPEG", quality=84, optimize=True)
            jpg_bytes = out.getvalue()
            if len(jpg_bytes) < len(png_bytes):
                return jpg_bytes, "image/jpeg"
    except Exception:
        pass
    return png_bytes, "image/png"


def _sanitize_evidence_key(prefix: str, item_id: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9_-]+", "_", (item_id or "").strip())[:24] or "item"
    return f"{prefix}_{clean}"


def build_public_report_snapshot(
    *,
    share_id: str,
    audit: AuditResponse,
    pdf_bytes: bytes,
    include_evidence_images: bool = True,
    corrected_summary: Optional[str] = None,
    ttl_days: int = 7,
) -> tuple[dict[str, Any], dict[str, tuple[bytes, str]], str]:
    """Create a sanitized read-only report payload, optional evidence images, and one-time revoke token."""
    now = time.time()
    clamped_days = max(1, min(30, int(ttl_days)))
    expires_epoch = int(now + clamped_days * 86400)
    revoke_token = secrets.token_urlsafe(24)

    evidence_blobs: dict[str, tuple[bytes, str]] = {}
    claim_key_map: dict[str, str] = {}
    omission_key_map: dict[str, str] = {}

    if include_evidence_images and pdf_bytes:
        # Prioritize contradicted claims, omissions, partial claims, then supported claims
        ordered_claims = sorted(
            [
                c
                for c in audit.claims
                if c.citation_verified and c.page_number is not None and c.evidence_quote
            ],
            key=lambda c: (
                0
                if c.verdict == Verdict.CONTRADICTED
                else (1 if c.verdict == Verdict.PARTIAL else 2),
                c.page_number or 999,
            ),
        )
        ordered_omissions = sorted(
            [o for o in audit.omissions if o.citation_verified and o.evidence_quote],
            key=lambda o: (0 if o.severity.value == "HIGH" else 1, o.page_number),
        )

        # Interleave top contradictions + omissions first so both always get screenshots
        render_queue: list[tuple[str, str, int, str, Verdict | str]] = []
        for c in ordered_claims:
            if c.verdict == Verdict.CONTRADICTED and c.page_number is not None and c.evidence_quote:
                render_queue.append(("claim", c.id, c.page_number, c.evidence_quote, c.verdict))
        for o in ordered_omissions:
            render_queue.append(("omission", o.id, o.page_number, o.evidence_quote, "OMISSION"))
        for c in ordered_claims:
            if c.verdict != Verdict.CONTRADICTED and c.page_number is not None and c.evidence_quote:
                render_queue.append(("claim", c.id, c.page_number, c.evidence_quote, c.verdict))

        for kind, item_id, page_num, quote, verdict in render_queue:
            if len(evidence_blobs) >= _MAX_EVIDENCE_IMAGES:
                break
            key = _sanitize_evidence_key(kind, item_id)
            if key in evidence_blobs:
                continue
            try:
                rendered = render_highlighted_page(
                    pdf_bytes=pdf_bytes,
                    page_number=page_num,
                    quote=quote,
                    verdict=verdict,
                    dpi=_EVIDENCE_RENDER_DPI,
                )
                blob, mime = _compress_evidence_image(rendered.png_bytes)
                evidence_blobs[key] = (blob, mime)
                if kind == "claim":
                    claim_key_map[item_id] = key
                else:
                    omission_key_map[item_id] = key
            except Exception:
                continue

    # Build sanitized copy of AuditResponse pointing ONLY to public report evidence URLs
    sanitized_claims = []
    for c in audit.claims:
        ev_key = claim_key_map.get(c.id)
        sanitized_claims.append(
            c.model_copy(
                update={
                    "highlight_image_url": (
                        f"/api/reports/{share_id}/evidence/{ev_key}" if ev_key else None
                    ),
                }
            )
        )

    sanitized_omissions = []
    for o in audit.omissions:
        ev_key = omission_key_map.get(o.id)
        sanitized_omissions.append(
            o.model_copy(
                update={
                    "highlight_image_url": (
                        f"/api/reports/{share_id}/evidence/{ev_key}" if ev_key else ""
                    ),
                }
            )
        )

    sanitized_audit = audit.model_copy(
        update={
            "audit_id": share_id,
            "claims": sanitized_claims,
            "omissions": sanitized_omissions,
            "model_used": "Demo Mode" if (audit.model_used or "").startswith("mock") else "ClaimAudit Verified",
            "inference": None,
        }
    )

    clean_corrected = (corrected_summary or "").strip() or None
    if clean_corrected and len(clean_corrected) > 12_000:
        clean_corrected = clean_corrected[:12_000]

    record: dict[str, Any] = {
        "share_id": share_id,
        "created_at": _iso_from_epoch(now),
        "expires_at": _iso_from_epoch(expires_epoch),
        "expires_epoch": expires_epoch,
        "include_evidence_images": bool(evidence_blobs),
        "evidence_image_count": len(evidence_blobs),
        "corrected_summary": clean_corrected,
        "revoke_token_hash": _hash_revoke_token(revoke_token),
        "audit": sanitized_audit.model_dump(mode="json"),
        "evidence_keys": sorted(evidence_blobs.keys()),
    }
    return record, evidence_blobs, revoke_token


@dataclass
class StoredEvidenceImage:
    data: bytes
    media_type: str


class PublicReportStore:
    """Stores shareable read-only audit reports in Upstash Redis REST or bounded local JSON files."""

    def __init__(
        self,
        *,
        redis_url: str = "",
        redis_token: str = "",
        local_dir: str = "",
        offline_mode: bool = False,
        key_prefix: str = "claimaudit:public-reports",
        max_local_reports: int = _MAX_REPORTS_LOCAL,
        http_transport: Optional[httpx.AsyncBaseTransport] = None,
    ) -> None:
        cleaned_url = (redis_url or "").strip().rstrip("/")
        parsed = urlparse(cleaned_url) if cleaned_url else None
        self._redis_url = (
            cleaned_url
            if (not offline_mode)
            and parsed is not None
            and parsed.scheme == "https"
            and parsed.netloc
            and (redis_token or "").strip()
            else ""
        )
        self._redis_token = (redis_token or "").strip() if self._redis_url else ""
        self._prefix = key_prefix.strip().strip(":") or "claimaudit:public-reports"
        self._max_local_reports = max(10, int(max_local_reports))
        self._transport = http_transport
        self._local_dir = (
            Path(local_dir).resolve()
            if (local_dir or "").strip()
            else Path(tempfile.gettempdir()) / "claimaudit_public_reports"
        )
        self._lock = asyncio.Lock()

    @property
    def backend_name(self) -> str:
        return "redis" if self._redis_url else "file"

    @staticmethod
    def validate_share_id(share_id: str) -> str:
        cleaned = (share_id or "").strip()
        if not _SHARE_ID_RE.fullmatch(cleaned):
            raise ValueError("Invalid report ID.")
        return cleaned

    @staticmethod
    def validate_evidence_key(evidence_key: str) -> str:
        cleaned = (evidence_key or "").strip()
        if not _EVIDENCE_KEY_RE.fullmatch(cleaned):
            raise ValueError("Invalid evidence key.")
        return cleaned

    def _meta_key(self, share_id: str) -> str:
        return f"{self._prefix}:{share_id}:meta"

    def _evidence_key(self, share_id: str, ev_key: str) -> str:
        return f"{self._prefix}:{share_id}:ev:{ev_key}"

    def _local_report_dir(self, share_id: str) -> Path:
        safe_id = self.validate_share_id(share_id)
        target = (self._local_dir / safe_id).resolve()
        if self._local_dir.resolve() not in target.parents:
            raise ValueError("Invalid report path.")
        return target

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._redis_token}",
            "Content-Type": "application/json",
        }

    async def _redis_cmd(self, client: httpx.AsyncClient, *args: Any) -> Any:
        resp = await client.post(self._redis_url, headers=self._headers(), json=list(args))
        resp.raise_for_status()
        payload = resp.json()
        if not isinstance(payload, dict) or "error" in payload:
            raise ValueError("Upstash Redis command failed.")
        return payload.get("result")

    def _prune_local_dir_sync(self) -> None:
        if not self._local_dir.exists():
            return
        now = time.time()
        entries: list[tuple[float, Path]] = []
        for child in self._local_dir.iterdir():
            if not child.is_dir():
                continue
            meta_file = child / "meta.json"
            if not meta_file.is_file():
                continue
            try:
                data = json.loads(meta_file.read_text(encoding="utf-8"))
                exp = float(data.get("expires_epoch", 0))
                if exp and exp < now:
                    self._remove_dir_sync(child)
                    continue
                entries.append((meta_file.stat().st_mtime, child))
            except Exception:
                self._remove_dir_sync(child)
        if len(entries) > self._max_local_reports:
            entries.sort(key=lambda item: item[0])
            for _, old_dir in entries[: len(entries) - self._max_local_reports]:
                self._remove_dir_sync(old_dir)

    @staticmethod
    def _remove_dir_sync(path: Path) -> None:
        if not path.exists():
            return
        for item in path.iterdir():
            try:
                item.unlink()
            except OSError:
                pass
        try:
            path.rmdir()
        except OSError:
            pass

    async def save_report(
        self,
        *,
        audit: AuditResponse,
        pdf_bytes: bytes,
        include_evidence_images: bool = True,
        corrected_summary: Optional[str] = None,
        ttl_days: int = 7,
    ) -> tuple[dict[str, Any], str, str]:
        """Create and persist a read-only public report snapshot.

        Returns `(record_dict, revoke_token, storage_backend)`.
        """
        share_id = secrets.token_urlsafe(9)
        record, evidence_blobs, revoke_token = await asyncio.to_thread(
            build_public_report_snapshot,
            share_id=share_id,
            audit=audit,
            pdf_bytes=pdf_bytes,
            include_evidence_images=include_evidence_images,
            corrected_summary=corrected_summary,
            ttl_days=ttl_days,
        )
        expires_epoch = int(record["expires_epoch"])
        meta_json = json.dumps(record, separators=(",", ":"), ensure_ascii=False)

        if self._redis_url:
            try:
                async with httpx.AsyncClient(
                    timeout=_REQUEST_TIMEOUT_SECONDS, transport=self._transport
                ) as client:
                    await self._redis_cmd(
                        client, "SET", self._meta_key(share_id), meta_json, "EXAT", expires_epoch
                    )
                    for ev_key, (blob, mime) in evidence_blobs.items():
                        encoded = json.dumps(
                            {"mime": mime, "b64": base64.b64encode(blob).decode("ascii")},
                            separators=(",", ":"),
                        )
                        if len(encoded) <= _REDIS_CHUNK_BYTES:
                            await self._redis_cmd(
                                client,
                                "SET",
                                self._evidence_key(share_id, ev_key),
                                encoded,
                                "EXAT",
                                expires_epoch,
                            )
                return record, revoke_token, "redis"
            except Exception:
                # Fall back to local file persistence if Redis is transiently unreachable
                pass

        async with self._lock:
            await asyncio.to_thread(
                self._save_local_sync, share_id, meta_json, evidence_blobs
            )
        return record, revoke_token, "file"

    def _save_local_sync(
        self,
        share_id: str,
        meta_json: str,
        evidence_blobs: dict[str, tuple[bytes, str]],
    ) -> None:
        self._local_dir.mkdir(parents=True, exist_ok=True)
        self._prune_local_dir_sync()
        report_dir = self._local_report_dir(share_id)
        report_dir.mkdir(parents=True, exist_ok=True)
        tmp_meta = report_dir / "meta.json.tmp"
        tmp_meta.write_text(meta_json, encoding="utf-8")
        os.replace(tmp_meta, report_dir / "meta.json")
        for ev_key, (blob, mime) in evidence_blobs.items():
            ext = ".jpg" if mime == "image/jpeg" else ".png"
            (report_dir / f"{ev_key}{ext}").write_bytes(blob)

    async def get_report_record(self, share_id: str) -> Optional[dict[str, Any]]:
        try:
            safe_id = self.validate_share_id(share_id)
        except ValueError:
            return None

        if self._redis_url:
            try:
                async with httpx.AsyncClient(
                    timeout=_REQUEST_TIMEOUT_SECONDS, transport=self._transport
                ) as client:
                    raw = await self._redis_cmd(client, "GET", self._meta_key(safe_id))
                if isinstance(raw, str) and raw:
                    data = json.loads(raw)
                    if float(data.get("expires_epoch", 0)) >= time.time():
                        return data
                    return None
            except Exception:
                pass

        return await asyncio.to_thread(self._load_local_meta_sync, safe_id)

    def _load_local_meta_sync(self, share_id: str) -> Optional[dict[str, Any]]:
        try:
            report_dir = self._local_report_dir(share_id)
        except ValueError:
            return None
        meta_file = report_dir / "meta.json"
        if not meta_file.is_file():
            return None
        try:
            data = json.loads(meta_file.read_text(encoding="utf-8"))
        except Exception:
            return None
        if float(data.get("expires_epoch", 0)) < time.time():
            self._remove_dir_sync(report_dir)
            return None
        return data

    async def get_public_report(self, share_id: str) -> Optional[PublicReportResponse]:
        record = await self.get_report_record(share_id)
        if record is None:
            return None
        audit = AuditResponse.model_validate(record["audit"])
        return PublicReportResponse(
            share_id=record["share_id"],
            created_at=record["created_at"],
            expires_at=record["expires_at"],
            include_evidence_images=bool(record.get("include_evidence_images")),
            evidence_image_count=int(record.get("evidence_image_count", 0)),
            corrected_summary=record.get("corrected_summary"),
            audit=audit,
        )

    async def get_evidence_image(
        self, share_id: str, evidence_key: str
    ) -> Optional[StoredEvidenceImage]:
        try:
            safe_id = self.validate_share_id(share_id)
            safe_ev = self.validate_evidence_key(evidence_key)
        except ValueError:
            return None

        # Verify report itself is still live & unrevoked
        record = await self.get_report_record(safe_id)
        if record is None or safe_ev not in (record.get("evidence_keys") or []):
            return None

        if self._redis_url:
            try:
                async with httpx.AsyncClient(
                    timeout=_REQUEST_TIMEOUT_SECONDS, transport=self._transport
                ) as client:
                    raw = await self._redis_cmd(
                        client, "GET", self._evidence_key(safe_id, safe_ev)
                    )
                if isinstance(raw, str) and raw:
                    parsed = json.loads(raw)
                    mime = parsed.get("mime", "image/png")
                    blob = base64.b64decode(parsed["b64"])
                    return StoredEvidenceImage(data=blob, media_type=mime)
            except Exception:
                pass

        return await asyncio.to_thread(self._load_local_evidence_sync, safe_id, safe_ev)

    def _load_local_evidence_sync(
        self, share_id: str, evidence_key: str
    ) -> Optional[StoredEvidenceImage]:
        try:
            report_dir = self._local_report_dir(share_id)
        except ValueError:
            return None
        for ext, mime in ((".jpg", "image/jpeg"), (".png", "image/png")):
            candidate = report_dir / f"{evidence_key}{ext}"
            if candidate.is_file():
                return StoredEvidenceImage(data=candidate.read_bytes(), media_type=mime)
        return None

    async def revoke_report(self, share_id: str, revoke_token: str) -> tuple[bool, str]:
        """Delete a public report if `revoke_token` matches its stored SHA-256 hash."""
        try:
            safe_id = self.validate_share_id(share_id)
        except ValueError:
            return False, "not_found"

        record = await self.get_report_record(safe_id)
        if record is None:
            return False, "not_found"

        expected_hash = str(record.get("revoke_token_hash") or "")
        provided_hash = _hash_revoke_token((revoke_token or "").strip())
        if not expected_hash or not hmac.compare_digest(expected_hash, provided_hash):
            return False, "forbidden"

        ev_keys = list(record.get("evidence_keys") or [])
        if self._redis_url:
            try:
                async with httpx.AsyncClient(
                    timeout=_REQUEST_TIMEOUT_SECONDS, transport=self._transport
                ) as client:
                    keys_to_del = [self._meta_key(safe_id)] + [
                        self._evidence_key(safe_id, ek) for ek in ev_keys
                    ]
                    await self._redis_cmd(client, "DEL", *keys_to_del)
            except Exception:
                pass

        async with self._lock:
            await asyncio.to_thread(self._delete_local_sync, safe_id)

        return True, "revoked"

    def _delete_local_sync(self, share_id: str) -> None:
        try:
            report_dir = self._local_report_dir(share_id)
        except ValueError:
            return
        self._remove_dir_sync(report_dir)
