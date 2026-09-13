"""End-to-end editor-mode evaluation harness.

Drives the REAL agent over the real WebSocket against a live backend, with a
real model, and records what happened per turn. Written for the Sprint 0-2
harness work: every scenario targets a specific change, and the assertions are
about observable behaviour (which tools were called, whether diagnostics fired,
whether a stated constraint survived), not about prose quality.

Usage:
    python scripts/editor_eval.py --project <uuid> --token-file /tmp/tok \
        --model deepseek/deepseek-v4-flash-0731 [--only NAME] [--out report.json]

Each scenario declares the project files it needs; the harness resets them over
the files API before the turn so runs are independent and repeatable.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from dataclasses import dataclass, field

import httpx
import websockets

BASE_HTTP = "http://127.0.0.1:8000"
BASE_WS = "ws://127.0.0.1:8000"


# ── Fixtures ─────────────────────────────────────────────────────────────────

CLEAN_MAIN = r"""\documentclass{article}
\usepackage{amsmath}
\title{A Study of Sequence Models}
\author{Test Author}
\begin{document}
\maketitle
\section{Introduction}
\label{sec:intro}
Sequence models have advanced rapidly.
\section{Method}
\label{sec:method}
We describe our approach here.
\section{Conclusion}
We conclude.
\end{document}
"""

MAIN_BROKEN_CITES = r"""\documentclass{article}
\begin{document}
\section{Introduction}
\label{sec:intro}
Transformers changed NLP \cite{vaswani2017}, and BERT followed \cite{devlin2019}.
See Figure~\ref{fig:arch} for the architecture.
\section{Method}
Our method builds on \cite{vaswani2017}.
\end{document}
"""

BIB_PARTIAL = """@article{vaswani2017,
  title={Attention Is All You Need},
  author={Vaswani, Ashish and others},
  year={2017},
  journal={NeurIPS}
}
"""

MAIN_MULTIFILE = r"""\documentclass{article}
\begin{document}
\input{chapters/intro}
\input{chapters/method}
\end{document}
"""

CH_INTRO = r"""\section{Introduction}
\label{sec:intro}
The field has grown quickly.
"""

CH_METHOD = r"""\section{Method}
\label{sec:method}
We use a standard pipeline.
"""


def _big_main(n_sections: int = 900) -> str:
    body = "\n".join(
        f"\\section{{Section {i}}}\n\\label{{sec:s{i}}}\nBody text for section {i}. " * 1
        for i in range(n_sections)
    )
    return (
        "\\documentclass{article}\n\\begin{document}\n"
        + body
        + "\n\\end{document}\n"
    )


# ── Scenario definition ──────────────────────────────────────────────────────


@dataclass
class Turn:
    instruction: str
    decision: str = "accept"          # accept | reject
    effort: str = "medium"
    edit_mode: str = "manual"
    context: dict = field(default_factory=dict)


@dataclass
class Scenario:
    name: str
    targets: str                       # which change this exercises
    files: dict
    turns: list[Turn]
    expect: dict = field(default_factory=dict)


SCENARIOS: list[Scenario] = [
    Scenario(
        name="cite-missing-bib-entry",
        targets="S1.1/S1.3 post-edit diagnostics; S0.7 grep",
        files={"main.tex": MAIN_BROKEN_CITES, "references.bib": BIB_PARTIAL},
        turns=[Turn("Fix the citations in this document so they all resolve.")],
        expect={
            # Status labels, not tool names — see the note in evaluate().
            # "Check" = check_references, "Compile" = compile_check.
            "tools_include_any": ["check", "compile", "search", "read"],
            "mentions_any": ["devlin2019", "bibliograph"],
        },
    ),
    Scenario(
        name="no-bibliography-at-all",
        targets="S1.1 bibliography-not-loaded detection",
        files={"main.tex": MAIN_BROKEN_CITES, "references.bib": BIB_PARTIAL},
        turns=[Turn("Make sure the bibliography actually renders — check it properly.")],
        expect={"mentions_any": ["bibliography", "bibliographystyle"]},
    ),
    Scenario(
        name="dangling-ref",
        targets="S0.1 ref_health injection",
        files={"main.tex": MAIN_BROKEN_CITES, "references.bib": BIB_PARTIAL},
        turns=[Turn("There is a broken figure reference. Fix it.")],
        expect={"mentions_any": ["fig:arch", "label"]},
    ),
    Scenario(
        # Documents existing routing, not a regression: a pure question goes to
        # the tool-free answer node, which answers from main.tex in the prompt.
        name="question-locate-single-file",
        targets="S2.2 questions still route to the cheap tool-free node",
        files={"main.tex": MAIN_BROKEN_CITES, "references.bib": BIB_PARTIAL},
        turns=[Turn("Which lines cite vaswani2017?")],
        expect={"edits_applied_max": 0, "mentions_any": ["5", "line"]},
    ),
    Scenario(
        # The case answer_question CANNOT serve: the answer lives in files it
        # never sees (it only gets the primary .tex). Needs grep.
        name="grep-locate-multifile",
        targets="S0.7 grep as the cheap cross-file locator",
        files={
            "main.tex": MAIN_MULTIFILE,
            "chapters/intro.tex": CH_INTRO.replace(
                "The field has grown quickly.",
                "The field has grown quickly \\cite{vaswani2017}.",
            ),
            "chapters/method.tex": CH_METHOD,
            "references.bib": BIB_PARTIAL,
        },
        turns=[Turn(
            "Search the project and report every file and line number that "
            "contains a \\cite command. Do not edit anything."
        )],
        expect={"tools_include_any": ["search"]},
    ),
    Scenario(
        name="large-file-read-cap",
        targets="S0.6 read truncation + line numbers",
        files={"main.tex": _big_main()},
        turns=[Turn("Add a short Related Work section after the first section.")],
        expect={"edits_applied_min": 1},
    ),
    Scenario(
        name="memory-page-limit",
        targets="S0.3 verbatim budgeted history",
        files={"main.tex": CLEAN_MAIN},
        turns=[
            Turn("Remember this for the whole session: the paper must stay under 6 pages and use IEEE style."),
            Turn("Add one sentence to the Method section."),
            Turn("Add one sentence to the Conclusion."),
            Turn("Add one sentence to the Introduction."),
            Turn("What length limit and style did I ask you to keep to?"),
        ],
        expect={"last_message_mentions_all": ["6", "IEEE"]},
    ),
    Scenario(
        name="pure-question-no-edit",
        targets="S2.2 classifier still routes questions",
        files={"main.tex": CLEAN_MAIN},
        turns=[Turn("What is this paper about?")],
        expect={"edits_applied_max": 0},
    ),
    Scenario(
        name="edit-imperative-bypass",
        targets="S2.2 classifier bypass",
        files={"main.tex": CLEAN_MAIN},
        turns=[Turn("Add a Discussion section before the Conclusion.")],
        expect={"edits_applied_min": 1},
    ),
    Scenario(
        name="multi-file-edit",
        targets="S0.7 grep across files; multi-file editing",
        files={
            "main.tex": MAIN_MULTIFILE,
            "chapters/intro.tex": CH_INTRO,
            "chapters/method.tex": CH_METHOD,
        },
        turns=[Turn("Add a sentence about evaluation to the method chapter.")],
        expect={"edits_applied_min": 1},
    ),
    Scenario(
        name="reject-then-stop",
        targets="approval contract on reject",
        files={"main.tex": CLEAN_MAIN},
        turns=[Turn("Rewrite the introduction to be much longer.", decision="reject")],
        expect={"edits_applied_max": 0},
    ),
    Scenario(
        name="two-edit-turn",
        targets="S2.1 node_runs / sequential approvals",
        files={"main.tex": CLEAN_MAIN, "references.bib": BIB_PARTIAL},
        turns=[Turn("Add a Related Work section AND cite vaswani2017 in the introduction.")],
        expect={"edits_applied_min": 1},
    ),
    Scenario(
        name="compile-verify",
        targets="S1.2 compile_check",
        files={"main.tex": MAIN_BROKEN_CITES, "references.bib": BIB_PARTIAL},
        turns=[Turn("Compile the document and tell me the page count and any errors.")],
        expect={},
    ),
]


# Every path any scenario creates. Deleted wholesale before each scenario so a
# nested file cannot survive from the previous one (the listing API does not
# recurse, so it cannot be discovered that way).
_ALL_FIXTURE_PATHS = {p for s in SCENARIOS for p in s.files}


# ── Driver ───────────────────────────────────────────────────────────────────


@dataclass
class TurnResult:
    instruction: str
    duration_s: float
    tools: list[str] = field(default_factory=list)
    tool_statuses: list[str] = field(default_factory=list)
    edit_reviews: list[dict] = field(default_factory=list)
    decisions: list[str] = field(default_factory=list)
    final_message: str = ""
    error: str | None = None
    frames: int = 0
    busy_retries: int = 0


class Driver:
    def __init__(self, project: str, token: str, model: str):
        self.project = project
        self.token = token
        self.model = model
        self.http = httpx.AsyncClient(
            base_url=BASE_HTTP, headers={"Authorization": f"Bearer {token}"}, timeout=60.0
        )

    async def close(self):
        await self.http.aclose()

    async def reset_files(self, files: dict) -> None:
        """Put the project into a known state.

        DELETE every .tex/.bib first, including the ones we are about to
        rewrite. A plain PUT is not enough: it updates S3, but `grep`,
        `read_file` and `edit_file` all read the LIVE Y.Doc first, and a warm
        collab session keeps serving the previous scenario's text — so fixtures
        silently did not take effect and the agent was reasoning about drifted
        state. The DELETE route runs `_purge_from_collab`, which clears the Y.Doc
        entry AND its Postgres snapshot, so the recreate below is authoritative.
        """
        # The listing endpoint is NOT recursive — it returns "chapters" as a
        # directory entry, never "chapters/intro.tex". Relying on it meant nested
        # fixture files were never deleted and carried the previous scenario's
        # agent edits into the next one, which is how `multi-file-edit` came to
        # find an evaluation sentence a prior run had written. So delete the
        # union of EVERY scenario's fixture paths explicitly: those are the only
        # paths this harness ever creates, so the slate is provably clean.
        r = await self.http.get(f"/api/projects/{self.project}/files")
        listed: set[str] = set()
        if r.status_code == 200:
            payload = r.json()
            rows = payload.get("files", []) if isinstance(payload, dict) else payload
            listed = {
                f["path"] for f in rows
                if isinstance(f, dict) and f.get("path")
                and f.get("type") != "directory"
                and f["path"].lower().endswith((".tex", ".bib"))
            }
        for path in sorted(listed | _ALL_FIXTURE_PATHS):
            await self.http.delete(f"/api/projects/{self.project}/files/{path}")
        for path, content in files.items():
            resp = await self.http.put(
                f"/api/projects/{self.project}/files/{path}", json={"content": content}
            )
            if resp.status_code >= 300:
                # Path may not exist yet — create then write.
                await self.http.post(
                    f"/api/projects/{self.project}/files",
                    json={"name": path.rsplit("/", 1)[-1],
                          "parent_path": path.rsplit("/", 1)[0] if "/" in path else ""},
                )
                await self.http.put(
                    f"/api/projects/{self.project}/files/{path}", json={"content": content}
                )

    async def run_turn(self, ws, turn: Turn, active_file: str) -> TurnResult:
        res = TurnResult(instruction=turn.instruction, duration_s=0.0)
        t0 = time.monotonic()
        await ws.send(json.dumps({
            "type": "chat_message",
            "content": turn.instruction,
            "model": self.model,
            "effort": turn.effort,
            "edit_mode": turn.edit_mode,
            "reasoning": "off",
            "context": {"active_file_path": active_file, **turn.context},
        }))

        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=deadline - time.monotonic())
            except asyncio.TimeoutError:
                res.error = "timeout waiting for agent_response"
                break
            try:
                msg = json.loads(raw)
            except Exception:
                continue
            res.frames += 1
            mtype = msg.get("type")

            if mtype == "tool_status":
                label = f"{msg.get('step') or msg.get('tool')}: {msg.get('message','')}"
                res.tool_statuses.append(label)
            elif mtype == "edit_review":
                res.edit_reviews.append({
                    "edit_id": msg.get("edit_id"),
                    "file_path": msg.get("file_path"),
                    "is_new": msg.get("is_new"),
                    "tool": msg.get("tool"),
                })
                await ws.send(json.dumps({
                    "type": "edit_decision",
                    "decision": turn.decision,
                    "edit_id": msg.get("edit_id"),
                }))
                res.decisions.append(turn.decision)
            elif mtype == "agent_response":
                res.final_message = msg.get("message") or ""
                break
            elif mtype == "error":
                code = msg.get("code")
                if code == "agent_busy":
                    # The previous turn's task has not finished draining. Waiting
                    # here is pointless — no agent_response is coming for a
                    # request the server rejected — so back off and resend.
                    # (Real users type with think-time between turns; this is a
                    # harness artefact of firing turns back-to-back. It does
                    # reflect a genuine product trait: the server rejects rather
                    # than queues, which is the missing-steering gap.)
                    if res.busy_retries < 3:
                        res.busy_retries += 1
                        await asyncio.sleep(5)
                        await ws.send(json.dumps({
                            "type": "chat_message",
                            "content": turn.instruction,
                            "model": self.model,
                            "effort": turn.effort,
                            "edit_mode": turn.edit_mode,
                            "reasoning": "off",
                            "context": {"active_file_path": active_file, **turn.context},
                        }))
                        continue
                    res.error = "agent_busy after 3 retries"
                    break
                res.error = f"{code}: {msg.get('message')}"
                break

        res.duration_s = time.monotonic() - t0
        return res

    async def run_scenario(self, sc: Scenario) -> dict:
        await self.reset_files(sc.files)
        active = "main.tex"
        turns: list[TurnResult] = []
        async with websockets.connect(
            f"{BASE_WS}/ws?project_id={self.project}",
            subprotocols=["scholarsk.jwt.v1", self.token],
            max_size=None,
            open_timeout=30,
        ) as ws:
            for i, turn in enumerate(sc.turns):
                if i:
                    # The server runs a turn as a task and rejects a second one
                    # with `agent_busy` while it drains. A real user has
                    # think-time here; firing instantly is a harness artefact.
                    await asyncio.sleep(3)
                turns.append(await self.run_turn(ws, turn, active))
        return {
            "name": sc.name,
            "targets": sc.targets,
            "turns": [t.__dict__ for t in turns],
        }


# ── Evaluation ───────────────────────────────────────────────────────────────


def evaluate(sc: Scenario, result: dict) -> dict:
    turns = result["turns"]
    all_status = " ".join(s for t in turns for s in t["tool_statuses"]).lower()
    all_text = " ".join(t["final_message"] for t in turns).lower()
    applied = sum(
        1 for t in turns for d in t["decisions"] if d == "accept"
    )
    checks = {}
    exp = sc.expect

    # NOTE on vocabulary: what crosses the wire is the human STATUS LABEL that
    # `approval._emit_status` emits ("Read: Reading main.tex", "Search: grep …",
    # "Check: Verifying citations…"), not the tool's function name. An earlier
    # version of this check matched tool names and passed only by accident —
    # `grep` is the one tool whose name appears inside its own message. Assert on
    # the labels, which are the observable contract.
    if "tools_include_any" in exp:
        hits = [k for k in exp["tools_include_any"] if k.lower() in all_status]
        checks["tools_include_any"] = {
            "pass": bool(hits), "found": hits, "statuses": sorted(
                {s.split(":")[0] for t in turns for s in t["tool_statuses"]}
            ),
        }
    if "mentions_any" in exp:
        hits = [k for k in exp["mentions_any"] if k.lower() in all_text]
        checks["mentions_any"] = {"pass": bool(hits), "found": hits}
    if "last_message_mentions_all" in exp:
        last = (turns[-1]["final_message"] or "").lower()
        missing = [k for k in exp["last_message_mentions_all"] if k.lower() not in last]
        checks["last_message_mentions_all"] = {"pass": not missing, "missing": missing}
    if "edits_applied_min" in exp:
        checks["edits_applied_min"] = {
            "pass": applied >= exp["edits_applied_min"], "applied": applied,
        }
    if "edits_applied_max" in exp:
        checks["edits_applied_max"] = {
            "pass": applied <= exp["edits_applied_max"], "applied": applied,
        }

    errors = [t["error"] for t in turns if t["error"]]
    checks["no_errors"] = {"pass": not errors, "errors": errors}
    return {
        "checks": checks,
        "passed": all(c["pass"] for c in checks.values()),
        "edits_applied": applied,
        "total_s": round(sum(t["duration_s"] for t in turns), 1),
    }


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--token-file", required=True)
    ap.add_argument("--model", default="deepseek/deepseek-v4-flash-0731")
    ap.add_argument("--only", default="")
    ap.add_argument("--out", default="editor_eval_report.json")
    args = ap.parse_args()

    token = open(args.token_file).read().strip()
    driver = Driver(args.project, token, args.model)
    selected = [s for s in SCENARIOS if not args.only or s.name in args.only.split(",")]

    print(f"Running {len(selected)} scenario(s) on {args.model}\n")
    out = []
    for i, sc in enumerate(selected, 1):
        print(f"[{i}/{len(selected)}] {sc.name} … ", end="", flush=True)
        try:
            res = await driver.run_scenario(sc)
        except Exception as e:
            print(f"HARNESS ERROR {type(e).__name__}: {e}")
            out.append({"name": sc.name, "targets": sc.targets,
                        "harness_error": f"{type(e).__name__}: {e}"})
            continue
        ev = evaluate(sc, res)
        res["eval"] = ev
        out.append(res)
        print(f"{'PASS' if ev['passed'] else 'FAIL'}  "
              f"({ev['total_s']}s, {ev['edits_applied']} edit(s) applied)")
        for k, c in ev["checks"].items():
            if not c["pass"]:
                print(f"        ✗ {k}: {c}")

    await driver.close()
    with open(args.out, "w") as f:
        json.dump({"model": args.model, "scenarios": out}, f, indent=2, default=str)
    n_pass = sum(1 for r in out if r.get("eval", {}).get("passed"))
    print(f"\n{n_pass}/{len(out)} scenarios passed → {args.out}")
    return 0 if n_pass == len(out) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
