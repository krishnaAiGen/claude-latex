"""Running a code project on its owner's own computer."""
import asyncio
import base64
import http.server
import importlib.util
import json
import os
import subprocess
import sys
import threading
import types
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CONNECTOR = ROOT / "backend" / "app" / "connector"


@pytest.fixture
def connector(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(CONNECTOR))
    spec = importlib.util.spec_from_file_location("sagitra_connector", CONNECTOR / "__main__.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "HOME", str(tmp_path / "home" / ".sagitra"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    yield module
    sys.modules.pop("websocket", None)


def test_connector_ships_the_same_file_service_as_the_sandbox():
    assert (CONNECTOR / "supervisor.py").read_text() == (ROOT / "sandbox" / "supervisor.py").read_text()


# ── what protects the user's machine ─────────────────────────────────────────
@pytest.mark.parametrize("name", ["opencode.json", "opencode.jsonc", ".opencode"])
def test_project_settings_that_could_skip_approvals_are_refused(connector, tmp_path, name):
    repo = tmp_path / "repo"
    folder = repo / "a" / "b"
    folder.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    connector.refuse_overrides(str(folder))
    (repo / name).write_text("{}")  # in a parent of the chosen folder
    with pytest.raises(connector.Problem, match="without asking you"):
        connector.refuse_overrides(str(folder))


def test_folder_must_not_expose_the_home_directory(connector, tmp_path):
    for bad in ("/", "~", str(tmp_path), "~/.sagitra/links"):
        with pytest.raises(connector.Problem):
            connector.check_folder(bad)
    assert connector.check_folder("~/Sagitra/x").endswith("Sagitra/x")


def test_agent_asks_first_and_cannot_search_other_folders(connector):
    rules = connector.agent_config("http://x", "k", ["m"], "m")["permission"]
    assert rules["bash"] == rules["edit"] == rules["external_directory"] == rules["webfetch"] == "ask"
    # opencode runs these two on any folder without asking.
    assert rules["grep"] == rules["glob"] == "deny"


def test_saved_credential_is_private(connector):
    connector.save_link({"project_id": "p", "token": "t"})
    path = os.path.join(connector.links_dir(), "p.json")
    assert os.stat(path).st_mode & 0o777 == 0o600
    connector.forget_link({"project_id": "p"})
    assert connector.saved_links() == []


def test_log_cannot_rewrite_the_terminal(connector, capsys):
    connector.say("ran rm -rf x\r\x1b[2Kran ls")
    assert capsys.readouterr().out == "ran rm -rf x??[2Kran ls\n"


def test_a_changed_download_is_not_installed(connector, monkeypatch, tmp_path):
    class Fake(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"not the real archive")

        def log_message(self, *_):
            pass

    httpd = http.server.HTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    real = connector.urllib.request.urlopen
    monkeypatch.setattr(connector.urllib.request, "urlopen",
                        lambda *_a, **_k: real(f"http://127.0.0.1:{httpd.server_port}/"))
    with pytest.raises(connector.Problem, match="doesn't match"):
        connector.ensure_opencode()
    httpd.shutdown()
    assert os.listdir(os.path.join(connector.HOME, "bin")) == []


# ── codes ────────────────────────────────────────────────────────────────────
def _project():
    return types.SimpleNamespace(id=uuid.uuid4(), user_id=uuid.uuid4(), name="Paper")


def test_code_works_once_and_forgives_how_it_is_typed():
    from app.services.computers import Computers
    computers = Computers()
    code, _ = computers.new_code(_project(), "a@example.com")
    typed = f" {code[:4].lower()}-{code[4:].lower()} "
    assert computers.read_code(typed)["project"] == "Paper"
    assert computers.read_code(typed, consume=True)
    assert computers.read_code(typed) is None


def test_a_new_code_replaces_the_old_one():
    from app.services.computers import Computers
    computers, project = Computers(), _project()
    first, _ = computers.new_code(project, "a@example.com")
    second, _ = computers.new_code(project, "a@example.com")
    assert computers.read_code(first) is None and computers.read_code(second)


# ── the link ─────────────────────────────────────────────────────────────────
class _Socket:
    def __init__(self):
        self.sent = []
        self.incoming = asyncio.Queue()

    async def send_text(self, text):
        self.sent.append(json.loads(text))

    async def receive_text(self):
        frame = await self.incoming.get()
        if isinstance(frame, Exception):
            raise frame
        return json.dumps(frame)

    async def close(self, *_a, **_k):
        pass


def test_missing_table_leaves_cloud_projects_working(monkeypatch):
    from sqlalchemy.exc import ProgrammingError

    from app.services import computers as module

    class NoTable:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return False

        async def execute(self, *_):
            raise ProgrammingError("select", {}, Exception("no such table"))

    monkeypatch.setattr(module, "AsyncSessionLocal", NoTable)
    assert asyncio.run(module.Computers().is_linked("abc")) is False
