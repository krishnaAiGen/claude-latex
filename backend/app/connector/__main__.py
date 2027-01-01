"""Connect this computer to a Sagitra code project.

    python3 sagitra.pyz --server https://…     connect a new project
    python3 sagitra.pyz                        reconnect one you connected before
    python3 sagitra.pyz --forget               remove saved connections

What it does: runs the coding agent here, in one folder, and holds a single
outgoing connection to Sagitra so the web page can work with it. Nothing on
this computer is opened to the network. Press Ctrl-C to stop; the web page can
do nothing here while this is not running.
"""
from __future__ import annotations

import argparse
import base64
import getpass
import hashlib
import http.client
import json
import os
import platform
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tarfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlencode, urlsplit

import files
import term
from term import say
from websocket import Closed, Refused, WebSocket, tls_context

HOME = os.path.join(os.path.expanduser("~"), ".sagitra")
OPENCODE_VERSION = "1.19.6"
# npm's published sha512 for each build, so what we download is what we tested.
OPENCODE_BUILDS = {
    "darwin-arm64": "GZjEsOTlr/e8fUF+lsFtTJGNIyHfUZcN9+iN6uXAbsH6t1PJABZrWE+5Lu2raX7g/EUXXCCB9NJ9L0AyMcWkKA==",
    "darwin-x64": "70AIcsjh9ywsh+cuRmSkMziKm/doJ0u9J/5BvU/ZCBpRYPWlKupGNWFRNua3xfjMqSjGuAmbQI2HjFpN+1OPyg==",
    "darwin-x64-baseline": "UkAI+p9HgDEnAlCOBLTAIqN4gW2+7yBEJxlNeioI1393n9RuMpJlHcOscvJG6yZn+wRRaFlSN2ct4sSLHGMhBQ==",
    "linux-x64": "SUQS023u46+2+wMUej1Cm8VSFpHUd2c6cO4m2r7suRaCgrdIjR1iXr7ebl31xb/gHzaYS65xnj1fxRqHpzhU1A==",
    "linux-x64-baseline": "514i1cj8ZGcgQKXg3EqAe2YVV5ID7EK3u6LuIqsSPhpVnWDwWjiJejYzhOWHbRMYpfbVbt6DHabs9BUbwHn7zg==",
    "linux-arm64": "WnlZe6BgxKMeauniWrfiKNSq2tkz4FGwAdsBMeN5WPwsxURVu6Qm2eQuv1SvmJYGEmNKxyVfX3m1worvcP+c9Q==",
}
_CHUNK = 64 * 1024
# Pause a stream once this much is on its way and not yet acknowledged.
_WINDOW = 1024 * 1024
# How soon a change here shows up in the cloud copy.
_SYNC_SECONDS = 3
# Names that could switch off the agent's approvals (see agent_overrides).
_AGENT_SETTINGS = ("opencode.json", "opencode.jsonc", ".opencode")


class Problem(Exception):
    """Something to tell the user, without a traceback."""


# ── talking to Sagitra ───────────────────────────────────────────────────────
def api(server: str, path: str, body: dict) -> dict:
    request = urllib.request.Request(
        f"{server}/code/connector/{path}", data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "User-Agent": "sagitra-connector"})
    context = tls_context() if server.startswith("https") else None
    try:
        with urllib.request.urlopen(request, timeout=30, context=context) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as err:
        try:
            detail = json.load(err).get("detail")
        except ValueError:
            detail = None
        raise Problem(detail or f"Sagitra answered with an error ({err.code}).")
    except (urllib.error.URLError, OSError) as err:
        raise Problem(f"Couldn't reach {server}: {getattr(err, 'reason', err)}")


# ── saved connections ────────────────────────────────────────────────────────
def links_dir() -> str:
    path = os.path.join(HOME, "links")
    os.makedirs(path, mode=0o700, exist_ok=True)
    return path


def saved_links() -> list:
    links = []
    for name in sorted(os.listdir(links_dir())):
        try:
            with open(os.path.join(links_dir(), name), encoding="utf-8") as fh:
                links.append(json.load(fh))
        except (OSError, ValueError):
            continue
    return links


def save_link(link: dict) -> None:
    path = os.path.join(links_dir(), f"{link['project_id']}.json")
    # Created private: it holds the credential for this project.
    with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as fh:
        json.dump(link, fh)


def forget_link(link: dict) -> None:
    try:
        os.remove(os.path.join(links_dir(), f"{link['project_id']}.json"))
    except FileNotFoundError:
        pass


