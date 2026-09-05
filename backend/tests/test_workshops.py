"""Workshop registration — pricing, codes, signatures, input validation.

The money-critical invariants live here:

  * the per-seat price and the early/standard tier are derived from the DB row,
    never from the request — a client that sends an amount must be ignored;
  * the early-bird tier flips exactly at `early_bird_seat_limit` paid seats;
  * a confirmed registration confirms ONCE, no matter how many times the verify
    endpoint and the webhook both fire.

Pure-unit tests run everywhere. The state-machine tests need real Postgres
(row locks, JSONB) and follow the suite's existing convention: gated behind
RUN_DB_TESTS=1.

Run:
    cd backend && python -m pytest tests/test_workshops.py
    cd backend && RUN_DB_TESTS=1 python -m pytest tests/test_workshops.py
"""

import os
import re
import uuid
from datetime import date

import pytest
from pydantic import ValidationError

from app.models.workshop import Workshop, WorkshopBatch
from app.routers.workshops import ParticipantInput, RegisterRequest, _is_ours, router
from app.services.razorpay_client import verify_checkout_signature, verify_webhook_signature
from app.services.workshops import (
    _CODE_ALPHABET,
    _CODE_LENGTH,
    EARLY,
    STANDARD,
    _random_code,
    batch_table,
    price_table,
    resolve_open_batch,
    resolve_pricing,
)

RUN_DB_TESTS = os.getenv("RUN_DB_TESTS") == "1"


@pytest.fixture(autouse=True)
def _no_test_price_override(monkeypatch):
    """Neutralise WORKSHOP_TEST_PRICE_PAISE for every test.

    That setting forces a flat ₹2 seat price so the live payment rails can be
    exercised cheaply. It's switched on in local .env files, which would
    otherwise make every price assertion here fail depending on whose machine
    runs the suite. The override has its own dedicated test below.
    """
    from app.config import settings
    monkeypatch.setattr(settings, "workshop_test_price_paise", 0, raising=False)

# The seeded ladder from migration 041, in paise.
PRICING = {
    "early": {"1": 9900, "2": 7900, "3": 6900},
    "standard": {"1": 14900, "2": 12900, "3": 11900},
}


def make_workshop(seats_sold: int = 0, limit: int = 100, **kw) -> Workshop:
    """An unsaved Workshop — enough for the pure pricing functions."""
    return Workshop(
        id=uuid.uuid4(),
        code=kw.get("code", "AWS-2026-01"),
        title="Academic Writing & Literature Review Workshop",
        currency="INR",
        pricing=kw.get("pricing", PRICING),
        early_bird_seat_limit=limit,
        seats_sold=seats_sold,
        max_seats_per_registration=kw.get("max_seats", 3),
        form_version=1,
        status="open",
    )


# ─── Pricing ladder ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("seats,unit", [(1, 9900), (2, 7900), (3, 6900)])
def test_early_tier_prices_per_seat(seats, unit):
    p = resolve_pricing(make_workshop(seats_sold=0), seats)
    assert p.tier == EARLY
    assert p.unit_amount == unit
    # Everyone in the group pays the same per-seat price.
    assert p.total_amount == unit * seats


@pytest.mark.parametrize("seats,unit", [(1, 14900), (2, 12900), (3, 11900)])
def test_standard_tier_prices_per_seat(seats, unit):
    p = resolve_pricing(make_workshop(seats_sold=100), seats)
    assert p.tier == STANDARD
    assert p.unit_amount == unit
    assert p.total_amount == unit * seats


@pytest.mark.parametrize("sold,expected", [(0, EARLY), (98, EARLY), (99, EARLY), (100, STANDARD), (101, STANDARD)])
def test_tier_flips_exactly_at_the_seat_limit(sold, expected):
    """The 100th paid seat is the last early one; #101 pays standard."""
    assert resolve_pricing(make_workshop(seats_sold=sold), 1).tier == expected


def test_group_spanning_the_boundary_keeps_its_quoted_tier():
    """98 sold + a 3-seat group: the group is quoted early and pays early. The
    documented, deliberate overshoot — a customer never sees the price change
    under them mid-checkout."""
    p = resolve_pricing(make_workshop(seats_sold=98), 3)
    assert p.tier == EARLY
    assert p.total_amount == 6900 * 3


