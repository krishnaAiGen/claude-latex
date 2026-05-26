"""USD→INR live FX rate with cache + fallback chain.

We advertise prices in USD but charge in INR so UPI / Netbanking / Indian
cards / wallets keep working in the Razorpay modal (international currencies
would lock the customer into international cards only). The rate is fetched
at order-creation time and locked into the Payment row, so refunds and
dispute investigations can always reference the exact rate the customer was
charged at.

Cache: 1 hour, in-memory only. Rates barely move intra-day and we don't need
per-order freshness; a process restart simply triggers one fresh fetch.

Failure strategy (in order):
1. open.er-api.com — primary, daily-updated, no API key.
2. api.frankfurter.app — ECB reference rates, no API key. Updates on weekdays
   only; on weekends it returns Friday's rate which is fine.
3. Last successful in-memory rate (even if older than the TTL).
4. Hardcoded conservative fallback (₹86/$, deliberately above market so we
   never under-charge during an outage). A Sentry alert fires so ops knows
   to update the hardcoded value if FX has moved significantly.
"""

import logging
import time
from typing import Final

import httpx
import sentry_sdk

logger = logging.getLogger(__name__)

_PRIMARY_URL: Final = "https://open.er-api.com/v6/latest/USD"
_FALLBACK_URL: Final = "https://api.frankfurter.app/latest?from=USD&to=INR"

# Above current market — we'd rather slightly over-charge during a provider
# outage than silently lose margin. Bump this manually if INR weakens meaningfully.
_HARDCODED_FALLBACK_RATE: Final = 86.0

_CACHE_TTL_SECONDS: Final = 3600
_HTTP_TIMEOUT_SECONDS: Final = 5.0

# Sanity bounds — any provider response outside this range is treated as bad
# data and triggers the fallback. ₹50–₹200 covers anything remotely plausible.
_MIN_PLAUSIBLE_RATE: Final = 50.0
_MAX_PLAUSIBLE_RATE: Final = 200.0


_cache: dict = {"rate": None, "fetched_at": 0.0}


async def _fetch_open_er_api() -> float:
    async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT_SECONDS) as client:
        res = await client.get(_PRIMARY_URL)
        res.raise_for_status()
        data = res.json()
        # open.er-api wraps the rates and reports success via a top-level field.
        if data.get("result") != "success":
            raise RuntimeError(f"open.er-api result={data.get('result')}")
        return float(data["rates"]["INR"])


async def _fetch_frankfurter() -> float:
    async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT_SECONDS) as client:
        res = await client.get(_FALLBACK_URL)
        res.raise_for_status()
        data = res.json()
        return float(data["rates"]["INR"])


async def get_usd_to_inr_rate() -> float:
    """Return current USD→INR rate. Never raises — falls back through tiers."""
    now = time.time()
    cached = _cache["rate"]
    if cached is not None and (now - _cache["fetched_at"]) < _CACHE_TTL_SECONDS:
        return cached

    for label, fetcher in (
        ("open.er-api", _fetch_open_er_api),
        ("frankfurter", _fetch_frankfurter),
    ):
        try:
            rate = await fetcher()
            if not (_MIN_PLAUSIBLE_RATE <= rate <= _MAX_PLAUSIBLE_RATE):
                raise ValueError(f"{label} returned implausible rate {rate}")
            _cache["rate"] = rate
            _cache["fetched_at"] = now
            logger.info("FX rate USD→INR refreshed via %s: %.4f", label, rate)
            return rate
        except Exception as e:
            # Don't bubble — try the next provider. Sentry captures the chain
            # so ops can see both providers failing if it ever happens.
            logger.warning("FX provider %s failed: %r", label, e)
            sentry_sdk.capture_exception(e)

    if cached is not None:
        # Both providers down — stale cache is still better than the hardcoded
        # fallback, which is intentionally conservative.
        logger.warning("Both FX providers failed; reusing stale cached rate %.4f", cached)
        return cached

    logger.error(
        "Both FX providers failed and no cached rate exists — using hardcoded %.2f",
        _HARDCODED_FALLBACK_RATE,
    )
    sentry_sdk.capture_message(
        "FX cold-start failure — both providers down, using hardcoded fallback rate",
        level="error",
    )
    return _HARDCODED_FALLBACK_RATE