def keep_a_copy() -> str:
    """Save this program, so reconnecting later needs no download."""
    target = os.path.join(HOME, "sagitra.pyz")
    source = os.path.abspath(sys.argv[0])
    if os.path.isfile(source) and source != target:
        shutil.copyfile(source, target)
    return target


# ── choosing the folder ──────────────────────────────────────────────────────
def check_folder(folder: str) -> str:
    folder = os.path.realpath(os.path.expanduser(folder))
    home = os.path.realpath(os.path.expanduser("~"))
    if folder == home or home.startswith(folder.rstrip(os.sep) + os.sep):
        raise Problem("Choose a folder for this project, not your whole home folder.")
    if folder == os.path.realpath(HOME) or folder.startswith(os.path.realpath(HOME) + os.sep):
        raise Problem("That folder belongs to this program. Choose another.")
    if os.path.exists(folder) and not os.path.isdir(folder):
        raise Problem(f"{folder} is a file, not a folder.")
    if not os.path.exists(folder):
        above = os.path.dirname(folder)
        while not os.path.isdir(above):
            above = os.path.dirname(above)
        if root := git_root(above):
            raise Problem(f"That would put this project inside another one ({root}). Choose a folder outside it.")
    return folder


def default_folder(project_id: str, project: str) -> str:
    slug = re.sub(r"[^\w-]+", "-", project).strip("-").lower() or "project"
    taken = {link["folder"] for link in saved_links() if link["project_id"] != project_id}
    base = folder = os.path.join(os.path.realpath(os.path.expanduser("~")), "Sagitra", slug)
    number = 1
    while folder in taken:  # two projects with the same name
        number += 1
        folder = f"{base}-{number}"
    return folder


def ask_folder(default: str) -> str:
    term.pairs([("Project folder", default)])
    while True:
        answer = ask("Press Enter to use it, or type the full path of another folder: ")
        if answer.lower() in ("", "y", "yes", "ok"):
            answer = default
        try:
            if not answer.startswith(("/", "~")):
                raise Problem("Type a full path, starting with / or ~")
            return check_folder(answer)
        except Problem as err:
            term.marked("warn", str(err))


