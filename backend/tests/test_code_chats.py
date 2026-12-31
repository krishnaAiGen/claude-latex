"""Several chats per code project, and the messages waiting in each."""
import asyncio
import types
import uuid

import pytest

from app.models.code import CodeSession
from app.routers import code
from app.services import code_chats


def chat(**kw):
    return CodeSession(**({"id": uuid.uuid4(), "opencode_session_id": "ses_1", "queue": None} | kw))


def message(text, mode="manual"):
    return {"id": text, "text": text, "model": None, "edit_mode": mode, "user_id": "u"}


def test_a_request_reaches_only_the_chat_it_names():
    a, b = chat(), chat()
    assert code_chats.pick([a, b], None) is a
    assert code_chats.pick([a, b], str(b.id)) is b
    assert code_chats.pick([a, b], str(uuid.uuid4())) is None
    assert code_chats.pick([], None) is None


def test_the_first_chat_is_a_different_one_on_a_computer():
    project = uuid.uuid4()
    assert code_chats.default_id(project, False) == code_chats.default_id(project, False)
    assert code_chats.default_id(project, False) != code_chats.default_id(project, True)


def test_titles_are_one_short_line():
    assert code_chats.title_from("  fix\n the   bug ") == "fix the bug"
    assert len(code_chats.title_from("word " * 50)) <= 60


def test_the_page_is_not_told_who_sent_a_waiting_message():
    c = chat(queue={"rev": 4, "items": [message("hi")]})
    assert code_chats.public_queue(c) == {"rev": 4, "items": [{"id": "hi", "text": "hi"}]}


@pytest.fixture
def agent(monkeypatch):
    """A chat whose agent takes a couple of polls over each message."""
    row = chat(queue={"rev": 1, "items": [message("one"), message("two")]})
    state = types.SimpleNamespace(chat=row, delivered=[], busy=0, fail=0)

    async def chat_of(project, chat_id):
        return state.chat

    async def working(sandbox_id, passive=True):
        state.busy -= 1
        return {"ses_1"} if state.busy > 0 else set()

    async def deliver(project, c, m):
        if state.fail:
            state.fail -= 1
            raise code.SandboxUnavailable("blip")
        state.delivered.append(m["text"])
        state.busy = 3

    async def change(chat_id, fn):
        row.queue = {"rev": row.queue["rev"] + 1, "items": fn(row.queue["items"])}

    monkeypatch.setattr(code, "_chat_of", chat_of)
    monkeypatch.setattr(code, "_active_sessions", working)
    monkeypatch.setattr(code, "_deliver", deliver)
    monkeypatch.setattr(code, "_sandbox_id", lambda p: "s")
    monkeypatch.setattr(code.code_chats, "change_queue", change)
    monkeypatch.setattr(code, "_DISPATCH_POLL_SECONDS", 0)
    return state


def test_waiting_messages_go_out_once_each_and_in_order(agent):
    agent.fail = 1  # a message that could not be delivered is kept and retried
    asyncio.run(code._dispatch_waiting(None, agent.chat.id))
    assert agent.delivered == ["one", "two"]
    assert agent.chat.queue["items"] == []


def test_nothing_goes_out_for_a_chat_that_was_closed(agent):
    agent.chat = None
    asyncio.run(code._dispatch_waiting(None, uuid.uuid4()))
    assert agent.delivered == []


def test_waiting_messages_are_kept_when_the_computer_is_off(agent, monkeypatch):
    async def off(sandbox_id, passive=True):
        raise code.SandboxNotRunning("offline")
    monkeypatch.setattr(code, "_active_sessions", off)
    asyncio.run(code._dispatch_waiting(None, agent.chat.id))
    assert agent.delivered == [] and len(agent.chat.queue["items"]) == 2
