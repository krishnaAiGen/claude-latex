"""Shared client-IP resolution.

Used by both the rate limiter (as its bucket key) and the GeoIP-based currency
detection. Kept in one place so the `trust_proxy_headers` / X-Forwarded-For
logic can't drift between the two callers.
"""

from starlette.requests import Request

from app.config import settings


def client_ip(request: Request) -> str:
    """Resolve the real client IP.

    Behind a proxy/LB, `request.client.host` is the proxy address. When
    `trust_proxy_headers` is set we use the left-most X-Forwarded-For hop (the
    original client). This assumes a trusted proxy that sets/overwrites the
    header; if the app is directly exposed, set `trust_proxy_headers=False` so
    the header (which a client could spoof) is ignored.
    """
    if settings.trust_proxy_headers:
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"
