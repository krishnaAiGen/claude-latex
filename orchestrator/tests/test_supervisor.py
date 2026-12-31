"""The file API inside the sandbox must never lose someone's work."""
import importlib.util
import json
import pathlib
import threading
import time
import urllib.error
import urllib.request

import pytest

SOURCE = pathlib.Path(__file__).resolve().parents[2] / "sandbox" / "supervisor.py"


@pytest.fixture
def box(tmp_path, monkeypatch):
    monkeypatch.setenv("SANDBOX_WORKSPACE", str(tmp_path))
    monkeypatch.delenv("SANDBOX_TOKEN", raising=False)
    spec = importlib.util.spec_from_file_location("supervisor_under_test", SOURCE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.WORKSPACE = str(tmp_path.resolve())
    server = module.ThreadingHTTPServer(("127.0.0.1", 0), module.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def call(path, body=None):
        req = urllib.request.Request(
            f"http://127.0.0.1:{server.server_port}{path}",
            data=None if body is None else json.dumps(body).encode())
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, json.load(resp)
        except urllib.error.HTTPError as err:
            return err.code, json.load(err)

    yield call, tmp_path
    server.shutdown()
    server.server_close()


def test_creating_never_empties_an_existing_file(box):
    call, root = box
    (root / "a.py").write_text("precious")
    status, body = call("/fs/write", {"path": "a.py", "content": "", "create": True})
    assert status == 409 and "already exists" in body["error"]
    assert (root / "a.py").read_text() == "precious"
    assert call("/fs/write", {"path": "a.py", "content": "saved"})[0] == 200


def test_rename_never_replaces_another_file(box):
    call, root = box
    (root / "a").write_text("a")
    (root / "b").write_text("b")
    assert call("/fs/rename", {"from": "a", "to": "b"})[0] == 409
    assert (root / "b").read_text() == "b"


def test_tree_lists_empty_folders_and_version_tracks_edits(box):
    call, root = box
    seen = [call("/fs/version")[1]["version"]]
    for change in (lambda: (root / "empty").mkdir(),
                   lambda: (root / "f").write_text("1"),
                   lambda: (root / "f").write_text("22")):
        change()
        seen.append(call("/fs/version")[1]["version"])
    assert len(set(seen)) == 4
    assert call("/fs/version")[1]["version"] == seen[-1]
    tree = call("/fs/tree")[1]
    assert tree["dirs"] == ["empty"]
    assert [f["path"] for f in tree["files"]] == ["f"]


def test_timed_out_command_takes_its_children_with_it(box):
    call, root = box
    started = time.time()
    _, body = call("/exec", {"command": "(sleep 3; touch late) & sleep 30", "timeout": 1})
    assert body["timed_out"] and time.time() - started < 3
    time.sleep(2.5)
    assert not (root / "late").exists()
