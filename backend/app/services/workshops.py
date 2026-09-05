"""Workshop pricing, attendee codes, and the paid-registration state machine.

Lives in services/ for the same reason app/services/payments.py does: the
synchronous verify endpoint AND the async webhook both have to flip a
registration to `paid`, and they MUST converge on one code path — otherwise one
of them eventually forgets to bump `seats_sold` or issue codes.

Pricing rules (all server-side; the client only picks how many seats):
- Per-seat price falls as the group grows: 1 / 2 / 3 seats each have their own
  price, and everyone in a group pays the same per-seat amount.
- The first `early_bird_seat_limit` PAID seats get the `early` ladder; after
  that the `standard` ladder applies.
- The tier is resolved and frozen into the registration at order-creation time.
  A checkout opened while seats remain is honoured at the quoted price even if
  the tier sells out mid-payment — the customer saw a price, they pay that
  price. The overshoot is bounded by however many checkouts are in flight.
"""

import logging
import secrets
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.workshop import (
    Workshop,
    WorkshopBatch,
    WorkshopParticipant,
    WorkshopRegistration,
)

logger = logging.getLogger(__name__)


# Unambiguous alphabet: no 0/O, 1/I/L, or U (which reads as V handwritten and is
# the classic source of "my code doesn't work" support tickets). 30^6 ≈ 729M.
_CODE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTVWXYZ"
_CODE_LENGTH = 6
# Attempts to find a free code per participant. Collisions are vanishingly rare;
# this only exists so a freak collision retries instead of 500-ing.
_CODE_ATTEMPTS = 8

EARLY = "early"
STANDARD = "standard"


@dataclass(frozen=True)
class SeatPricing:
    tier: str          # early | standard
    unit_amount: int   # per seat, smallest currency unit (paise)
    total_amount: int  # unit_amount × seats
    currency: str
    seats: int


def resolve_pricing(workshop: Workshop, seats: int) -> SeatPricing:
    """Price `seats` at the workshop's CURRENT tier. Raises ValueError for a
    seat count the workshop doesn't sell — callers turn that into a 400."""
    if seats < 1 or seats > workshop.max_seats_per_registration:
        raise ValueError(f"seats must be between 1 and {workshop.max_seats_per_registration}")

    tier = EARLY if workshop.seats_sold < workshop.early_bird_seat_limit else STANDARD
    ladder = (workshop.pricing or {}).get(tier) or {}
    unit = ladder.get(str(seats))
    if unit is None:
        # A workshop row was seeded without a price for this seat count.
        raise ValueError(f"workshop {workshop.code} has no {tier} price for {seats} seat(s)")

    unit = int(unit)

    # ── TEMPORARY TEST PRICE — remove with WORKSHOP_TEST_PRICE_PAISE ──────────
    # Forces a ₹2 seat price so the whole pay → verify → codes flow can be run
    # for the cost of a coffee. Off unless the setting is > 0.
    #
    # It belongs HERE, not at the order-creation call site: price_table() (what
    # the registration page renders) and the register endpoint (what Razorpay
    # charges) both come through this function. Overriding only one would show
    # the visitor one price and charge them another.
    #
    # INR-only — the value is in paise, so it would be meaningless against a
    # USD-priced workshop.
    if settings.workshop_test_price_paise > 0 and workshop.currency == "INR":
        # Deliberately allowed on a LIVE account: a ₹2 real payment is how the
        # true UPI/card rails get exercised. That also means a forgotten setting
        # sells real seats for ₹2, so say so at ERROR level when the workshop
        # account is live — a WARNING is too easy to scroll past.
        is_live = settings.razorpay_workshop_key_id.startswith("rzp_live_")
        logger.log(
            logging.ERROR if is_live else logging.WARNING,
            "TEST PRICE ACTIVE%s: WORKSHOP_TEST_PRICE_PAISE=%d overriding the %s "
            "price for workshop %s (%d → %d paise per seat)",
            " ON A LIVE RAZORPAY ACCOUNT — REAL MONEY" if is_live else "",
            settings.workshop_test_price_paise, tier, workshop.code,
            unit, settings.workshop_test_price_paise,
        )
        unit = settings.workshop_test_price_paise
    # ── end temporary test price ──────────────────────────────────────────────

    return SeatPricing(
        tier=tier,
        unit_amount=unit,
        total_amount=unit * seats,
        currency=workshop.currency,
        seats=seats,
    )


