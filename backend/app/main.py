from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.config import settings
from app.routers import document, compile, ws, files, auth, chat, projects, collaboration, review, venues, chat_attachments, usage, research, stats
from app.db import init_db, AsyncSessionLocal
import app.models.collaboration  # noqa: F401 — registers tables with Base.metadata
import app.models.review  # noqa: F401 — registers reviews table with Base.metadata
import app.models.usage  # noqa: F401 — registers token_usage table with Base.metadata
import app.models.coupon  # noqa: F401 — registers coupon tables with Base.metadata
import app.models.user_review  # noqa: F401 — registers user_reviews table with Base.metadata
import app.models.research  # noqa: F401 — registers research_papers table with Base.metadata
from app.services.auth import ensure_admin_exists
from app.services.venue_index import load_venues
from app.agent.graph import init_agent, shutdown_agent
app = FastAPI(title="Academic OS Backend", version="0.1.0")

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
app.include_router(collaboration.router, prefix="/api")
app.include_router(review.router, prefix="/api")
app.include_router(venues.router, prefix="/api")
app.include_router(chat_attachments.router, prefix="/api")
app.include_router(usage.router, prefix="/api")
app.include_router(research.router, prefix="/api")
app.include_router(stats.router, prefix="/api")
app.include_router(ws.router)


@app.on_event("startup")
async def startup():
    # Create database tables (schema managed by Alembic)
    await init_db()

    # Ensure admin user exists
    async with AsyncSessionLocal() as db:
        await ensure_admin_exists(db)

    # Load SCImago venue index into memory
    load_venues()

    # Create local temp storage dir
    settings.storage_dir.mkdir(parents=True, exist_ok=True)

    # Initialize agent with PostgreSQL checkpointer
    await init_agent()


@app.on_event("shutdown")
async def shutdown():
    # Close the checkpointer connection pool so the DB doesn't see stale connections
    # on the next deploy / restart cycle.
    await shutdown_agent()


@app.get("/health")
async def health():
    try:
        async with AsyncSessionLocal() as db:
            await db.execute(text("SELECT 1"))
        return {"status": "ok", "database": "connected"}
    except Exception as e:
        return JSONResponse(status_code=503, content={"status": "error", "database": str(e)})