@pytest.mark.parametrize("seats", [0, -1, 4, 99])
def test_seat_counts_outside_the_allowed_range_are_rejected(seats):
    with pytest.raises(ValueError):
        resolve_pricing(make_workshop(), seats)


def test_missing_price_for_a_seat_count_raises_rather_than_charging_zero():
    """A workshop row seeded without a 3-seat price must fail loudly, not
    silently sell a free seat."""
    broken = make_workshop(pricing={"early": {"1": 9900}, "standard": {"1": 14900}})
    with pytest.raises(ValueError):
        resolve_pricing(broken, 3)


def test_price_table_covers_every_sellable_seat_count():
    rows = price_table(make_workshop())
    assert [r["seats"] for r in rows] == [1, 2, 3]
    assert all(r["tier"] == EARLY for r in rows)
    assert [r["total_amount"] for r in rows] == [9900, 15800, 20700]


def test_price_table_follows_the_current_tier():
    rows = price_table(make_workshop(seats_sold=100))
    assert all(r["tier"] == STANDARD for r in rows)
    assert [r["unit_amount"] for r in rows] == [14900, 12900, 11900]


def test_early_seats_remaining_never_goes_negative():
    assert make_workshop(seats_sold=0).early_seats_remaining == 100
    assert make_workshop(seats_sold=97).early_seats_remaining == 3
    # Oversold past the limit (the bounded overshoot above) must read as 0.
    assert make_workshop(seats_sold=102).early_seats_remaining == 0


def test_test_price_override_replaces_every_seat_price(monkeypatch):
    """WORKSHOP_TEST_PRICE_PAISE forces a flat per-seat price so the real
    payment rails can be exercised for ₹2. It must apply to BOTH the displayed
    table and the charged amount — showing one price and charging another is
    the failure mode this guards."""
    from app.config import settings
    monkeypatch.setattr(settings, "workshop_test_price_paise", 200, raising=False)

    w = make_workshop()
    p = resolve_pricing(w, 3)
    assert p.unit_amount == 200
    assert p.total_amount == 600                      # charged
    assert all(r["unit_amount"] == 200 for r in price_table(w))   # displayed


def test_test_price_override_is_ignored_for_non_inr_workshops(monkeypatch):
    """The override is a paise value, so it would be meaningless against a
    USD-priced workshop."""
    from app.config import settings
    monkeypatch.setattr(settings, "workshop_test_price_paise", 200, raising=False)

    w = make_workshop()
    w.currency = "USD"
    assert resolve_pricing(w, 1).unit_amount == 9900   # untouched


# ─── Attendee codes ───────────────────────────────────────────────────────────


def test_code_shape_and_alphabet():
    for _ in range(500):
        code = _random_code()
        assert len(code) == _CODE_LENGTH == 6
        assert set(code) <= set(_CODE_ALPHABET)


def test_code_alphabet_excludes_ambiguous_characters():
    """0/O, 1/I/L and U are the ones people mistype off a screenshot."""
    assert not (set("01OILU") & set(_CODE_ALPHABET))


def test_codes_are_not_trivially_colliding():
    codes = {_random_code() for _ in range(5000)}
    assert len(codes) > 4990   # 30^6 keyspace; duplicates should be ~0


# ─── Razorpay signatures ──────────────────────────────────────────────────────


def test_checkout_signature_roundtrip_and_rejection():
    import hashlib
    import hmac

    secret = "test_secret"
    order_id, payment_id = "order_ABC123", "pay_XYZ789"
    good = hmac.new(secret.encode(), f"{order_id}|{payment_id}".encode(), hashlib.sha256).hexdigest()

    assert verify_checkout_signature(order_id, payment_id, good, secret)
    assert not verify_checkout_signature(order_id, payment_id, "deadbeef", secret)
    # Operand order matters — payment|order is the SUBSCRIPTION formula.
    reversed_sig = hmac.new(secret.encode(), f"{payment_id}|{order_id}".encode(), hashlib.sha256).hexdigest()
    assert not verify_checkout_signature(order_id, payment_id, reversed_sig, secret)
    # A signature from the other merchant account must not validate here.
    assert not verify_checkout_signature(order_id, payment_id, good, "other_account_secret")


def test_webhook_signature_is_computed_over_raw_bytes():
    import hashlib
    import hmac

    secret = "hook_secret"
    raw = b'{"event":"payment.captured","payload":{}}'
    good = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()

    assert verify_webhook_signature(raw, good, secret)
    # Re-serialized JSON (different whitespace) must NOT validate — this is why
    # the router hashes request.body() rather than the parsed dict.
    assert not verify_webhook_signature(b'{"event": "payment.captured"}', good, secret)
    assert not verify_webhook_signature(raw, good, "wrong_secret")


