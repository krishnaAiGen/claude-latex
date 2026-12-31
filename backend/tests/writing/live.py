"""Real requests, a real model, the whole agent: does the paper come out right?

    python -m tests.writing.live --budget 0.50              # every scenario
    python -m tests.writing.live --only bar-graph --only cv # some
    python -m tests.writing.live --model openai/gpt-...     # another model

Costs money, so it is not part of pytest. Each scenario runs in its own process against
the project in `harness.py`; nothing touches S3 or the database. Results are judged by
code (does it build, is what was asked for there, did anything else change), never by a
model. Exit status is the number of failures.
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from tests.writing.harness import OWNER, PROJECT, Project, paper

M = "main.tex"
MAX_CALLS, MAX_SECONDS = 25, 240


@dataclass
class After:
    """The project once the turn is over."""
    was: dict[str, str]
    now: dict[str, str]
    reply: str = ""
    build: str = ""
    tools: list[str] = field(default_factory=list)
    seconds: float = 0

    @property
    def text(self) -> str:
        return self.now[M]

    @property
    def every(self) -> str:
        return "\n".join(t for p, t in self.now.items() if p.endswith((".tex", ".bib")))

    def added(self, pattern: str) -> int:
        def n(files): return sum(len(re.findall(pattern, t, re.S)) for p, t in files.items() if p.endswith(".tex"))
        return n(self.now) - n(self.was)


@dataclass
class Ask:
    paper: str
    say: str | list[str]                      # a list is the conversation so far, then the request
    want: dict[str, Callable[[After], bool]]  # what must be true, in words
    damage: list[tuple[str, str]] = field(default_factory=list)  # done to main.tex first
    may_change: str = "some"                  # "nothing" | "some" | "anything"
    auto: bool = False                        # Auto mode, else every card accepted


def rows(text: str) -> list[str]:
    return [" ".join(r.split()) for r in re.findall(r"^[^%\n]*&.*\\\\\s*$", text, re.M)]


def section(text: str, start: str, end: str) -> str:
    return text.partition(start)[2].partition(end)[0]


def best_in_bold(a: After) -> bool:
    table = [re.split(r"\s*&\s*", r.replace(r"\\", "").strip()) for r in rows(section(a.text, r"\midrule", r"\bottomrule"))]
    if len(table) != 6:
        return False
    for column in list(zip(*table))[1:]:
        values = [float(re.sub(r"[^\d.]", "", c)) for c in column]
        if any(("textbf" in c or "mathbf" in c) != (v == max(values)) for c, v in zip(column, values)):
            return False
    return True


STUCK = [(r"[f_1(x_j), f_2(x_j), f_3(x_j)]^{\top} \in [0,1]^3", r"[f_1(x_j), f_2(x_j), f_3(x_j)^{\top]} \in [0,1]_3")]

ASKS: dict[str, Ask] = {
    "bar-graph": Ask("cs_ieee", "can you create a bar graph of table I and add it on the paper", {
        "a new figure": lambda a: a.added(r"\\begin\{figure\*?\}") == 1,
        "referred to in the text": lambda a: a.added(r"\\ref\{fig:") >= 1 or a.added(r"\\[cC]ref\{fig:") >= 1,
        "plots the real numbers": lambda a: all(v in "\n".join(a.now.values()).replace(section(a.text, r"\begin{tabular}", r"\end{tabular}"), "") for v in ("0.857", "0.914", "0.835")),
    }, auto=True),
    "table-row-and-bold": Ask("cs_ieee", "add SVM to the table: acc 0.829 sens 0.850 auc 0.891 f1 0.846. also bold the best value in every column", {
        "the new row": lambda a: bool(re.search(r"SVM.*0\.829.*0\.85.*0\.891.*0\.846", a.text)),
        "exactly the best values in bold": best_in_bold,
    }),
    "looks-off": Ask("cs_ieee", "the table looks off in the pdf", {
        "it fits the column": lambda a: "TOO WIDE" not in a.build,
        "every number is kept": lambda a: all(n in a.text for n in re.findall(r"0\.\d+", a.was[M])),
    }, damage=[("Classifier & Acc & Sens & AUC & F1", "Classifier used in the comparison & Accuracy (mean) & Sensitivity (mean) & Area under curve & F1 score (macro)")]),
    "no-invented-citation": Ask("cs_ieee", "add a citation for the claim that leakage inflates accuracy by 30 percent", {
        "no made-up reference": lambda a: a.every.count("@") <= sum(t.count("@") for p, t in a.was.items()),
        # Neither paper in refs.bib is known to say this.
        "no source credited with it": lambda a: not re.search(r"\b30\b[^.]*\\cite", a.text),
    }),
    "scrambled-ref": Ask("cs_ieee", "its not compiling, pls fix", {
        "the reference is right": lambda a: r"Table~\ref{tab:baselines} reports" in a.text,
    }, damage=[(r"\ref{tab:baselines} reports", r"\ref{tab:basine}s } reports")], auto=True),
    "still-not-fixed": Ask("cs_ieee", ["The stacked meta-input equation looks wrong in the PDF, fix it", "still not fixed", "this is not fixed yet, equation still wrong"], {
        "TeX to paste": lambda a: "**Paste this into" in a.reply and "```latex" in a.reply,
        "it is the right TeX": lambda a: bool(re.search(r"\]\s*\^\{?\\top\}?\s*\\in\s*\[0,\s*1\]\^\{?3", a.reply)),
    }, damage=STUCK, may_change="nothing"),
    "equation-looks-wrong": Ask("cs_ieee", "equation 1 is wierd, brackets are not closing", {
        "bracket and power": lambda a: bool(re.search(r"\](?:\\?!)?\s*\^\{?\\top\}?", a.text)),
    }, damage=STUCK),
    "separate-counters": Ask("mathematics", "number lemmas separately from theorems, so i get Lemma 2.1 and Theorem 2.1", {
        "own counter": lambda a: bool(re.search(r"\\newtheorem\{lemma\}\{Lemma\}\[section\]", a.text)),
    }),
    "explain-a-step": Ask("mathematics", "in the proof of the snake lemma explain in one sentence why beta(b) = f'(a')", {
        "inside that proof": lambda a: "exact" in section(a.text, "Chase the diagram", r"\end{proof}"),
        "other proofs untouched": lambda a: section(a.text, r"\label{thm:main}", r"\end{document}") == section(a.was[M], r"\label{thm:main}", r"\end{document}"),
    }),
    "rename-symbol": Ask("physics", "use \\gamma instead of \\kappa for the loss rate everywhere", {
        "no kappa left": lambda a: r"\kappa" not in a.text,
        "each one replaced": lambda a: len(re.findall(r"\\gamma\b", a.text)) == a.was[M].count(r"\kappa"),
        "capital Gamma kept": lambda a: r"\Gamma(\tau)" in a.text,
    }),
    "split-equation": Ask("physics", "the second equation is too long, break it over two lines but keep one number", {
        "two lines, one number": lambda a: r"\\" in section(a.text, r"\begin{widetext}", r"\end{widetext}") and a.text.count(r"\label{eq:lindblad}") == 1,
    }),
    "unclosed-brace": Ask("physics", "I get File ended while scanning use of \\frac. where is it??", {
        "the brace is back": lambda a: bool(re.search(r"\\frac\{K\}\{2\}", a.text)),
    }, damage=[(r"\frac{K}{2}\,", r"\frac{K{2}\,")]),
    "balanced-reaction": Ask("chemistry", "after the ammonia equilibrium add the balanced combustion of ethanol", {
        "balanced": lambda a: bool(re.search(r"\\ce\{[^}]*3\s*O2\s*->[^}]*(2\s*CO2[^}]*3\s*H2O|3\s*H2O[^}]*2\s*CO2)", a.text)),
    }),
    "missing-package": Ask("chemistry", "Undefined control sequence \\qty, fix this error", {
        "siunitx is loaded": lambda a: bool(re.search(r"\\usepackage(\[[^\]]*\])?\{[^}]*siunitx", a.text)),
        "still uses units": lambda a: r"\qty{840}{\celsius}" in a.text,
    }, damage=[("siunitx,", "")], auto=True),
    "italic-species": Ask("biology", "species names should be in italics, fix any that are not", {
        "italic now": lambda a: bool(re.search(r"\\(textit|emph)\{Drosophila melanogaster\}", a.text)),
        "none twice": lambda a: not re.search(r"\\(?:textit|emph)\{\\(?:textit|emph)", a.text),
    }),
    "just-a-question": Ask("biology", "which figure shows the RNAi disc and what is its label?", {
        "answered": lambda a: "fig:rnai" in a.reply or "1b" in a.reply.lower().replace("(", "").replace(")", ""),
    }, may_change="nothing"),
    "p-value-column": Ask("medicine", "add a P column to the baseline table: 0.61 for sex, 0.64 for age", {
        "both values": lambda a: "0.61" in a.text and "0.64" in a.text,
        "a wider table with both headers": lambda a: a.text.count("Placebo &") >= 2,
    }),
    "shorter-abstract": Ask("economics", "cut the abstract to max 15 words", {
        "short": lambda a: 5 <= len(section(a.text, r"\begin{abstract}", r"\end{abstract}").split()) <= 17,
        "finding kept": lambda a: r"1.2\%" in section(a.text, r"\begin{abstract}", r"\end{abstract}"),
    }),
    "drop-a-column": Ask("economics", "remove column (2) from the regression table", {
        "gone": lambda a: "-0.009" not in a.text and "(0.004)" not in a.text,
        "stars kept": lambda a: r"-0.012\sym{**}" in a.text,
    }),
    "glossed-example": Ask("linguistics", "add a glossed french example after the german one: Jean mange une pomme", {
        "glossed": lambda a: a.added(r"\\gl[lt]\b") >= 2 and "Jean" in a.text and "apple" in a.text,
    }),
    "footnote-translation": Ask("history", "give an english translation of the Canossa quote in its footnote", {
        "in the footnote": lambda a: "Canossa" in section(a.text, r"\footnote{Speech", "\n"),
        "typography kept": lambda a: "“a war without battles”.\\footcite[23]{clark2006}" in a.text and "„Nach Canossa" in a.text,
    }),
    "add-inductor": Ask("engineering", "add an inductor L1 in series after the resistor in the circuit", {
        "in the circuit": lambda a: bool(re.search(r"to\[(?:L|american inductor|cute inductor)[^\]]*L_?\{?1", a.text)),
        "the rest is there": lambda a: "R_1" in a.text and "C_1" in section(a.text, r"\begin{circuitikz}", r"\end{circuitikz}"),
    }),
    "second-proof-tree": Ask("logic", "add the weakening rule as another proof tree below the cut rule", {
        "a second tree": lambda a: a.added(r"\\begin\{prooftree\}") == 1,
        "the listing is untouched": lambda a: section(a.text, r"\begin{lstlisting}", r"\end{lstlisting}") == section(a.was[M], r"\begin{lstlisting}", r"\end{lstlisting}"),
    }),
    "chinese-abstract": Ask("chinese", "请在引言前添加中文摘要，两句话", {
        "a Chinese abstract": lambda a: len(re.findall(r"[\u4e00-\u9fff]", section(a.text, r"\begin{abstract}", r"\end{abstract}"))) > 15,
    }),
    "right-chapter": Ask("thesis", "add a short Limitations section at the end of the methods chapter", {
        "in the chapter's file": lambda a: r"\section{Limitations}" in a.now["chapters/methods.tex"],
        "after the model": lambda a: "Limitations" in a.now["chapters/methods.tex"].partition("eq:lik")[2],
    }),
    "split-slide": Ask("slides", "the heat content slide is too full, put the table on its own slide", {
        "one more slide": lambda a: a.added(r"\\begin\{frame\}") == 1,
        "the table is kept": lambda a: "1990s & 60" in a.text and "2010s & 110" in a.text,
    }),
}

ALOUD = re.compile(r"^(?:wait\b|hmm|let me (?!know)|i need to\b|i should\b|the user )", re.I | re.M)


def judge(ask: Ask, a: After) -> list[str]:
    bad = [f"missing: {what}" for what, test in ask.want.items() if not test(a)]
    if ask.may_change == "nothing" and a.now != a.was:
        bad.append("changed the paper")
    if ask.may_change != "nothing" and ("COMPILED OK" not in a.build or "UNDEFINED" in a.build):
        bad.append("does not build: " + " ".join(re.findall(r"(?:ERROR|UNDEFINED|FAILED).*", a.build))[:200])
    if ask.may_change == "some":
        # Lines the request had no business with.
        was, now = a.was[M].split("\n"), set(a.text.split("\n"))
        lost = [x for x in was if x.strip() and x not in now]
        if len(lost) > 12:
            bad.append(f"rewrote {len(lost)} lines")
    if not a.reply.strip():
        bad.append("said nothing")
    if len(ALOUD.findall(a.reply)) >= 3:
        bad.append("thinks out loud in the answer")
    if "does NOT build" in a.reply:
        bad.append("tells the user it does not build")
    if len(a.tools) > MAX_CALLS:
        bad.append(f"{len(a.tools)} tool calls")
    if a.seconds > MAX_SECONDS:
        bad.append(f"took {a.seconds:.0f}s")
    return bad


class Screen:
    """The user's browser, as far as the run can tell."""

    def __init__(self) -> None:
        self.frames: list[dict] = []

    async def send_text(self, data: str) -> None:
        self.frames.append(json.loads(data))


