"""Alembic environment configuration.

Loads the database URL from app.config.settings and runs migrations
using the SQLAlchemy metadata from app.db.Base.
"""
import sys
from pathlib import Path

from alembic import context
from sqlalchemy import engine_from_config, pool, text

# Add the backend directory to sys.path so we can import app modules
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import settings
from app.db import Base

# Import all models so Base.metadata knows about them
import app.models.user  # noqa: F401
import app.models.chat_conversation  # noqa: F401
import app.models.review  # noqa: F401
import app.models.payment  # noqa: F401
import app.models.subscription  # noqa: F401

config = context.config

# Set the database URL from our app config. Use the psycopg v3 driver
# (sync-capable) directly — do NOT strip to a bare postgresql:// URL, which
# makes SQLAlchemy default to psycopg2 (not installed; we ship psycopg v3).
config.set_main_option("sqlalchemy.url", settings.database_url)

target_metadata = Base.metadata


def run_migrations_offline():
    """Run migrations in 'offline' mode — generates SQL without connecting."""
    url = config.get_main_option("sqlalchemy.url")
    context.configure(url=url, target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online():
    """Run migrations in 'online' mode — connects to the database."""
    connectable = engine_from_config(
        config.get_section(config.config_ini_section),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