def git_root(folder: str) -> str | None:
    done = subprocess.run(["git", "-C", folder, "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    return os.path.realpath(done.stdout.strip()) if done.returncode == 0 and done.stdout.strip() else None


def agent_overrides(folder: str) -> list:
    """Files in the project that could switch off the agent's approvals.

    opencode reads settings from the project folder, and from the folders above
    it up to the repository's root, and lets them win over ours. A repository
    someone else wrote could therefore allow every command. They are read when
    the agent starts, so this is checked before every start.
    """
    root = git_root(folder) or folder
    found, here = [], folder
    while True:
        found += [os.path.join(here, name) for name in _AGENT_SETTINGS
                  if os.path.lexists(os.path.join(here, name))]
        if here == root or here == os.path.dirname(here):
            return found
        here = os.path.dirname(here)


def refuse_overrides(folder: str) -> None:
    if found := agent_overrides(folder):
        raise Problem(
            "This project has its own agent settings, which could let commands run without asking you:\n"
            + "".join(f"  {path}\n" for path in found)
            + "Rename or remove them, then try again.")


def prepare_folder(folder: str) -> None:
    os.makedirs(folder, exist_ok=True)
    if not git_root(folder):
        # The page shows what changed by comparing with git, and a repository
        # also stops the agent's settings search at this folder.
        subprocess.run(["git", "init", "--quiet", folder], check=True)
    refuse_overrides(folder)


# ── files ────────────────────────────────────────────────────────────────────
def _synced_path(link: dict) -> str:
    return os.path.join(HOME, "projects", link["project_id"], "synced.json")


def last_copy(link: dict) -> dict:
    try:
        with open(_synced_path(link), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def remember_copy(link: dict, digests: dict) -> None:
    os.makedirs(os.path.dirname(_synced_path(link)), exist_ok=True)
    with open(f"{_synced_path(link)}.part", "w", encoding="utf-8") as fh:
        json.dump(digests, fh)
    os.replace(f"{_synced_path(link)}.part", _synced_path(link))


def fetch_files(link: dict) -> bytes:
    """The project's files from the cloud; empty if it has none."""
    request = urllib.request.Request(f"{link['server']}/code/connector/files", headers={
        "Authorization": f"Bearer {link['token']}", "User-Agent": "sagitra-connector"})
    context = tls_context() if link["server"].startswith("https") else None
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(request, timeout=60, context=context) as resp:
                if resp.status == 202:  # the cloud sandbox is still starting
                    time.sleep(2)
                    continue
                return resp.read()
        except urllib.error.HTTPError as err:
            if err.code in (401, 403):
                forget_link(link)
                raise Problem("This connection is no longer valid. Get a new code on the web page.")
            break
        except OSError:
            break
    raise Problem("Couldn't get this project's files from the cloud.")


def copy_from_cloud(link: dict) -> None:
    """Fill the folder with the project's files, once, when it is connected."""
    try:
        with term.working("Getting the project's files") as step:
            data = fetch_files(link)
            step.done("Got the project's files" if data else "The project has no files yet")
    except Problem as err:
        term.marked("warn", str(err))
        if ask("Connect without them? They stay in the cloud. [y/N] ").lower() not in ("y", "yes"):
            raise Problem("Not connected. Run the same command to try again.")
        data = b""
    if data:
        report = files.apply(link["folder"], data, last_copy(link), True, _AGENT_SETTINGS)
        remember_copy(link, files.manifest(data))
        count = len(report["written"])
        if count or report["removed"]:
            term.marked("ok", f"{count} {'file' if count == 1 else 'files'} copied here" + (
                f", {len(report['removed'])} removed" if report["removed"] else ""))
        for path in report["both"]:
            term.marked("warn", f"yours was different, so the cloud version is saved as {path}")
        for path in report["refused"]:
            term.marked("note", f"not copied: {path}")
    link["copied"] = True
    save_link(link)


# ── the agent ────────────────────────────────────────────────────────────────
def platform_name() -> str:
    system = {"Darwin": "darwin", "Linux": "linux"}.get(platform.system())
    arch = {"arm64": "arm64", "aarch64": "arm64", "x86_64": "x64", "amd64": "x64"}.get(platform.machine().lower())
    if not system or not arch:
        raise Problem("This works on Mac and Linux for now. On Windows, run it inside WSL.")
    name = f"{system}-{arch}"
    if arch == "x64" and not _has_avx2(system):
        name += "-baseline"
    return name


def _has_avx2(system: str) -> bool:
    try:
        if system == "linux":
            with open("/proc/cpuinfo", encoding="utf-8") as fh:
                return "avx2" in fh.read()
        done = subprocess.run(["sysctl", "-n", "machdep.cpu.leaf7_features"], capture_output=True, text=True)
        return "AVX2" in done.stdout
    except OSError:
        return False


def ensure_opencode() -> str:
    target = os.path.join(HOME, "bin", f"opencode-{OPENCODE_VERSION}")
    if os.access(target, os.X_OK):
        return target
    name = platform_name()
    url = f"https://registry.npmjs.org/opencode-{name}/-/opencode-{name}-{OPENCODE_VERSION}.tgz"
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with term.working("Downloading the coding agent (first time only)") as step:
        _download_opencode(name, url, target, step)
        step.done("Coding agent installed")
    return target


def _download_opencode(name: str, url: str, target: str, step) -> None:
    archive = f"{target}.{os.getpid()}.tgz"
    try:
        digest = hashlib.sha512()
        with urllib.request.urlopen(url, timeout=60, context=tls_context()) as resp, open(archive, "wb") as out:
            total, done = int(resp.headers.get("Content-Length") or 0), 0
            while chunk := resp.read(256 * 1024):
                digest.update(chunk)
                out.write(chunk)
                done += len(chunk)
                if total:
                    step.progress(done / total, f"{done // 1_000_000} of {total // 1_000_000} MB")
        if base64.b64encode(digest.digest()).decode() != OPENCODE_BUILDS[name]:
            raise Problem("The download doesn't match the version we tested, so it was not installed. Please try again.")
        with tarfile.open(archive) as tar:
            # Only the one file, read by name: nothing else in it is unpacked.
            member = tar.extractfile("package/bin/opencode")
            with open(f"{archive}.bin", "wb") as out:
                shutil.copyfileobj(member, out)
        os.chmod(f"{archive}.bin", 0o755)
        os.replace(f"{archive}.bin", target)
    except (OSError, KeyError, tarfile.TarError) as err:
        raise Problem(f"Couldn't download the coding agent: {err}")
    finally:
        for leftover in (archive, f"{archive}.bin"):
            if os.path.exists(leftover):
                os.remove(leftover)


def agent_config(gateway_url: str, gateway_key: str, models: list, model: str) -> dict:
    """Mirrors build_opencode_config in the orchestrator, but stricter."""
    return {
        "$schema": "https://opencode.ai/config.json",
        "permission": {
            "edit": "ask", "bash": "ask", "webfetch": "ask", "websearch": "ask",
            # Reading or writing outside the project folder.
            "external_directory": "ask",
            # These two will search ANY folder without asking. Without them the
            # agent searches with shell commands, which you approve.
            "grep": "deny", "glob": "deny",
        },
        "autoupdate": False, "share": "disabled", "autoshare": False,
        "model": model,
        "provider": {"sagittra": {
            "name": "Sagitra", "npm": "@ai-sdk/openai-compatible",
            "options": {"baseURL": gateway_url, "apiKey": gateway_key},
            "models": {m: {"id": m, "name": m.split("/")[-1], "tool_call": True,
                           "reasoning": False, "attachment": False} for m in models},
        }},
    }


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class Services:
    """The agent and the file service, both reachable only from this computer."""

    def __init__(self, link: dict, opencode: str):
        self.link = link
        self.folder = link["folder"]
        self.server = link["server"]
        self.token = ""  # for the model gateway; Sagitra keeps it fresh
        self.models: list = []
        self.model = ""
        self._opencode = opencode
        self._data = os.path.join(HOME, "projects", link["project_id"])
        self._key = secrets.token_urlsafe(24)       # agent -> our model proxy
        self._password = secrets.token_urlsafe(24)  # us -> agent
        self._supervisor_token = secrets.token_urlsafe(24)
        self._agent = None
        self._lock = threading.Lock()
        self.stopping = False
        self._left_out: list = []
        self._exported: dict = {}
        self.ports = {"opencode": free_port()}
        self._start_supervisor()
        self._start_model_proxy()

    def _start_supervisor(self) -> None:
        os.environ.update(SANDBOX_WORKSPACE=self.folder, SANDBOX_TOKEN=self._supervisor_token)
        import supervisor
        # Commands run from the page inherit our environment; not this one.
        del os.environ["SANDBOX_TOKEN"]
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), supervisor.Handler)
        httpd.daemon_threads = True
        self.ports["supervisor"] = httpd.server_port
        threading.Thread(target=httpd.serve_forever, daemon=True).start()

    def _start_model_proxy(self) -> None:
        """Forwards the agent's model calls, adding the current credential.

        The agent reads its key once, at start. Going through here lets the real
        one be replaced every few hours without interrupting anything.
        """
        services = self

        class Proxy(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):  # noqa: N802
                if not secrets.compare_digest(self.headers.get("Authorization", ""), f"Bearer {services._key}"):
                    self.send_error(401)
                    return
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                conn = None
                try:
                    conn, base = services._server_connection(300)
                    conn.request("POST", f"{base}/llm{self.path}", body, {
                        "Content-Type": "application/json", "Authorization": f"Bearer {services.token}"})
                    resp = conn.getresponse()
                except OSError:
                    # A status opencode reports, rather than a dropped socket.
                    payload = b'{"error":{"message":"This computer has lost its connection to Sagitra.","code":503}}'
                    self.send_response(503)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                    if conn:
                        conn.close()
                    return
                try:
                    self.send_response(resp.status)
                    self.send_header("Content-Type", resp.getheader("Content-Type") or "application/json")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    while chunk := resp.read1(_CHUNK):
                        self.wfile.write(chunk)
                        self.wfile.flush()
                except (OSError, http.client.HTTPException):
                    pass  # either side went away; the agent reports it
                finally:
                    conn.close()

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), Proxy)
        httpd.daemon_threads = True
        self._proxy_port = httpd.server_port
        threading.Thread(target=httpd.serve_forever, daemon=True).start()

    def _server_connection(self, timeout: float):
        parts = urlsplit(self.server)
        if parts.scheme == "https":
            return http.client.HTTPSConnection(parts.netloc, timeout=timeout, context=tls_context()), parts.path
        return http.client.HTTPConnection(parts.netloc, timeout=timeout), parts.path

    def start_agent(self) -> None:
        """Start the agent if it is not running. Raises Problem if it won't."""
        with self._lock:
            if self.stopping or (self._agent and self._agent.poll() is None):
                return
            refuse_overrides(self.folder)
            config_dir = os.path.join(self._data, "config", "opencode")
            os.makedirs(config_dir, mode=0o700, exist_ok=True)
            os.chmod(config_dir, 0o700)
            config = agent_config(f"http://127.0.0.1:{self._proxy_port}/v1", self._key, self.models, self.model)
            with open(os.path.join(config_dir, "opencode.json"), "w", encoding="utf-8") as fh:
                json.dump(config, fh)
            # With a folder it can write to, opencode installs 60 MB of plugin
            # packages we don't use, and freezes for most of a minute doing it.
            os.chmod(config_dir, 0o500)
            env = {
                **os.environ,
                # Its own settings and history, apart from any opencode you use.
                "XDG_CONFIG_HOME": os.path.join(self._data, "config"),
                "XDG_DATA_HOME": os.path.join(self._data, "data"),
                "XDG_STATE_HOME": os.path.join(self._data, "state"),
                "OPENCODE_SERVER_PASSWORD": self._password,
                "OPENCODE_DISABLE_AUTOUPDATE": "1",
                "OPENCODE_DISABLE_MODELS_FETCH": "1",
                "OPENCODE_DISABLE_LSP_DOWNLOAD": "1",
                "OPENCODE_DISABLE_PROJECT_CONFIG": "1",
            }
            for name in ("OPENCODE_CONFIG", "OPENCODE_CONFIG_DIR", "OPENCODE_CONFIG_CONTENT", "OPENCODE_PERMISSION"):
                env.pop(name, None)
            with open(os.path.join(self._data, "agent.log"), "w", encoding="utf-8") as log:
                self._agent = subprocess.Popen(
                    [self._opencode, "serve", "--hostname", "127.0.0.1", "--port", str(self.ports["opencode"])],
                    cwd=self.folder, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
            for _ in range(150):
                if self._agent.poll() is not None:
                    break
                try:
                    if self.fetch("opencode", "GET", "api/session/active")[0] == 200:
                        return
                except OSError:
                    pass
                time.sleep(0.2)
            raise Problem(f"The coding agent didn't start. Details are in {self._data}/agent.log")

    def watch_agent(self) -> None:
        """Bring the agent back if it crashes."""
        while not self.stopping:
            time.sleep(3)
            if self._agent and self._agent.poll() is not None and not self.stopping:
                term.marked("warn", "The coding agent stopped. Starting it again…")
                try:
                    self.start_agent()
                except Problem as err:
                    term.marked("bad", str(err))
                    time.sleep(20)

    def stop(self) -> None:
        self.stopping = True
        if self._agent and self._agent.poll() is None:
            for sig in (signal.SIGTERM, signal.SIGKILL):
                try:
                    os.killpg(self._agent.pid, sig)
                    self._agent.wait(5)
                    return
                except ProcessLookupError:
                    return
                except subprocess.TimeoutExpired:
                    continue

    def auth(self, target: str) -> dict:
        if target == "supervisor":
            return {"X-Sandbox-Token": self._supervisor_token}
        basic = base64.b64encode(f"opencode:{self._password}".encode()).decode()
        return {"Authorization": f"Basic {basic}"}

    def connect(self, target: str, method: str, path: str, params: dict | None = None, body=None, timeout=None):
        """Send a local request; returns (connection, response)."""
        conn = http.client.HTTPConnection("127.0.0.1", self.ports[target], timeout=timeout)
        headers = self.auth(target)
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        query = f"?{urlencode(params)}" if params else ""
        try:
            conn.request(method, f"/{path.lstrip('/')}{query}", data, headers)
            return conn, conn.getresponse()
        except (OSError, http.client.HTTPException) as err:
            conn.close()
            raise ConnectionError(str(err))

    def fetch(self, target: str, method: str, path: str, body=None):
        conn, resp = self.connect(target, method, path, body=body, timeout=10)
        try:
            return resp.status, resp.read()
        finally:
            conn.close()

    def version(self) -> str:
        """Changes whenever a file does."""
        import supervisor
        return supervisor.workspace_version()

    def export(self) -> bytes:
        """This project's files, for the copy the web page keeps."""
        data, left_out = files.archive(self.folder, with_secrets=False)
        self._exported = files.manifest(data)
        if new := [path for path in left_out if path not in self._left_out]:
            shown = ", ".join(new[:5]) + (f" and {len(new) - 5} more" if len(new) > 5 else "")
            term.marked("note", f"only here (too large or private to copy): {shown}")
        self._left_out = left_out
        return data

    def export_saved(self) -> None:
        """Sagitra has stored the last export. Only now does it count as copied:
        this decides later which files are safe to replace."""
        remember_copy(self.link, self._exported)

    def stats(self) -> dict:
        """CPU and memory of everything started from here."""
        listing = subprocess.run(["ps", "-axo", "pid=,ppid=,rss=,%cpu="], capture_output=True, text=True).stdout
        rows = [line.split() for line in listing.splitlines()]
        children: dict = {}
        usage = {}
        for row in rows:
            if len(row) == 4:
                children.setdefault(row[1], []).append(row[0])
                usage[row[0]] = (int(row[2]), float(row[3].replace(",", ".")))
        todo, memory, cpu = [str(os.getpid())], 0, 0.0
        while todo:
            pid = todo.pop()
            rss, percent = usage.get(pid, (0, 0.0))
            memory, cpu = memory + rss * 1024, cpu + percent
            todo += children.get(pid, [])
        try:
            total = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
        except (ValueError, OSError):
            total = None
        return {"status": "ready", "cpu_percent": round(cpu, 1), "cpu_limit_percent": 100 * (os.cpu_count() or 1),
                "memory_bytes": memory, "memory_limit_bytes": total}


# ── answering the web page ───────────────────────────────────────────────────
class Stream:
    """One request from the page, being answered on its own thread."""

    def __init__(self, session: "Session", stream_id: int):
        self._session = session
        self._id = stream_id
        self._room = threading.Condition()
        self._in_flight = 0
        self.cancelled = False
        self.on_cancel = None
        self.terminal = None

    def frame(self, op: str, **fields) -> None:
        self._session.send({"id": self._id, "op": op, **fields})

    def data(self, chunk) -> None:
        with self._room:
            while self._in_flight > _WINDOW and not self.cancelled:
                self._room.wait(5)
            if self.cancelled:
                raise Closed("no longer wanted")
            self._in_flight += len(chunk)
        if isinstance(chunk, str):
            self.frame("text", text=chunk)
        else:
            self.frame("data", b64=base64.b64encode(chunk).decode())

    def ack(self, count: int) -> None:
        with self._room:
            self._in_flight -= count
            self._room.notify_all()

    def cancel(self) -> None:
        with self._room:
            self.cancelled = True
            self._room.notify_all()
        if self.on_cancel:
            self.on_cancel()


class Session:
    """One connection to Sagitra."""

    def __init__(self, services: Services, socket_: WebSocket):
        self._services = services
        self._ws = socket_
        self._streams: dict = {}
        self.unlinked = False
        self._export_seconds = 0.0

    def send(self, frame: dict) -> None:
        self._ws.send(json.dumps(frame))

    def run(self) -> None:
        done = threading.Event()
        threading.Thread(target=self._report_changes, args=(done,), daemon=True).start()
        try:
            while not self.unlinked:
                self._handle(json.loads(self._ws.receive()))
        finally:
            done.set()
            # Commands and training started here carry on; only the watching stops.
            for stream in list(self._streams.values()):
                stream.cancel()
            self._ws.close()

    def _report_changes(self, done: threading.Event) -> None:
        """Tell Sagitra when files change, so it can refresh its copy."""
        told, pause = None, _SYNC_SECONDS
        while not done.wait(pause):
            try:
                version = self._services.version()
                if version != told:
                    self._export_seconds = 0.0
                    self.send({"op": "changed"})
                    told = version
                # A big project, or a log that grows all day, must not fill the line.
                pause = max(_SYNC_SECONDS, min(self._export_seconds * 10, 300))
            except OSError:
                return

    def _handle(self, frame: dict) -> None:
        op, stream = frame.get("op"), self._streams.get(frame.get("id"))
        if op == "token":
            self._services.token = frame["token"]
        elif op == "saved":
            self._services.export_saved()
        elif op == "unlinked":
            self.unlinked = True
        elif op == "ack" and stream:
            stream.ack(frame["n"])
        elif op == "cancel" and stream:
            stream.cancel()
        elif op == "send" and stream and stream.terminal:
            try:
                stream.terminal.send(frame["text"] if "text" in frame else base64.b64decode(frame["b64"]))
            except OSError:
                stream.cancel()
        elif op in ("http", "pty"):
            stream = self._streams[frame["id"]] = Stream(self, frame["id"])
            threading.Thread(target=self._answer, args=(stream, frame), daemon=True).start()

    def _answer(self, stream: Stream, frame: dict) -> None:
        try:
            (self._http if frame["op"] == "http" else self._terminal)(stream, frame)
            stream.frame("end")
        except Exception as err:  # noqa: BLE001 - one bad request must not end the session
            if not stream.cancelled:
                try:
                    stream.frame("error", message=str(err) or type(err).__name__)
                except OSError:
                    pass
        finally:
            self._streams.pop(frame["id"], None)

    def _http(self, stream: Stream, frame: dict) -> None:
        target, method, path = frame["target"], frame["method"], frame["path"]
        if target == "connector":
            started = time.monotonic()
            data = self._services.export() if path == "export" else json.dumps(self._services.stats()).encode()
            stream.frame("head", status=200, headers={"content-type": "application/json"})
            for start in range(0, len(data), _CHUNK):
                stream.data(data[start:start + _CHUNK])
            if path == "export":
                self._export_seconds = time.monotonic() - started
            return
        if target not in ("supervisor", "opencode"):
            raise ValueError("unknown target")
        self._announce(target, method, path, frame.get("body") or {})
        conn, resp = self._services.connect(target, method, path, frame.get("params"), frame.get("body"))
        # Closing the socket is what wakes a thread waiting on a quiet feed.
        stream.on_cancel = lambda: _hang_up(conn, resp)
        try:
            stream.frame("head", status=resp.status, headers={
                "content-type": resp.getheader("Content-Type") or "application/octet-stream"})
            while chunk := resp.read1(_CHUNK):
                stream.data(chunk)
        finally:
            conn.close()

    def _announce(self, target: str, method: str, path: str, body: dict) -> None:
        """Show here what the page is having this computer do."""
        if target == "supervisor" and path == "exec":
            term.activity("ran", body.get("command", ""))
        elif target == "supervisor" and path == "fs/delete":
            term.activity("deleted", body.get("path", ""), "warn")
        elif target == "opencode" and method == "POST" and path == "api/pty":
            term.activity("opened", "a terminal", "violet")
        elif match := re.fullmatch(r"(api/session/[\w-]+/permission/[\w-]+)/reply", path):
            status, raw = self._services.fetch("opencode", "GET", match[1])
            request = (json.loads(raw).get("data") or {}) if status == 200 else {}
            declined = body.get("reply") == "reject"
            term.activity("declined" if declined else "approved",
                          f"{request.get('action', 'request')}: {', '.join(request.get('resources') or [])}",
                          "bad" if declined else "ok")

    def _terminal(self, stream: Stream, frame: dict) -> None:
        if not re.fullmatch(r"[\w-]+", frame["pty_id"]):
            raise ValueError("bad terminal id")
        terminal = WebSocket(
            f"ws://127.0.0.1:{self._services.ports['opencode']}/api/pty/{frame['pty_id']}/connect",
            self._services.auth("opencode"), timeout=None)
        stream.terminal, stream.on_cancel = terminal, terminal.close
        try:
            while True:
                stream.data(terminal.receive())
        except (Closed, OSError, ValueError):
            pass
        finally:
            terminal.close()


def _hang_up(conn, resp) -> None:
    sock = conn.sock or getattr(getattr(resp.fp, "raw", None), "_sock", None)
    try:
        if sock:
            sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


# ── running ──────────────────────────────────────────────────────────────────
def computer_name() -> str:
    if platform.system() == "Darwin":
        name = subprocess.run(["scutil", "--get", "ComputerName"], capture_output=True, text=True).stdout.strip()
        if name:
            return name
    return socket.gethostname().split(".")[0] or "My computer"


def describe_system() -> str:
    cpu = platform.machine()
    if platform.system() == "Darwin":
        cpu = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"],
                             capture_output=True, text=True).stdout.strip() or cpu
    elif shutil.which("nvidia-smi"):
        gpus = subprocess.run(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
                              capture_output=True, text=True, timeout=10).stdout.strip().splitlines()
        cpu = ", ".join(gpus) or cpu
    return cpu