# ─── Request validation ───────────────────────────────────────────────────────


def _participant(**over) -> dict:
    base = {
        "name": "Asha Rao",
        "email": "asha@uni.edu",
        "university": "IIT Bombay",
        "whatsapp": "+91 98765 43210",
        "role": "phd",
    }
    base.update(over)
    return base


def test_minimal_participant_needs_only_the_required_fields():
    p = ParticipantInput(**_participant())
    assert p.preferred_topic is None and p.challenge is None and p.mentorship_reason is None


@pytest.mark.parametrize("field", ["name", "email", "university", "whatsapp", "role"])
def test_required_fields_are_required(field):
    data = _participant()
    data.pop(field)
    with pytest.raises(ValidationError):
        ParticipantInput(**data)


@pytest.mark.parametrize("role", ["undergraduate", "masters", "phd", "other", "PhD", " Masters "])
def test_known_roles_are_accepted_case_insensitively(role):
    assert ParticipantInput(**_participant(role=role)).role in {
        "undergraduate", "masters", "phd", "other"
    }


def test_unknown_role_is_rejected():
    with pytest.raises(ValidationError):
        ParticipantInput(**_participant(role="professor"))


@pytest.mark.parametrize("number", ["+91 98765 43210", "919876543210", "+1 (415) 555-0134"])
def test_plausible_whatsapp_numbers_pass(number):
    assert ParticipantInput(**_participant(whatsapp=number)).whatsapp


@pytest.mark.parametrize("number", ["12345", "not a number", "+" + "9" * 20])
def test_implausible_whatsapp_numbers_fail(number):
    with pytest.raises(ValidationError):
        ParticipantInput(**_participant(whatsapp=number))


def test_mentorship_reason_is_capped_at_500_characters():
    ParticipantInput(**_participant(mentorship_reason="x" * 500))       # boundary is allowed
    with pytest.raises(ValidationError):
        ParticipantInput(**_participant(mentorship_reason="x" * 501))


def test_email_must_be_an_email():
    with pytest.raises(ValidationError):
        ParticipantInput(**_participant(email="asha-at-uni"))


@pytest.mark.parametrize("seats", [0, 4, 10])
def test_seat_count_outside_1_3_is_rejected_by_the_schema(seats):
    with pytest.raises(ValidationError):
        RegisterRequest(seats=seats, participants=[_participant()])


def test_more_than_three_participants_is_rejected_by_the_schema():
    with pytest.raises(ValidationError):
        RegisterRequest(seats=3, participants=[_participant(email=f"p{i}@u.edu") for i in range(4)])


def test_client_cannot_supply_an_amount():
    """Extra fields are dropped, so a hand-rolled request claiming amount=100
    still gets priced from the workshop row."""
    req = RegisterRequest(seats=1, participants=[_participant()], amount=100, total_amount=1)
    assert not hasattr(req, "amount")
    assert not hasattr(req, "total_amount")


# ─── Batches ──────────────────────────────────────────────────────────────────
# Exactly one batch is selectable at a time; the next unlocks only when the
# current one is full; the last is uncapped so registration never dead-ends.


# A fixed "today" well before every batch date, so the fill-order tests below
# exercise capacity logic alone. The date-cutoff tests pick their own days.
LONG_BEFORE = date(2026, 8, 1)


def make_batches(sold=(0, 0, 0, 0)) -> Workshop:
    """A workshop with the seeded 40 / 50 / 60 / uncapped ladder."""
    w = make_workshop()
    caps = [40, 50, 60, None]
    w.batches = [
        WorkshopBatch(
            id=uuid.uuid4(), workshop_id=w.id, position=i + 1, label=f"Batch {i + 1}",
            capacity=caps[i], seats_sold=sold[i],
            starts_on=date(2026, 9, [1, 6, 13, 20][i]),
            ends_on=date(2026, 9, [3, 8, 16, 22][i]),
        )
        for i in range(4)
    ]
    return w


def test_batch_one_is_open_when_nothing_is_sold():
    assert resolve_open_batch(make_batches(), today=LONG_BEFORE).label == "Batch 1"


