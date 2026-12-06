"""Thread-safe daily quota and global circuit breaker for live server LLM calls."""

from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from fastapi import Request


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


def extract_client_ip(request: Request) -> str:
    """Extract client IP behind reverse proxies (e.g., Render X-Forwarded-For)."""
    forwarded_for = (request.headers.get("x-forwarded-for") or "").strip()
    if forwarded_for:
        first_ip = forwarded_for.split(",")[0].strip()
        if first_ip:
            return first_ip
    real_ip = (request.headers.get("x-real-ip") or "").strip()
    if real_ip:
        return real_ip
    if request.client and request.client.host:
        return request.client.host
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

    def check_and_consume(
        self,
        ip: str,
        visitor_id: Optional[str],
        per_visitor_limit: int,
        global_limit: int,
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
                    f"You've used all {per_visitor_limit} free live AI audits for today. Come back tomorrow, enter your own API key for unlimited audits, or email charlesdataaws@gmail.com if you don't have one.",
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
