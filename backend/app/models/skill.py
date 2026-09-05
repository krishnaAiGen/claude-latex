"""Writing-mode Skills — reusable, user-defined prompt fragments.

A skill is *only extra prompt text* that constrains how the writing-mode agent
generates files, writes LaTeX, and searches. Two kinds exist:

- **Global** skills are defined in code (`app.services.skills_catalog.GLOBAL_SKILLS`)
  and are NOT stored here.
- **User** skills live in this table, private to each user. A row is either a
  from-scratch user skill (`base_skill_id` null) or a private FORK of a global
  skill (`base_skill_id` = the global's string id, e.g. "global:ats-resume").
  Editing a global never mutates the code default — it upserts a fork row.
"""

import uuid
from datetime import datetime, timezone

from sqlalchemy import String, DateTime, Text, ForeignKey, Index, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.dialects.postgresql import UUID

from app.db import Base


class Skill(Base):
    __tablename__ = "skills"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    prompt: Mapped[str] = mapped_column(Text, nullable=False)
    # Which agent this skill constrains: "writing" (the LaTeX editor agent) or
    # "research" (the research chat loop). One table serves both; the resolvers
    # and the /api/skills surface filter on it.
    mode: Mapped[str] = mapped_column(String(16), nullable=False, default="writing", server_default="writing")
    # When set, this row is a private fork/override of the code-defined global
    # skill with this id (e.g. "global:ats-resume"). Null → a from-scratch user skill.
    base_skill_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc)
    )

    __table_args__ = (
        Index("ix_skills_user", "user_id"),
        # At most one fork per (user, global skill) so editing a global is idempotent.
        UniqueConstraint("user_id", "base_skill_id", name="uq_skill_user_base"),
    )
