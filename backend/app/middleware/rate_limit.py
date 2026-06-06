"""Shared rate limiter (slowapi) for the API.

Backed by Redis (`settings.redis_url`) so limits are enforced across all
Uvicorn workers and replicas — an in-memory limiter would let each process
keep its own counter, multiplying the effective limit by the worker count.

`swallow_errors=True` makes the limiter fail OPEN: if Redis is briefly
unreachable the request is allowed rather than the endpoint 500-ing. We'd
rather lose rate limiting for a few seconds than lock users out of auth.

Usage: decorate a route with `@limiter.limit(settings.rate_limit_x)` and make
sure the handler declares `request: Request` (slowapi reads the client IP from
it). The limiter instance is also registered on `app.state.limiter` in main.py.
"""

from slowapi import Limiter
from starlette.requests import Request

from app.config import settings


def _client_ip(request: Request) -> str:
    """Resolve the real client IP as the rate-limit key.

    Behind a proxy/LB, `request.client.host` is the proxy address — every user
    would then share one bucket and lock each other out. When `trust_proxy_headers`
    is set we use the left-most X-Forwarded-For hop (the original client). This
    assumes a trusted proxy that sets/overwrites the header; if the app is
    directly exposed, set `trust_proxy_headers=False` so the header (which a
    client could spoof) is ignored.
    """
    if settings.trust_proxy_headers:
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


limiter = Limiter(
    key_func=_client_ip,
    storage_uri=settings.redis_url,
    swallow_errors=True,
)
