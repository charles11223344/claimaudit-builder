"""Thread-safe daily quota and global circuit breaker for live server LLM calls."""

from __future__ import annotations

import ipaddress
import threading
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from fastapi import Request

from .config import settings


VISITOR_COOKIE_NAME = "claimaudit_vid"


@dataclass(frozen=True)
class QuotaStatus:
    """Snapshot of a visitor's daily free live-AI quota and global circuit breaker."""

    enabled: bool
    per_visitor_limit: int
    used_today: int
    remaining_today: int
    global_limit: int
    global_used_today: int
    global_exhausted: bool


def _normalize_ip_token(raw: str) -> Optional[str]:
    """Strip optional port suffixes (e.g. Azure Envoy 'ip:port' or '[ipv6]:port') and validate IP."""
    token = (raw or "").strip()
    if not token:
        return None
    if token.startswith("["):
        end = token.find("]")
        if end != -1:
            token = token[1:end]
    elif token.count(":") == 1:
        host_part, port_part = token.rsplit(":", 1)
        if port_part.isdigit():
            token = host_part
    try:
        ip_obj = ipaddress.ip_address(token)
        if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
            ip_obj = ip_obj.ipv4_mapped
        return str(ip_obj)
    except ValueError:
        return None


def extract_client_ip(request: Request, trusted_proxy_hops: Optional[int] = None) -> str:
    """Extract client IP safely behind reverse proxies (Azure Container Apps / Render).

    Reads from the RIGHT side of X-Forwarded-For (appended by trusted reverse proxy hops)
    rather than the leftmost client-controllable value, preventing header spoofing.
    """
    hops = (
        max(1, int(trusted_proxy_hops))
        if trusted_proxy_hops is not None
        else max(1, int(settings.trusted_proxy_hops))
    )
    forwarded_for = (request.headers.get("x-forwarded-for") or "").strip()
    if forwarded_for:
        parsed_ips = [
            ip
            for part in forwarded_for.split(",")
            if (ip := _normalize_ip_token(part)) is not None
        ]
        if parsed_ips:
            idx = max(0, len(parsed_ips) - hops)
            return parsed_ips[idx]
    real_ip = _normalize_ip_token(request.headers.get("x-real-ip") or "")
    if real_ip:
        return real_ip
    if request.client and request.client.host:
        return _normalize_ip_token(request.client.host) or request.client.host
    return "unknown"