def test_batch_one_stays_open_until_it_is_completely_full():
    """39 of 40 sold is still open — the rule is 'until full', not 'nearly full'."""
    assert resolve_open_batch(make_batches(sold=(39, 0, 0, 0)), today=LONG_BEFORE).label == "Batch 1"


def test_batch_two_opens_exactly_when_batch_one_fills():
    assert resolve_open_batch(make_batches(sold=(40, 0, 0, 0)), today=LONG_BEFORE).label == "Batch 2"


def test_batches_unlock_strictly_in_order():
    assert resolve_open_batch(make_batches(sold=(40, 50, 0, 0)), today=LONG_BEFORE).label == "Batch 3"
    assert resolve_open_batch(make_batches(sold=(40, 50, 60, 0)), today=LONG_BEFORE).label == "Batch 4"


def test_the_uncapped_batch_never_fills():
    """Batch 4 has no cap, so registration can't dead-end however many join."""
    w = make_batches(sold=(40, 50, 60, 10_000))
    assert resolve_open_batch(w, today=LONG_BEFORE).label == "Batch 4"
    assert w.batches[3].is_full is False
    assert w.batches[3].seats_remaining is None


def test_an_overshooting_batch_still_reads_as_full():
    """A 3-person group joining with 2 seats left overshoots by design — groups
    are never split. The batch must still count as full afterwards."""
    w = make_batches(sold=(41, 0, 0, 0))
    assert w.batches[0].is_full
    assert w.batches[0].seats_remaining == 0     # never negative
    assert resolve_open_batch(w, today=LONG_BEFORE).label == "Batch 2"


def test_batch_table_marks_exactly_one_batch_open():
    rows = batch_table(make_batches(sold=(40, 0, 0, 0)), today=LONG_BEFORE)
    assert [r["status"] for r in rows] == ["full", "open", "locked", "locked"]
    assert sum(r["status"] == "open" for r in rows) == 1


def test_batch_table_shows_every_batch_with_its_dates():
    """All four are always visible — a visitor should see the whole schedule,
    not just the one they can pick."""
    rows = batch_table(make_batches(), today=LONG_BEFORE)
    assert len(rows) == 4
    assert [r["position"] for r in rows] == [1, 2, 3, 4]
    assert rows[0]["starts_on"] == "2026-09-01" and rows[0]["ends_on"] == "2026-09-03"
    assert rows[3]["capacity"] is None


def test_workshop_without_batches_still_resolves():
    """Pre-batch workshops keep working — registration just has no batch."""
    assert resolve_open_batch(make_workshop()) is None
    assert batch_table(make_workshop()) == []


def test_batch_selection_is_independent_of_the_price_tier():
    """Batch = when you attend; tier = the first 100 paid seats. A workshop deep
    into the standard tier can still be on Batch 1, and vice versa."""
    w = make_batches(sold=(40, 0, 0, 0))
    w.seats_sold = 0
    assert resolve_open_batch(w, today=LONG_BEFORE).label == "Batch 2"
    assert resolve_pricing(w, 1).tier == EARLY


# ─── Batch date cutoff ────────────────────────────────────────────────────────
# A batch also closes by date, BATCH_CLOSE_BUFFER_DAYS before it starts:
# Batch 2 starts 6 Sept, so it is selectable through 4 Sept and closed from the
# 5th. Resolution skips a date-closed batch exactly as it skips a full one.


def test_batch_selectable_through_its_cutoff_day():
    w = make_batches(sold=(40, 0, 0, 0))   # Batch 2 (starts 6 Sept) is next
    assert resolve_open_batch(w, today=date(2026, 9, 4)).label == "Batch 2"


def test_batch_closes_the_day_after_its_cutoff():
    w = make_batches(sold=(40, 0, 0, 0))
    assert resolve_open_batch(w, today=date(2026, 9, 5)).label == "Batch 3"


def test_date_closed_batch_is_skipped_even_with_seats_free():
    """Batch 1 starts 1 Sept; on 31 Aug it's inside the buffer with all 40
    seats free — the calendar closes it anyway."""
    assert resolve_open_batch(make_batches(), today=date(2026, 8, 31)).label == "Batch 2"


def test_batch_table_marks_date_closed_batches():
    rows = batch_table(make_batches(), today=date(2026, 9, 5))
    assert [r["status"] for r in rows] == ["closed", "closed", "open", "locked"]