def ask(question: str) -> str:
    try:
        return term.ask(question)
    except EOFError:
        raise Problem("This needs to be run in a terminal, so you can answer its questions.")


def connect_new(server: str) -> dict:
    code = ask("Enter the code shown on the web page: ")
    found = api(server, "check", {"code": code})
    say()
    term.pairs([("Project", found["project"]), ("Account", found["account"])])
    say()
    term.marked("warn", "Whoever is signed in to that account will be able to run commands and use files\n"
                        "on this computer while this program is running. Only continue if it's yours.")
    say()
    folder = ask_folder(default_folder(found["project_id"], found["project"]))
    if os.path.isdir(folder) and os.listdir(folder):
        term.marked("note", "That folder already has files. They will be kept, and combined with the project's.")
    if ask(f"Connect {folder}? [y/N] ").lower() not in ("y", "yes"):
        raise Problem("Nothing was connected.")
    prepare_folder(folder)
    token = api(server, "pair", {"code": code, "name": computer_name(), "folder": folder})["token"]
    link = {"server": server, "project_id": found["project_id"], "project": found["project"],
            "folder": folder, "token": token, "copied": False}
    save_link(link)
    return link


def choose_link(links: list) -> dict:
    if len(links) == 1:
        return links[0]
    for number, link in enumerate(links, 1):
        say(f"  {number}. {link['project']}  ({link['folder']})")
    answer = ask("Which project? ")
    if not answer.isdigit() or not 1 <= int(answer) <= len(links):
        raise Problem("That isn't one of the choices.")
    return links[int(answer) - 1]


