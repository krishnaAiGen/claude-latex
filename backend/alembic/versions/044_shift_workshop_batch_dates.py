"""shift AWS-2026-01 batch dates one week later

Revision ID: 044
Revises: 043
Create Date: 2026-09-01

The dates seeded in 043 were placeholders. The schedule now starts a week later
and every batch is a clean 3-day window (043's Batch 3 was 4 days, which was an
inconsistency, not a longer session):

    position   043 seed              this revision
    1          Sep 1  – Sep 3   →    Sep 6  – Sep 8
    2          Sep 6  – Sep 8   →    Sep 13 – Sep 15
    3          Sep 13 – Sep 16  →    Sep 20 – Sep 22
    4          Sep 20 – Sep 22  →    Sep 27 – Sep 29

Data-only: no schema change. 043's seed is deliberately left untouched — it has
already run everywhere, so editing it would move nothing and would only make the
file disagree with the databases built from it. Fresh databases replay 043 then
this revision and land on the same dates.

Matched on (workshop code, position) rather than batch id, since the ids are
generated per-database. Capacity and seats_sold are not touched.

Hand-authored to match the 0NN_* style. `alembic current` is the source of truth.
"""
from alembic import op

revision = "044"
down_revision = "043"
branch_labels = None
depends_on = None


# (position, starts_on, ends_on) — keep upgrade/downgrade in sync.
_NEW_DATES = [
    (1, "2026-09-06", "2026-09-08"),
    (2, "2026-09-13", "2026-09-15"),
    (3, "2026-09-20", "2026-09-22"),
    (4, "2026-09-27", "2026-09-29"),
]

_OLD_DATES = [
    (1, "2026-09-01", "2026-09-03"),
    (2, "2026-09-06", "2026-09-08"),
    (3, "2026-09-13", "2026-09-16"),
    (4, "2026-09-20", "2026-09-22"),
]


def _apply(dates: list[tuple[int, str, str]]) -> None:
    # One statement per position: the windows overlap between the old and new
    # schedules (new Batch 1 == old Batch 2), so a single UPDATE ... FROM VALUES
    # keyed on dates rather than position could match the wrong row.
    for position, starts_on, ends_on in dates:
        op.execute(
            f"""
            UPDATE workshop_batches AS b
               SET starts_on = DATE '{starts_on}',
                   ends_on   = DATE '{ends_on}'
              FROM workshops AS w
             WHERE b.workshop_id = w.id
               AND w.code = 'AWS-2026-01'
               AND b.position = {position}
            """
        )


def upgrade() -> None:
    _apply(_NEW_DATES)


def downgrade() -> None:
    _apply(_OLD_DATES)
