"""Razorpay HTTP + signature helpers that take credentials as arguments.

The original integration (app/routers/payments.py) reads `settings.razorpay_*`
directly, which hard-binds it to one merchant account. Workshops settle into a
different bank account — a different Razorpay account entirely — so the pieces
both flows need are factored here with key_id / key_secret passed IN. Using a
second account then costs nothing but different arguments.

Left deliberately dependency-free of any model or table so either caller can use
it. app/routers/payments.py still has its own copies; it can adopt this module
later, but changing a live payment path is not this feature's business.
"""

import hashlib
import hmac
import logging

import httpx
import sentry_sdk
from fastapi import HTTPException

logger = logging.getLogger(__name__)

ORDERS_URL = "https://api.razorpay.com/v1/orders"

# Razorpay's minimum charge per currency, in the smallest unit (paise / cents).
MIN_AMOUNT = {"INR": 100, "USD": 50}


def verify_checkout_signature(order_id: str, payment_id: str, signature: str, key_secret: str) -> bool:
    """Checkout-callback signature for a one-time ORDER:
    HMAC-SHA256(order_id|payment_id, key_secret).

    Note the operand order — subscriptions use payment_id|subscription_id, the
    reverse. Getting it backwards silently rejects every legitimate payment.
    """
    expected = hmac.new(
        key=key_secret.encode("utf-8"),
        msg=f"{order_id}|{payment_id}".encode("utf-8"),
        digestmod=hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, signature)


def verify_webhook_signature(raw_body: bytes, signature: str, webhook_secret: str) -> bool:
    """Webhook signature: HMAC-SHA256(raw_request_body, webhook_secret).

    MUST be computed over the raw bytes — re-serializing the parsed JSON changes
    key order/whitespace and every signature then fails.
    """
    expected = hmac.new(
        key=webhook_secret.encode("utf-8"),
        msg=raw_body,
        digestmod=hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, signature)


async def create_order(
    *,
    amount: int,
    currency: str,
    receipt: str,
    notes: dict[str, str],
    key_id: str,
    key_secret: str,
) -> str:
    """Create a Razorpay order and return its id. Raises HTTPException on any
    failure so callers can let it propagate — every branch here is a 5xx from
    our side or the provider's, never something the client can fix by retrying
    with different input.
    """
    if amount < MIN_AMOUNT.get(currency, 100):
        # Guards against a mispriced workshop row reaching the provider.
        logger.error("Computed amount=%d %s is below the Razorpay minimum", amount, currency)
        raise HTTPException(status_code=500, detail="Computed amount below the payment minimum")

    payload = {
        "amount": amount,
        "currency": currency,
        "receipt": receipt,
        # Echoed back in the webhook payload — lets ops correlate an order to a
        # registration without a DB join.
        "notes": notes,
    }

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            res = await client.post(ORDERS_URL, json=payload, auth=(key_id, key_secret))
    except httpx.HTTPError as e:
        sentry_sdk.capture_exception(e)
        logger.exception("Razorpay order creation request failed")
        raise HTTPException(status_code=502, detail="Could not reach payment provider")

    if res.status_code == 401:
        # Log the key_id (public — it ships to the browser for Checkout) and the
        # provider's own wording. Without them a 401 is indistinguishable between
        # "wrong secret", "keys from two different accounts" and "key revoked",
        # and the caller can't tell which of the two Razorpay accounts was used.
        try:
            provider_msg = res.json().get("error", {}).get("description") or res.text[:200]
        except ValueError:
            provider_msg = res.text[:200]
        logger.error(
            "Razorpay rejected our credentials (401) for key_id=%s (mode=%s): %s",
            key_id,
            "test" if key_id.startswith("rzp_test_") else "live",
            provider_msg,
        )
        raise HTTPException(status_code=500, detail="Payment provider authentication failed")
    if res.status_code >= 400:
        try:
            detail = res.json().get("error", {}).get("description") or "Order creation failed"
        except ValueError:
            detail = "Order creation failed"
        logger.warning("Razorpay order creation failed: %s %s", res.status_code, detail)
        raise HTTPException(status_code=500, detail=detail)

    return res.json()["id"]
