"""Unit tests for with_deadlock_retry.

Pure-Python — no DB required. Verifies the retry helper's contract:
  - returns the function result on success
  - retries on PG SQLSTATE 40P01 (deadlock_detected)
  - gives up after `attempts` and re-raises the last error
  - propagates non-40P01 errors immediately (no retry)
  - propagates non-OperationalError exceptions unchanged

Run:
    cd backend && python -m unittest tests.test_deadlock_retry
or:
    cd backend && pytest tests/test_deadlock_retry.py
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from sqlalchemy.exc import OperationalError  # noqa: E402

from app.db_retry import with_deadlock_retry  # noqa: E402


def _make_op_error(sqlstate: str) -> OperationalError:
    """Build an OperationalError whose .orig.sqlstate matches `sqlstate`.

    psycopg's real errors expose .sqlstate on the underlying DBAPI error;
    SQLAlchemy preserves it as e.orig. We mimic that surface so the
    retry helper's `getattr(getattr(e, "orig", None), "sqlstate", None)`
    works without a real DB.
    """
    class _FakeOrig:
        def __init__(self, s: str) -> None:
            self.sqlstate = s

    err = OperationalError("stmt", {}, Exception("synthetic"))
    err.orig = _FakeOrig(sqlstate)
    return err


class TestWithDeadlockRetry(unittest.IsolatedAsyncioTestCase):

    async def test_returns_result_on_first_success(self):
        async def fn():
            return 42

        self.assertEqual(await with_deadlock_retry(fn), 42)

    async def test_retries_40P01_and_returns_eventual_success(self):
        calls = {"n": 0}

        async def fn():
            calls["n"] += 1
            if calls["n"] < 3:
                raise _make_op_error("40P01")
            return "ok"

        result = await with_deadlock_retry(fn, base_delay=0.0)
        self.assertEqual(result, "ok")
        self.assertEqual(calls["n"], 3)

    async def test_gives_up_after_attempts_exhausted(self):
        calls = {"n": 0}

        async def fn():
            calls["n"] += 1
            raise _make_op_error("40P01")

        with self.assertRaises(OperationalError) as ctx:
            await with_deadlock_retry(fn, attempts=2, base_delay=0.0)
        self.assertEqual(ctx.exception.orig.sqlstate, "40P01")
        self.assertEqual(calls["n"], 2)

    async def test_default_attempts_is_three(self):
        calls = {"n": 0}

        async def fn():
            calls["n"] += 1
            raise _make_op_error("40P01")

        with self.assertRaises(OperationalError):
            await with_deadlock_retry(fn, base_delay=0.0)
        self.assertEqual(calls["n"], 3)

    async def test_propagates_non_40P01_immediately(self):
        calls = {"n": 0}

        async def fn():
            calls["n"] += 1
            # 23505 = unique_violation. Not safe to retry blindly.
            raise _make_op_error("23505")

        with self.assertRaises(OperationalError) as ctx:
            await with_deadlock_retry(fn, base_delay=0.0)
        self.assertEqual(ctx.exception.orig.sqlstate, "23505")
        self.assertEqual(calls["n"], 1, "non-deadlock errors must not retry")

    async def test_propagates_operational_error_without_orig(self):
        calls = {"n": 0}

        async def fn():
            calls["n"] += 1
            # OperationalError but no .orig.sqlstate (e.g. connection dropped)
            raise OperationalError("stmt", {}, Exception("no sqlstate"))

        with self.assertRaises(OperationalError):
            await with_deadlock_retry(fn, base_delay=0.0)
        self.assertEqual(calls["n"], 1)

    async def test_propagates_non_operational_exception(self):
        calls = {"n": 0}

        async def fn():
            calls["n"] += 1
            raise ValueError("boom")

        with self.assertRaises(ValueError):
            await with_deadlock_retry(fn, base_delay=0.0)
        self.assertEqual(calls["n"], 1, "non-OperationalError must not retry")

    async def test_each_retry_runs_a_fresh_call(self):
        """Idempotency contract: each retry must invoke fn() again from scratch."""
        seen = []

        async def fn():
            seen.append("call")
            if len(seen) == 1:
                raise _make_op_error("40P01")
            return len(seen)

        result = await with_deadlock_retry(fn, base_delay=0.0)
        self.assertEqual(result, 2)
        self.assertEqual(seen, ["call", "call"])


if __name__ == "__main__":
    unittest.main()
