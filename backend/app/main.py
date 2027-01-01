from dotenv import load_dotenv
load_dotenv()

import logging

# App loggers (billing/webhook audit lines especially) must reach stderr even
# under stock uvicorn, which configures only its own loggers. basicConfig is a
# no-op if a root handler already exists, so this never double-logs.
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)

import sentry_sdk

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.config import settings

if settings.sentry_dsn:
    sentry_sdk.init(
        dsn=settings.sentry_dsn,
        environment=settings.sentry_environment,
        release=settings.sentry_release or None,
        traces_sample_rate=settings.sentry_traces_sample_rate,
        send_default_pii=True,
    )

from app.routers import document, compile, ws, files, auth, chat, projects, collaboration, review, venues, chat_attachments, usage, research, stats, waitlist, feedback, payments, support, chat_stream, skills, workshops, code, computers, llm_gateway
from app.services.sandbox_client import SandboxUnavailable
from app.db import init_db, AsyncSessionLocal
import app.models.collaboration  # noqa: F401 — registers tables with Base.metadata
import app.models.review  # noqa: F401 — registers reviews table with Base.metadata
import app.models.usage  # noqa: F401 — registers token_usage table with Base.metadata
import app.models.coupon  # noqa: F401 — registers coupon tables with Base.metadata
import app.models.user_review  # noqa: F401 — registers user_reviews table with Base.metadata
import app.models.research  # noqa: F401 — registers research_papers table with Base.metadata
import app.models.waitlist  # noqa: F401 — registers waitlist_signups table with Base.metadata
import app.models.feedback  # noqa: F401 — registers message_feedback table with Base.metadata
import app.models.collab  # noqa: F401 — registers collab_documents + compile_jobs tables with Base.metadata
import app.models.payment  # noqa: F401 — registers payments table with Base.metadata
import app.models.chat_snapshot  # noqa: F401 — registers chat_snapshots table with Base.metadata
import app.models.support  # noqa: F401 — registers support_requests table with Base.metadata
import app.models.skill  # noqa: F401 — registers skills table with Base.metadata
import app.models.workshop  # noqa: F401 — registers workshop tables with Base.metadata
import app.models.code  # noqa: F401 — registers code_sessions, sandbox_audit_log + code_computers with Base.metadata
from app.services.venue_index import load_venues
from app.services.usage_tracker import run_reservation_sweeper
from app.agent.graph import init_agent, shutdown_agent
from app.middleware.rate_limit import limiter
from slowapi.errors import RateLimitExceeded
from slowapi import _rate_limit_exceeded_handler
app = FastAPI(title="Academic OS Backend", version="0.1.0")

# Rate limiting (slowapi). The limiter is looked up via app.state by the
# @limiter.limit(...) decorators on individual routes; the handler turns a
# tripped limit into a clean 429 instead of falling through to the catch-all
# 500 handler below.
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

_reservation_sweeper_task = None


@app.exception_handler(Exception)
async def _unhandled_exception_handler(request: Request, exc: Exception):
    sentry_sdk.capture_exception(exc)
    print(f"[ERROR] Unhandled exception on {request.method} {request.url.path}: {exc!r}")
    return JSONResponse(
        status_code=500,
        content={"detail": "Something went wrong. Please try again later."},
    )


@app.exception_handler(SandboxUnavailable)
async def _sandbox_unavailable_handler(request: Request, exc: SandboxUnavailable):
    print(f"[code] sandbox unavailable on {request.method} {request.url.path}: {exc}")
    if exc.status == 409:
        return JSONResponse(status_code=409, content={"detail": str(exc)})
    return JSONResponse(
        status_code=503,
        content={"detail": "The coding sandbox can't be reached right now. Please try again."},
    )


app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router, prefix="/api")
app.include_router(projects.router, prefix="/api")
app.include_router(document.router, prefix="/api")
app.include_router(compile.router, prefix="/api")
app.include_router(files.router, prefix="/api")
app.include_router(chat.router, prefix="/api")
app.include_router(chat_stream.router, prefix="/api")  # SSE chat (hybrid, behind settings.chat_sse)
app.include_router(collaboration.router, prefix="/api")
app.include_router(review.router, prefix="/api")
app.include_router(venues.router, prefix="/api")
app.include_router(chat_attachments.router, prefix="/api")
app.include_router(usage.router, prefix="/api")
app.include_router(research.router, prefix="/api")
app.include_router(stats.router, prefix="/api")
app.include_router(feedback.router, prefix="/api")
app.include_router(skills.router, prefix="/api")
if settings.local_mode:
    from fastapi.middleware.trustedhost import TrustedHostMiddleware
    from app.routers import local
    from app.services import local_config

    # Without this, a web page anywhere could point its own domain at 127.0.0.1
    # and read this app as if it were part of that page (DNS rebinding).
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])
    app.include_router(local.router, prefix="/api")
    local.apply_config(local_config.load())
else:
    # Selling, support and sign-up lists: all of these need us at the other end.
    app.include_router(waitlist.router, prefix="/api")
    app.include_router(payments.router, prefix="/api")
    app.include_router(support.router, prefix="/api")
    app.include_router(workshops.router, prefix="/api")
app.include_router(code.router, prefix="/api")  # code mode (behind settings.code_mode)
app.include_router(computers.router, prefix="/api")  # code mode on the user's own computer
# The LLM gateway is what sandboxes call instead of holding a provider key.
# It authenticates with short-lived per-sandbox tokens, not user sessions.
app.include_router(llm_gateway.router, prefix="/api")
app.include_router(ws.router)


@app.on_event("startup")
async def startup():
    # Create database tables (schema managed by Alembic)
    await init_db()

    # Auto-admin-create was removed (audit C5). To bootstrap an admin user, run
    # `python -m scripts.bootstrap_admin --email you@example.com` once.

    # Load SCImago venue index into memory
    load_venues()

    # Create local temp storage dir
    settings.storage_dir.mkdir(parents=True, exist_ok=True)

    # Initialize agent with PostgreSQL checkpointer
    await init_agent()

    # Background sweeper that commits stale credit reservations so a worker crash
    # mid-call doesn't leak free quota.
    import asyncio
    global _reservation_sweeper_task
    _reservation_sweeper_task = asyncio.create_task(run_reservation_sweeper())


@app.on_event("shutdown")
async def shutdown():
    # Close the checkpointer connection pool so the DB doesn't see stale connections
    # on the next deploy / restart cycle.
    await shutdown_agent()

    global _reservation_sweeper_task
    if _reservation_sweeper_task is not None:
        _reservation_sweeper_task.cancel()
        try:
            await _reservation_sweeper_task
        except BaseException:
            pass
        _reservation_sweeper_task = None


@app.get("/health")
async def health():
    try:
        async with AsyncSessionLocal() as db:
            await db.execute(text("SELECT 1"))
        return {"status": "ok", "database": "connected"}
    except Exception as e:
        sentry_sdk.capture_exception(e)
        print(f"[ERROR] /health database check failed: {e!r}")
        return JSONResponse(status_code=503, content={"status": "error", "database": "unavailable"})
