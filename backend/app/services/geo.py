"""GeoIP → billing currency. Decides INR (Indian users) vs USD (everyone else).

We advertise prices in USD but Indian customers must be able to pay in INR
(UPI / Netbanking / Indian cards). Razorpay subscription Plans are fixed-currency
objects, so we can't FX-convert per charge — instead we route each user to a
fixed INR or USD Plan/Order based on where they are. This module answers "which
currency for this request?" from the client IP.

Shaped after app/services/fx.py: in-memory cache, a free keyless provider chain,
Sentry on exhaustion, and a never-raises contract — currency detection must never
break checkout. On any failure we fall back to `settings.geo_default_currency`.

Note: unlike the rest of the historical app (which charged INR to everyone), the
fallback here is USD — a fixed advertised price with no FX drift, the safest
default for an unknown origin.
"""

import ipaddress
import logging
import time
from typing import Final, Literal

import httpx
import sentry_sdk
from starlette.requests import Request

from app.config import settings
from app.utils.net import client_ip

logger = logging.getLogger(__name__)

Currency = Literal["INR", "USD"]

# Country rarely changes for a given IP; cache far longer than fx's 1h.
_CACHE_TTL_SECONDS: Final = 24 * 3600
_HTTP_TIMEOUT_SECONDS: Final = 3.0

# Per-IP country cache: ip -> {"country": str|None, "fetched_at": float}
_cache: dict[str, dict] = {}


def _default_currency() -> Currency:
    c = (settings.geo_default_currency or "USD").upper()
    return "INR" if c == "INR" else "USD"


async def _fetch_ipapi(ip: str) -> str | None:
    # Returns a bare 2-letter country code as plain text, e.g. "IN".
    async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT_SECONDS) as client:
        res = await client.get(f"https://ipapi.co/{ip}/country/")
        res.raise_for_status()
        code = res.text.strip().upper()
        return code if len(code) == 2 and code.isalpha() else None


async def _fetch_ipwhois(ip: str) -> str | None:
    async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT_SECONDS) as client:
        res = await client.get(f"https://ipwho.is/{ip}")
        res.raise_for_status()
        data = res.json()
        if data.get("success") is False:
            return None
        code = (data.get("country_code") or "").strip().upper()
        return code if len(code) == 2 and code.isalpha() else None


def _is_non_public(ip: str) -> bool:
    """True for loopback/private/unroutable IPs — no point hitting a geo API
    (dev/localhost, internal traffic). Caller falls back to the default."""
    if not ip or ip == "unknown":
        return True
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return True
    return addr.is_private or addr.is_loopback or addr.is_link_local or addr.is_reserved


async def country_for_ip(ip: str) -> str | None:
    """Cached GeoIP country lookup. Never raises; returns None on failure."""
    if _is_non_public(ip):
        return None

    now = time.time()
    cached = _cache.get(ip)
    if cached is not None and (now - cached["fetched_at"]) < _CACHE_TTL_SECONDS:
        return cached["country"]

    for label, fetcher in (("ipapi.co", _fetch_ipapi), ("ipwho.is", _fetch_ipwhois)):
        try:
            country = await fetcher(ip)
            if country:
                _cache[ip] = {"country": country, "fetched_at": now}
                return country
        except Exception as e:
            logger.warning("GeoIP provider %s failed for %s: %r", label, ip, e)
            sentry_sdk.capture_exception(e)

    logger.warning("All GeoIP providers failed for %s — using default currency", ip)
    return None


async def currency_for_request(request: Request) -> Currency:
    """The billing currency for this request: INR for India, USD otherwise.

    Honors `settings.geo_force_currency` (dev/test override) first, then GeoIP,
    then `settings.geo_default_currency`. Never raises.
    """
    forced = (settings.geo_force_currency or "").upper()
    if forced in ("INR", "USD"):
        return forced  # type: ignore[return-value]

    country = await country_for_ip(client_ip(request))
    if country == "IN":
        return "INR"
    if country is None:
        return _default_currency()
    return "USD"
