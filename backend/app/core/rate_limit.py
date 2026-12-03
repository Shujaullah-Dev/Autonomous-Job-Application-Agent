"""Bounded request throttling for expensive endpoints.

Resume AI parsing, hybrid ranking, workflow runs and job imports cost seconds
of CPU or an external AI call per request. Without a limit one signed-in
caller can exhaust the process, run up the AI bill or block everyone else.

The counters live in process memory, which is intentional: no extra service is
required, and with several workers each worker enforces its own window. The
limit is a per-client abuse control, not a billing quota.
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

from fastapi import HTTPException, Request, status

from app.core.config import settings

# Stop the table from growing without bound when many addresses are seen.
MAX_TRACKED_CLIENTS = 4096

_hits: dict[tuple[str, str], deque[float]] = {}
_lock = threading.Lock()


@dataclass(frozen=True)
class Limit:
    """How many requests one client may make in a sliding window."""

    max_requests: int
    window_seconds: float


def _client_key(request: Request) -> str:
    """Identify the caller for throttling purposes.

    ``request.client`` is the transport peer. Behind a reverse proxy configure
    trusted proxy headers there; this value must not be taken from a header the
    client controls, or the limit is trivial to bypass.
    """

    client = request.client

    return client.host if client is not None else "unknown"


def _prune(store: dict[tuple[str, str], deque[float]], now: float) -> None:
    """Drop windows that are already empty when the table grows too large."""

    if len(store) <= MAX_TRACKED_CLIENTS:
        return

    for key in [key for key, hits in store.items() if not hits]:
        del store[key]

    if len(store) <= MAX_TRACKED_CLIENTS:
        return

    # Still oversized: keep the most recently active clients only.
    recent = sorted(
        store.items(),
        key=lambda item: item[1][-1] if item[1] else 0.0,
        reverse=True,
    )

    for key, _ in recent[MAX_TRACKED_CLIENTS:]:
        del store[key]


def check_rate_limit(name: str, limit: Limit, key: str) -> float | None:
    """Record a request, or return the seconds to wait when it is refused."""

    now = time.monotonic()
    bucket = (name, key)

    with _lock:
        hits = _hits.setdefault(bucket, deque())

        while hits and now - hits[0] >= limit.window_seconds:
            hits.popleft()

        if len(hits) >= limit.max_requests:
            return max(1.0, limit.window_seconds - (now - hits[0]))

        hits.append(now)
        _prune(_hits, now)

    return None


def reset_rate_limits() -> None:
    """Clear every window. Used by tests and after configuration changes."""

    with _lock:
        _hits.clear()


def throttle(
    name: str,
    *,
    max_requests: int,
    window_seconds: float,
) -> Callable[[Request], None]:
    """Build a dependency that answers ``429`` once a client exceeds a limit."""

    limit = Limit(
        max_requests=max_requests,
        window_seconds=window_seconds,
    )

    def dependency(request: Request) -> None:
        if not settings.rate_limit_enabled:
            return

        wait_seconds = check_rate_limit(name, limit, _client_key(request))

        if wait_seconds is None:
            return

        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=(
                "Too many requests for this action. "
                f"Try again in {math.ceil(wait_seconds)} seconds."
            ),
            headers={"Retry-After": str(math.ceil(wait_seconds))},
        )

    dependency.__name__ = f"throttle_{name}"

    return dependency
