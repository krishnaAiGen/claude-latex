from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from sqlalchemy.orm import DeclarativeBase

from app.config import settings
from app.db_retry import with_deadlock_retry  # re-exported for app.db.with_deadlock_retry callers

# Pool configured for long-running operations (review pipeline can hold a
# session for 5+ minutes). pool_pre_ping validates each checkout with a cheap
# SELECT 1; pool_recycle pre-emptively closes connections older than 3 min
# so the DB never times them out from under us.
#
# idle_in_transaction_session_timeout (libpq -c option; ms): Postgres terminates
# any connection left `idle in transaction` >60s, which releases its advisory
# lock. Self-healing net for wedged transactions — e.g. a request aborted
# mid-check_quota that leaves the per-user quota lock held would otherwise hang
# every same-user request forever (we hit a 75-min idle holder). This affects
# ONLY abandoned/leaked transactions in the `idle in transaction` state; running
# queries (`active`) and the review pipeline's brief, promptly-committed
# transactions are never in that state and are unaffected. One setting on this
# shared pool covers every mode (research/editor/review/quota).
engine = create_async_engine(
    settings.database_url,
    echo=False,
    pool_size=10,
    max_overflow=20,
    pool_timeout=30,
    pool_pre_ping=True,
    pool_recycle=180,
    connect_args={"options": "-c idle_in_transaction_session_timeout=60000"},
)
AsyncSessionLocal = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


async def get_db():
    async with AsyncSessionLocal() as session:
        yield session


async def init_db():
    """Verify DB connectivity at startup. Schema is owned by Alembic — do
    NOT call `Base.metadata.create_all` here. When a new model is added,
    `create_all` would silently create its table out-of-band, and the next
    `alembic upgrade` would then fail with DuplicateTable. `alembic current`
    is the single source of truth for applied schema."""
    from sqlalchemy import text
    async with engine.begin() as conn:
        await conn.execute(text("SELECT 1"))


__all__ = ["engine", "AsyncSessionLocal", "Base", "get_db", "init_db", "with_deadlock_retry"]