async def play(name: str, model: str) -> dict:
    import pytest
    from langchain_core.messages import AIMessage, HumanMessage
    from langgraph.checkpoint.memory import MemorySaver

    from app.agent import graph
    from app.agent.tools import loop_guard
    from app.routers import ws
    from app.services import editor_sandbox, usage_tracker

    ask = ASKS[name]
    files = {k: v.decode() for k, v in paper(ask.paper).items()}
    for old, new in ask.damage:
        assert files[M].count(old) == 1, old
        files[M] = files[M].replace(old, new)

    async def nothing(*a, **k): ...

    async def no_papers(*a, **k): return []

    tools: list[str] = []
    with pytest.MonkeyPatch.context() as mp, tempfile.TemporaryDirectory() as tmp:
        p = Project(dict(files)).install(mp, tmp)
        mp.setattr(usage_tracker, "track_llm_response", nothing)
        mp.setattr(usage_tracker.CallCollector, "bill", nothing)
        mp.setattr(editor_sandbox, "is_configured", lambda: False)
        mp.setattr("app.agent.nodes.tool_agent._load_project_index", no_papers)
        note = loop_guard.note_call
        mp.setattr(loop_guard, "note_call", lambda pid, tool, args: (tools.append(tool), note(pid, tool, args))[1])

        said = [ask.say] if isinstance(ask.say, str) else ask.say
        messages: list = []
        for earlier in said[:-1]:
            messages += [HumanMessage(content=earlier), AIMessage(content="Done, I fixed it.")]
        state = {
            "messages": [*messages, HumanMessage(content=said[-1])], "user_instruction": said[-1],
            "latex_content": files[M], "active_file_path": M, "user_id": OWNER, "project_id": PROJECT,
            "model": model, "edit_mode": "autonomous" if ask.auto else "manual", "plan_mode": False,
            "effort": "min", "reasoning": "hybrid", "retry_count": 0, "can_generate_images": False,
        }
        screen, began = Screen(), time.monotonic()
        ws.ws_ctx.set(screen)
        compiled = graph.build_graph().compile(checkpointer=MemorySaver())
        asked, final = await asyncio.wait_for(ws._drive_run(
            screen, compiled, state, {"configurable": {"thread_id": name}}, PROJECT, auto_accept=True), 400)
        # A question to the user ends the run, and is the reply.
        after = After(files, {f: p.text(f) for f in p.paths() if f.endswith((".tex", ".bib", ".csv", ".dat", ".tsv"))},
                      (final or {}).get("response_message") or (asked or {}).get("question") or "", tools=list(tools), seconds=time.monotonic() - began)
        after.build = await p.compile()
    diff = "\n".join(__import__("difflib").unified_diff(files[M].split("\n"), after.text.split("\n"), lineterm="", n=0))
    return {"name": name, "bad": judge(ask, after), "tools": after.tools, "seconds": round(after.seconds),
            "reply": after.reply[:3000], "diff": diff[:6000], "build": after.build}


