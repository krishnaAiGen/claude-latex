"""Subscription billing lifecycle — webhook routing, lazy expiry, credit banking.

Regression suite for the 2026-09 incident: subscription.* webhook events were
never enabled in the Razorpay dashboard, renewal card declines never reached
us, and `subscriptions.status` rows stuck at "active" blocked the lazy-expiry
backstop forever — users kept paid plans indefinitely after their card started
declining.

The money-critical invariants:

  * a renewal's payment.captured (carries invoice_id) is acked, NOT routed to
    the one-time-order branch (which 503-looped and flooded Sentry);
  * a renewal's payment.failed is recorded as a failed Payment row (dunning
    trail), not silently dropped;
  * an "active" subscription row is only trusted while its current_period_end
    is plausibly current — a stale row cannot block the downgrade;
  * subscription.cancelled honors cancel_at_cycle_end: paid access survives
    until the period actually lapses;
  * a coupon holder's unspent allowance is banked into bonus_credits on a
    subscription's FIRST charge only — renewals never roll credits over.

Pure-unit tests run everywhere. State-machine tests need real Postgres and
follow the suite's convention: gated behind RUN_DB_TESTS=1.

Run:
    cd backend && python -m pytest tests/test_billing_lifecycle.py
    cd backend && RUN_DB_TESTS=1 python -m pytest tests/test_billing_lifecycle.py
"""

import hashlib
import hmac
import json
import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.routers.payments as payments_router
from app.db import get_db
from app.routers.payments import _verify_subscription_signature, _verify_webhook_signature

RUN_DB_TESTS = os.getenv("RUN_DB_TESTS") == "1"

SECRET = "whsec_test_secret"


def _sign(body: bytes, secret: str = SECRET) -> str:
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


# ─── Signature helpers ────────────────────────────────────────────────────────


def test_webhook_signature_round_trip():
    body = b'{"event":"subscription.charged"}'
    assert _verify_webhook_signature(body, _sign(body), SECRET)
    assert not _verify_webhook_signature(body, _sign(body, "wrong"), SECRET)
    assert not _verify_webhook_signature(body + b" ", _sign(body), SECRET)


def test_subscription_checkout_signature_operand_order():
    # Checkout callback signs "payment_id|subscription_id" — in that order.
    key_secret = "rzp_secret"
    payment_id, sub_id = "pay_123", "sub_456"
    sig = hmac.new(key_secret.encode(), f"{payment_id}|{sub_id}".encode(), hashlib.sha256).hexdigest()
    assert _verify_subscription_signature(payment_id, sub_id, sig, key_secret)
    assert not _verify_subscription_signature(sub_id, payment_id, sig, key_secret)


# ─── Webhook routing (unit — fake DB, monkeypatched services) ────────────────


class FakeDB:
    """Just enough AsyncSession surface for routing tests: the handlers under
    test are monkeypatched, so only commit/rollback are ever awaited."""

    def __init__(self):
        self.committed = False
        self.rolled_back = False

    async def commit(self):
        self.committed = True

    async def rollback(self):
        self.rolled_back = True


@pytest.fixture
def webhook_client(monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "razorpay_webhook_secret", SECRET, raising=False)

    fake_db = FakeDB()

    async def _fake_get_db():
        yield fake_db

    test_app = FastAPI()
    test_app.include_router(payments_router.router, prefix="/api")
    test_app.dependency_overrides[get_db] = _fake_get_db
    with TestClient(test_app) as client:
        yield client, fake_db


def _post_event(client, event: dict):
    body = json.dumps(event).encode()
    return client.post(
        "/api/payments/webhook",
        content=body,
        headers={"X-Razorpay-Signature": _sign(body), "Content-Type": "application/json"},
    )


def test_renewal_payment_captured_is_acked_not_routed_to_order_branch(webhook_client, monkeypatch):
    """A subscription renewal's payment.captured has an invoice_id and an
    auto-created order_id with no local Payment row. Before the fix it hit
    apply_payment_success → ValueError → 503, and Razorpay retried for ~24h."""
    client, _ = webhook_client

    async def _boom(*a, **kw):
        raise AssertionError("apply_payment_success must not run for subscription invoices")

    monkeypatch.setattr(payments_router, "apply_payment_success", _boom)

    res = _post_event(client, {
        "event": "payment.captured",
        "payload": {"payment": {"entity": {
            "id": "pay_renewal1", "order_id": "order_invoice_auto",
            "invoice_id": "inv_123", "amount": 237500, "currency": "INR",
        }}},
    })
    assert res.status_code == 200
    assert res.json() == {"status": "ignored", "reason": "subscription_charge"}


