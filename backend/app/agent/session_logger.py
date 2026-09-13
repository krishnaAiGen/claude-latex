"""Unified per-turn session logger for the Writing/Editor mode.

ONE append-only file per project — logs/editor/{project_id}.log — carries the whole
story of every turn in wall-clock order: turn header → node entered → LLM prompt sent →
LLM response (+ tokens + duration) → each tool call (name+args) + result (+ duration) →
ReAct iterations → proposed diff → accept/reject decision → apply result → next turn
appended below.

It supersedes the old per-node EditorLogger / ToolLogger by merging both method sets, so
node call-sites only swap construction for `get_session_logger()` and drop their own
`.close()` (the request entry-point owns the lifecycle).

Threading: the logger is request-scoped and carried in `session_log_ctx` (a ContextVar —
it cannot live on AgentState, which is serialized into Postgres checkpoints). The entry
handler sets it; every node reads it via `get_session_logger()`. Built mode-agnostic so
Research/Review can fold in later by setting the same ContextVar.

Gated by `settings.debug_log` (DEBUG_LOG). Disabled → every method is a no-op and no file
is created.

Note: concurrent turns on the same project append to one file and may interleave; each
turn is timestamp-headered so it stays readable. This is a dev-only debug log.
"""
from __future__ import annotations

import json
import logging
import os
import time
from datetime import datetime
from contextvars import ContextVar
from typing import TYPE_CHECKING

from app.config import settings

if TYPE_CHECKING:
    from app.services.udiff import ApplyResult, Hunk

_LOGS_ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "logs")

_SEP = "=" * 80
_SUB = "─" * 60

# Request-scoped logger. Set at the editor entry/resume points; read by every node.
session_log_ctx: ContextVar["SessionLogger | None"] = ContextVar("session_log", default=None)

_NULL: "SessionLogger | None" = None


def get_session_logger() -> "SessionLogger":
    """Return the active session logger, or a shared disabled no-op if none is set.

    Always returns a usable object so call-sites never need `if slog:` guards."""
    slog = session_log_ctx.get()
    if slog is not None:
        return slog
    global _NULL
    if _NULL is None:
        _NULL = SessionLogger("editor", "_unset", enabled=False)
    return _NULL


