"""Suggestions while typing, and downloading a code project."""
import io
import zipfile

import httpx
import pytest

from app.config import settings
from app.connector import files
from app.routers import code
from app.services import code_complete, code_sync
from app.services.code_complete import tidy


@pytest.mark.parametrize("reply, before, after, expected", [
    ("return a + b", "def add(a, b):\n    ", "", "return a + b"),
    # repeats the line being typed
    ("x = nn.Linear(4, 2)", "x = nn.Lin", "\n", "ear(4, 2)"),
    ("    return a", "def f(a):\n    ", "", "return a"),
    # wrapped in a code block
    ("```python\nreturn a\n```", "    ", "", "return a"),
    # runs on into what is already there
    ("name)", "print(", ")\n", "name"),
    ("names):", "for i, n in enumerate(", ")\n    print(n)\n", "names"),
    ("range(3)", "list(", ")", "range(3)"),
    ("y = 2\nprint(total)", "x = 1\n", "\nprint(total)\n", "y = 2"),
    ("<CURSOR>", "x", "", ""),
    ("  \n ", "x", "", ""),
])
def test_a_reply_becomes_text_that_fits_at_the_cursor(reply, before, after, expected):
    assert tidy(reply, before, after) == expected


def test_a_reply_cut_off_by_the_limit_loses_its_broken_last_line():
    assert tidy("a = 1\nb = compu", "", "", cut_off=True) == "a = 1"


@pytest.fixture
def asked(monkeypatch):
    state = {"calls": [], "billed": [], "payer": "owner", "error": None}

    async def suggest(path, before, after):
        state["calls"].append(path)
        if state["error"]:
            raise state["error"]
        return "done", {"prompt_tokens": 7, "completion_tokens": 2}

    async def payer(*_):
        return state["payer"]

    async def record(**kw):
        state["billed"].append(kw)

    monkeypatch.setattr(settings, "code_mode", True)
    monkeypatch.setattr(code_complete, "suggest", suggest)
    monkeypatch.setattr(code.usage_tracker, "payer_with_credit", payer)
    monkeypatch.setattr(code.usage_tracker, "record_usage", record)

    async def go(path="main.py"):
        return await code.complete("p", code.CompleteBody(path=path, before="x = "), {"id": "u"}, "editor")

    return state, go


@pytest.mark.asyncio
async def test_a_suggestion_is_billed_to_whoever_pays_for_the_project(asked):
    state, go = asked
    assert await go() == {"text": "done"}
    assert (state["billed"][0]["billed_user_id"], state["billed"][0]["input_tokens"]) == ("owner", 7)


@pytest.mark.asyncio
@pytest.mark.parametrize("path", [".env", "config/.env.local", "keys/server.pem", "credentials.json"])
async def test_secrets_are_never_sent_to_a_model(asked, path):
    state, go = asked
    assert await go(path) == {"text": ""}
    assert state["calls"] == []


@pytest.mark.asyncio
async def test_no_credit_or_a_failing_model_is_just_no_suggestion(asked):
    state, go = asked
    state["error"] = httpx.ReadTimeout("slow")
    assert await go() == {"text": ""}
    state["payer"] = None
    assert await go() == {"text": ""}
    assert len(state["calls"]) == 1 and state["billed"] == []


def test_the_zip_holds_the_project_in_one_folder(tmp_path, monkeypatch):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("print(1)")
    (tmp_path / "run.sh").write_text("echo")
    (tmp_path / "run.sh").chmod(0o755)
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "x.js").write_text("x")
    (tmp_path / "big.bin").write_bytes(b"0" * 200)
    monkeypatch.setattr(files, "MAX_FILE", 100)
    bundle, left_out = code_sync.to_zip(files.archive(str(tmp_path))[0], "My-app")
    with zipfile.ZipFile(io.BytesIO(bundle)) as z:
        assert sorted(z.namelist()) == ["My-app/run.sh", "My-app/src/a.py"]
        assert z.read("My-app/src/a.py") == b"print(1)"
        assert z.getinfo("My-app/run.sh").external_attr >> 16 & 0o111
    assert left_out == ["big.bin"]