def test_registration_ends_when_the_final_batch_hits_its_cutoff():
    """Batch 4 starts 20 Sept → cutoff 18 Sept; from the 19th nothing is open,
    even though the batch is uncapped."""
    assert resolve_open_batch(make_batches(), today=date(2026, 9, 18)).label == "Batch 4"
    assert resolve_open_batch(make_batches(), today=date(2026, 9, 19)) is None


def test_dateless_batches_never_date_close():
    """Pre-batch-dates rows (starts_on NULL) only ever close by filling."""
    w = make_workshop()
    w.batches = [WorkshopBatch(
        id=uuid.uuid4(), workshop_id=w.id, position=1, label="Batch 1",
        capacity=None, seats_sold=0, starts_on=None, ends_on=None,
    )]
    assert resolve_open_batch(w, today=date(2099, 1, 1)).label == "Batch 1"


# ─── Webhook event filtering ──────────────────────────────────────────────────
# Razorpay webhooks are account-wide: if the workshop account also sells
# something else, those payments are delivered to our endpoint too. Ours are
# identified by the `workshop_code` note stamped at order-creation time.


def test_a_workshop_payment_is_recognised_as_ours():
    assert _is_ours({
        "id": "pay_1", "order_id": "order_1",
        "notes": {"workshop_code": "AWS-2026-01", "seats": "2"},
    })


def test_another_products_payment_on_the_same_account_is_not_ours():
    """The case that matters when a second webhook is added to an account that
    already serves a different site — those events must be ignored, not retried."""
    assert not _is_ours({"id": "pay_2", "order_id": "order_2", "notes": {"site": "kroomoney"}})


@pytest.mark.parametrize("entity", [
    {"id": "pay_3", "order_id": "order_3"},                      # no notes at all
    {"id": "pay_4", "order_id": "order_4", "notes": {}},         # empty notes
    {"id": "pay_5", "order_id": "order_5", "notes": None},       # null notes
    {"id": "pay_6", "order_id": "order_6", "notes": "garbage"},  # wrong type
    {"id": "pay_7", "order_id": "order_7", "notes": {"workshop_code": ""}},  # blank
])
def test_payments_without_a_workshop_note_are_not_ours(entity):
    assert not _is_ours(entity)


# ─── Route wiring ─────────────────────────────────────────────────────────────


def test_literal_routes_are_not_shadowed_by_the_code_parameter():
    """`POST /workshops/verify-payment` and `/workshops/webhook` must not be
    swallowed by `/workshops/{code}/…`-style siblings declared above them.
    FastAPI matches in declaration order."""
    param_seg = re.compile(r"\{[^}]+\}")

    def first_match(path: str, method: str):
        for r in router.routes:
            if method not in (r.methods or ()):
                continue
            pattern = "^" + "/".join(
                r"[^/]+" if seg.startswith("{") and seg.endswith("}") else re.escape(seg)
                for seg in r.path.split("/")
            ) + "$"
            if re.match(pattern, path):
                return r.name
        return None

    assert first_match("/workshops/verify-payment", "POST") == "verify_payment"
    assert first_match("/workshops/webhook", "POST") == "webhook"

    for r in router.routes:
        if param_seg.search(r.path):
            continue
        for method in set(r.methods or ()) & {"GET", "POST", "PATCH", "PUT", "DELETE"}:
            assert first_match(r.path, method) == r.name, f"{method} {r.path} is shadowed"


# ─── Payment state machine (needs live Postgres) ──────────────────────────────


