"""Run Python for the LaTeX editor inside the code-mode sandbox.

Model-written code never runs on this host: it goes to the same hardened
container code mode uses. Files travel through the supervisor's existing HTTP
API, which only carries text, so everything is base64 both ways.

Two deliberate choices:
  * the sandbox is started WITHOUT an LLM-gateway token. A plotting script has no
    use for one, and a script steered by hostile text in a paper could spend it.
  * this talks to the orchestrator directly, never through the "connect my
    computer" routing, so an editor turn cannot run code on somebody's machine.
"""
from __future__ import annotations

import base64
import json
import logging
import uuid
from dataclasses import dataclass, field

from app.config import settings
from app.services.sandbox_client import SandboxUnavailable, orchestrator, sandbox_id_for

logger = logging.getLogger("editor_sandbox")

MAX_INPUT_BYTES = 5 * 1024 * 1024        # per file; the supervisor caps a write at 8MB of text
MAX_OUTPUT_FILES = 12
MAX_OUTPUT_FILE_BYTES = 8 * 1024 * 1024
MAX_TIMEOUT_S = 120

# Paper-ready defaults, applied through matplotlib's own config file so a script
# that sets nothing still looks right. fonttype 42 matters: matplotlib's default
# embeds Type 3 fonts, which IEEE and ACM reject at submission.
_MATPLOTLIBRC = """backend: Agg
pdf.fonttype: 42
ps.fonttype: 42
figure.figsize: 3.5, 2.6
figure.constrained_layout.use: True
savefig.dpi: 300
savefig.bbox: tight
font.size: 8
axes.labelsize: 8
axes.titlesize: 8
legend.fontsize: 7
xtick.labelsize: 7
ytick.labelsize: 7
axes.spines.top: False
axes.spines.right: False
axes.prop_cycle: cycler('color', ['0072B2', 'D55E00', '009E73', 'CC79A7', 'E69F00', '56B4E9', '000000'])
"""

# Runs INSIDE the sandbox. Standard library only.
_RUNNER = r'''
import base64, hashlib, json, os, signal, subprocess, sys
RUN = os.path.dirname(os.path.abspath(__file__))
WORK, OUT = os.path.join(RUN, "work"), os.path.join(RUN, "out")
job = json.load(open(os.path.join(RUN, "job.json")))
os.makedirs(WORK, exist_ok=True); os.makedirs(OUT, exist_ok=True)

def digest(p):
    with open(p, "rb") as f:
        return hashlib.sha1(f.read()).hexdigest()

before = {}
for i, rel in enumerate(job["inputs"]):
    dest = os.path.join(WORK, rel)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with open(os.path.join(RUN, "in", str(i))) as f, open(dest, "wb") as g:
        g.write(base64.b64decode(f.read()))
    before[rel] = digest(dest)
for rel in job["outputs"]:
    os.makedirs(os.path.dirname(os.path.join(WORK, rel)), exist_ok=True)

# An image built before the plotting stack was added still works: install once
# into the persistent home volume.
need = [m for m in ("numpy", "matplotlib", "pandas", "scipy")
        if subprocess.run([sys.executable, "-c", "import " + m], capture_output=True).returncode]
if need:
    subprocess.run([sys.executable, "-m", "pip", "install", "--user", "-q",
                    "--break-system-packages", *need, "openpyxl"], capture_output=True, timeout=150)

env = dict(os.environ, MATPLOTLIBRC=os.path.join(RUN, "matplotlibrc"), PYTHONDONTWRITEBYTECODE="1")
timed_out = False
with open(os.path.join(RUN, "so"), "wb") as so, open(os.path.join(RUN, "se"), "wb") as se:
    p = subprocess.Popen([sys.executable, os.path.join(RUN, "script.py")], cwd=WORK, env=env,
                         stdin=subprocess.DEVNULL, stdout=so, stderr=se, start_new_session=True)
    try:
        code = p.wait(timeout=job["timeout"])
    except subprocess.TimeoutExpired:
        timed_out, code = True, 124
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass

def tail(name, n):
    with open(os.path.join(RUN, name), "rb") as f:
        b = f.read()
    t = b[-n:].decode("utf-8", "replace")
    return t if len(b) <= n else "[earlier output cut]\n" + t

found = []
for root, dirs, names in os.walk(WORK):
    dirs[:] = [d for d in dirs if d not in ("__pycache__",) and not d.startswith(".")]
    for name in sorted(names):
        full = os.path.join(root, name)
        rel = os.path.relpath(full, WORK)
        if os.path.islink(full) or not os.path.isfile(full):
            continue
        if rel in before and before[rel] == digest(full):
            continue
        found.append(rel)
# Files that were asked for come first, so a limit never drops one of them.
found.sort(key=lambda r: (r not in job["outputs"], r))
files, skipped = [], []
for rel in found:
    full = os.path.join(WORK, rel)
    size = os.path.getsize(full)
    if len(files) >= job["max_files"] or size > job["max_bytes"]:
        skipped.append("%s (%d bytes)" % (rel, size)); continue
    idx, chunks = len(files), 0
    with open(full, "rb") as f:
        while True:
            block = f.read(1200000)
            if not block and chunks:
                break
            with open(os.path.join(OUT, "%d.%d" % (idx, chunks)), "w") as g:
                g.write(base64.b64encode(block).decode("ascii"))
            chunks += 1
    files.append({"path": rel, "chunks": chunks})
with open(os.path.join(OUT, "manifest.json"), "w") as f:
    json.dump({"exit_code": code, "timed_out": timed_out, "stdout": tail("so", 12000),
               "stderr": tail("se", 6000), "files": files, "skipped": skipped}, f)
'''