class SessionLogger:
    """Append-mode, per-(mode,key) structured logger. One instance per turn."""

    def __init__(self, mode: str, key: str, enabled: bool | None = None):
        self._enabled: bool = settings.debug_log if enabled is None else enabled
        self._start = time.monotonic()
        self._turn_start_t = self._start
        self._llm_start: float | None = None
        # run_id (or name#n) → (monotonic_start, tool_name) for per-tool wall-clock.
        self._inflight: dict[str, tuple[float, str]] = {}
        self._fh: logging.FileHandler | None = None
        self._log: logging.Logger | None = None

        if not self._enabled:
            return

        log_dir = os.path.join(_LOGS_ROOT, mode)
        os.makedirs(log_dir, exist_ok=True)
        filepath = os.path.join(log_dir, f"{key}.log")

        # Unique logger name per instance avoids handler accumulation across turns.
        name = f"session.{mode}.{key}.{int(time.monotonic() * 1000)}"
        self._log = logging.getLogger(name)
        self._log.setLevel(logging.DEBUG)
        self._log.propagate = False

        self._fh = logging.FileHandler(filepath, mode="a", encoding="utf-8")
        self._fh.setFormatter(logging.Formatter("%(message)s"))
        self._log.addHandler(self._fh)

    # ── Internal helpers ─────────────────────────────────────────────────────

    def _w(self, line: str = "") -> None:
        if self._log:
            self._log.info(line)

    # ToolLogger / paper_search call this name; keep it as an alias.
    def _write(self, text: str) -> None:
        self._w(text)

    def _ts(self) -> str:
        return f"{time.monotonic() - self._start:.2f}s"

    def _block(self, title: str, text: str, max_lines: int = 300) -> None:
        text = text or ""
        lines = text.split("\n")
        truncated = len(lines) > max_lines
        if truncated:
            lines = lines[:max_lines]
        self._w(f"  ┌── {title} ({len(text)} chars) {'[truncated]' if truncated else ''}")
        for l in lines:
            self._w(f"  │ {l}")
        self._w(f"  └{_SUB[:58]}")

    # ── Turn framing / generic events ────────────────────────────────────────

    def turn_start(self, label: str = "TURN", model: str = "", query: str = "") -> None:
        self._turn_start_t = time.monotonic()
        self._w("")
        self._w(_SEP)
        self._w(f"{label} — {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        if model:
            self._w(f"Model   : {model}")
        if query:
            self._w(f"Query   : {query}")
        self._w(_SEP)

    def turn_end(self, metrics: str = "") -> None:
        elapsed = time.monotonic() - self._turn_start_t
        self._w(f"\n{_SEP}")
        self._w(f"TURN COMPLETE — {elapsed:.2f}s")
        # One grep-able key=value line per completed turn. This is the baseline
        # the harness work is measured against; `node_runs` in particular is the
        # replay multiplier (1 = no replay).
        if metrics:
            self._w(f"METRICS {metrics}")
        self._w(f"{_SEP}\n")

    def node(self, name: str) -> None:
        self._w(f"\n[{self._ts()}] NODE  {name}")

    def decision(self, decision: str, edit_id: str | None = None) -> None:
        suffix = f"  edit_id={edit_id}" if edit_id else ""
        self._w(f"\n[{self._ts()}] DECISION  {str(decision).upper()}{suffix}")

    def log_error(self, msg: str) -> None:
        self._w(f"\n[{self._ts()}] ERROR  {msg}")

    error = log_error

    # ── Scope / context (editor) ─────────────────────────────────────────────

    def log_scope(self, scope: str, sections: list[str], include_preamble: bool, doc_context: str) -> None:
        self._w(f"\n[{self._ts()}] SCOPE")
        self._w(f"  Scope     : {scope}")
        self._w(f"  Sections  : {sections or '(all)'}")
        self._w(f"  Preamble  : {include_preamble}")
        self._w(f"  Doc chars : {len(doc_context)}")
        self._block("DOCUMENT CONTEXT SENT TO LLM", doc_context)

    # ── LLM calls (superset of editor + tool signatures) ─────────────────────

    def log_llm_call(self, model: str | None = None, is_continuation: bool = False,
                     has_papers: bool = False, round_num: int | None = None) -> None:
        self._llm_start = time.monotonic()
        header = f"\n[{self._ts()}] LLM_CALL"
        if round_num is not None:
            header += f" — Round {round_num}"
        self._w(header)
        if model is not None:
            self._w(f"  Model         : {model}")
        if is_continuation:
            self._w(f"  Continuation  : {is_continuation}")
        if has_papers:
            self._w(f"  Prior papers  : {has_papers}")

    def log_llm_prompt(self, system_prompt: str, user_content: str) -> None:
        self._block("SYSTEM PROMPT", system_prompt, max_lines=80)
        self._block(f"USER CONTENT", user_content)

    def log_llm_response(self, response_text: str = "", tokens: dict | None = None,
                         finish_reason: str = "", tool_calls: list | None = None) -> None:
        tokens = tokens or {}
        dur = ""
        if self._llm_start is not None:
            dur = f"  ({time.monotonic() - self._llm_start:.2f}s)"
            self._llm_start = None
        self._w(f"\n[{self._ts()}] LLM_RESPONSE{dur}")
        self._w(f"  Tokens      : in={tokens.get('input_tokens','?')} out={tokens.get('output_tokens','?')}")
        if finish_reason:
            self._w(f"  Finish      : {finish_reason}")
            self._w(f"  Truncated   : {finish_reason == 'length'}")
        self._block("RAW LLM OUTPUT", response_text)
        if tool_calls:
            self._w(f"  Tool calls: {len(tool_calls)}")
            for tc in tool_calls:
                self._w(f"    → {tc.get('name', '?')}({json.dumps(tc.get('args', {}), default=str)})")

    # ── Search / enrich shims (called by paper_search via _tool_logger_ctx) ──

    def log_search_start(self, query: str, venue: str | None, num_results: int) -> None:
        self._w(f"\n[{self._ts()}] GOOGLE_SCHOLAR_SEARCH")
        self._w(f"  Query: \"{query}\"")
        self._w(f"  Venue: {venue or '(any)'}")
        self._w(f"  Max results: {num_results}")

    def log_search_results(self, papers: list[dict]) -> None:
        self._w(f"  Results: {len(papers)} papers")
        for i, p in enumerate(papers, 1):
            self._w(f"  {i}. \"{p.get('title', '?')}\"")
            self._w(f"     Authors: {p.get('authors', '?')}")
            self._w(f"     Year: {p.get('year', '?')} | Venue: {p.get('venue', '?')} | Citations: {p.get('citations', 0)}")
            snippet = p.get("snippet", "")
            if snippet:
                self._w(f"     Snippet: {snippet}")

    def log_search_error(self, error: str) -> None:
        self._w(f"  ERROR: {error}")

    def log_enrich_start(self, count: int) -> None:
        self._w(f"\n[{self._ts()}] SEMANTIC_SCHOLAR_ENRICH — {count} papers")

    def log_enrich_result(self, title: str, abstract: str | None, link: str | None) -> None:
        status = "✓" if abstract else "✗"
        self._w(f"  {status} \"{title}\"")
        if abstract:
            self._w(f"    Abstract: {abstract}")
        if link:
            self._w(f"    Link: {link}")

    def log_enrich_summary(self, enriched: int, total: int) -> None:
        self._w(f"  Enriched: {enriched}/{total} papers with abstracts")

    # ── Tool execution (with per-tool wall-clock) ────────────────────────────

    def log_tool_call(self, name: str, args: dict, run_id: str | None = None) -> None:
        key = run_id or f"{name}#{len(self._inflight)}"
        self._inflight[key] = (time.monotonic(), name)
        self._w(f"\n[{self._ts()}] TOOL_EXECUTION — {name}")
        self._w(f"  Args: {json.dumps(args, indent=2, default=str)}")

    def log_tool_result(self, name: str, result: str, run_id: str | None = None) -> None:
        key = run_id
        if key is None or key not in self._inflight:
            key = next((k for k, (_, nm) in reversed(list(self._inflight.items())) if nm == name), None)
        dur = ""
        if key and key in self._inflight:
            t0, _ = self._inflight.pop(key)
            dur = f" ({time.monotonic() - t0:.2f}s)"
        self._w(f"  Result{dur} ({len(result)} chars):")
        for line in result.split("\n"):
            self._w(f"  │ {line}")

    # ── Udiff parse / apply (editor) ─────────────────────────────────────────

    def log_parsed_hunks(self, hunks: list["Hunk"]) -> None:
        self._w(f"\n[{self._ts()}] UDIFF_PARSE")
        self._w(f"  Hunks parsed: {len(hunks)}")
        if not hunks:
            self._w("  ⚠  No hunks found — LLM may not have emitted a valid unified diff")
            return
        for idx, h in enumerate(hunks, 1):
            self._w(f"\n  Hunk {idx}  file={h.file or 'main.tex'}")
            self._w(f"    pre_lines  ({len(h.pre_lines)}): {h.pre_lines[:3]}{'...' if len(h.pre_lines) > 3 else ''}")
            self._w(f"    post_lines ({len(h.post_lines)}): {h.post_lines[:3]}{'...' if len(h.post_lines) > 3 else ''}")
            self._w(f"    ┌── RAW HUNK")
            for l in h.raw.split("\n"):
                self._w(f"    │ {l}")
            self._w(f"    └{_SUB[:56]}")

    def log_apply_result(self, result: "ApplyResult", pass_name: str = "primary") -> None:
        self._w(f"\n[{self._ts()}] APPLY_CASCADE  pass={pass_name}")
        self._w(f"  Applied : {len(result.applied)}   Failed : {len(result.failed)}")
        self._w(f"  Tiers   : {result.tier_counts}")
        for hunk, tier in result.applied:
            self._w(f"  ✓ [{tier:16s}] {(hunk.pre_lines[0] if hunk.pre_lines else '')[:60]!r}")
        for hunk in result.failed:
            self._w(f"  ✗ [FAILED         ] {(hunk.pre_lines[0] if hunk.pre_lines else '')[:60]!r}")
            self._w(f"      pre_lines : {hunk.pre_lines}")
            self._w(f"      Hint: the context above does not appear in the document")

    def log_patches(self, patches: str) -> None:
        self._block("PATCHES", patches)

    # ── Fallback / escalation (editor) ───────────────────────────────────────

    def log_fallback_start(self, fallback_model: str, n_failed: int, post_doc: str) -> None:
        self._w(f"\n[{self._ts()}] FALLBACK_START")
        self._w(f"  Fallback model : {fallback_model}")
        self._w(f"  Failed hunks   : {n_failed}")
        self._block("POST-PARTIAL-APPLICATION DOCUMENT (sent to fallback LLM)", post_doc, max_lines=150)

    def log_fallback_response(self, response_text: str, tokens: dict) -> None:
        self._w(f"\n[{self._ts()}] FALLBACK_RESPONSE")
        self._w(f"  Tokens : in={tokens.get('input_tokens','?')} out={tokens.get('output_tokens','?')}")
        self._block("FALLBACK LLM OUTPUT", response_text)

    def log_fallback(self, original_model: str, fallback_model: str, reason: str) -> None:
        self._w(f"\n[{self._ts()}] FALLBACK")
        self._w(f"  From: {original_model}")
        self._w(f"  To: {fallback_model}")
        self._w(f"  Reason: {reason}")

    def log_two_strike(self, still_failed: int, message_shown: str) -> None:
        self._w(f"\n[{self._ts()}] TWO_STRIKE_ESCALATION")
        self._w(f"  Hunks still failed : {still_failed}")
        self._w(f"  Message shown to user:")
        for l in message_shown.split("\n"):
            self._w(f"    {l}")

    # ── Final result (editor / tool) ─────────────────────────────────────────

    def log_result(self, changed: bool, hunks_primary: int, hunks_fallback: int,
                   hunks_failed: int, fallback_fired: bool) -> None:
        self._w(f"\n[{self._ts()}] RESULT")
        self._w(f"  Changed          : {'YES ✓' if changed else 'NO  ✗'}")
        self._w(f"  Hunks primary    : {hunks_primary}")
        self._w(f"  Hunks fallback   : {hunks_fallback}")
        self._w(f"  Hunks failed     : {hunks_failed}")
        self._w(f"  Fallback fired   : {fallback_fired}")

    def log_final_output(self, papers_count: int, has_patches: bool, response_len: int) -> None:
        self._w(f"\n[{self._ts()}] FINAL_OUTPUT")
        self._w(f"  Papers collected: {papers_count}")
        self._w(f"  Has udiff patches: {has_patches}")
        self._w(f"  Response length: {response_len} chars")

    # ── ReAct trace (editor / unified agent) ─────────────────────────────────

    def log_react_input(self, system_prompt: str, user_content: str) -> None:
        self._w(f"\n[{self._ts()}] REACT_INPUT")
        self._block("SYSTEM PROMPT", system_prompt, max_lines=60)
        self._block("USER CONTENT (sent to ReAct agent)", user_content)

    def log_react_messages(self, messages: list) -> None:
        self._w(f"\n[{self._ts()}] REACT_CHAIN  total={len(messages)} messages")
        for i, m in enumerate(messages, 1):
            mtype = getattr(m, "type", "?")
            if mtype == "human":
                content = getattr(m, "content", "") or ""
                self._w(f"\n  [{i}] HUMAN  ({len(content)} chars — see USER CONTENT above)")
            elif mtype == "ai":
                content = getattr(m, "content", "") or ""
                tool_calls = getattr(m, "tool_calls", None) or []
                usage = getattr(m, "usage_metadata", None) or {}
                self._w(
                    f"\n  [{i}] AI  ({len(content)} chars, {len(tool_calls)} tool_calls"
                    f"  in={usage.get('input_tokens','?')} out={usage.get('output_tokens','?')})"
                )
                for tc in tool_calls:
                    args_repr = str(tc.get("args", {}))[:300]
                    self._w(f"      → CALL {tc.get('name', '?')}({args_repr})")
                if content:
                    self._block(f"AI message [{i}]", content, max_lines=200)
            elif mtype == "tool":
                content = getattr(m, "content", "") or ""
                name = getattr(m, "name", "?")
                self._w(f"\n  [{i}] TOOL_RESULT  name={name}  ({len(content)} chars)")
                try:
                    parsed = json.loads(content)
                    papers = parsed.get("papers", [])
                    if papers:
                        self._w(f"      Papers returned: {len(papers)}")
                        for p in papers[:5]:
                            self._w(f"        • {p.get('title','?')[:70]} ({p.get('year','?')})")
                        if len(papers) > 5:
                            self._w(f"        ... and {len(papers) - 5} more")
                    elif "message" in parsed:
                        self._w(f"      {parsed['message']}")
                except Exception:
                    self._w(f"      {content[:400]}")

    # ── Close (release handler; turn footer is written by turn_end) ───────────

    def close(self) -> None:
        if self._fh:
            self._fh.flush()
            self._fh.close()
            if self._log:
                self._log.removeHandler(self._fh)
            self._fh = None