def price_table(workshop: Workshop) -> list[dict]:
    """Every seat count the workshop sells, priced at the current tier — what the
    registration page renders on its seat-picker cards."""
    table: list[dict] = []
    for seats in range(1, workshop.max_seats_per_registration + 1):
        try:
            p = resolve_pricing(workshop, seats)
        except ValueError:
            continue
        table.append({
            "seats": seats,
            "tier": p.tier,
            "unit_amount": p.unit_amount,
            "total_amount": p.total_amount,
        })
    return table


# ─── Batches ──────────────────────────────────────────────────────────────────
#
# Batches fill strictly in order: exactly ONE is selectable at a time, and the
# next unlocks only when the current one is full. The last batch is uncapped
# (capacity NULL), so it can never fill and registration never dead-ends.
#
# "Full" is measured in PAID seats. A pending checkout holds no place — an
# abandoned form must never be able to block a batch, the same rule the
# early-bird counter follows.
#
# A batch also closes by DATE: attendees need lead time (emails, WhatsApp group,
# prep), so registration for a batch shuts `BATCH_CLOSE_BUFFER_DAYS` before it
# starts — a batch starting 6 Sept is selectable through 4 Sept and closed from
# the 5th. A date-closed batch behaves exactly like a full one: resolution skips
# past it to the next batch in line.

BATCH_FULL = "full"
BATCH_OPEN = "open"
BATCH_LOCKED = "locked"
BATCH_CLOSED = "closed"   # its start date is too near (or past) to join

BATCH_CLOSE_BUFFER_DAYS = 2

# Batch dates are calendar dates in India (Razorpay/INR product), so "today" for
# the cutoff must tick over at IST midnight, not UTC's — otherwise the cutoff
# lands 5½ hours late.
_BATCH_TZ = ZoneInfo("Asia/Kolkata")


def _today() -> date:
    return datetime.now(_BATCH_TZ).date()


def batch_is_closed(batch: WorkshopBatch, today: date | None = None) -> bool:
    """True once `batch` is within the pre-start buffer (or already started).
    Dateless batches never close this way — they only fill."""
    if batch.starts_on is None:
        return False
    if today is None:
        today = _today()
    return today > batch.starts_on - timedelta(days=BATCH_CLOSE_BUFFER_DAYS)


def resolve_open_batch(workshop: Workshop, today: date | None = None) -> WorkshopBatch | None:
    """The one batch accepting registrations: the lowest-positioned one that is
    neither full nor date-closed. None when the workshop has no batches
    configured (pre-batch workshops still register fine) or when every batch is
    full/closed — which, unlike fullness alone, is genuinely reachable once the
    final batch's start date draws near."""
    for batch in sorted(workshop.batches, key=lambda b: b.position):
        if not batch.is_full and not batch_is_closed(batch, today):
            return batch
    return None


def batch_table(workshop: Workshop, today: date | None = None) -> list[dict]:
    """All batches with their display state, in order. Every batch is SHOWN;
    only the open one is selectable, so a visitor can see the whole schedule and
    where the queue currently is."""
    open_batch = resolve_open_batch(workshop, today)
    rows: list[dict] = []
    for batch in sorted(workshop.batches, key=lambda b: b.position):
        if batch_is_closed(batch, today):
            # Date-closed beats "full": once the start date is near, the reason
            # nobody can join is the calendar, whatever the seat count says.
            status = BATCH_CLOSED
        elif batch.is_full:
            status = BATCH_FULL
        elif open_batch is not None and batch.id == open_batch.id:
            status = BATCH_OPEN
        else:
            status = BATCH_LOCKED
        rows.append({
            "id": str(batch.id),
            "position": batch.position,
            "label": batch.label,
            "status": status,
            "capacity": batch.capacity,
            "seats_remaining": batch.seats_remaining,
            "starts_on": batch.starts_on.isoformat() if batch.starts_on else None,
            "ends_on": batch.ends_on.isoformat() if batch.ends_on else None,
        })
    return rows


def _random_code() -> str:
    return "".join(secrets.choice(_CODE_ALPHABET) for _ in range(_CODE_LENGTH))


async def _assign_codes(db: AsyncSession, participants: list[WorkshopParticipant]) -> None:
    """Give every participant a unique attendee code.

    Each candidate is checked against the table first; the UNIQUE constraint on
    `code` remains the real guard. If a concurrent insert wins that race the
    flush raises IntegrityError, the whole transaction rolls back, and Razorpay's
    webhook retry re-runs this — so a lost race delays a code, never duplicates one.
    """
    taken: set[str] = set()
    for p in participants:
        if p.code:
            continue  # already issued (re-entrant call) — never re-issue
        for _ in range(_CODE_ATTEMPTS):
            candidate = _random_code()
            if candidate in taken:
                continue
            exists = await db.scalar(
                select(WorkshopParticipant.id).where(WorkshopParticipant.code == candidate)
            )
            if exists is None:
                p.code = candidate
                taken.add(candidate)
                break
        else:
            raise RuntimeError("Could not allocate a unique workshop code")