@dataclass
class SandboxRun:
    exit_code: int
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    files: dict[str, bytes] = field(default_factory=dict)
    skipped: list[str] = field(default_factory=list)


def is_configured() -> bool:
    return bool(settings.code_mode and settings.orchestrator_token)


async def _fs(sandbox_id: str, route: str, *, method: str = "POST", **kw) -> dict:
    resp = await orchestrator.call(sandbox_id, "supervisor", route, method=method, **kw)
    if resp.status_code >= 400:
        raise SandboxUnavailable(f"sandbox file transfer failed (HTTP {resp.status_code})")
    return resp.json()


async def run_python(
    owner_id: str, project_id: str, code: str,
    inputs: dict[str, bytes], outputs: list[str], timeout: int = 60,
) -> SandboxRun:
    """Run `code` with `inputs` laid out at their project-relative paths. Returns
    every file it created or changed. Raises SandboxUnavailable."""
    timeout = max(5, min(int(timeout or 60), MAX_TIMEOUT_S))
    await orchestrator.ensure_sandbox(owner_id, project_id, gateway=False)
    sid = sandbox_id_for(owner_id, project_id)
    run = f".editor-runs/{uuid.uuid4().hex}"

    async def write(name: str, content: str) -> None:
        await _fs(sid, "fs/write", json_body={"path": f"{run}/{name}", "content": content})

    try:
        names = sorted(inputs)
        for i, name in enumerate(names):
            await write(f"in/{i}", base64.b64encode(inputs[name]).decode("ascii"))
        await write("job.json", json.dumps({
            "inputs": names, "outputs": outputs, "timeout": timeout,
            "max_files": MAX_OUTPUT_FILES, "max_bytes": MAX_OUTPUT_FILE_BYTES,
        }))
        await write("matplotlibrc", _MATPLOTLIBRC)
        await write("script.py", code)
        await write("runner.py", _RUNNER)

        # 160s of headroom covers the one-off install on an older image.
        res = await orchestrator.exec(sid, "python3 runner.py", cwd=run, timeout=timeout + 160)
        if res.get("exit_code"):
            raise SandboxUnavailable(
                f"the sandbox could not run the script: {(res.get('stderr') or '')[-400:]}"
            )

        async def read(name: str) -> str:
            got = await _fs(sid, "fs/read", method="GET", params={"path": f"{run}/out/{name}"})
            return got.get("content", "")

        report = json.loads(await read("manifest.json"))
        result = SandboxRun(
            exit_code=int(report["exit_code"]), stdout=report["stdout"], stderr=report["stderr"],
            timed_out=bool(report["timed_out"]), skipped=list(report["skipped"]),
        )
        for i, f in enumerate(report["files"]):
            blocks = [base64.b64decode(await read(f"{i}.{c}")) for c in range(f["chunks"])]
            result.files[f["path"]] = b"".join(blocks)
        return result
    finally:
        try:
            await _fs(sid, "fs/delete", json_body={"path": run})
        except Exception:  # the sandbox may have gone away; its volume is reaped with it
            logger.warning("could not clean up sandbox run %s", run)
