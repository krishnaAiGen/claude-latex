"""Live probe for the Sprint 4-5 features that scenario tests don't reach.

`editor_eval.py` drives realistic editing turns; these features need specific
conditions instead — a mid-run message, a 3+ step request, a plan-mode flag, a
repeated call, an autonomous turn with no human. Each probe asserts the
OBSERVABLE contract over the real WebSocket.

Usage:
    python scripts/feature_probe.py --project <uuid> --token-file /tmp/tok
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys

import httpx
import websockets

BASE_HTTP = "http://127.0.0.1:8000"
BASE_WS = "ws://127.0.0.1:8000"
MODEL = "deepseek/deepseek-v4-flash-0731"

MAIN = """\\documentclass{article}
\\begin{document}
\\section{Introduction}
Transformers changed NLP.
\\section{Method}
We use a standard pipeline.
\\section{Conclusion}
We conclude.
\\end{document}
"""
BIB = "@article{vaswani2017,\n  title={Attention Is All You Need},\n  year={2017}\n}\n"


class Probe:
    def __init__(self, project: str, token: str):
        self.project, self.token = project, token
        self.http = httpx.AsyncClient(
            base_url=BASE_HTTP, headers={"Authorization": f"Bearer {token}"}, timeout=60
        )

    async def close(self):
        await self.http.aclose()

    async def reset(self, files: dict | None = None):
        files = files or {"main.tex": MAIN, "references.bib": BIB}
        for p in ("main.tex", "references.bib", "chapters/intro.tex", "chapters/method.tex",
                  "CONSTRAINTS.md"):
            await self.http.delete(f"/api/projects/{self.project}/files/{p}")
        for path, content in files.items():
            await self.http.put(
                f"/api/projects/{self.project}/files/{path}", json={"content": content}
            )

    async def turn(self, content: str, *, steer: str | None = None, timeout: int = 220, **extra):
        """Run one turn. Collects every frame; auto-accepts review cards unless
        the mode is autonomous (which should produce none). `steer` is sent a few
        seconds in, to exercise the mid-run inbox."""
        out = {
            "reviews": [], "applied": [], "todos": [], "steering_acks": [],
            "statuses": [], "final": "", "error": None,
        }
        async with websockets.connect(
            f"{BASE_WS}/ws?project_id={self.project}",
            subprotocols=["scholarsk.jwt.v1", self.token],
            max_size=None, open_timeout=30,
        ) as ws:
            payload = {
                "type": "chat_message", "content": content, "model": MODEL,
                "effort": "medium", "reasoning": "off",
                "context": {"active_file_path": "main.tex"},
            }
            payload.update(extra)
            await ws.send(json.dumps(payload))

            steer_task = None
            if steer:
                async def _steer():
                    await asyncio.sleep(6)
                    await ws.send(json.dumps({
                        "type": "chat_message", "content": steer, "model": MODEL,
                        "context": {"active_file_path": "main.tex"},
                    }))
                steer_task = asyncio.create_task(_steer())

            loop = asyncio.get_event_loop()
            deadline = loop.time() + timeout
            while loop.time() < deadline:
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=deadline - loop.time())
                except asyncio.TimeoutError:
                    out["error"] = "timeout"
                    break
                if isinstance(raw, (bytes, bytearray)):
                    continue  # Yjs binary sync shares this socket
                try:
                    m = json.loads(raw)
                except Exception:
                    continue
                t = m.get("type")
                if t == "edit_review":
                    out["reviews"].append(m.get("file_path"))
                    await ws.send(json.dumps({
                        "type": "edit_decision", "decision": "accept",
                        "edit_id": m.get("edit_id"),
                    }))
                elif t == "edit_applied":
                    out["applied"].append({"file": m.get("file_path"), "auto": m.get("auto")})
                elif t == "todo_update":
                    out["todos"].append(m.get("todos") or [])
                elif t == "steering_queued":
                    out["steering_acks"].append(m.get("message"))
                elif t == "tool_status":
                    out["statuses"].append(f"{m.get('step') or m.get('tool')}: {m.get('message','')}")
                elif t == "agent_response":
                    out["final"] = m.get("message") or ""
                    break
                elif t == "error":
                    out["error"] = f"{m.get('code')}: {m.get('message')}"
                    if m.get("code") != "agent_busy":
                        break
            if steer_task:
                steer_task.cancel()
        return out

    async def read(self, path: str) -> str:
        """S3 copy. NOTE: this is NOT where a live edit lands.

        An accepted edit is spliced into the live Y.Doc and persisted to the
        collab snapshot in Postgres; S3 is reconciled later by the compile path.
        So asserting on this after an edit tests the wrong source — use
        `grep_live` instead. Kept for asserting a file was NOT changed, where
        S3 is a valid lower bound.
        """
        r = await self.http.get(f"/api/projects/{self.project}/files/{path}")
        if r.status_code != 200:
            return ""
        return r.json().get("content", "")

    async def grep_live(self, needle: str) -> bool:
        """Whether `needle` is in the LIVE document, asked via the agent's own
        grep — which reads the Y.Doc, the same source edit_file writes to."""
        r = await self.turn(
            f"Search the project for the exact text {needle!r} and say only "
            "FOUND or NOTFOUND. Do not edit anything.",
            timeout=200,
        )
        return "FOUND" in r["final"].upper() and "NOTFOUND" not in r["final"].upper()


def check(name: str, ok: bool, detail: str = "") -> bool:
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  — {detail}" if detail else ""))
    return ok


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--token-file", required=True)
    ap.add_argument("--only", default="")
    args = ap.parse_args()

    p = Probe(args.project, open(args.token_file).read().strip())
    want = set(args.only.split(",")) if args.only else None
    results: list[bool] = []

    def selected(n):
        return want is None or n in want

    # ── 1. AUTONOMOUS = no human in the loop ────────────────────────────────
    if selected("autonomous"):
        print("\n[autonomous] edits apply with NO review card")
        await p.reset()
        r = await p.turn(
            "Add a one-sentence Discussion section before the Conclusion.",
            edit_mode="autonomous",
        )
        results += [
            check("no edit_review cards", len(r["reviews"]) == 0, f"{len(r['reviews'])} shown"),
            check("edit applied automatically", any(a["auto"] for a in r["applied"]),
                  str(r["applied"])),
            check("turn completed", bool(r["final"]) and not r["error"], r["error"] or ""),
            # Verified against the LIVE doc, not S3 — see Probe.read's note.
            check("live document actually changed", await p.grep_live("Discussion")),
        ]

    # ── 2. PLAN MODE = changes nothing ──────────────────────────────────────
    if selected("plan"):
        print("\n[plan] proposes a plan and cannot edit")
        await p.reset()
        before = await p.read("main.tex")
        r = await p.turn(
            "Rewrite the introduction to be much longer and add three citations.",
            plan_mode=True,
        )
        after = await p.read("main.tex")
        low = r["final"].lower()
        results += [
            check("no edit_review cards", len(r["reviews"]) == 0),
            check("nothing applied", len(r["applied"]) == 0, str(r["applied"])),
            check("document byte-identical", before == after),
            check("produced a plan", "plan" in low or "##" in r["final"],
                  r["final"][:80]),
        ]

    # ── 3. TODO list on a multi-step request ────────────────────────────────
    if selected("todo"):
        print("\n[todo] multi-step request produces a visible plan")
        await p.reset()
        r = await p.turn(
            "Three things please: add a Related Work section, add a Limitations "
            "section, and make sure the bibliography is loaded.",
            edit_mode="autonomous",
        )
        flat = [t for snap in r["todos"] for t in snap]
        results += [
            check("todo_update frames emitted", len(r["todos"]) > 0, f"{len(r['todos'])} update(s)"),
            check("at least 3 items", any(len(s) >= 3 for s in r["todos"]),
                  str([len(s) for s in r["todos"]])),
            check("items reach completed", any(t.get("status") == "completed" for t in flat)),
        ]

    # ── 4. STEERING mid-run ─────────────────────────────────────────────────
    if selected("steering"):
        print("\n[steering] a mid-run message is queued, not refused")
        await p.reset()
        r = await p.turn(
            "Add a long Discussion section, then a long Limitations section, then "
            "a long Future Work section.",
            steer="Actually stop after the Discussion section — skip the others.",
            edit_mode="autonomous",
        )
        results += [
            check("steering acknowledged", len(r["steering_acks"]) > 0, str(r["steering_acks"])),
            check("not rejected as agent_busy",
                  r["error"] is None or "agent_busy" not in str(r["error"]),
                  str(r["error"])),
        ]

    # ── 5. CONSTRAINTS remembered and reloaded ──────────────────────────────
    if selected("constraints"):
        print("\n[constraints] a standing rule persists to CONSTRAINTS.md")
        await p.reset()
        r = await p.turn(
            "Remember for this whole project: the paper must stay under 6 pages "
            "and use IEEE style. Do not edit anything yet.",
            edit_mode="autonomous",
        )
        saved = await p.read("CONSTRAINTS.md")
        results += [
            check("CONSTRAINTS.md written", bool(saved.strip()), saved[:70].replace("\n", " ")),
            check("contains the page limit", "6" in saved),
            check("contains the style", "ieee" in saved.lower()),
        ]

    await p.close()
    ok = sum(1 for r in results if r)
    print(f"\n{ok}/{len(results)} checks passed")
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