def stay_connected(link: dict, services: Services) -> None:
    hello = json.dumps({"name": computer_name(), "folder": link["folder"], "system": describe_system(), "sync": 1})
    url = link["server"].replace("http", "ws", 1) + "/code/connector/ws"
    wait, was_connected = 1, False
    while True:
        try:
            ws = WebSocket(url, {"Authorization": f"Bearer {link['token']}"})
            ws.send(hello)
            session = Session(services, ws)
            if was_connected:
                term.marked("ok", "Connected again")
            else:
                term.marked("ok", "Connected. Go back to the web page to work on this project.")
                say()
                term.pairs([("Project", link["project"]), ("Folder", link["folder"]),
                            ("Computer", f"{computer_name()} ({describe_system()})")])
                say()
                say("  What the web page does here is listed below. Press Ctrl-C to stop.", "dim")
                say()
            term.connected(link["project"])
            wait, was_connected = 1, True
            session.run()
            if session.unlinked:
                forget_link(link)
                raise Problem("This project was disconnected from the web page. Your files are still here.")
        except Refused as err:
            if err.status in (401, 403):
                forget_link(link)
                raise Problem("This connection is no longer valid. Get a new code on the web page.")
            reason = str(err)
        except (OSError, ValueError) as err:
            reason = str(err) or type(err).__name__
        if wait == 1:
            term.marked("warn", "The connection was lost" if was_connected else "Couldn't connect yet")
        term.waiting(reason, wait)
        wait = min(wait * 2, 30)


