"""The chats of a code project, and the messages waiting in each.

A chat is one agent conversation. Which ones exist depends on where the project
runs: the cloud sandbox and a connected computer each keep their own.

Messages sent while the agent is busy wait here rather than in the agent's own
queue, because nothing can be removed from that one: a message still in it when
the user pressed Stop was answered after whatever they sent next.
"""
from __future__ import annotations

import uuid
from typing import Callable

from sqlalchemy import select

from app.db import AsyncSessionLocal
from app.models.code import CodeSession
from app.models.user import Project

MAX_CHATS = 10
MAX_WAITING = 20
_TITLE_CHARS = 60


def default_id(project_id: uuid.UUID, on_computer: bool) -> uuid.UUID:
    """The id of a project's first chat, known before it has been saved."""
    return uuid.uuid5(project_id, "computer" if on_computer else "cloud")


def new_chat(project: Project, on_computer: bool, chat_id: uuid.UUID | None = None) -> CodeSession:
    return CodeSession(id=chat_id or uuid.uuid4(), project_id=project.id,
                       user_id=project.user_id, on_computer=on_computer)


async def list_chats(project_id: uuid.UUID, on_computer: bool) -> list[CodeSession]:
    async with AsyncSessionLocal() as db:
        return list((await db.execute(
            select(CodeSession)
            .where(CodeSession.project_id == project_id, CodeSession.on_computer == on_computer)
            .order_by(CodeSession.created_at, CodeSession.id)
        )).scalars())


def pick(chats: list[CodeSession], chat_id: str | None) -> CodeSession | None:
    """The chat asked for, or the first when the caller names none."""
    if chat_id is None:
        return chats[0] if chats else None
    return next((c for c in chats if str(c.id) == chat_id), None)


def title_from(text: str) -> str:
    line = " ".join(text.split())
    return line if len(line) <= _TITLE_CHARS else line[:_TITLE_CHARS - 1].rstrip() + "…"


# ── waiting messages ────────────────────────────────────────────────────────
def waiting(chat: CodeSession | None) -> list[dict]:
    return list((chat.queue or {}).get("items") or []) if chat else []


def public_queue(chat: CodeSession | None) -> dict:
    """What the page needs. `rev` lets it ignore news older than what it knows."""
    return {
        "rev": (chat.queue or {}).get("rev", 0) if chat else 0,
        "items": [{"id": i["id"], "text": i["text"]} for i in waiting(chat)],
    }


async def change_queue(chat_id: uuid.UUID, change: Callable[[list[dict]], list[dict]]) -> dict:
    """Apply `change` to a chat's waiting messages and return the public result."""
    async with AsyncSessionLocal() as db:
        chat = (await db.execute(
            select(CodeSession).where(CodeSession.id == chat_id).with_for_update()
        )).scalar_one_or_none()
        if chat is None:
            return public_queue(None)
        # A new object: SQLAlchemy does not notice changes inside a JSON value.
        chat.queue = {"rev": (chat.queue or {}).get("rev", 0) + 1, "items": change(waiting(chat))}
        await db.commit()
        return public_queue(chat)