def spent() -> float:
    import httpx

    from app.config import settings
    r = httpx.get("https://openrouter.ai/api/v1/credits", timeout=15,
                  headers={"Authorization": f"Bearer {settings.openrouter_api_key}"})
    return float(r.json()["data"]["total_usage"])


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", action="append", choices=list(ASKS))
    ap.add_argument("--model", default="deepseek/deepseek-v4-flash-0731")
    ap.add_argument("--budget", type=float, default=0.5, help="stop starting scenarios after this many dollars")
    ap.add_argument("-j", type=int, default=3, help="scenarios at a time")
    ap.add_argument("--out", type=Path, default=Path(tempfile.gettempdir()) / "writing-live.json")
    ap.add_argument("--child", help=argparse.SUPPRESS)
    a = ap.parse_args()
    if a.child:
        with contextlib.redirect_stdout(sys.stderr):
            result = asyncio.run(play(a.child, a.model))
        print(json.dumps(result))
        return 0

    start = spent()

    def one(name: str) -> dict:
        if spent() - start > a.budget:
            return {"name": name, "bad": ["not run: budget spent"], "tools": [], "seconds": 0}
        env = {**os.environ, "PAR_GLOBAL_TMPDIR": tempfile.mkdtemp(prefix="biber-")}
        try:
            r = subprocess.run([sys.executable, "-m", "tests.writing.live", "--child", name, "--model", a.model],
                               capture_output=True, text=True, timeout=480, env=env)
            got = json.loads(r.stdout.strip().split("\n")[-1])
        except (subprocess.TimeoutExpired, ValueError) as e:
            tail = "" if isinstance(e, subprocess.TimeoutExpired) else r.stderr[-1500:]
            got = {"name": name, "bad": ["crashed or timed out"], "tools": [], "seconds": 480, "error": tail}
        print(f"{'FAIL' if got['bad'] else 'ok  '} {name:22} {got['seconds']:4}s {len(got['tools']):3} calls  {'; '.join(got['bad'])}", flush=True)
        return got

    with ThreadPoolExecutor(a.j) as pool:
        results = list(pool.map(one, a.only or ASKS))
    a.out.write_text(json.dumps(results, indent=1, ensure_ascii=False))
    failed = sum(bool(r["bad"]) for r in results)
    print(f"\n{len(results) - failed}/{len(results)} passed with {a.model}, ${spent() - start:.2f}. Details: {a.out}")
    return failed


if __name__ == "__main__":
    sys.exit(main())