def main() -> None:
    parser = argparse.ArgumentParser(prog="sagitra", description="Connect this computer to a Sagitra code project.")
    parser.add_argument("--server", help="the address shown on the web page; connects a new project")
    parser.add_argument("--forget", action="store_true", help="remove saved connections from this computer")
    args = parser.parse_args()

    term.banner()
    if hasattr(os, "geteuid") and os.geteuid() == 0 and getpass.getuser() == "root" and sys.stdin.isatty():
        term.marked("warn", "Running as root lets the agent change anything on this computer.")
    if args.forget:
        for link in saved_links():
            forget_link(link)
        term.marked("ok", "Saved connections removed. Your project files were not touched.")
        return
    if not shutil.which("git"):
        raise Problem("Git is needed. On a Mac, run: xcode-select --install")
    platform_name()

    if args.server:
        link = connect_new(args.server.rstrip("/"))
        copy = keep_a_copy()
        say()
        term.marked("note", f"To reconnect later, run: python3 {copy}")
    elif links := saved_links():
        link = choose_link(links)
        # A folder that was deleted is filled again, not taken as "all deleted".
        link["copied"] = link.get("copied", False) and os.path.isdir(link["folder"])
        prepare_folder(check_folder(link["folder"]))
    else:
        raise Problem("Nothing is connected yet. Use the command shown on the web page.")

    if not link["copied"]:
        copy_from_cloud(link)
    services = Services(link, ensure_opencode())
    try:
        with term.working("Starting the coding agent") as step:
            settings = api(link["server"], "models", {})
            services.models, services.model = settings["models"], settings["default"]
            services.start_agent()
            step.done("Coding agent ready")
        threading.Thread(target=services.watch_agent, daemon=True).start()
        stay_connected(link, services)
    finally:
        services.stop()


def _terminated(*_) -> None:
    raise KeyboardInterrupt


if __name__ == "__main__":
    # SIGINT too: a shell starts background jobs with Ctrl-C switched off.
    for signum in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(signum, _terminated)
    try:
        main()
    except KeyboardInterrupt:
        term.quiet()
        say()
        term.marked("ok", "Stopped. The web page can no longer use this computer.")
    except Problem as err:
        term.quiet()
        say()
        term.marked("bad", str(err))
        sys.exit(1)
