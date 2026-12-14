"""Small in-memory rate limiter for a single-instance deployment.

Stops password guessing on /login and /signup (keyed by client IP) and stops one account from
burning through the shared free AI quota (keyed by user). It resets when the server restarts,
which is fine for this purpose; a multi-instance deployment would need a shared store like Redis.
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable

from fastapi import HTTPException, Request, status

_hits: dict[str, deque] = defaultdict(deque)
_lock = threading.Lock()


def client_ip(request: Request) -> str:
    # Render, Vercel and most hosts put the real client first in X-Forwarded-For
    fwd = request.headers.get("x-forwarded-for", "")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def check(key: str, per_minute: int) -> None:
    if per_minute <= 0:
        return
    now = time.monotonic()
    with _lock:
        q = _hits[key]
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= per_minute:
            retry = int(60 - (now - q[0])) + 1
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS,
                                "Too many requests. Please wait a minute and try again.",
                                headers={"Retry-After": str(retry)})
        q.append(now)
        if len(_hits) > 50_000:  # bound memory: drop idle keys
            for k in [k for k, v in _hits.items() if not v or now - v[-1] > 60]:
                _hits.pop(k, None)


def reset() -> None:
    with _lock:
        _hits.clear()


def by_ip(bucket: str, limit: Callable[[], int]):
    """FastAPI dependency: limit a route per client IP."""
    def dep(request: Request) -> None:
        check(f"{bucket}:ip:{client_ip(request)}", limit())
    return dep
