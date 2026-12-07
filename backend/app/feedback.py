"""Anonymous, text-free feedback labels (👍/👎) for improving the deterministic verifier.

Privacy contract (mirrored in the /privacy page):
- NEVER stores document text, summary text, claim text, quotes, filenames, URLs,
  IP addresses, cookies, or API keys.
- Stores only enum labels and numeric verifier signals (verdict, claim type,
  match confidence, page count, input type, lens, trust score, ...).
- Audit IDs are replaced by a keyed hash with a per-process random salt, so
  labels from the same audit can be grouped but cannot be linked back to a
  session after the server restarts.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import secrets
import threading
import uuid
from collections import Counter, deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

from .schemas import (
    AuditedClaim,
    AuditResponse,
    FeedbackItemType,
    FeedbackReason,
    FeedbackRequest,
    FeedbackVote,
    VerifiedOmission,
)

logger = logging.getLogger("claimaudit.feedback")

FEEDBACK_SCHEMA_VERSION = 1
MAX_EVENTS_IN_MEMORY = 5000
MAX_EVENTS_PER_VISITOR_PER_DAY = 300
LOG_PREFIX = "CLAIMAUDIT_FEEDBACK "

# Built-in synthetic demo packs are not user content, so their IDs may be recorded.
BUILTIN_SAMPLE_IDS = frozenset({"earnings_q3", "clinical_ml", "student_lease"})
SOURCE_KINDS = frozenset({"pdf", "docx", "photo", "url", "text", "sample", "unknown"})


def _confidence_bucket(value: float) -> str:
    if value >= 0.99:
        return ">=0.99"
    if value >= 0.95:
        return "0.95-0.99"
    if value >= 0.90:
        return "0.90-0.95"
    if value >= 0.85:
        return "0.85-0.90"
    if value > 0:
        return "<0.85"
    return "none"


def build_feedback_record(
    *,
    payload: FeedbackRequest,
    audit: AuditResponse,
    audit_ref: str,
    claim: Optional[AuditedClaim] = None,
    omission: Optional[VerifiedOmission] = None,
    source_kind: str = "unknown",
    sample_id: Optional[str] = None,
    is_reaudit: bool = False,
    demo_mode: bool = False,
) -> dict[str, Any]:
    """Build a strictly text-free feedback record from verifier metadata."""
    if payload.vote == FeedbackVote.UP:
        reason = FeedbackReason.CORRECT
    else:
        reason = payload.reason or FeedbackReason.OTHER

    expected_verdict = (
        payload.expected_verdict.value
        if (
            payload.vote == FeedbackVote.DOWN
            and payload.item_type == FeedbackItemType.CLAIM
            and payload.expected_verdict is not None
        )
        else None
    )

    record: dict[str, Any] = {
        "v": FEEDBACK_SCHEMA_VERSION,
        "event_id": uuid.uuid4().hex,
        "ts": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "client": payload.client.value,
        "audit_ref": audit_ref,
        "item_type": payload.item_type.value,
        "item_id": payload.item_id,
        "vote": payload.vote.value,
        "reason": reason.value,
        "expected_verdict": expected_verdict,
        "doc": {
            "page_count": audit.page_count,
            "source_kind": source_kind if source_kind in SOURCE_KINDS else "unknown",
            "sample_id": sample_id if sample_id in BUILTIN_SAMPLE_IDS else None,
            "lens": audit.lens,
            "ocr_used": audit.ocr_used,
            "vision_ocr_used": audit.vision_ocr_used,
            "scanned_warning": audit.scanned_pdf_warning,
            "generated_summary": audit.generated_summary,
            "is_reaudit": is_reaudit,
            "demo_mode": demo_mode,
        },
        "audit": {
            "trust_score": audit.trust_score,
            "claims_total": len(audit.claims),
            "omissions_total": len(audit.omissions),
            "counts": audit.counts.model_dump(),
        },
        "model": audit.model_used,
    }

    if claim is not None:
        numeric = claim.numeric_diff
        record["item"] = {
            "verdict": claim.verdict.value,
            "claim_type": claim.claim_type.value,
            "citation_verified": claim.citation_verified,
            "unverified_citation": claim.unverified_citation,
            "reanchored": claim.reanchored_from_page is not None,
            "page_number": claim.page_number,
            "match_confidence": round(float(claim.match_confidence), 3),
            "confidence_bucket": _confidence_bucket(float(claim.match_confidence)),
            "has_numeric": bool(numeric and numeric.has_numeric),
            "numeric_discrepancy": bool(numeric and numeric.discrepancy_detected),
            "claimed_number_count": len(numeric.claimed_numbers) if numeric else 0,
        }
    elif omission is not None:
        record["item"] = {
            "verdict": "OMISSION",
            "omission_category": omission.category.value,
            "omission_severity": omission.severity.value,
            "citation_verified": omission.citation_verified,
            "reanchored": omission.reanchored_from_page is not None,
            "page_number": omission.page_number,
            "match_confidence": round(float(omission.match_confidence), 3),
            "confidence_bucket": _confidence_bucket(float(omission.match_confidence)),
            "has_key_value": bool(omission.key_value),
        }
    return record


class FeedbackStore:
    """Thread-safe sink for anonymous feedback: memory ring buffer + JSONL + stdout + webhook."""

    def __init__(
        self,
        log_path: Optional[Path] = None,
        emit_stdout: bool = True,
        webhook_url: str = "",
        max_events: int = MAX_EVENTS_IN_MEMORY,
    ) -> None:
        self.log_path = log_path
        self.emit_stdout = emit_stdout
        self.webhook_url = self._validate_webhook(webhook_url)
        self._events: deque[dict[str, Any]] = deque(maxlen=max(1, max_events))
        self._lock = threading.Lock()
        self._salt = secrets.token_bytes(32)
        self._last_vote: dict[tuple[str, str, str, str], tuple[str, str, Optional[str]]] = {}
        self._day_key = self._today()
        self._per_visitor_counts: Counter[str] = Counter()
        self._pending_tasks: set[asyncio.Task] = set()

    @staticmethod
    def _today() -> str:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")

    @staticmethod
    def _validate_webhook(url: str) -> str:
        cleaned = (url or "").strip()
        if not cleaned:
            return ""
        parsed = urlparse(cleaned)
        if parsed.scheme != "https" or not parsed.netloc:
            logger.warning("Ignoring FEEDBACK_WEBHOOK_URL: must be an https:// URL.")
            return ""
        return cleaned

    def audit_ref(self, audit_id: str) -> str:
        """Keyed hash of the audit ID (unlinkable after restart because the salt is per-process)."""
        return hmac.new(self._salt, audit_id.encode("utf-8"), hashlib.sha256).hexdigest()[:16]

    def _visitor_key(self, visitor_key: str) -> str:
        return hmac.new(self._salt, visitor_key.encode("utf-8"), hashlib.sha256).hexdigest()[:16]

    def check_rate_limit(self, visitor_key: str) -> bool:
        """Return False when this visitor exceeded today's feedback cap (in-memory only)."""
        hashed = self._visitor_key(visitor_key)
        with self._lock:
            today = self._today()
            if today != self._day_key:
                self._day_key = today
                self._per_visitor_counts.clear()
            return self._per_visitor_counts[hashed] < MAX_EVENTS_PER_VISITOR_PER_DAY

    def is_duplicate(
        self, visitor_key: str, audit_id: str, item_type: str, item_id: str, signature: tuple
    ) -> bool:
        key = (self._visitor_key(visitor_key), self.audit_ref(audit_id), item_type, item_id)
        with self._lock:
            return self._last_vote.get(key) == signature

    def record(
        self,
        record: dict[str, Any],
        visitor_key: str,
        audit_id: str,
        signature: tuple,
    ) -> None:
        key = (
            self._visitor_key(visitor_key),
            self.audit_ref(audit_id),
            record["item_type"],
            record["item_id"],
        )
        with self._lock:
            self._events.append(record)
            self._last_vote[key] = signature
            self._per_visitor_counts[key[0]] += 1
            if len(self._last_vote) > MAX_EVENTS_IN_MEMORY * 2:
                # Drop oldest half of dedupe keys to bound memory
                for stale in list(self._last_vote.keys())[: MAX_EVENTS_IN_MEMORY]:
                    self._last_vote.pop(stale, None)

        line = json.dumps(record, separators=(",", ":"), ensure_ascii=True)
        if self.emit_stdout:
            print(LOG_PREFIX + line, flush=True)
        if self.log_path is not None:
            try:
                self.log_path.parent.mkdir(parents=True, exist_ok=True)
                with self._lock, self.log_path.open("a", encoding="utf-8") as fh:
                    fh.write(line + "\n")
            except OSError as exc:  # pragma: no cover - disk issues must not break the API
                logger.warning("Could not append feedback to %s: %s", self.log_path, exc)
        if self.webhook_url:
            self._schedule_webhook(record)

    def _schedule_webhook(self, record: dict[str, Any]) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        task = loop.create_task(self._post_webhook(record))
        self._pending_tasks.add(task)
        task.add_done_callback(self._pending_tasks.discard)

    async def _post_webhook(self, record: dict[str, Any]) -> None:
        try:
            import httpx

            async with httpx.AsyncClient(timeout=4.0, follow_redirects=False) as client:
                await client.post(self.webhook_url, json=record)
        except Exception as exc:  # pragma: no cover - best effort only
            logger.warning("Feedback webhook delivery failed: %s", exc.__class__.__name__)

    def events(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._events)

    def load_persisted(self, limit: int = MAX_EVENTS_IN_MEMORY) -> list[dict[str, Any]]:
        """Read back the JSONL log (falls back to memory if no file is configured)."""
        if self.log_path is None or not self.log_path.is_file():
            return self.events()
        rows: deque[dict[str, Any]] = deque(maxlen=limit)
        with self.log_path.open("r", encoding="utf-8") as fh:
            for raw in fh:
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    rows.append(json.loads(raw))
                except json.JSONDecodeError:
                    continue
        return list(rows)

    def clear(self) -> None:
        with self._lock:
            self._events.clear()
            self._last_vote.clear()
            self._per_visitor_counts.clear()


