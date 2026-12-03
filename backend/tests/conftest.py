"""Shared test configuration."""

import pytest
from app.core.config import settings


@pytest.fixture(autouse=True)
def _disable_rate_limits(monkeypatch):
    """Test clients share one address, so the abuse limiter is off by default.

    The limiter itself is covered in ``test_security_hardening.py``, which turns
    it back on for the tests that exercise it.
    """

    monkeypatch.setattr(settings, "rate_limit_enabled", False)