async def apply_workshop_payment_success(
    db: AsyncSession,
    *,
    razorpay_order_id: str,
    razorpay_payment_id: str,
    razorpay_signature: str | None,
) -> tuple[WorkshopRegistration, bool]:
    """Idempotently move a registration pending → paid: issue attendee codes and
    charge the seats against the workshop's early-bird counter.

    Returns (registration, confirmed_now). `confirmed_now` is True only for the
    call that actually performed the transition — the caller uses it to decide
    whether to send confirmation emails, so a duplicate webhook doesn't re-mail
    everyone.

    Callers MUST have verified the Razorpay signature first; this function
    trusts that the ids came from a real, Razorpay-signed event.
    """
    # Row-lock so a webhook and a verify call arriving together serialize rather
    # than both issuing codes and both bumping seats_sold.
    reg = (await db.execute(
        select(WorkshopRegistration)
        .where(WorkshopRegistration.razorpay_order_id == razorpay_order_id)
        .with_for_update()
    )).scalar_one_or_none()

    if reg is None:
        # A webhook for an order we never created. Refuse to confirm anything —
        # the caller returns 4xx so Razorpay retries, and if this was merely
        # racing the create-order commit, the retry will find the row.
        raise ValueError(f"No workshop registration for order {razorpay_order_id}")

    if reg.status == "paid":
        return reg, False   # duplicate event — codes already issued
    if reg.status == "failed":
        # Don't resurrect a terminal failure (a late `captured` arriving after a
        # `failed` was recorded).
        return reg, False

    workshop = await db.get(Workshop, reg.workshop_id, with_for_update=True)
    if workshop is None:
        raise ValueError(f"Registration {reg.id} references missing workshop {reg.workshop_id}")

    participants = (await db.execute(
        select(WorkshopParticipant)
        .where(WorkshopParticipant.registration_id == reg.id)
        .order_by(WorkshopParticipant.position)
    )).scalars().all()

    await _assign_codes(db, list(participants))

    # Seats count against the early-bird quota only once actually paid.
    workshop.seats_sold += reg.seats

    # …and against the chosen batch, which is what closes it and unlocks the
    # next one. Row-locked for the same reason as the workshop counter: two
    # concurrent payments must not both read a stale seats_sold and let a batch
    # overshoot silently.
    if reg.batch_id is not None:
        batch = await db.get(WorkshopBatch, reg.batch_id, with_for_update=True)
        if batch is not None:
            batch.seats_sold += reg.seats
            if batch.is_full:
                logger.info(
                    "workshop.batch_full workshop=%s batch=%s (%d/%s) — next batch now open",
                    workshop.code, batch.label, batch.seats_sold, batch.capacity,
                )

    reg.razorpay_payment_id = razorpay_payment_id
    reg.razorpay_signature = razorpay_signature
    reg.status = "paid"
    reg.paid_at = datetime.now(timezone.utc)

    await db.flush()

    logger.info(
        "workshop.paid workshop=%s order=%s payment=%s seats=%d tier=%s amount=%d seats_sold=%d",
        workshop.code, razorpay_order_id, razorpay_payment_id,
        reg.seats, reg.price_tier, reg.total_amount, workshop.seats_sold,
    )
    return reg, True


async def mark_workshop_payment_failed(
    db: AsyncSession,
    *,
    razorpay_order_id: str,
    razorpay_payment_id: str | None = None,
) -> WorkshopRegistration | None:
    """Flip a pending registration to `failed`. Idempotent; never overwrites a
    terminal state, so a failed-then-captured sequence can't un-confirm a paid
    registration."""
    reg = (await db.execute(
        select(WorkshopRegistration)
        .where(WorkshopRegistration.razorpay_order_id == razorpay_order_id)
        .with_for_update()
    )).scalar_one_or_none()
    if reg is None:
        return None
    if reg.status in ("paid", "failed"):
        return reg
    reg.status = "failed"
    if razorpay_payment_id:
        reg.razorpay_payment_id = razorpay_payment_id
    await db.flush()
    return reg