def summarize_feedback(events: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate labels into the error-analysis views that matter for the verifier."""
    total = len(events)
    votes = Counter(e.get("vote") for e in events)
    reasons = Counter(e.get("reason") for e in events if e.get("vote") == FeedbackVote.DOWN.value)

    def _rate_table(key_fn) -> dict[str, dict[str, Any]]:
        buckets: dict[str, Counter] = {}
        for e in events:
            k = key_fn(e)
            if k is None:
                continue
            buckets.setdefault(str(k), Counter())[e.get("vote")] += 1
        table: dict[str, dict[str, Any]] = {}
        for k, c in sorted(buckets.items()):
            n = c["up"] + c["down"]
            table[k] = {
                "up": c["up"],
                "down": c["down"],
                "down_rate": round(c["down"] / n, 3) if n else 0.0,
            }
        return table

    confusion: Counter[str] = Counter()
    for e in events:
        if e.get("vote") == "down" and e.get("expected_verdict"):
            confusion[f"{(e.get('item') or {}).get('verdict')}->{e['expected_verdict']}"] += 1

    return {
        "total": total,
        "up": votes.get("up", 0),
        "down": votes.get("down", 0),
        "down_rate": round(votes.get("down", 0) / total, 3) if total else 0.0,
        "down_reasons": dict(reasons.most_common()),
        "by_verdict": _rate_table(lambda e: (e.get("item") or {}).get("verdict")),
        "by_claim_type": _rate_table(lambda e: (e.get("item") or {}).get("claim_type")),
        "by_confidence_bucket": _rate_table(lambda e: (e.get("item") or {}).get("confidence_bucket")),
        "by_reanchored": _rate_table(lambda e: (e.get("item") or {}).get("reanchored")),
        "by_source_kind": _rate_table(lambda e: (e.get("doc") or {}).get("source_kind")),
        "by_lens": _rate_table(lambda e: (e.get("doc") or {}).get("lens")),
        "by_model": _rate_table(lambda e: e.get("model")),
        "by_item_type": _rate_table(lambda e: e.get("item_type")),
        "verdict_confusion": dict(confusion.most_common()),
    }


__all__ = [
    "FeedbackStore",
    "FeedbackItemType",
    "build_feedback_record",
    "summarize_feedback",
    "LOG_PREFIX",
]
