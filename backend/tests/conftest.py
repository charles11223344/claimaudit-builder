import pytest

from backend.app.config import settings


@pytest.fixture(autouse=True)
def disable_shipmas_tracking_in_tests(monkeypatch):
    monkeypatch.setattr(settings, "shipmas_tracking_enabled", False)
    monkeypatch.setattr(settings, "ms_ingest_key", "")
