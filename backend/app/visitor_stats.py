"""Privacy-first anonymous visitor & page-view counter for ClaimAudit.

Supports three storage tiers (selected automatically):
1. Upstash Redis REST API (``UPSTASH_REDIS_REST_URL`` + ``UPSTASH_REDIS_REST_TOKEN``)
   — atomic ``INCR`` + HyperLogLog ``PFADD``/``PFCOUNT``, persists across Render Free Tier restarts.
2. Local JSON file (``VISITOR_STATS_PATH``)
   — atomic temp-file writes, persists across container restarts when backed by a volume/disk.
3. Ephemeral in-memory fallback (zero configuration)
   — works out of the box locally; resets on process restart (reported via ``persistent=False``).

Privacy guarantees:
- Never stores raw IP addresses, raw cookies, document text, filenames, or User-Agent strings.
- Unique visitors are tracked strictly via truncated HMAC-SHA256 digests (or Redis HyperLogLog).
- Known bots, crawlers, and health-check probes are ignored during increment.
- Completely disabled when ``OFFLINE_PRIVACY_MODE=true`` or ``VISITOR_COUNTER_ENABLED=false``.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import tempfile
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

import httpx

logger = logging.getLogger(__name__)

MAX_STORED_DIGESTS = 100_000
MAX_COOLDOWN_ENTRIES = 10_000
_UPSTASH_TIMEOUT_SECONDS = 2.5
VALID_FUNNEL_EVENTS = ("sample_clicked", "evidence_opened", "custom_audit_started")

_BOT_UA_RE = re.compile(
    r"(?:"
    r"bot\b|crawler|spider|slurp|bingpreview|mediapartners-google|adsbot|"
    r"facebookexternalhit|twitterbot|linkedinbot|slackbot|discordbot|whatsapp|telegrambot|"
    r"curl/|wget/|python-requests|python-urllib|python-httpx|go-http-client|java/|apache-httpclient|"
    r"uptime|pingdom|statuscake|datadog|newrelic|betterstack|checkly|render/|kube-probe|"
    r"headlesschrome|phantomjs|lighthouse|pagespeed"
    r")",
    re.IGNORECASE,
)


def is_bot_user_agent(user_agent: Optional[str]) -> bool:
    """Return True if the request User-Agent looks like an automated bot or health probe."""
    ua = (user_agent or "").strip()
    if not ua:
        return True
    return bool(_BOT_UA_RE.search(ua))


@dataclass(frozen=True)
class VisitorStatsSnapshot:
    """Public aggregate visitor counter payload (never contains PII)."""

    enabled: bool
    unique_visitors: int
    total_views: int
    today_visitors: int
    today_views: int
    persistent: bool
    backend: str
    counted: bool = False


@dataclass(frozen=True)
class AdoptionMetricsSnapshot:
    """Privacy-preserving aggregate adoption & audit completion metrics (zero PII or text)."""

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


class VisitorStatsStore:
    """Thread-safe anonymous visitor counter with optional file or Upstash Redis persistence."""

    def __init__(
        self,
        *,
        file_path: Optional[Path] = None,
        hash_salt: str = "",
        upstash_url: str = "",
        upstash_token: str = "",
        key_prefix: str = "claimaudit",
        view_cooldown_seconds: float = 15.0,
        new_cookie_ip_cooldown_seconds: float = 600.0,
        http_transport: Optional[httpx.AsyncBaseTransport] = None,
    ) -> None:
        self._lock = threading.Lock()
        self._file_path: Optional[Path] = file_path
        self._key_prefix = (key_prefix or "claimaudit").strip().strip(":") or "claimaudit"
        self._view_cooldown_seconds = max(0.0, float(view_cooldown_seconds))
        self._new_cookie_ip_cooldown_seconds = max(0.0, float(new_cookie_ip_cooldown_seconds))
        self._http_transport = http_transport

        cleaned_url = (upstash_url or "").strip().rstrip("/")
        cleaned_token = (upstash_token or "").strip()
        parsed = urlparse(cleaned_url) if cleaned_url else None
        if (
            cleaned_url
            and cleaned_token
            and parsed is not None
            and parsed.scheme == "https"
            and parsed.netloc
        ):
            self._upstash_url = cleaned_url
            self._upstash_token = cleaned_token
        else:
            if cleaned_url and not (parsed and parsed.scheme == "https" and parsed.netloc):
                logger.warning("Ignoring invalid UPSTASH_REDIS_REST_URL (must be https://).")
            self._upstash_url = ""
            self._upstash_token = ""

        self._explicit_salt = (hash_salt or "").strip()
        self._salt: str = self._init_salt()

        self._total_views: int = 0
        self._unique_overflow: int = 0
        self._visitor_digests: set[str] = set()
        self._day_key: str = self._current_day_key()
        self._today_views: int = 0
        self._today_digests: set[str] = set()
        self._returning_visitor_digests: set[str] = set()
        self._audits_completed: int = 0
        self._live_audits_completed: int = 0
        self._demo_audits_completed: int = 0
        self._nebius_audits_completed: int = 0
        self._reaudits_completed: int = 0
        self._auditor_digests: set[str] = set()
        self._returning_auditor_digests: set[str] = set()
        self._funnel_counts: dict[str, int] = {ev: 0 for ev in VALID_FUNNEL_EVENTS}
        self._funnel_digests: dict[str, set[str]] = {ev: set() for ev in VALID_FUNNEL_EVENTS}

        # In-memory anti-spam cooldown maps (monotonic timestamps, keyed by hashed IDs only)
        self._recent_views: dict[str, float] = {}
        self._recent_new_cookie_ips: dict[str, float] = {}

        if self._file_path is not None:
            self._load_file_locked()

    @staticmethod
    def _current_day_key() -> str:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")

    def _init_salt(self) -> str:
        if self._explicit_salt:
            return self._explicit_salt
        if self._upstash_token:
            # Stable across restarts whenever the same Upstash token is configured.
            return hashlib.sha256(
                f"claimaudit-visitor-salt:{self._upstash_token}".encode("utf-8")
            ).hexdigest()
        return secrets.token_hex(16)

    @property
    def uses_upstash(self) -> bool:
        return bool(self._upstash_url and self._upstash_token)

    def _digest(self, namespace: str, value: str) -> str:
        return hmac.new(
            self._salt.encode("utf-8"),
            f"{namespace}:{value}".encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()[:24]

    def _rollover_day_locked(self) -> None:
        today = self._current_day_key()
        if today != self._day_key:
            self._day_key = today
            self._today_views = 0
            self._today_digests.clear()

    def _prune_cooldowns_locked(self, now: float) -> None:
        if len(self._recent_views) > MAX_COOLDOWN_ENTRIES:
            cutoff = now - max(self._view_cooldown_seconds, 1.0)
            self._recent_views = {k: ts for k, ts in self._recent_views.items() if ts >= cutoff}
            if len(self._recent_views) > MAX_COOLDOWN_ENTRIES:
                self._recent_views.clear()
        if len(self._recent_new_cookie_ips) > MAX_COOLDOWN_ENTRIES:
            cutoff = now - max(self._new_cookie_ip_cooldown_seconds, 1.0)
            self._recent_new_cookie_ips = {
                k: ts for k, ts in self._recent_new_cookie_ips.items() if ts >= cutoff
            }
            if len(self._recent_new_cookie_ips) > MAX_COOLDOWN_ENTRIES:
                self._recent_new_cookie_ips.clear()

    def _check_and_mark_cooldown_locked(
        self,
        *,
        visitor_digest: str,
        ip_digest: str,
        is_new_cookie: bool,
    ) -> bool:
        """Return True if this visit should be counted; False if throttled."""
        now = time.monotonic()
        self._prune_cooldowns_locked(now)

        if self._view_cooldown_seconds > 0:
            last_view = self._recent_views.get(visitor_digest)
            if last_view is not None and (now - last_view) < self._view_cooldown_seconds:
                return False

        if is_new_cookie and self._new_cookie_ip_cooldown_seconds > 0:
            last_new = self._recent_new_cookie_ips.get(ip_digest)
            if last_new is not None and (now - last_new) < self._new_cookie_ip_cooldown_seconds:
                return False
            self._recent_new_cookie_ips[ip_digest] = now

        self._recent_views[visitor_digest] = now
        return True

    def _load_file_locked(self) -> None:
        if self._file_path is None or not self._file_path.is_file():
            return
        try:
            raw = json.loads(self._file_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return
            file_salt = raw.get("salt")
            if not self._explicit_salt and isinstance(file_salt, str) and len(file_salt) >= 16:
                self._salt = file_salt
            self._total_views = max(0, int(raw.get("total_views", 0) or 0))
            self._unique_overflow = max(0, int(raw.get("unique_overflow", 0) or 0))
            digests = raw.get("visitor_digests")
            if isinstance(digests, list):
                self._visitor_digests = {
                    str(d)[:24] for d in digests[:MAX_STORED_DIGESTS] if isinstance(d, str) and d
                }
            ret_vis = raw.get("returning_visitor_digests")
            if isinstance(ret_vis, list):
                self._returning_visitor_digests = {
                    str(d)[:24] for d in ret_vis[:MAX_STORED_DIGESTS] if isinstance(d, str) and d
                }
            self._audits_completed = max(0, int(raw.get("audits_completed", 0) or 0))
            self._live_audits_completed = max(0, int(raw.get("live_audits_completed", 0) or 0))
            self._demo_audits_completed = max(0, int(raw.get("demo_audits_completed", 0) or 0))
            self._nebius_audits_completed = max(0, int(raw.get("nebius_audits_completed", 0) or 0))
            self._reaudits_completed = max(0, int(raw.get("reaudits_completed", 0) or 0))
            aud_digests = raw.get("auditor_digests")
            if isinstance(aud_digests, list):
                self._auditor_digests = {
                    str(d)[:24] for d in aud_digests[:MAX_STORED_DIGESTS] if isinstance(d, str) and d
                }
            ret_aud = raw.get("returning_auditor_digests")
            if isinstance(ret_aud, list):
                self._returning_auditor_digests = {
                    str(d)[:24] for d in ret_aud[:MAX_STORED_DIGESTS] if isinstance(d, str) and d
                }
            funnel_counts = raw.get("funnel_counts")
            if isinstance(funnel_counts, dict):
                for ev in VALID_FUNNEL_EVENTS:
                    self._funnel_counts[ev] = max(0, int(funnel_counts.get(ev, 0) or 0))
            funnel_digests = raw.get("funnel_digests")
            if isinstance(funnel_digests, dict):
                for ev in VALID_FUNNEL_EVENTS:
                    vals = funnel_digests.get(ev)
                    if isinstance(vals, list):
                        self._funnel_digests[ev] = {
                            str(d)[:24]
                            for d in vals[:MAX_STORED_DIGESTS]
                            if isinstance(d, str) and d
                        }
            today = self._current_day_key()
            if raw.get("day_key") == today:
                self._day_key = today
                self._today_views = max(0, int(raw.get("today_views", 0) or 0))
                today_digests = raw.get("today_digests")
                if isinstance(today_digests, list):
                    self._today_digests = {
                        str(d)[:24]
                        for d in today_digests[:MAX_STORED_DIGESTS]
                        if isinstance(d, str) and d
                    }
        except Exception as exc:
            logger.warning("Could not load visitor stats file %s: %s", self._file_path, exc)

    def _save_file_locked(self) -> bool:
        if self._file_path is None:
            return False
        payload = {
            "version": 2,
            "salt": self._salt,
            "total_views": self._total_views,
            "unique_overflow": self._unique_overflow,
            "visitor_digests": sorted(self._visitor_digests),
            "returning_visitor_digests": sorted(self._returning_visitor_digests),
            "day_key": self._day_key,
            "today_views": self._today_views,
            "today_digests": sorted(self._today_digests),
            "audits_completed": self._audits_completed,
            "live_audits_completed": self._live_audits_completed,
            "demo_audits_completed": self._demo_audits_completed,
            "nebius_audits_completed": self._nebius_audits_completed,
            "reaudits_completed": self._reaudits_completed,
            "auditor_digests": sorted(self._auditor_digests),
            "returning_auditor_digests": sorted(self._returning_auditor_digests),
            "funnel_counts": dict(self._funnel_counts),
            "funnel_digests": {ev: sorted(self._funnel_digests[ev]) for ev in VALID_FUNNEL_EVENTS},
        }
        tmp_path: Optional[str] = None
        try:
            self._file_path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_path = tempfile.mkstemp(
                prefix=".visitor_stats_",
                suffix=".tmp",
                dir=str(self._file_path.parent),
            )
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, separators=(",", ":"), ensure_ascii=True)
            os.replace(tmp_path, self._file_path)
            return True
        except Exception as exc:
            logger.warning("Could not persist visitor stats file %s: %s", self._file_path, exc)
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
            return False

    def _local_snapshot_locked(self, *, counted: bool, persisted: bool) -> VisitorStatsSnapshot:
        return VisitorStatsSnapshot(
            enabled=True,
            unique_visitors=self._unique_overflow + len(self._visitor_digests),
            total_views=self._total_views,
            today_visitors=len(self._today_digests),
            today_views=self._today_views,
            persistent=persisted,
            backend="file" if persisted else "memory",
            counted=counted,
        )

    def _record_local_locked(self, visitor_digest: str) -> VisitorStatsSnapshot:
        self._rollover_day_locked()
        self._total_views += 1
        self._today_views += 1
        seen_before = visitor_digest in self._visitor_digests
        seen_today = visitor_digest in self._today_digests
        if not seen_before:
            if len(self._visitor_digests) < MAX_STORED_DIGESTS:
                self._visitor_digests.add(visitor_digest)
            else:
                self._unique_overflow += 1
        elif not seen_today and len(self._returning_visitor_digests) < MAX_STORED_DIGESTS:
            # Returning visitor seen on a prior UTC day
            self._returning_visitor_digests.add(visitor_digest)
        if not seen_today and len(self._today_digests) < MAX_STORED_DIGESTS:
            self._today_digests.add(visitor_digest)
        persisted = self._save_file_locked() if self._file_path is not None else False
        return self._local_snapshot_locked(counted=True, persisted=persisted)

    async def _upstash_pipeline(self, commands: list[list[Any]]) -> list[Any]:
        headers = {
            "Authorization": f"Bearer {self._upstash_token}",
            "Content-Type": "application/json",
        }
        async with httpx.AsyncClient(
            timeout=_UPSTASH_TIMEOUT_SECONDS,
            transport=self._http_transport,
        ) as client:
            resp = await client.post(
                f"{self._upstash_url}/pipeline",
                headers=headers,
                json=commands,
            )
            resp.raise_for_status()
            data = resp.json()
        if not isinstance(data, list) or len(data) != len(commands):
            raise ValueError("Unexpected Upstash Redis pipeline response shape.")
        results: list[Any] = []
        for item in data:
            if not isinstance(item, dict) or "error" in item:
                raise ValueError(f"Upstash command error: {item}")
            results.append(item.get("result"))
        return results

    @staticmethod
    def _safe_int(value: Any) -> int:
        if value is None:
            return 0
        try:
            return max(0, int(value))
        except (TypeError, ValueError):
            return 0

    def _redis_keys(self, day_key: str) -> tuple[str, str, str, str]:
        p = self._key_prefix
        return (
            f"{p}:visits:total_views",
            f"{p}:visits:unique_visitors",
            f"{p}:visits:day:{day_key}:views",
            f"{p}:visits:day:{day_key}:visitors",
        )

    def _metric_redis_keys(self) -> dict[str, str]:
        p = self._key_prefix
        return {
            "returning_visitors": f"{p}:metrics:returning_visitors",
            "audits_completed": f"{p}:metrics:audits_completed",
            "live_audits_completed": f"{p}:metrics:live_audits_completed",
            "demo_audits_completed": f"{p}:metrics:demo_audits_completed",
            "nebius_audits_completed": f"{p}:metrics:nebius_audits_completed",
            "reaudits_completed": f"{p}:metrics:reaudits_completed",
            "unique_auditors": f"{p}:metrics:unique_auditors",
            "returning_auditors": f"{p}:metrics:returning_auditors",
            "funnel_sample_clicked": f"{p}:funnel:sample_clicked:count",
            "funnel_evidence_opened": f"{p}:funnel:evidence_opened:count",
            "funnel_custom_audit_started": f"{p}:funnel:custom_audit_started:count",
            "funnel_unique_sample_clickers": f"{p}:funnel:sample_clicked:unique",
            "funnel_unique_evidence_openers": f"{p}:funnel:evidence_opened:unique",
            "funnel_unique_custom_auditors": f"{p}:funnel:custom_audit_started:unique",
        }

    async def get_snapshot(self, *, enabled: bool = True) -> VisitorStatsSnapshot:
        """Read current aggregate visitor statistics without incrementing."""
        if not enabled:
            return VisitorStatsSnapshot(
                enabled=False,
                unique_visitors=0,
                total_views=0,
                today_visitors=0,
                today_views=0,
                persistent=False,
                backend="disabled",
                counted=False,
            )

        if self.uses_upstash:
            day_key = self._current_day_key()
            k_views, k_visitors, k_day_views, k_day_visitors = self._redis_keys(day_key)
            try:
                res = await self._upstash_pipeline(
                    [
                        ["GET", k_views],
                        ["PFCOUNT", k_visitors],
                        ["GET", k_day_views],
                        ["PFCOUNT", k_day_visitors],
                    ]
                )
                return VisitorStatsSnapshot(
                    enabled=True,
                    total_views=self._safe_int(res[0]),
                    unique_visitors=self._safe_int(res[1]),
                    today_views=self._safe_int(res[2]),
                    today_visitors=self._safe_int(res[3]),
                    persistent=True,
                    backend="upstash",
                    counted=False,
                )
            except Exception as exc:
                logger.warning("Upstash read failed; falling back to local stats: %s", exc)

        with self._lock:
            self._rollover_day_locked()
            return self._local_snapshot_locked(
                counted=False,
                persisted=self._file_path is not None,
            )

    async def record_visit(
        self,
        *,
        visitor_id: str,
        client_ip: str,
        user_agent: Optional[str],
        is_new_cookie: bool,
        enabled: bool = True,
    ) -> VisitorStatsSnapshot:
        """Record an anonymous visit (subject to bot & cooldown filtering) and return totals."""
        if not enabled:
            return await self.get_snapshot(enabled=False)

        if is_bot_user_agent(user_agent):
            return await self.get_snapshot(enabled=True)

        with self._lock:
            visitor_digest = self._digest("vid", visitor_id or "anon")
            ip_digest = self._digest("ip", client_ip or "unknown")
            should_count = self._check_and_mark_cooldown_locked(
                visitor_digest=visitor_digest,
                ip_digest=ip_digest,
                is_new_cookie=is_new_cookie,
            )

        if not should_count:
            return await self.get_snapshot(enabled=True)

        if self.uses_upstash:
            day_key = self._current_day_key()
            k_views, k_visitors, k_day_views, k_day_visitors = self._redis_keys(day_key)
            mk = self._metric_redis_keys()
            try:
                res = await self._upstash_pipeline(
                    [
                        ["INCR", k_views],
                        ["PFADD", k_visitors, visitor_digest],
                        ["PFCOUNT", k_visitors],
                        ["INCR", k_day_views],
                        ["EXPIRE", k_day_views, 172800],
                        ["PFADD", k_day_visitors, visitor_digest],
                        ["EXPIRE", k_day_visitors, 172800],
                        ["PFCOUNT", k_day_visitors],
                    ]
                )
                # If already in all-time HLL (res[1] == 0) but new today (res[5] == 1), record returning visitor
                if res[1] == 0 and res[5] == 1:
                    try:
                        await self._upstash_pipeline([["PFADD", mk["returning_visitors"], visitor_digest]])
                    except Exception:
                        pass
                return VisitorStatsSnapshot(
                    enabled=True,
                    total_views=self._safe_int(res[0]),
                    unique_visitors=self._safe_int(res[2]),
                    today_views=self._safe_int(res[3]),
                    today_visitors=self._safe_int(res[7]),
                    persistent=True,
                    backend="upstash",
                    counted=True,
                )
            except Exception as exc:
                logger.warning("Upstash increment failed; falling back to local stats: %s", exc)

        with self._lock:
            return self._record_local_locked(visitor_digest)

    async def record_audit_completion(
        self,
        *,
        visitor_id: str,
        mode: str,
        provider: str,
        is_reaudit: bool = False,
        enabled: bool = True,
    ) -> None:
        """Record one privacy-preserving aggregate audit completion (never stores content or raw IDs)."""
        if not enabled:
            return
        auditor_digest = self._digest("aud", visitor_id or "anon")
        is_live = mode == "live"
        is_nebius = is_live and provider == "nebius"

        if self.uses_upstash:
            mk = self._metric_redis_keys()
            cmds: list[list[Any]] = [
                ["INCR", mk["audits_completed"]],
                ["INCR", mk["live_audits_completed"] if is_live else mk["demo_audits_completed"]],
                ["PFADD", mk["unique_auditors"], auditor_digest],
            ]
            if is_nebius:
                cmds.append(["INCR", mk["nebius_audits_completed"]])
            if is_reaudit:
                cmds.append(["INCR", mk["reaudits_completed"]])
            try:
                res = await self._upstash_pipeline(cmds)
                if res[2] == 0:
                    await self._upstash_pipeline(
                        [["PFADD", mk["returning_auditors"], auditor_digest]]
                    )
                return
            except Exception as exc:
                logger.warning("Upstash audit metrics increment failed; recording locally: %s", exc)

        with self._lock:
            self._audits_completed += 1
            if is_live:
                self._live_audits_completed += 1
            else:
                self._demo_audits_completed += 1
            if is_nebius:
                self._nebius_audits_completed += 1
            if is_reaudit:
                self._reaudits_completed += 1
            if auditor_digest in self._auditor_digests:
                if len(self._returning_auditor_digests) < MAX_STORED_DIGESTS:
                    self._returning_auditor_digests.add(auditor_digest)
            elif len(self._auditor_digests) < MAX_STORED_DIGESTS:
                self._auditor_digests.add(auditor_digest)
            if self._file_path is not None:
                self._save_file_locked()

    async def record_funnel_event(
        self,
        *,
        event: str,
        visitor_id: str,
        user_agent: Optional[str],
        enabled: bool = True,
    ) -> bool:
        """Record one anonymous action-only funnel step (no filenames, text, or raw IDs)."""
        if not enabled or event not in VALID_FUNNEL_EVENTS:
            return False
        if is_bot_user_agent(user_agent):
            return False

        actor_digest = self._digest("fnl", visitor_id or "anon")
        count_key_map = {
            "sample_clicked": "funnel_sample_clicked",
            "evidence_opened": "funnel_evidence_opened",
            "custom_audit_started": "funnel_custom_audit_started",
        }
        unique_key_map = {
            "sample_clicked": "funnel_unique_sample_clickers",
            "evidence_opened": "funnel_unique_evidence_openers",
            "custom_audit_started": "funnel_unique_custom_auditors",
        }

        if self.uses_upstash:
            mk = self._metric_redis_keys()
            try:
                await self._upstash_pipeline(
                    [
                        ["INCR", mk[count_key_map[event]]],
                        ["PFADD", mk[unique_key_map[event]], actor_digest],
                    ]
                )
                return True
            except Exception as exc:
                logger.warning("Upstash funnel increment failed; recording locally: %s", exc)

        with self._lock:
            self._funnel_counts[event] = self._funnel_counts.get(event, 0) + 1
            if len(self._funnel_digests[event]) < MAX_STORED_DIGESTS:
                self._funnel_digests[event].add(actor_digest)
            if self._file_path is not None:
                self._save_file_locked()
        return True

    async def get_adoption_metrics(self, *, enabled: bool = True) -> AdoptionMetricsSnapshot:
        """Read privacy-preserving aggregate visit + audit completion counts."""
        if not enabled:
            return AdoptionMetricsSnapshot(
                enabled=False,
                unique_visitors=0,
                returning_visitors=0,
                total_views=0,
                audits_completed=0,
                live_audits_completed=0,
                demo_audits_completed=0,
                nebius_audits_completed=0,
                reaudits_completed=0,
                unique_auditors=0,
                returning_auditors=0,
                persistent=False,
                backend="disabled",
            )

        if self.uses_upstash:
            day_key = self._current_day_key()
            k_views, k_visitors, _, _ = self._redis_keys(day_key)
            mk = self._metric_redis_keys()
            try:
                res = await self._upstash_pipeline(
                    [
                        ["GET", k_views],
                        ["PFCOUNT", k_visitors],
                        ["PFCOUNT", mk["returning_visitors"]],
                        ["GET", mk["audits_completed"]],
                        ["GET", mk["live_audits_completed"]],
                        ["GET", mk["demo_audits_completed"]],
                        ["GET", mk["nebius_audits_completed"]],
                        ["GET", mk["reaudits_completed"]],
                        ["PFCOUNT", mk["unique_auditors"]],
                        ["PFCOUNT", mk["returning_auditors"]],
                        ["GET", mk["funnel_sample_clicked"]],
                        ["GET", mk["funnel_evidence_opened"]],
                        ["GET", mk["funnel_custom_audit_started"]],
                        ["PFCOUNT", mk["funnel_unique_sample_clickers"]],
                        ["PFCOUNT", mk["funnel_unique_evidence_openers"]],
                        ["PFCOUNT", mk["funnel_unique_custom_auditors"]],
                    ]
                )
                return AdoptionMetricsSnapshot(
                    enabled=True,
                    total_views=self._safe_int(res[0]),
                    unique_visitors=self._safe_int(res[1]),
                    returning_visitors=self._safe_int(res[2]),
                    audits_completed=self._safe_int(res[3]),
                    live_audits_completed=self._safe_int(res[4]),
                    demo_audits_completed=self._safe_int(res[5]),
                    nebius_audits_completed=self._safe_int(res[6]),
                    reaudits_completed=self._safe_int(res[7]),
                    unique_auditors=self._safe_int(res[8]),
                    returning_auditors=self._safe_int(res[9]),
                    persistent=True,
                    backend="upstash",
                    funnel_sample_clicked=self._safe_int(res[10]),
                    funnel_evidence_opened=self._safe_int(res[11]),
                    funnel_custom_audit_started=self._safe_int(res[12]),
                    funnel_unique_sample_clickers=self._safe_int(res[13]),
                    funnel_unique_evidence_openers=self._safe_int(res[14]),
                    funnel_unique_custom_auditors=self._safe_int(res[15]),
                )
            except Exception as exc:
                logger.warning("Upstash metrics read failed; falling back locally: %s", exc)

        with self._lock:
            self._rollover_day_locked()
            persisted = self._file_path is not None
            return AdoptionMetricsSnapshot(
                enabled=True,
                unique_visitors=self._unique_overflow + len(self._visitor_digests),
                returning_visitors=len(self._returning_visitor_digests),
                total_views=self._total_views,
                audits_completed=self._audits_completed,
                live_audits_completed=self._live_audits_completed,
                demo_audits_completed=self._demo_audits_completed,
                nebius_audits_completed=self._nebius_audits_completed,
                reaudits_completed=self._reaudits_completed,
                unique_auditors=len(self._auditor_digests),
                returning_auditors=len(self._returning_auditor_digests),
                persistent=persisted,
                backend="file" if persisted else "memory",
                funnel_sample_clicked=self._funnel_counts["sample_clicked"],
                funnel_evidence_opened=self._funnel_counts["evidence_opened"],
                funnel_custom_audit_started=self._funnel_counts["custom_audit_started"],
                funnel_unique_sample_clickers=len(self._funnel_digests["sample_clicked"]),
                funnel_unique_evidence_openers=len(self._funnel_digests["evidence_opened"]),
                funnel_unique_custom_auditors=len(self._funnel_digests["custom_audit_started"]),
            )

    def reset(self) -> None:
        """Reset local in-memory counters and cooldown maps (for automated tests)."""
        with self._lock:
            self._total_views = 0
            self._unique_overflow = 0
            self._visitor_digests.clear()
            self._returning_visitor_digests.clear()
            self._day_key = self._current_day_key()
            self._today_views = 0
            self._today_digests.clear()
            self._audits_completed = 0
            self._live_audits_completed = 0
            self._demo_audits_completed = 0
            self._nebius_audits_completed = 0
            self._reaudits_completed = 0
            self._auditor_digests.clear()
            self._returning_auditor_digests.clear()
            self._funnel_counts = {ev: 0 for ev in VALID_FUNNEL_EVENTS}
            self._funnel_digests = {ev: set() for ev in VALID_FUNNEL_EVENTS}
            self._recent_views.clear()
            self._recent_new_cookie_ips.clear()
