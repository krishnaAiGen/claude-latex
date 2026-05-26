"""Integration test that forces a real PostgreSQL deadlock on `research_papers`
and verifies the retry helper recovers from it.

Why this test exists:
  Unit-testing the retry helper with mocked OperationalErrors proves the
  control flow is correct, but it does NOT prove that PG actually raises
  40P01 in your environment, or that ON CONFLICT DO NOTHING produces the
  expected idempotency when a retry sees rows committed by the racing
  transaction. This test exercises the real database.

Skipped by default — set RUN_DB_TESTS=1 to enable. Needs a live PG with the
schema applied (i.e. `alembic upgrade head` has run). The test creates and
cleans up its own User + Project so no pre-existing IDs are required.

Run:
    cd backend && RUN_DB_TESTS=1 python -m unittest tests.test_deadlock_integration
"""
import asyncio
import os
import sys
import unittest
from uuid import uuid4

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

RUN_DB_TESTS = os.getenv("RUN_DB_TESTS") == "1"


@unittest.skipUnless(RUN_DB_TESTS, "set RUN_DB_TESTS=1 to enable (needs live PG)")
class TestRealDeadlockOnResearchPapers(unittest.IsolatedAsyncioTestCase):
    """Verifies the fix against PG-detected deadlocks (SQLSTATE 40P01).

    Strategy — the deterministic deadlock recipe:

        TX-A: BEGIN; INSERT (proj, "X") -- holds index lock on X
        TX-B: BEGIN; INSERT (proj, "Y") -- holds index lock on Y
        TX-A: INSERT (proj, "Y") -- waits for TX-B's uncommitted Y
        TX-B: INSERT (proj, "X") -- waits for TX-A's uncommitted X
        => PG kills one with 40P01

    This is exactly the production failure mode: two concurrent
    `search_and_index` calls trying to insert overlapping titles.
    """

    @classmethod
    def setUpClass(cls):
        # Imports deferred to avoid loading psycopg if DB tests aren't enabled.
        # Pull every model module so Base.metadata is populated before
        # create_all runs.
        import app.models.user  # noqa: F401
        import app.models.research  # noqa: F401
        try:
            import app.models.review  # noqa: F401
        except Exception:
            pass

        # create_all once per test class — idempotent. Skips Alembic on
        # purpose: we're testing deadlock behaviour, not migration history.
        from app.db import Base, engine

        async def _create_all():
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)

        asyncio.run(_create_all())

    async def asyncSetUp(self):
        from app.db import AsyncSessionLocal
        from app.models.user import User, Project
        from sqlalchemy import select

        self.user_id = uuid4()
        self.project_id = uuid4()

        async with AsyncSessionLocal() as db:
            db.add(User(
                id=self.user_id,
                email=f"deadlock-test-{self.user_id}@example.test",
                name="Deadlock Test",
                plan="free",
                is_verified=True,
            ))
            await db.flush()
            db.add(Project(
                id=self.project_id,
                user_id=self.user_id,
                name=f"deadlock-test-{self.project_id}",
                source="research",
            ))
            await db.commit()

    async def asyncTearDown(self):
        from app.db import AsyncSessionLocal
        from app.models.user import User

        async with AsyncSessionLocal() as db:
            user = await db.get(User, self.user_id)
            if user:
                # Cascade-deletes project + research_papers
                await db.delete(user)
                await db.commit()

    # ── Helpers ──────────────────────────────────────────────────────────────

    async def _crossing_insert(self, first_title: str, second_title: str,
                                pre_wait: float, barrier: asyncio.Event):
        """Insert first_title, signal+wait at barrier, then insert second_title.

        Both coroutines call this with swapped titles. The barrier ensures both
        have taken their first lock before either tries the second insert,
        guaranteeing the cross-wait that produces a deadlock.
        """
        from app.db import AsyncSessionLocal
        from app.models.research import ResearchPaper
        from sqlalchemy.dialects.postgresql import insert as pg_insert

        async with AsyncSessionLocal() as db:
            await db.execute(
                pg_insert(ResearchPaper).values(
                    id=uuid4(),
                    project_id=self.project_id,
                    title=first_title,
                    authors="test",
                    year=2026,
                    abstract_source="none",
                    added_by="manual",
                ).on_conflict_do_nothing(index_elements=["project_id", "title"])
            )
            # Hand-off: both coroutines must have taken their first lock
            # before either tries the cross-insert.
            barrier.set()
            try:
                await asyncio.wait_for(barrier.wait(), timeout=2.0)
            except asyncio.TimeoutError:
                pass
            await asyncio.sleep(pre_wait)  # tiny jitter to encourage cross
            await db.execute(
                pg_insert(ResearchPaper).values(
                    id=uuid4(),
                    project_id=self.project_id,
                    title=second_title,
                    authors="test",
                    year=2026,
                    abstract_source="none",
                    added_by="manual",
                ).on_conflict_do_nothing(index_elements=["project_id", "title"])
            )
            await db.commit()

    async def _count_papers(self) -> int:
        from app.db import AsyncSessionLocal
        from app.models.research import ResearchPaper
        from sqlalchemy import select, func

        async with AsyncSessionLocal() as db:
            return (await db.execute(
                select(func.count()).where(ResearchPaper.project_id == self.project_id)
            )).scalar() or 0

    # ── Tests ────────────────────────────────────────────────────────────────

    async def test_pg_actually_raises_40P01(self):
        """Sanity: confirm PG produces a real 40P01 in this environment.

        Without retry, at least one of the two crossing coroutines must fail
        with OperationalError whose orig.sqlstate is "40P01". If this test
        FAILS, the rest of the fix is irrelevant — the env doesn't deadlock
        in the expected way.
        """
        from sqlalchemy.exc import OperationalError

        title_a = f"dl-A-{uuid4()}"
        title_b = f"dl-B-{uuid4()}"
        # Two barriers so the test waits for both first-inserts before either
        # second-insert fires.
        b1 = asyncio.Event()
        b2 = asyncio.Event()
        # Wire both barriers to a single composite event
        composite = asyncio.Event()

        async def wait_both_then_signal():
            await b1.wait()
            await b2.wait()
            composite.set()

        async def one(first, second, my_barrier):
            from app.db import AsyncSessionLocal
            from app.models.research import ResearchPaper
            from sqlalchemy.dialects.postgresql import insert as pg_insert
            async with AsyncSessionLocal() as db:
                await db.execute(
                    pg_insert(ResearchPaper).values(
                        id=uuid4(),
                        project_id=self.project_id,
                        title=first,
                        authors="test",
                        year=2026,
                        abstract_source="none",
                        added_by="manual",
                    ).on_conflict_do_nothing(index_elements=["project_id", "title"])
                )
                my_barrier.set()
                await asyncio.wait_for(composite.wait(), timeout=3.0)
                await db.execute(
                    pg_insert(ResearchPaper).values(
                        id=uuid4(),
                        project_id=self.project_id,
                        title=second,
                        authors="test",
                        year=2026,
                        abstract_source="none",
                        added_by="manual",
                    ).on_conflict_do_nothing(index_elements=["project_id", "title"])
                )
                await db.commit()

        results = await asyncio.gather(
            one(title_a, title_b, b1),
            one(title_b, title_a, b2),
            wait_both_then_signal(),
            return_exceptions=True,
        )

        deadlocks = [
            r for r in results
            if isinstance(r, OperationalError)
            and getattr(getattr(r, "orig", None), "sqlstate", None) == "40P01"
        ]
        self.assertGreaterEqual(
            len(deadlocks), 1,
            f"Expected at least one 40P01 deadlock. Got: {[type(r).__name__ for r in results]}",
        )

    async def test_retry_helper_recovers_from_real_deadlock(self):
        """The end-to-end claim: when each side of the crossing insert is
        wrapped in with_deadlock_retry, BOTH coroutines complete successfully.

        Mechanism: the deadlocked TX rolls back; on retry it re-issues the
        crossing pair. By then the other TX has committed, so the retry's
        INSERTs hit ON CONFLICT DO NOTHING and complete cleanly.

        This is the actual production claim: real deadlocks → automatic
        recovery with no caller-visible error.
        """
        from app.db_retry import with_deadlock_retry

        title_a = f"retry-A-{uuid4()}"
        title_b = f"retry-B-{uuid4()}"
        b1 = asyncio.Event()
        b2 = asyncio.Event()
        composite = asyncio.Event()

        async def wait_both_then_signal():
            await b1.wait()
            await b2.wait()
            composite.set()

        async def one(first, second, my_barrier):
            from app.db import AsyncSessionLocal
            from app.models.research import ResearchPaper
            from sqlalchemy.dialects.postgresql import insert as pg_insert

            async def attempt():
                async with AsyncSessionLocal() as db:
                    await db.execute(
                        pg_insert(ResearchPaper).values(
                            id=uuid4(),
                            project_id=self.project_id,
                            title=first,
                            authors="test",
                            year=2026,
                            abstract_source="none",
                            added_by="manual",
                        ).on_conflict_do_nothing(index_elements=["project_id", "title"])
                    )
                    my_barrier.set()
                    # Only wait on the first attempt — retries should run
                    # straight through without barrier coordination.
                    if not composite.is_set():
                        try:
                            await asyncio.wait_for(composite.wait(), timeout=3.0)
                        except asyncio.TimeoutError:
                            pass
                    await db.execute(
                        pg_insert(ResearchPaper).values(
                            id=uuid4(),
                            project_id=self.project_id,
                            title=second,
                            authors="test",
                            year=2026,
                            abstract_source="none",
                            added_by="manual",
                        ).on_conflict_do_nothing(index_elements=["project_id", "title"])
                    )
                    await db.commit()

            await with_deadlock_retry(attempt, base_delay=0.0)

        results = await asyncio.gather(
            one(title_a, title_b, b1),
            one(title_b, title_a, b2),
            wait_both_then_signal(),
            return_exceptions=True,
        )

        # No exception should escape — every error means the retry didn't save us.
        errors = [r for r in results if isinstance(r, BaseException)]
        self.assertEqual(
            errors, [],
            f"with_deadlock_retry should have absorbed all 40P01s. Got: {errors}",
        )
        # Both titles must be present exactly once.
        count = await self._count_papers()
        self.assertEqual(count, 2, f"Expected 2 papers, found {count}")


if __name__ == "__main__":
    unittest.main()
