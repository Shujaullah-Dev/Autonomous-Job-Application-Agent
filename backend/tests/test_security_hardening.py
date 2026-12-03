"""Deployment hardening.

Covers the fixes from the security audit: the candidate-creation auth gate,
security headers, per-client throttling, environment-scoped CORS, JWKS outage
resilience, and bounded public pagination.
"""

import time
from collections.abc import Iterator
from datetime import datetime, timezone

import httpx
import pytest
from app.api.routes import jobs as jobs_routes
from app.core import auth
from app.core.config import settings
from app.core.rate_limit import reset_rate_limits, throttle
from app.db.session import get_db
from app.main import app
from app.models.candidate import CandidateProfile
from fastapi import Depends, FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool


@pytest.fixture(autouse=True)
def clean_state() -> Iterator[None]:
    reset_rate_limits()
    auth._jwks_cache.clear()
    yield
    reset_rate_limits()
    auth._jwks_cache.clear()


@pytest.fixture
def engine():
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    CandidateProfile.__table__.create(engine)

    yield engine

    engine.dispose()


@pytest.fixture
def client(engine):
    def override_db():
        with Session(engine) as db:
            yield db

    app.dependency_overrides[get_db] = override_db

    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()


def test_anonymous_profile_creation_is_refused_in_production(client, monkeypatch):
    monkeypatch.setattr(settings, "app_env", "production")

    response = client.post(
        "/api/v1/candidates",
        json={"full_name": "Anonymous", "email": "anonymous@example.com"},
    )

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert "Sign in" in response.json()["detail"]


def test_development_setup_still_creates_records_without_a_token(client, monkeypatch):
    monkeypatch.setattr(settings, "app_env", "development")

    response = client.post(
        "/api/v1/candidates",
        json={"full_name": "Local Only", "email": "local@example.com"},
    )

    assert response.status_code == 201


def test_api_responses_carry_security_headers(client):
    response = client.get("/health")

    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["cross-origin-opener-policy"] == "same-origin"
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]


def test_candidate_responses_are_never_cached(client):
    response = client.get("/api/v1/candidates/me")

    assert response.status_code == 401
    assert response.headers["cache-control"] == "no-store"


def test_public_job_pages_reject_deep_offsets(client):
    response = client.get("/api/v1/jobs?offset=10001")

    assert response.status_code == 422


def test_cors_origins_drop_local_ports_outside_development(monkeypatch):
    monkeypatch.setattr(settings, "frontend_url", "https://jobs.example.com")

    monkeypatch.setattr(settings, "app_env", "production")
    assert settings.cors_origins == ["https://jobs.example.com"]

    monkeypatch.setattr(settings, "app_env", "development")
    assert "http://localhost:5173" in settings.cors_origins
    assert "http://127.0.0.1:3000" in settings.cors_origins


def test_throttled_route_answers_429_after_the_limit(monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_enabled", True)

    limited = FastAPI()

    @limited.get(
        "/limited",
        dependencies=[
            Depends(
                throttle(
                    "unit-limited",
                    max_requests=2,
                    window_seconds=60,
                )
            )
        ],
    )
    def read_limited():
        return {"ok": True}

    with TestClient(limited) as test_client:
        assert test_client.get("/limited").status_code == 200
        assert test_client.get("/limited").status_code == 200
        blocked = test_client.get("/limited")

    assert blocked.status_code == 429
    assert blocked.headers["retry-after"].isdigit()
    assert blocked.json()["detail"].startswith("Too many requests")


def test_throttling_can_be_disabled(monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_enabled", False)

    limited = FastAPI()


    @limited.get(
        "/limited",
        dependencies=[
            Depends(
                throttle(
                    "unit-disabled",
                    max_requests=1,
                    window_seconds=60,
                )
            )
        ],
    )
    def read_limited():
        return {"ok": True}

    with TestClient(limited) as test_client:
        assert test_client.get("/limited").status_code == 200
        assert test_client.get("/limited").status_code == 200


def test_refresh_conflict_is_a_409_json_response(client, monkeypatch):
    monkeypatch.setattr(settings, "app_env", "development")
    monkeypatch.setattr(settings, "dev_job_write_key", "test-key")

    run = {
        "running": True,
        "trigger": "manual",
        "started_at": datetime(2026, 11, 30, tzinfo=timezone.utc),  # noqa: UP017
        "finished_at": None,
        "created": 0,
        "updated": 0,
        "skipped": 0,
        "deactivated": 0,
        "possible_duplicates": 0,
        "sources_total": 41,
        "sources_ok": 0,
        "failures": [],
        "enabled": True,
        "interval_hours": 6.0,
        "message": None,
    }

    monkeypatch.setattr(
        jobs_routes,
        "start_refresh",
        lambda *_args, **_kwargs: (
            False,
            "already_running",
            run,
        ),
    )

    response = client.post(
        "/api/v1/jobs/refresh",
        headers={"X-Dev-Job-Key": "test-key"},
    )

    assert response.status_code == 409

    detail = response.json()["detail"]

    assert detail["reason"] == "already_running"
    assert detail["status"]["started_at"].startswith("2026-11-30")


def test_jwks_outage_reuses_recently_cached_keys(monkeypatch):
    url = "https://identity.example/.well-known/jwks.json"
    keys = [{"kid": "key-1", "alg": "ES256"}]

    auth._jwks_cache[url] = (
        time.monotonic() - auth.JWKS_CACHE_SECONDS - 1,
        keys,
    )

    def unreachable(*_args, **_kwargs):
        raise httpx.ConnectError("identity provider unreachable")

    monkeypatch.setattr(auth.httpx, "get", unreachable)

    assert auth._load_jwks(url) == keys


def test_keys_are_not_served_beyond_the_stale_window(monkeypatch):
    url = "https://identity.example/.well-known/jwks.json"

    auth._jwks_cache[url] = (
        time.monotonic() - auth.JWKS_STALE_MAX_SECONDS - 1,
        [{"kid": "key-1", "alg": "ES256"}],
    )

    def unreachable(*_args, **_kwargs):
        raise httpx.ConnectError("identity provider unreachable")

    monkeypatch.setattr(auth.httpx, "get", unreachable)

    with pytest.raises(HTTPException) as raised:
        auth._load_jwks(url)

    assert raised.value.status_code == 503
