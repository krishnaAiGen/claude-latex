"""arq worker for the long-running review pipeline.

Why: the review pipeline is minutes-long and multi-agent. Running it in-process
(asyncio.create_task in the HTTP handler) means it dies on web deploy/restart and
competes with web requests. Moving it to a dedicated arq worker process makes it
restart-safe and isolates it from the web event loop. Progress is unchanged — the
pipeline still publishes to Redis pub/sub (`review:{id}`) which the review_stream
WebSocket subscribes to, so the worker and web process need no other coupling.

Run the worker (separate process/container, same image):
    arq app.workers.arq_worker.WorkerSettings

Gated by settings.review_use_queue — until that's on (and this worker is running),
start_review keeps using the in-process path (non-blocking after Phase-A).
"""
from __future__ import annotations

import logging

from arq import create_pool
from arq.connections import RedisSettings

from app.config import settings
from app.review.pipeline import run_review_pipeline

logger = logging.getLogger("workers.arq")


def _redis_settings() -> RedisSettings:
    return RedisSettings.from_dsn(settings.redis_url)


async def run_review_job(
    ctx: dict,
    review_id: str,
    project_id: str,
    user_id: str,
    latex: str,
    venue: str,
    topic: str,
    mode: str,
) -> None:
    """arq task: run the review pipeline. On abort (Job.abort) arq raises
    CancelledError into this coroutine, which run_review_pipeline already handles
    the same way the in-process task.cancel() path does."""
    logger.info("[review:%s] arq job start venue=%s mode=%s", review_id, venue, mode)
    await run_review_pipeline(
        review_id=review_id,
        project_id=project_id,
        user_id=user_id,
        latex=latex,
        venue=venue,
        topic=topic,
        mode=mode,
    )
    logger.info("[review:%s] arq job done", review_id)


class WorkerSettings:
    """arq worker config. `arq app.workers.arq_worker.WorkerSettings` runs it."""

    functions = [run_review_job]
    redis_settings = _redis_settings()
    # Let the web process cancel a running review via Job.abort().
    allow_abort_jobs = True
    # Bound concurrency on the worker box — reviews are heavy; tune per-deploy.
    max_jobs = 4
    # A review can run several minutes; don't let arq time it out prematurely.
    job_timeout = 60 * 60  # 1 hour
    keep_result = 60  # seconds; we don't rely on arq results (progress is via Redis pub/sub)


# ── Web-process side: a shared pool to enqueue / abort jobs ──────────────────
_pool = None


async def get_arq_pool():
    """Lazily create (and cache) the arq Redis pool used by the web process to
    enqueue review jobs and abort them. Safe to call per-request."""
    global _pool
    if _pool is None:
        _pool = await create_pool(_redis_settings())
    return _pool
