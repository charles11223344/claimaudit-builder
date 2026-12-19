"""Tests for the privacy-first anonymous footer visitor counter."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app.config import settings
from backend.app.main import app, visitor_stats
from backend.app.visitor_stats import VisitorStatsStore, is_bot_user_agent


@pytest.fixture(autouse=True)
def _reset_visitor_stats(monkeypatch):
    visitor_stats.reset()
    monkeypatch.setattr(settings, "visitor_counter_enabled", True)
    monkeypatch.setattr(settings, "offline_privacy_mode", False)
    yield
    visitor_stats.reset()


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def test_bot_user_agent_detection():
    assert is_bot_user_agent("") is True
    assert is_bot_user_agent(None) is True
    assert is_bot_user_agent("curl/8.4.0") is True
    assert is_bot_user_agent("Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)") is True
    assert is_bot_user_agent("UptimeRobot/2.0") is True
    assert is_bot_user_agent("Mozilla/5.0 HeadlessChrome/131.0.0.0") is True
    assert is_bot_user_agent("python-httpx/0.27.0") is True

    assert (
        is_bot_user_agent(
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        )
        is False
    )
    assert is_bot_user_agent("Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) Safari/604.1") is False
    assert is_bot_user_agent("testclient") is False


def test_visits_api_read_write_dedupe_and_health_exclusion(client: TestClient):
    # /api/health pings (e.g. keep-alive workflow) must never inflate visitor counts
    for _ in range(3):
        assert client.get("/api/health").status_code == 200

    snap0 = client.get("/api/visits")
    assert snap0.status_code == 200
    assert snap0.headers.get("cache-control") == "no-store"
    d0 = snap0.json()
    assert d0["enabled"] is True
    assert d0["unique_visitors"] == 0
    assert d0["total_views"] == 0
    assert d0["counted"] is False

    # Visitor A arrives (already got cookie from /api/health, just like frontend bootstrap)
    browser_ua = (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )
    r1 = client.post(
        "/api/visits",
        headers={"User-Agent": browser_ua, "X-Forwarded-For": "203.0.113.10"},
    )
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["counted"] is True
    assert d1["unique_visitors"] == 1
    assert d1["total_views"] == 1
    assert d1["today_visitors"] == 1
    assert d1["today_views"] == 1
    assert d1["persistent"] is False
    assert d1["backend"] == "memory"

    # Immediate duplicate POST from same visitor is throttled by view cooldown
    r_dup = client.post(
        "/api/visits",
        headers={"User-Agent": browser_ua, "X-Forwarded-For": "203.0.113.10"},
    )
    assert r_dup.status_code == 200
    assert r_dup.json()["counted"] is False
    assert r_dup.json()["total_views"] == 1
    assert r_dup.json()["unique_visitors"] == 1

    # Visitor B behind the SAME campus NAT IP gets their own cookie via /api/health first
    with TestClient(app) as client_b:
        assert (
            client_b.get(
                "/api/health",
                headers={"User-Agent": browser_ua, "X-Forwarded-For": "203.0.113.10"},
            ).status_code
            == 200
        )
        rb = client_b.post(
            "/api/visits",
            headers={"User-Agent": browser_ua, "X-Forwarded-For": "203.0.113.10"},
        )
        assert rb.status_code == 200
        db = rb.json()
        assert db["counted"] is True
        assert db["unique_visitors"] == 2
        assert db["total_views"] == 2

    # Bot requests are never counted even on POST
    r_bot = client.post(
        "/api/visits",
        headers={"User-Agent": "curl/8.5.0", "X-Forwarded-For": "198.51.100.5"},
    )
    assert r_bot.status_code == 200
    assert r_bot.json()["counted"] is False
    assert r_bot.json()["unique_visitors"] == 2
    assert r_bot.json()["total_views"] == 2

    # GET remains strictly read-only
    r_get = client.get("/api/visits")
    assert r_get.status_code == 200
    assert r_get.json()["unique_visitors"] == 2
    assert r_get.json()["total_views"] == 2
    assert r_get.json()["counted"] is False


def test_cookieless_ip_flood_is_throttled():
    store = VisitorStatsStore(view_cooldown_seconds=0.0, new_cookie_ip_cooldown_seconds=600.0)
    ua = "Mozilla/5.0 Chrome/131.0"

    async def _run():
        first = await store.record_visit(
            visitor_id="vid1111111111111111",
            client_ip="198.51.100.77",
            user_agent=ua,
            is_new_cookie=True,
        )
        second = await store.record_visit(
            visitor_id="vid2222222222222222",
            client_ip="198.51.100.77",
            user_agent=ua,
            is_new_cookie=True,
        )
        return first, second

    first, second = asyncio.run(_run())
    assert first.counted is True
    assert first.unique_visitors == 1
    assert second.counted is False
    assert second.unique_visitors == 1
    assert second.total_views == 1


def test_offline_and_disabled_flags_suppress_counter(client: TestClient, monkeypatch):
    monkeypatch.setattr(settings, "offline_privacy_mode", True)
    resp = client.post("/api/visits", headers={"User-Agent": "Mozilla/5.0 Chrome/131.0"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["enabled"] is False
    assert data["backend"] == "disabled"
    assert data["counted"] is False

    monkeypatch.setattr(settings, "offline_privacy_mode", False)
    monkeypatch.setattr(settings, "visitor_counter_enabled", False)
    resp2 = client.get("/api/visits")
    assert resp2.status_code == 200
    assert resp2.json()["enabled"] is False


def test_file_persistence_survives_restart_without_raw_pii(tmp_path: Path):
    stats_file = tmp_path / "visits.json"
    raw_cookie = "abcdef1234567890abcdef1234567890"
    raw_ip = "203.0.113.199"
    ua = "Mozilla/5.0 Chrome/131.0"

    store1 = VisitorStatsStore(file_path=stats_file, view_cooldown_seconds=0.0)

    async def _phase1():
        s1 = await store1.record_visit(
            visitor_id=raw_cookie,
            client_ip=raw_ip,
            user_agent=ua,
            is_new_cookie=False,
        )
        s2 = await store1.record_visit(
            visitor_id=raw_cookie,
            client_ip=raw_ip,
            user_agent=ua,
            is_new_cookie=False,
        )
        return s1, s2

    s1, s2 = asyncio.run(_phase1())
    assert s1.persistent is True
    assert s1.backend == "file"
    assert s2.unique_visitors == 1
    assert s2.total_views == 2

    # Ensure no raw cookie or raw IP was persisted to disk
    disk_text = stats_file.read_text(encoding="utf-8")
    assert raw_cookie not in disk_text
    assert raw_ip not in disk_text

    # Reload in a brand-new store instance (simulating server restart)
    store2 = VisitorStatsStore(file_path=stats_file, view_cooldown_seconds=0.0)

    async def _phase2():
        same_user = await store2.record_visit(
            visitor_id=raw_cookie,
            client_ip=raw_ip,
            user_agent=ua,
            is_new_cookie=False,
        )
        new_user = await store2.record_visit(
            visitor_id="99998888777766665555444433332222",
            client_ip="198.51.100.42",
            user_agent=ua,
            is_new_cookie=False,
        )
        return same_user, new_user

    same_user, new_user = asyncio.run(_phase2())
    assert same_user.unique_visitors == 1
    assert same_user.total_views == 3
    assert new_user.unique_visitors == 2
    assert new_user.total_views == 4


def test_upstash_redis_pipeline_and_graceful_fallback():
    state: dict[str, Any] = {
        "views": 100,
        "visitors": {"seed_a", "seed_b"},
        "day_views": 4,
        "day_visitors": {"seed_a"},
    }
    calls: list[list[Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("authorization") == "Bearer test-upstash-token"
        assert request.url.path == "/pipeline"
        cmds = json.loads(request.content.decode("utf-8"))
        calls.append(cmds)
        out = []
        for cmd in cmds:
            op = cmd[0]
            key = cmd[1]
            if op == "INCR":
                if ":day:" in key:
                    state["day_views"] += 1
                    out.append({"result": state["day_views"]})
                else:
                    state["views"] += 1
                    out.append({"result": state["views"]})
            elif op == "GET":
                val = state["day_views"] if ":day:" in key else state["views"]
                out.append({"result": str(val)})
            elif op == "PFADD":
                target = state["day_visitors"] if ":day:" in key else state["visitors"]
                before = len(target)
                target.add(cmd[2])
                out.append({"result": 1 if len(target) > before else 0})
            elif op == "PFCOUNT":
                target = state["day_visitors"] if ":day:" in key else state["visitors"]
                out.append({"result": len(target)})
            elif op == "EXPIRE":
                out.append({"result": 1})
            else:
                out.append({"error": f"unsupported {op}"})
        return httpx.Response(200, json=out)

    store = VisitorStatsStore(
        upstash_url="https://example.upstash.io",
        upstash_token="test-upstash-token",
        view_cooldown_seconds=0.0,
        http_transport=httpx.MockTransport(handler),
    )

    async def _run():
        snap = await store.record_visit(
            visitor_id="vid_upstash_1234567890",
            client_ip="203.0.113.5",
            user_agent="Mozilla/5.0 Chrome/131.0",
            is_new_cookie=False,
        )
        read_snap = await store.get_snapshot(enabled=True)
        return snap, read_snap

    snap, read_snap = asyncio.run(_run())
    assert snap.persistent is True
    assert snap.backend == "upstash"
    assert snap.counted is True
    assert snap.total_views == 101
    assert snap.unique_visitors == 3
    assert snap.today_views == 5
    assert snap.today_visitors == 2
    assert read_snap.total_views == 101
    assert read_snap.unique_visitors == 3
    assert len(calls) == 2

    # Ensure Upstash never receives the raw cookie string
    assert "vid_upstash_1234567890" not in json.dumps(calls)

    # Verify graceful fallback to local memory when Upstash fails
    def failing_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("simulated timeout")

    fallback_store = VisitorStatsStore(
        upstash_url="https://example.upstash.io",
        upstash_token="test-upstash-token",
        view_cooldown_seconds=0.0,
        http_transport=httpx.MockTransport(failing_handler),
    )
    fb = asyncio.run(
        fallback_store.record_visit(
            visitor_id="vid_fallback_1234567890",
            client_ip="203.0.113.9",
            user_agent="Mozilla/5.0 Chrome/131.0",
            is_new_cookie=False,
        )
    )
    assert fb.enabled is True
    assert fb.persistent is False
    assert fb.backend == "memory"
    assert fb.unique_visitors == 1
    assert fb.total_views == 1


def test_funnel_endpoint_forbids_pii_and_tracks_three_steps(monkeypatch):
    from fastapi.testclient import TestClient

    from backend.app import main as main_mod

    monkeypatch.setattr(main_mod.settings, "offline_privacy_mode", False)
    monkeypatch.setattr(main_mod.settings, "visitor_counter_enabled", True)
    main_mod.visitor_stats.reset()

    client = TestClient(main_mod.app)
    headers = {"User-Agent": "Mozilla/5.0 Chrome/131.0"}

    # Extra fields like filename or document_text must be rejected (422)
    bad = client.post(
        "/api/funnel",
        json={"event": "custom_audit_started", "filename": "secret_contract.pdf"},
        headers=headers,
    )
    assert bad.status_code == 422

    # Valid action-only events increment funnel counters & unique actor sets
    assert client.post("/api/funnel", json={"event": "sample_clicked"}, headers=headers).json() == {
        "accepted": True,
        "recorded": True,
    }
    assert client.post("/api/funnel", json={"event": "evidence_opened"}, headers=headers).json() == {
        "accepted": True,
        "recorded": True,
    }
    assert client.post("/api/funnel", json={"event": "evidence_opened"}, headers=headers).json() == {
        "accepted": True,
        "recorded": True,
    }
    assert client.post(
        "/api/funnel", json={"event": "custom_audit_started"}, headers=headers
    ).json() == {"accepted": True, "recorded": True}

    metrics = client.get("/api/metrics").json()
    assert metrics["funnel_sample_clicked"] == 1
    assert metrics["funnel_evidence_opened"] == 2
    assert metrics["funnel_custom_audit_started"] == 1
    assert metrics["funnel_unique_sample_clickers"] == 1
    assert metrics["funnel_unique_evidence_openers"] == 1
    assert metrics["funnel_unique_custom_auditors"] == 1

    # Bots are ignored
    bot_res = client.post(
        "/api/funnel",
        json={"event": "sample_clicked"},
        headers={"User-Agent": "Googlebot/2.1"},
    )
    assert bot_res.status_code == 200
    assert bot_res.json()["recorded"] is False
    assert client.get("/api/metrics").json()["funnel_sample_clicked"] == 1
