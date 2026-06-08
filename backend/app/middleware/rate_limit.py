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

from app.config import settings
from app.utils.net import client_ip

# Rate-limit bucket key. Lives in app.utils.net so the proxy-header logic is
# shared with GeoIP currency detection (app/services/geo.py).
_client_ip = client_ip


limiter = Limiter(
    key_func=_client_ip,
    storage_uri=settings.redis_url,
    swallow_errors=True,
)