class DailyQuotaTracker:
    """In-memory UTC-day quota tracker with per-IP, per-cookie, and global limits."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._day_key: str = self._current_day_key()
        self._ip_counts: dict[str, int] = {}
        self._cookie_counts: dict[str, int] = {}
        self._global_count: int = 0

    @staticmethod
    def _current_day_key() -> str:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")

    def _rollover_if_needed_locked(self) -> None:
        today = self._current_day_key()
        if today != self._day_key:
            self._day_key = today
            self._ip_counts.clear()
            self._cookie_counts.clear()
            self._global_count = 0

    def reset(self) -> None:
        """Clear all counters (useful in automated tests)."""
        with self._lock:
            self._day_key = self._current_day_key()
            self._ip_counts.clear()
            self._cookie_counts.clear()
            self._global_count = 0

    def _snapshot_locked(
        self,
        ip: str,
        visitor_id: Optional[str],
        per_visitor_limit: int,
        global_limit: int,
        enabled: bool,
    ) -> QuotaStatus:
        ip_used = self._ip_counts.get(ip, 0)
        cookie_used = self._cookie_counts.get(visitor_id, 0) if visitor_id else 0
        used_today = max(ip_used, cookie_used)
        global_remaining = max(0, global_limit - self._global_count) if global_limit > 0 else 0
        visitor_remaining = (
            max(0, per_visitor_limit - used_today) if per_visitor_limit > 0 else 0
        )
        remaining_today = min(visitor_remaining, global_remaining) if enabled else per_visitor_limit
        return QuotaStatus(
            enabled=enabled,
            per_visitor_limit=per_visitor_limit,
            used_today=used_today,
            remaining_today=remaining_today,
            global_limit=global_limit,
            global_used_today=self._global_count,
            global_exhausted=enabled and global_limit > 0 and self._global_count >= global_limit,
        )

    def get_status(
        self,
        ip: str,
        visitor_id: Optional[str],
        per_visitor_limit: int,
        global_limit: int,
        enabled: bool = True,
    ) -> QuotaStatus:
        with self._lock:
            self._rollover_if_needed_locked()
            return self._snapshot_locked(
                ip=ip,
                visitor_id=visitor_id,
                per_visitor_limit=per_visitor_limit,
                global_limit=global_limit,
                enabled=enabled,
            )

    def check_available(
        self,
        ip: str,
        visitor_id: Optional[str],
        per_visitor_limit: int,
        global_limit: int,
        *,
        action_label: str = "live AI audits",
    ) -> tuple[bool, str, QuotaStatus]:
        """Non-consuming pre-check to block already-exhausted callers before heavy OCR/fetching."""
        with self._lock:
            self._rollover_if_needed_locked()
            if global_limit > 0 and self._global_count >= global_limit:
                status = self._snapshot_locked(
                    ip=ip,
                    visitor_id=visitor_id,
                    per_visitor_limit=per_visitor_limit,
                    global_limit=global_limit,
                    enabled=True,
                )
                return (
                    False,
                    "Today's shared free AI quota is full. Come back tomorrow, enter your own API key for unlimited audits, or email charlesdataaws@gmail.com if you don't have one.",
                    status,
                )

            ip_used = self._ip_counts.get(ip, 0)
            cookie_used = self._cookie_counts.get(visitor_id, 0) if visitor_id else 0
            if per_visitor_limit > 0 and max(ip_used, cookie_used) >= per_visitor_limit:
                status = self._snapshot_locked(
                    ip=ip,
                    visitor_id=visitor_id,
                    per_visitor_limit=per_visitor_limit,
                    global_limit=global_limit,
                    enabled=True,
                )
                return (
                    False,
                    f"You've used all {per_visitor_limit} free {action_label} for today. Come back tomorrow, enter your own API key for unlimited audits, or email charlesdataaws@gmail.com if you don't have one.",
                    status,
                )

            status = self._snapshot_locked(
                ip=ip,
                visitor_id=visitor_id,
                per_visitor_limit=per_visitor_limit,
                global_limit=global_limit,
                enabled=True,
            )
            return True, "", status

    def check_and_consume(
        self,
        ip: str,
        visitor_id: Optional[str],
        per_visitor_limit: int,
        global_limit: int,
        *,
        action_label: str = "live AI audits",
    ) -> tuple[bool, str, QuotaStatus]:
        """Atomically verify both global & per-visitor caps and consume 1 slot if allowed."""
        with self._lock:
            self._rollover_if_needed_locked()
            if global_limit > 0 and self._global_count >= global_limit:
                status = self._snapshot_locked(
                    ip=ip,
                    visitor_id=visitor_id,
                    per_visitor_limit=per_visitor_limit,
                    global_limit=global_limit,
                    enabled=True,
                )
                return (
                    False,
                    "Today's shared free AI quota is full. Come back tomorrow, enter your own API key for unlimited audits, or email charlesdataaws@gmail.com if you don't have one.",
                    status,
                )

            ip_used = self._ip_counts.get(ip, 0)
            cookie_used = self._cookie_counts.get(visitor_id, 0) if visitor_id else 0
            if per_visitor_limit > 0 and max(ip_used, cookie_used) >= per_visitor_limit:
                status = self._snapshot_locked(
                    ip=ip,
                    visitor_id=visitor_id,
                    per_visitor_limit=per_visitor_limit,
                    global_limit=global_limit,
                    enabled=True,
                )
                return (
                    False,
                    f"You've used all {per_visitor_limit} free {action_label} for today. Come back tomorrow, enter your own API key for unlimited audits, or email charlesdataaws@gmail.com if you don't have one.",
                    status,
                )

            self._global_count += 1
            self._ip_counts[ip] = ip_used + 1
            if visitor_id:
                self._cookie_counts[visitor_id] = cookie_used + 1

            status = self._snapshot_locked(
                ip=ip,
                visitor_id=visitor_id,
                per_visitor_limit=per_visitor_limit,
                global_limit=global_limit,
                enabled=True,
            )
            return True, "", status

    def refund(self, ip: str, visitor_id: Optional[str]) -> None:
        """Refund a previously consumed slot if the upstream LLM request failed."""
        with self._lock:
            self._rollover_if_needed_locked()
            if self._global_count > 0:
                self._global_count -= 1
            if self._ip_counts.get(ip, 0) > 0:
                self._ip_counts[ip] -= 1
            if visitor_id and self._cookie_counts.get(visitor_id, 0) > 0:
                self._cookie_counts[visitor_id] -= 1


class SlidingWindowRateLimiter:
    """Bounded thread-safe per-IP sliding-window rate limiter to mitigate CPU/OCR abuse."""

    def __init__(self, window_seconds: float = 600.0, max_tracked_keys: int = 5000) -> None:
        self._lock = threading.Lock()
        self._window_seconds = max(1.0, float(window_seconds))
        self._max_tracked_keys = max(100, int(max_tracked_keys))
        self._hits: dict[str, deque[float]] = {}

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()

    def allow(self, key: str, limit: int) -> bool:
        if limit <= 0:
            return True
        now = time.monotonic()
        cutoff = now - self._window_seconds
        with self._lock:
            if len(self._hits) > self._max_tracked_keys:
                stale = [k for k, dq in self._hits.items() if not dq or dq[-1] < cutoff]
                for k in stale:
                    self._hits.pop(k, None)
                if len(self._hits) > self._max_tracked_keys:
                    self._hits.clear()

            dq = self._hits.get(key)
            if dq is None:
                dq = deque()
                self._hits[key] = dq
            while dq and dq[0] < cutoff:
                dq.popleft()
            if len(dq) >= limit:
                return False
            dq.append(now)
            return True
