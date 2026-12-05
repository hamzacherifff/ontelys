"""Authentication, authorisation, rate limiting and audit logging.

Access model
------------
* **Public / viewer** (no token): read-only access to every page and *analysis* endpoints
  (forecasts, simulations, optimisations are computations, not writes to operational data).
* **Operator** (``Authorization: Bearer <ONTELYS_OPERATOR_TOKEN>``): may trigger pipelines,
  retrain models and approve/reject decisions. If no token is configured, write actions are disabled
  entirely - the safe default for a public demo.

Rate limiting is an in-memory sliding window per client IP. It is per-process: adequate for a
single-instance demo, not for a horizontally scaled deployment (documented limitation).
"""

from __future__ import annotations

import hmac
import threading
import time
from collections import defaultdict, deque
from typing import Any

from fastapi import Depends, HTTPException, Request, status

from ontelys.core.config import get_settings
from ontelys.core.db import session_scope
from ontelys.core.models import AuditLog


class Principal:
    def __init__(self, name: str, role: str):
        self.name, self.role = name, role

    @property
    def is_operator(self) -> bool:
        return self.role == "operator"


def current_principal(request: Request) -> Principal:
    header = request.headers.get("authorization", "")
    token = get_settings().operator_token
    if header.lower().startswith("bearer ") and token is not None:
        supplied = header[7:].strip()
        if hmac.compare_digest(supplied.encode(), token.get_secret_value().encode()):
            return Principal("operator", "operator")
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid token")
    return Principal("public", "viewer")


def require_operator(p: Principal = Depends(current_principal)) -> Principal:
    if get_settings().operator_token is None:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "write actions are disabled on this deployment (read-only demo)"
        )
    if not p.is_operator:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "operator token required")
    return p


class RateLimiter:
    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, key: str, limit: int, window: float = 60.0) -> bool:
        now = time.monotonic()
        with self._lock:
            q = self._hits[key]
            while q and now - q[0] > window:
                q.popleft()
            if len(q) >= limit:
                return False
            q.append(now)
            return True

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


limiter = RateLimiter()


def client_key(request: Request) -> str:
    # Behind ONE trusted proxy (e.g. a PaaS load balancer), that proxy *appends* the address it saw,
    # so the right-most X-Forwarded-For value is the real client. Earlier values are whatever the
    # client sent and must never be trusted (they would let anyone dodge the rate limit).
    # Without a trusted proxy the header is ignored entirely.
    fwd = request.headers.get("x-forwarded-for") if get_settings().trust_proxy_headers else None
    last = fwd.split(",")[-1].strip() if fwd else ""
    return (last or (request.client.host if request.client else "unknown"))[:64]


def assistant_rate_limit(request: Request) -> None:
    if not limiter.check("assistant:" + client_key(request), get_settings().assistant_rate_limit_per_minute):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "assistant rate limit exceeded")


def audit(actor: str, action: str, target: str | None = None, **detail: Any) -> None:
    with session_scope() as s:
        s.add(AuditLog(actor=actor, action=action, target=target, detail=detail))
