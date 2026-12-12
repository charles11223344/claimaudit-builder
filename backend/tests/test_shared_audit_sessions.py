from __future__ import annotations

import asyncio
import json
import time
from typing import Any
import uuid

import httpx
from fastapi.testclient import TestClient

from backend.app.main import AuditCache, app, audit_cache
from backend.app.schemas import (
    AskCitation,
    AuditResponse,
    ClaimCounts,
    ExtractedDocument,
    ExtractedPage,
)
from backend.app.shared_audit_sessions import (
    SharedAuditSessionError,
    SharedAuditSessionStore,
)


class _FakeRedis:
    def __init__(self) -> None:
        self.strings: dict[str, tuple[str, float | None]] = {}
        self.sorted_sets: dict[str, dict[str, float]] = {}
        self.hashes: dict[str, dict[str, str]] = {}

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def _get(self, key: str) -> str | None:
        value = self.strings.get(key)
        if value is None:
            return None
        contents, expires_at = value
        if expires_at is not None and expires_at <= time.time():
            del self.strings[key]
            return None
        return contents

    def _execute(self, command: list[Any]) -> Any:
        name, *args = command
        if name == "SET":
            key, value, *options = args
            expires_at = None
            if options and options[0] == "EX":
                expires_at = time.time() + int(options[1])
            elif options and options[0] == "EXAT":
                expires_at = int(options[1])
            self.strings[str(key)] = (str(value), expires_at)
            return "OK"
        if name == "GET":
            return self._get(str(args[0]))
        if name == "TTL":
            value = self.strings.get(str(args[0]))
            if value is None or self._get(str(args[0])) is None:
                return -2
            expires_at = value[1]
            return -1 if expires_at is None else max(0, int(expires_at - time.time()))
        if name == "ZADD":
            key, score, member = str(args[0]), float(args[1]), str(args[2])
            values = self.sorted_sets.setdefault(key, {})
            is_new = member not in values
            values[member] = score
            return int(is_new)
        if name == "ZRANGE":
            key, start, stop = str(args[0]), int(args[1]), int(args[2])
            ordered = sorted(
                self.sorted_sets.get(key, {}).items(),
                key=lambda item: (item[1], item[0]),
            )
            end = len(ordered) if stop == -1 else stop + 1
            return [member for member, _ in ordered[start:end]]
        if name == "HSET":
            key, field, value = str(args[0]), str(args[1]), str(args[2])
            values = self.hashes.setdefault(key, {})
            is_new = field not in values
            values[field] = value
            return int(is_new)
        if name == "HGETALL":
            values = self.hashes.get(str(args[0]), {})
            return [part for pair in values.items() for part in pair]
        if name == "MGET":
            return [self._get(str(key)) for key in args]
        if name == "ZREM":
            values = self.sorted_sets.get(str(args[0]), {})
            return int(values.pop(str(args[1]), None) is not None)
        if name == "HDEL":
            values = self.hashes.get(str(args[0]), {})
            return int(values.pop(str(args[1]), None) is not None)
        if name == "DEL":
            removed = 0
            for key in args:
                key = str(key)
                removed += int(self.strings.pop(key, None) is not None)
                removed += int(self.sorted_sets.pop(key, None) is not None)
                removed += int(self.hashes.pop(key, None) is not None)
            return removed
        raise AssertionError(f"Unexpected Redis command: {name}")

    def _handle(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer test-token"
        assert len(request.content) < 10 * 1024 * 1024
        result = self._execute(json.loads(request.content))
        return httpx.Response(200, json={"result": result})


def _shared_store(redis: _FakeRedis, *, max_size: int = 20) -> SharedAuditSessionStore:
    return SharedAuditSessionStore(
        url="https://redis.example",
        token="test-token",
        ttl_seconds=3600,
        max_size=max_size,
        max_bytes=120 * 1024 * 1024,
        http_transport=redis.transport(),
    )


def test_audit_session_is_shared_between_cache_instances_and_updates_citations():
    redis = _FakeRedis()
    pdf_bytes = b"%PDF-1.7\nshared-session"
    response = AuditResponse(
        audit_id="audit-1",
        document_title="Sample",
        page_count=1,
        trust_score=100,
        counts=ClaimCounts(),
        claims=[],
    )
    document = ExtractedDocument(
        title="Sample",
        page_count=1,
        pages=[ExtractedPage(page_number=1, text="Evidence from the document.")],
    )
    first_cache = AuditCache(shared_store=_shared_store(redis))

    async def round_trip() -> None:
        original = first_cache.put(
            "audit-1",
            pdf_bytes,
            response,
            document=document,
        )
        await first_cache.persist_entry(original, include_pdf=True)
        manifest_key = "claimaudit:audit-sessions:audit-1:manifest"
        original_manifest = json.loads(redis._get(manifest_key) or "{}")

        second_cache = AuditCache(shared_store=_shared_store(redis))
        restored = await second_cache.get_shared("audit-1")
        assert restored is not None
        assert restored.pdf_bytes == pdf_bytes
        assert restored.document is not None
        assert restored.document.pages[0].text == "Evidence from the document."

        restored.ask_citations_by_id["q1"] = AskCitation(
            id="q1",
            page_number=1,
            evidence_quote="Evidence from the document.",
            highlight_image_url="/api/audit/audit-1/page/1?citation_id=q1",
        )
        await second_cache.persist_entry(restored)

        updated_manifest = json.loads(redis._get(manifest_key) or "{}")
        assert updated_manifest["expires_at"] == original_manifest["expires_at"]
        read_again = await first_cache.get_shared("audit-1")
        assert read_again is not None
        assert "q1" in read_again.ask_citations_by_id

    asyncio.run(round_trip())


def test_shared_session_chunks_large_payloads_and_evicts_oldest_entry():
    redis = _FakeRedis()
    store = _shared_store(redis, max_size=1)
    large_pdf = b"x" * (6 * 1024 * 1024 + 1)

    async def round_trip() -> None:
        await store.put("old", b'{"old":true}', large_pdf)
        restored = await store.get("old")
        assert restored is not None
        assert restored[0] == b'{"old":true}'
        assert restored[1] == large_pdf

        await store.put("new", b'{"new":true}', b"%PDF-new")
        assert await store.get("old") is None
        assert (await store.get("new")) is not None

    asyncio.run(round_trip())


def test_shared_cache_outage_returns_retryable_service_error(monkeypatch):
    class _UnavailableStore:
        enabled = True

        async def get(self, *_args, **_kwargs):
            raise SharedAuditSessionError("Unavailable.")

    monkeypatch.setattr(audit_cache, "_shared_store", _UnavailableStore())
    with TestClient(app) as client:
        response = client.get(f"/api/audit/{uuid.uuid4()}/export/pdf")

    assert response.status_code == 503
    assert "temporarily unavailable" in response.json()["detail"]
