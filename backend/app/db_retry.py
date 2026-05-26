"""Deadlock-retry helper kept separate from app.db so it can be imported
without instantiating the async engine (which requires psycopg). Tests
in CI environments without DB drivers can still exercise the retry logic
in isolation."""
import asyncio
import random

from sqlalchemy.exc import OperationalError


async def with_deadlock_retry(fn, *, attempts: int = 3, base_delay: float = 0.05):
    """Retry an async DB operation when PG raises deadlock-detected (40P01).
    The wrapped fn MUST open and close its own session — each retry runs a
    brand new transaction. Only 40P01 is retried; PG promises it is safe to
    retry verbatim. Idempotent writes (ON CONFLICT DO NOTHING, DELETE by id)
    are the intended callers."""
    for i in range(attempts):
        try:
            return await fn()
        except OperationalError as e:
            sqlstate = getattr(getattr(e, "orig", None), "sqlstate", None)
            if sqlstate != "40P01" or i == attempts - 1:
                raise
            await asyncio.sleep(base_delay * (2 ** i) + random.random() * base_delay)