def test_renewal_payment_failed_records_a_failure(webhook_client, monkeypatch):
    client, fake_db = webhook_client
    seen = {}

    async def _record(db, payment_entity):
        seen["entity"] = payment_entity

    monkeypatch.setattr(payments_router, "record_subscription_payment_failure", _record)

    res = _post_event(client, {
        "event": "payment.failed",
        "payload": {"payment": {"entity": {
            "id": "pay_declined1", "order_id": "order_invoice_auto",
            "invoice_id": "inv_124", "amount": 237500, "currency": "INR",
            "error_description": "Card declined",
        }}},
    })
    assert res.status_code == 200
    assert seen["entity"]["id"] == "pay_declined1"
    assert fake_db.committed


def test_one_time_payment_captured_still_routes_to_order_branch(webhook_client, monkeypatch):
    """No invoice_id ⇒ credit-pack/order flow is untouched by the gate."""
    client, _ = webhook_client
    calls = {}

    async def _apply(db, *, razorpay_order_id, razorpay_payment_id, razorpay_signature):
        calls["order_id"] = razorpay_order_id
        return object(), True

    monkeypatch.setattr(payments_router, "apply_payment_success", _apply)

    res = _post_event(client, {
        "event": "payment.captured",
        "payload": {"payment": {"entity": {
            "id": "pay_pack1", "order_id": "order_pack1", "invoice_id": None,
        }}},
    })
    assert res.status_code == 200
    assert calls["order_id"] == "order_pack1"


def test_cancelled_with_future_period_defers_downgrade(webhook_client, monkeypatch):
    client, _ = webhook_client
    future = int((datetime.now(timezone.utc) + timedelta(days=20)).timestamp())
    calls = {}

    async def _set_status(db, *, razorpay_subscription_id, status, current_period_end=None):
        calls["status"] = status
        calls["period_end"] = current_period_end

    async def _end(*a, **kw):
        raise AssertionError("end_subscription must not run while the paid period is still current")

    monkeypatch.setattr(payments_router, "set_subscription_status", _set_status)
    monkeypatch.setattr(payments_router, "end_subscription", _end)

    res = _post_event(client, {
        "event": "subscription.cancelled",
        "payload": {"subscription": {"entity": {"id": "sub_x", "current_end": future}}},
    })
    assert res.status_code == 200
    assert calls["status"] == "pending_cancel"
    assert calls["period_end"] is not None


def test_cancelled_with_past_period_downgrades_immediately(webhook_client, monkeypatch):
    client, _ = webhook_client
    past = int((datetime.now(timezone.utc) - timedelta(days=2)).timestamp())
    calls = {}

    async def _end(db, *, razorpay_subscription_id, status):
        calls["status"] = status

    monkeypatch.setattr(payments_router, "end_subscription", _end)

    res = _post_event(client, {
        "event": "subscription.cancelled",
        "payload": {"subscription": {"entity": {"id": "sub_x", "current_end": past}}},
    })
    assert res.status_code == 200
    assert calls["status"] == "cancelled"


def test_halted_downgrades_immediately(webhook_client, monkeypatch):
    client, _ = webhook_client
    calls = {}

    async def _end(db, *, razorpay_subscription_id, status):
        calls["status"] = status

    monkeypatch.setattr(payments_router, "end_subscription", _end)

    res = _post_event(client, {
        "event": "subscription.halted",
        "payload": {"subscription": {"entity": {"id": "sub_x"}}},
    })
    assert res.status_code == 200
    assert calls["status"] == "halted"


def test_bad_signature_is_rejected(webhook_client):
    client, _ = webhook_client
    body = json.dumps({"event": "subscription.charged", "payload": {}}).encode()
    res = client.post(
        "/api/payments/webhook",
        content=body,
        headers={"X-Razorpay-Signature": _sign(body, "wrong"), "Content-Type": "application/json"},
    )
    assert res.status_code == 400


# ─── State machine (needs live Postgres) ──────────────────────────────────────