@pytest.mark.skipif(not RUN_DB_TESTS, reason="set RUN_DB_TESTS=1 to enable (needs live PG)")
class TestPaymentStateMachine:
    """Exercises apply_workshop_payment_success against real Postgres — row
    locks and JSONB can't be faked meaningfully."""

    @pytest.fixture
    async def seeded(self):
        from app.db import AsyncSessionLocal
        from app.models.workshop import WorkshopParticipant, WorkshopRegistration

        async with AsyncSessionLocal() as db:
            w = make_workshop(code=f"TEST-{uuid.uuid4().hex[:8]}")
            db.add(w)
            await db.flush()
            reg = WorkshopRegistration(
                workshop_id=w.id, form_version=1,
                contact_name="Asha Rao", contact_email="asha@uni.edu", contact_phone="+919876543210",
                seats=2, price_tier=EARLY, unit_amount=7900, total_amount=15800,
                currency="INR", status="pending",
                razorpay_order_id=f"order_test_{uuid.uuid4().hex[:12]}",
            )
            db.add(reg)
            await db.flush()
            for i, email in enumerate(["asha@uni.edu", "ben@uni.edu"], start=1):
                db.add(WorkshopParticipant(
                    registration_id=reg.id, workshop_id=w.id, position=i,
                    name=f"P{i}", email=email, university="IIT Bombay",
                    whatsapp="+919876543210", role="phd",
                ))
            await db.commit()
            yield w.id, reg.id, reg.razorpay_order_id

            await db.execute(
                WorkshopParticipant.__table__.delete().where(WorkshopParticipant.workshop_id == w.id)
            )
            await db.execute(
                WorkshopRegistration.__table__.delete().where(WorkshopRegistration.workshop_id == w.id)
            )
            await db.execute(Workshop.__table__.delete().where(Workshop.id == w.id))
            await db.commit()

    async def test_confirming_twice_only_counts_once(self, seeded):
        from sqlalchemy import select

        from app.db import AsyncSessionLocal
        from app.models.workshop import WorkshopParticipant
        from app.services.workshops import apply_workshop_payment_success

        workshop_id, reg_id, order_id = seeded

        async with AsyncSessionLocal() as db:
            reg, first = await apply_workshop_payment_success(
                db, razorpay_order_id=order_id, razorpay_payment_id="pay_1", razorpay_signature="sig"
            )
            await db.commit()
            assert first is True and reg.status == "paid"

        async with AsyncSessionLocal() as db:
            codes_after_first = (await db.execute(
                select(WorkshopParticipant.code).where(WorkshopParticipant.registration_id == reg_id)
            )).scalars().all()
            assert all(c and len(c) == 6 for c in codes_after_first)
            assert len(set(codes_after_first)) == 2      # distinct per person
            w = await db.get(Workshop, workshop_id)
            assert w.seats_sold == 2

        # Duplicate delivery (webhook after verify).
        async with AsyncSessionLocal() as db:
            _, second = await apply_workshop_payment_success(
                db, razorpay_order_id=order_id, razorpay_payment_id="pay_1", razorpay_signature="sig"
            )
            await db.commit()
            assert second is False                        # caller must not re-email

        async with AsyncSessionLocal() as db:
            codes_after_second = (await db.execute(
                select(WorkshopParticipant.code).where(WorkshopParticipant.registration_id == reg_id)
            )).scalars().all()
            assert codes_after_second == codes_after_first   # codes never reissued
            w = await db.get(Workshop, workshop_id)
            assert w.seats_sold == 2                          # counted once

    async def test_unknown_order_raises_so_the_webhook_retries(self, seeded):
        from app.db import AsyncSessionLocal
        from app.services.workshops import apply_workshop_payment_success

        async with AsyncSessionLocal() as db:
            with pytest.raises(ValueError):
                await apply_workshop_payment_success(
                    db, razorpay_order_id="order_does_not_exist",
                    razorpay_payment_id="pay_x", razorpay_signature=None,
                )

    async def test_failed_then_captured_does_not_resurrect(self, seeded):
        from app.db import AsyncSessionLocal
        from app.services.workshops import (
            apply_workshop_payment_success,
            mark_workshop_payment_failed,
        )

        workshop_id, _, order_id = seeded

        async with AsyncSessionLocal() as db:
            await mark_workshop_payment_failed(db, razorpay_order_id=order_id, razorpay_payment_id="pay_f")
            await db.commit()

        async with AsyncSessionLocal() as db:
            reg, confirmed = await apply_workshop_payment_success(
                db, razorpay_order_id=order_id, razorpay_payment_id="pay_f", razorpay_signature=None
            )
            await db.commit()
            assert confirmed is False and reg.status == "failed"

        async with AsyncSessionLocal() as db:
            w = await db.get(Workshop, workshop_id)
            assert w.seats_sold == 0    # a failed payment never consumes seats


# ─── Registrations endpoint ───────────────────────────────────────────────────


class TestRegistrationsRoute:
    """The registrations list is public by design (no admin account needed),
    like every other route in this router."""

    def test_route_has_no_auth_dependency(self):
        from app.middleware.auth import get_admin_user

        route = next(
            r for r in router.routes
            if getattr(r, "path", "") == "/workshops/{code}/registrations"
        )
        dep_calls = [d.call for d in route.dependant.dependencies]
        assert get_admin_user not in dep_calls
