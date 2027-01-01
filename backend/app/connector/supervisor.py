#!/usr/bin/env python3
"""In-sandbox supervisor API.

Runs inside the untrusted container next to `opencode serve`. The orchestrator
on the host talks to it over the private bridge network for the operations that
would otherwise cost a `docker exec` round-trip each time — listing the file
tree, reading a file into the editor, saving a buffer, `git status`.

Interactive terminals do NOT come through here; those are a `docker exec -it`
from the host, which gets a real PTY without this process having to broker one.

Stdlib only, on purpose: the image stays reproducible and this file can be
copied into any base image without a pip install.

Auth: a shared secret passed as SANDBOX_TOKEN and checked on every request.
That is defense-in-depth only — the real boundary is that the container has no
published ports and sits on a network the public internet cannot route to.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import signal
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

WORKSPACE = os.path.realpath(os.environ.get("SANDBOX_WORKSPACE", "/workspace"))
TOKEN = os.environ.get("SANDBOX_TOKEN", "")
PORT = int(os.environ.get("SUPERVISOR_PORT", "8080"))
# A container's own network is private. A user's computer is not: there, the
# connector sets this to loopback.
HOST = os.environ.get("SUPERVISOR_HOST", "0.0.0.0")

# Hard ceilings so a runaway agent or a pathological repo cannot wedge the
# supervisor or blow the orchestrator's memory by streaming a 2 GB "text" file.
MAX_READ_BYTES = 2 * 1024 * 1024
MAX_WRITE_BYTES = 8 * 1024 * 1024
MAX_RAW_BYTES = 30 * 1024 * 1024  # a picture, a PDF, a data file
MAX_TREE_ENTRIES = 20_000
DEFAULT_EXEC_TIMEOUT = 120
MAX_EXEC_TIMEOUT = 900
MAX_OUTPUT_BYTES = 1 * 1024 * 1024

IGNORED_DIRS = {
    ".git", "node_modules", "__pycache__", ".venv", "venv", ".mypy_cache",
    ".pytest_cache", ".next", ".ruff_cache", ".turbo",
}


class SafePathError(ValueError):
    pass


def resolve(rel: str) -> str:
    """Resolve a caller-supplied path, refusing anything outside the workspace.

    Uses realpath so symlinks planted inside the workspace (by the agent, or by
    a dependency's postinstall) cannot be used to read /etc/shadow or write to
    the opencode config dir.
    """
    rel = (rel or "").lstrip("/")
    candidate = os.path.realpath(os.path.join(WORKSPACE, rel))
    if candidate != WORKSPACE and not candidate.startswith(WORKSPACE + os.sep):
        raise SafePathError(f"path escapes workspace: {rel}")
    return candidate


def is_probably_binary(path: str) -> bool:
    try:
        with open(path, "rb") as fh:
            return b"\0" in fh.read(8000)
    except OSError:
        return True


def list_tree() -> tuple[list[dict], list[str]]:
    """Every visible file, plus every folder (so an empty one still shows)."""
    out: list[dict] = []
    folders: list[str] = []
    for root, dirs, files in os.walk(WORKSPACE):
        dirs[:] = sorted(d for d in dirs if d not in IGNORED_DIRS and not d.startswith(".cache"))
        folders.extend(os.path.relpath(os.path.join(root, d), WORKSPACE) for d in dirs)
        for name in sorted(files):
            full = os.path.join(root, name)
            rel = os.path.relpath(full, WORKSPACE)
            try:
                st = os.lstat(full)
            except OSError:
                continue
            # Skip symlinks in the listing — following them is the escape vector
            # resolve() guards, and the editor has no use for them.
            if not os.path.isfile(full) or os.path.islink(full):
                continue
            out.append({"path": rel, "size": st.st_size, "mtime": int(st.st_mtime)})
            if len(out) >= MAX_TREE_ENTRIES:
                return out, folders
    return out, folders


def workspace_version() -> str:
    """Changes whenever a file or folder is added, removed, or written.

    Lets the UI notice work done in a terminal or by a running program without
    fetching the whole listing each time it checks.
    """
    digest = hashlib.sha1()
    files, folders = list_tree()
    for folder in folders:
        digest.update(f"{folder}/\n".encode("utf-8", "replace"))
    for entry in files:
        try:
            mtime = os.stat(os.path.join(WORKSPACE, entry["path"])).st_mtime_ns
        except OSError:
            mtime = 0
        digest.update(f"{entry['path']}\0{entry['size']}\0{mtime}\n".encode("utf-8", "replace"))
    return digest.hexdigest()


# Nothing here has a screen, so matplotlib's `plt.show()` would do nothing. This
# is a matplotlib backend that saves each open figure into the project instead.
# Python only looks at it if the program uses matplotlib, and a program that
# picks its own backend keeps it.
_FIGURES_BACKEND = """
import os, re, sys
from matplotlib.backend_bases import FigureManagerBase
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib._pylab_helpers import Gcf

FigureCanvas, FigureManager = FigureCanvasAgg, FigureManagerBase
_shown = 0

def new_figure_manager_given_figure(num, figure):
    return FigureManagerBase(FigureCanvasAgg(figure), num)

def new_figure_manager(num, *args, FigureClass=None, **kwargs):
    from matplotlib.figure import Figure
    return new_figure_manager_given_figure(num, (FigureClass or Figure)(*args, **kwargs))

def draw_if_interactive():
    pass

def show(*args, **kwargs):
    global _shown
    name = os.path.splitext(os.path.basename(sys.argv[0] or ""))[0]
    name = re.sub(r"[^\\w-]+", "-", name).strip("-") or "figure"
    for manager in Gcf.get_all_fig_managers():
        _shown += 1
        path = f"figures/{name}-{_shown}.png"
        os.makedirs("figures", exist_ok=True)
        manager.canvas.figure.savefig(path, dpi=150, bbox_inches="tight")
        print(f"Saved figure to {path}", flush=True)
    Gcf.destroy_all()
"""
_figures_dir = None


def figures_env() -> dict:
    global _figures_dir
    env = dict(os.environ)
    if env.get("MPLBACKEND"):
        return env
    if not _figures_dir or not os.path.isdir(_figures_dir):
        _figures_dir = tempfile.mkdtemp(prefix="sagitra-")
        with open(os.path.join(_figures_dir, "sagitra_figures.py"), "w", encoding="utf-8") as fh:
            fh.write(_FIGURES_BACKEND)
    env["MPLBACKEND"] = "module://sagitra_figures"
    env["PYTHONPATH"] = os.pathsep.join(p for p in (_figures_dir, env.get("PYTHONPATH")) if p)
    return env


def run_command(cmd: str, cwd_rel: str = "", timeout: int = DEFAULT_EXEC_TIMEOUT, figures: bool = False) -> dict:
    cwd = resolve(cwd_rel) if cwd_rel else WORKSPACE
    if not os.path.isdir(cwd):
        cwd = WORKSPACE
    timeout = max(1, min(int(timeout or DEFAULT_EXEC_TIMEOUT), MAX_EXEC_TIMEOUT))
    proc = subprocess.Popen(
        ["/bin/bash", "-lc", cmd],
        cwd=cwd,
        env=figures_env() if figures else None,
        # Nobody can type into this; without it `input()` waits out the timeout.
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        # Own process group: isolates the child from our signals, and lets a
        # timeout kill everything it started rather than just the shell.
        start_new_session=True,
    )
    timed_out = False
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        stdout, stderr = proc.communicate()
    return {
        "exit_code": 124 if timed_out else proc.returncode,
        "stdout": stdout[:MAX_OUTPUT_BYTES].decode("utf-8", "replace"),
        "stderr": stderr[:MAX_OUTPUT_BYTES].decode("utf-8", "replace"),
        "timed_out": timed_out,
    }


def git_status() -> dict:
    res = run_command("git status --porcelain=v1 --untracked-files=all", timeout=20)
    entries = []
    for line in res["stdout"].splitlines():
        if len(line) < 4:
            continue
        entries.append({"status": line[:2].strip() or "?", "path": line[3:].strip()})
    return {"entries": entries}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "sandbox-supervisor/1.0"

    def log_message(self, fmt, *args):  # noqa: A003 - silence per-request stderr spam
        pass

    # ── plumbing ────────────────────────────────────────────────────────────
    def _send(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_bytes(self, body: bytes):
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _authed(self) -> bool:
        if not TOKEN:
            return True
        return self.headers.get("X-Sandbox-Token", "") == TOKEN

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        if length > MAX_WRITE_BYTES + 65536:
            raise ValueError("body too large")
        return json.loads(self.rfile.read(length) or b"{}")

    # ── routes ──────────────────────────────────────────────────────────────
    def do_GET(self):  # noqa: N802
        url = urlparse(self.path)
        if url.path == "/health":
            # Unauthenticated on purpose: the orchestrator polls this to decide
            # when the container is ready, before it has any session context.
            return self._send(200, {"status": "ok", "workspace": WORKSPACE})
        if not self._authed():
            return self._send(401, {"error": "unauthorized"})
        try:
            if url.path == "/fs/tree":
                files, folders = list_tree()
                return self._send(200, {"files": files, "dirs": folders})
            if url.path == "/fs/version":
                return self._send(200, {"version": workspace_version()})
            if url.path == "/fs/read":
                rel = (parse_qs(url.query).get("path") or [""])[0]
                path = resolve(rel)
                if not os.path.isfile(path):
                    return self._send(404, {"error": "not found"})
                size = os.path.getsize(path)
                if size > MAX_READ_BYTES:
                    return self._send(413, {"error": "file too large", "size": size})
                if is_probably_binary(path):
                    return self._send(415, {"error": "binary file", "size": size})
                with open(path, "r", encoding="utf-8", errors="replace") as fh:
                    return self._send(200, {"path": rel, "content": fh.read(), "size": size})
            if url.path == "/fs/raw":
                path = resolve((parse_qs(url.query).get("path") or [""])[0])
                if not os.path.isfile(path):
                    return self._send(404, {"error": "not found"})
                if os.path.getsize(path) > MAX_RAW_BYTES:
                    return self._send(413, {"error": "file too large"})
                with open(path, "rb") as fh:
                    return self._send_bytes(fh.read(MAX_RAW_BYTES))
            if url.path == "/git/status":
                return self._send(200, git_status())
            return self._send(404, {"error": "no such route"})
        except SafePathError as exc:
            return self._send(400, {"error": str(exc)})
        except Exception as exc:  # noqa: BLE001 - never leak a traceback to the caller
            return self._send(500, {"error": type(exc).__name__})

    def do_POST(self):  # noqa: N802
        url = urlparse(self.path)
        if not self._authed():
            return self._send(401, {"error": "unauthorized"})
        try:
            body = self._body()
            if url.path == "/exec":
                cmd = body.get("command") or ""
                if not cmd.strip():
                    return self._send(400, {"error": "command required"})
                return self._send(200, run_command(cmd, body.get("cwd", ""), body.get("timeout", DEFAULT_EXEC_TIMEOUT),
                                                   bool(body.get("figures"))))
            if url.path == "/fs/write":
                path = resolve(body.get("path", ""))
                content = body.get("content", "")
                if len(content.encode("utf-8")) > MAX_WRITE_BYTES:
                    return self._send(413, {"error": "content too large"})
                os.makedirs(os.path.dirname(path) or WORKSPACE, exist_ok=True)
                # "x" refuses an existing file, so "New file" can never empty one.
                with open(path, "x" if body.get("create") else "w", encoding="utf-8") as fh:
                    fh.write(content)
                return self._send(200, {"ok": True, "path": body.get("path", "")})
            if url.path == "/fs/mkdir":
                os.makedirs(resolve(body.get("path", "")), exist_ok=not body.get("create"))
                return self._send(200, {"ok": True})
            if url.path == "/fs/delete":
                path = resolve(body.get("path", ""))
                if path == WORKSPACE:
                    return self._send(400, {"error": "refusing to delete workspace root"})
                if os.path.isdir(path) and not os.path.islink(path):
                    shutil.rmtree(path, ignore_errors=True)
                elif os.path.exists(path) or os.path.islink(path):
                    os.remove(path)
                return self._send(200, {"ok": True})
            if url.path == "/fs/rename":
                src = resolve(body.get("from", ""))
                dst = resolve(body.get("to", ""))
                if not os.path.exists(src):
                    return self._send(404, {"error": "source not found"})
                # samefile: a case-only rename on a case-insensitive disk.
                if os.path.lexists(dst) and not os.path.samefile(src, dst):
                    return self._send(409, {"error": f"{body.get('to')} already exists"})
                os.makedirs(os.path.dirname(dst) or WORKSPACE, exist_ok=True)
                os.replace(src, dst)
                return self._send(200, {"ok": True})
            return self._send(404, {"error": "no such route"})
        except SafePathError as exc:
            return self._send(400, {"error": str(exc)})
        except FileExistsError:
            return self._send(409, {"error": f"{body.get('path')} already exists"})
        except NotADirectoryError:
            return self._send(400, {"error": "part of that path is a file, not a folder"})
        except IsADirectoryError:
            return self._send(400, {"error": "that path is a folder"})
        except json.JSONDecodeError:
            return self._send(400, {"error": "invalid json"})
        except Exception as exc:  # noqa: BLE001
            return self._send(500, {"error": type(exc).__name__})


def main() -> None:
    os.makedirs(WORKSPACE, exist_ok=True)
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    server.daemon_threads = True
    print(f"[supervisor] listening on :{PORT} workspace={WORKSPACE}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