@pytest.mark.skipif(not RUN_DB_TESTS, reason="set RUN_DB_TESTS=1 to enable (needs live PG)")
class TestBillingStateMachine:
    """Lazy expiry, resurrection, idempotency, and first-charge banking against
    real Postgres — row locks make faking pointless."""

    @pytest.fixture
    async def seeded(self):
        """A pro user with an 'active' subscription whose period lapsed 5 days
        ago (past the 3-day grace) — the incident's exact shape."""
        from app.db import AsyncSessionLocal
        from app.models.payment import Payment
        from app.models.subscription import Subscription
        from app.models.user import User

        now = datetime.now(timezone.utc)
        sub_rzp_id = f"sub_test_{uuid.uuid4().hex[:12]}"
        async with AsyncSessionLocal() as db:
            user = User(
                email=f"billing-test-{uuid.uuid4().hex[:8]}@example.com",
                plan="pro",
                monthly_credit_grant=13000,
                bonus_credits=500,
                cycle_anchor=now - timedelta(days=35),
                billing_period_end=now - timedelta(days=5),
            )
            db.add(user)
            await db.flush()
            sub = Subscription(
                user_id=user.id,
                razorpay_subscription_id=sub_rzp_id,
                razorpay_plan_id="plan_test",
                plan_id="pro",
                billing_cycle="monthly",
                currency="INR",
                status="active",
                current_period_end=now - timedelta(days=5),
            )
            db.add(sub)
            await db.commit()
            user_id = user.id
            yield user_id, sub_rzp_id

            await db.execute(Payment.__table__.delete().where(Payment.user_id == user_id))
            await db.execute(Subscription.__table__.delete().where(Subscription.user_id == user_id))
            await db.execute(User.__table__.delete().where(User.id == user_id))
            await db.commit()

    async def _get(self, user_id, sub_rzp_id):
        from sqlalchemy import select

        from app.db import AsyncSessionLocal
        from app.models.subscription import Subscription
        from app.models.user import User

        async with AsyncSessionLocal() as db:
            user = await db.get(User, user_id)
            sub = (await db.execute(
                select(Subscription).where(Subscription.razorpay_subscription_id == sub_rzp_id)
            )).scalar_one_or_none()
            return user, sub

    async def test_stale_active_sub_no_longer_blocks_lazy_expiry(self, seeded):
        from app.db import AsyncSessionLocal
        from app.models.user import User
        from app.services.payments import maybe_expire_paid_access

        user_id, sub_rzp_id = seeded
        async with AsyncSessionLocal() as db:
            user = await db.get(User, user_id)
            assert await maybe_expire_paid_access(db, user) is True
            await db.commit()

        user, sub = await self._get(user_id, sub_rzp_id)
        assert user.plan == "free"
        assert user.monthly_credit_grant == 0
        assert user.bonus_credits == 500  # bonus survives the downgrade
        assert sub.status == "stale"

    async def test_fresh_active_sub_still_blocks_expiry(self, seeded):
        """Webhook-lag case: user.billing_period_end is stale but the sub's own
        period end is current — must NOT downgrade."""
        from sqlalchemy import update

        from app.db import AsyncSessionLocal
        from app.models.subscription import Subscription
        from app.models.user import User
        from app.services.payments import maybe_expire_paid_access

        user_id, sub_rzp_id = seeded
        async with AsyncSessionLocal() as db:
            await db.execute(
                update(Subscription)
                .where(Subscription.razorpay_subscription_id == sub_rzp_id)
                .values(current_period_end=datetime.now(timezone.utc) + timedelta(days=20))
            )
            await db.commit()

        async with AsyncSessionLocal() as db:
            user = await db.get(User, user_id)
            assert await maybe_expire_paid_access(db, user) is False
            await db.commit()

        user, sub = await self._get(user_id, sub_rzp_id)
        assert user.plan == "pro"
        assert sub.status == "active"

    async def test_within_grace_no_downgrade(self, seeded):
        from sqlalchemy import update

        from app.db import AsyncSessionLocal
        from app.models.user import User
        from app.services.payments import maybe_expire_paid_access

        user_id, _ = seeded
        async with AsyncSessionLocal() as db:
            await db.execute(
                update(User).where(User.id == user_id)
                .values(billing_period_end=datetime.now(timezone.utc) - timedelta(days=1))
            )
            await db.commit()

        async with AsyncSessionLocal() as db:
            user = await db.get(User, user_id)
            assert await maybe_expire_paid_access(db, user) is False

    async def test_pending_cancel_past_grace_downgrades(self, seeded):
        from sqlalchemy import update

        from app.db import AsyncSessionLocal
        from app.models.subscription import Subscription
        from app.models.user import User
        from app.services.payments import maybe_expire_paid_access

        user_id, sub_rzp_id = seeded
        async with AsyncSessionLocal() as db:
            await db.execute(
                update(Subscription)
                .where(Subscription.razorpay_subscription_id == sub_rzp_id)
                .values(status="pending_cancel")
            )
            await db.commit()

        async with AsyncSessionLocal() as db:
            user = await db.get(User, user_id)
            assert await maybe_expire_paid_access(db, user) is True
            await db.commit()

        user, _ = await self._get(user_id, sub_rzp_id)
        assert user.plan == "free"

    async def test_late_charge_resurrects_a_stale_downgrade(self, seeded):
        from app.db import AsyncSessionLocal
        from app.models.user import User
        from app.services.payments import apply_subscription_charge, maybe_expire_paid_access

        user_id, sub_rzp_id = seeded
        async with AsyncSessionLocal() as db:
            user = await db.get(User, user_id)
            await maybe_expire_paid_access(db, user)
            await db.commit()

        async with AsyncSessionLocal() as db:
            granted = await apply_subscription_charge(
                db,
                razorpay_subscription_id=sub_rzp_id,
                razorpay_payment_id=f"pay_test_{uuid.uuid4().hex[:12]}",
                current_period_end=datetime.now(timezone.utc) + timedelta(days=30),
                amount=237500,
            )
            assert granted is True
            await db.commit()

        user, sub = await self._get(user_id, sub_rzp_id)
        assert user.plan == "pro"
        assert user.monthly_credit_grant == 13000
        assert sub.status == "active"

    async def test_charge_idempotent_on_payment_id(self, seeded):
        from app.db import AsyncSessionLocal
        from app.services.payments import apply_subscription_charge

        _, sub_rzp_id = seeded
        payment_id = f"pay_test_{uuid.uuid4().hex[:12]}"
        for expected in (True, False):
            async with AsyncSessionLocal() as db:
                granted = await apply_subscription_charge(
                    db,
                    razorpay_subscription_id=sub_rzp_id,
                    razorpay_payment_id=payment_id,
                    current_period_end=datetime.now(timezone.utc) + timedelta(days=30),
                )
                assert granted is expected
                await db.commit()

    async def test_first_charge_banks_unspent_coupon_allowance(self, seeded):
        """Coupon holder (6000 grant, nothing spent) subscribes → first charge
        moves the 6000 into bonus; the renewal banks nothing."""
        from sqlalchemy import update

        from app.db import AsyncSessionLocal
        from app.models.user import User
        from app.services.payments import apply_subscription_charge

        user_id, sub_rzp_id = seeded
        async with AsyncSessionLocal() as db:
            await db.execute(
                update(User).where(User.id == user_id)
                .values(plan="plus", monthly_credit_grant=6000, bonus_credits=0,
                        cycle_anchor=datetime.now(timezone.utc))
            )
            await db.commit()

        async with AsyncSessionLocal() as db:
            await apply_subscription_charge(
                db,
                razorpay_subscription_id=sub_rzp_id,
                razorpay_payment_id=f"pay_test_{uuid.uuid4().hex[:12]}",
                current_period_end=datetime.now(timezone.utc) + timedelta(days=30),
            )
            await db.commit()

        user, _ = await self._get(user_id, sub_rzp_id)
        assert user.bonus_credits == 6000       # banked
        assert user.monthly_credit_grant == 13000  # pro allowance (sub plan_id=pro)

        async with AsyncSessionLocal() as db:
            await apply_subscription_charge(
                db,
                razorpay_subscription_id=sub_rzp_id,
                razorpay_payment_id=f"pay_test_{uuid.uuid4().hex[:12]}",
                current_period_end=datetime.now(timezone.utc) + timedelta(days=60),
            )
            await db.commit()

        user, _ = await self._get(user_id, sub_rzp_id)
        assert user.bonus_credits == 6000  # renewal banked nothing

    async def test_end_subscription_keeps_bonus(self, seeded):
        from app.db import AsyncSessionLocal
        from app.services.payments import end_subscription

        user_id, sub_rzp_id = seeded
        async with AsyncSessionLocal() as db:
            await end_subscription(db, razorpay_subscription_id=sub_rzp_id, status="halted")
            await db.commit()

        user, sub = await self._get(user_id, sub_rzp_id)
        assert user.plan == "free"
        assert user.monthly_credit_grant == 0
        assert user.bonus_credits == 500
        assert sub.status == "halted"

    async def test_record_subscription_payment_failure(self, seeded):
        from sqlalchemy import select

        from app.db import AsyncSessionLocal
        from app.models.payment import Payment
        from app.services.payments import record_subscription_payment_failure

        user_id, _ = seeded
        entity = {
            "id": f"pay_test_{uuid.uuid4().hex[:12]}",
            "amount": 237500,
            "currency": "INR",
            "error_description": "Card declined",
            "notes": {"user_id": str(user_id), "plan_id": "pro", "billing_cycle": "monthly"},
        }
        async with AsyncSessionLocal() as db:
            row = await record_subscription_payment_failure(db, entity)
            assert row is not None and row.status == "failed"
            await db.commit()

        # Duplicate delivery no-ops on the same payment id.
        async with AsyncSessionLocal() as db:
            again = await record_subscription_payment_failure(db, entity)
            assert again is not None
            await db.commit()
            rows = (await db.execute(
                select(Payment).where(Payment.razorpay_payment_id == entity["id"])
            )).scalars().all()
            assert len(rows) == 1

        # Unattributable event (no notes) is acked without a row.
        async with AsyncSessionLocal() as db:
            assert await record_subscription_payment_failure(
                db, {"id": f"pay_test_{uuid.uuid4().hex[:12]}", "notes": {}}
            ) is None
