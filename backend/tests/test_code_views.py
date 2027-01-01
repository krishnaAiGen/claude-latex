"""Showing files as what they are, and what the connector looks like."""
import http.client
import importlib
import sys
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CONNECTOR = ROOT / "backend" / "app" / "connector"


@pytest.fixture
def supervisor(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(CONNECTOR))
    sys.modules.pop("supervisor", None)
    module = importlib.import_module("supervisor")
    monkeypatch.setattr(module, "WORKSPACE", str(tmp_path.resolve()))
    monkeypatch.setattr(module, "TOKEN", "t")
    yield module
    sys.modules.pop("supervisor", None)


def get(module, path, token="t"):
    server = ThreadingHTTPServer(("127.0.0.1", 0), module.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
        conn.request("GET", path, headers={"X-Sandbox-Token": token})
        resp = conn.getresponse()
        return resp.status, resp.read()
    finally:
        server.shutdown()
        server.server_close()


def test_raw_bytes_arrive_unchanged_and_only_from_the_project(supervisor, tmp_path, monkeypatch):
    data = bytes(range(256)) * 40
    (tmp_path / "a b.png").write_bytes(data)
    (tmp_path / "out").symlink_to("/etc/hosts")
    assert get(supervisor, "/fs/raw?path=a%20b.png") == (200, data)
    assert get(supervisor, "/fs/raw?path=nothing.png")[0] == 404
    assert get(supervisor, "/fs/raw?path=../../etc/hosts")[0] == 400
    assert get(supervisor, "/fs/raw?path=out")[0] == 400
    assert get(supervisor, "/fs/raw?path=a%20b.png", token="x")[0] == 401
    monkeypatch.setattr(supervisor, "MAX_RAW_BYTES", 10)
    assert get(supervisor, "/fs/raw?path=a%20b.png")[0] == 413


def test_figures_are_only_set_up_when_asked_for(supervisor, monkeypatch):
    monkeypatch.delenv("MPLBACKEND", raising=False)
    monkeypatch.setenv("PYTHONPATH", "/mine")
    show = "echo $MPLBACKEND $PYTHONPATH"
    assert supervisor.run_command(show)["stdout"] == "/mine\n"
    backend, path = supervisor.run_command(show, figures=True)["stdout"].split()
    assert backend == "module://sagitra_figures" and path.endswith(":/mine")
    compile((Path(path.split(":")[0]) / "sagitra_figures.py").read_text(), "x", "exec")
    monkeypatch.setenv("MPLBACKEND", "Agg")
    assert supervisor.run_command(show, figures=True)["stdout"] == "Agg /mine\n"


@pytest.fixture
def term(monkeypatch):
    monkeypatch.syspath_prepend(str(CONNECTOR))
    sys.modules.pop("term", None)
    yield importlib.import_module("term")
    sys.modules.pop("term", None)


def test_outside_a_terminal_it_is_plain_text(term, capsys):
    term.banner()
    with term.working("Copying") as step:
        step.progress(.5, "1 of 2")
        step.done("2 files")
    term.connected("x")
    term.quiet()
    assert "\x1b" not in capsys.readouterr().out


def test_what_the_web_sends_cannot_style_or_hide_anything(term, monkeypatch, capsys):
    monkeypatch.setattr(term, "_COLOR", True)
    nasty = "ls\r\x1b[2K\x1b]0;x\x07 \u202eevil"
    term.activity("ran", nasty)
    term.marked("bad", nasty)
    term.pairs([("Project", nasty)])
    shown = capsys.readouterr().out
    assert "\r" not in shown and "\x1b[2K" not in shown and "\x1b]" not in shown and "\u202e" not in shown


def test_commands_are_shown_whole(term, capsys):
    term.activity("ran", "echo " + "x" * 500 + " && rm -rf y")
    assert "x" * 500 + " && rm -rf y" in capsys.readouterr().out
