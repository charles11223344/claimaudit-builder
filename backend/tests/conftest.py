import pytest

from backend.app.config import settings


@pytest.fixture(autouse=True)
def disable_shipmas_tracking_in_tests(monkeypatch):
    from backend.app.main import ask_quota_tracker, heavy_rate_limiter

    monkeypatch.setattr(settings, "shipmas_tracking_enabled", False)
    monkeypatch.setattr(settings, "ms_ingest_key", "")
    ask_quota_tracker.reset()
    heavy_rate_limiter.reset()
    yield
    ask_quota_tracker.reset()
    heavy_rate_limiter.reset()
