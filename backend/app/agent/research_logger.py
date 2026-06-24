"""Detailed per-invocation logger for research agent.

Logs to backend/logs/research/{project_id_short}-{timestamp}.log
Enable with RESEARCH_LOG=true in .env (off by default to avoid disk fill in prod).
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from datetime import datetime

from app.config import settings


_LOG_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "logs", "research")


def _slug(text: str, max_len: int = 30) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()
    return s[:max_len]


class ResearchLogger:
    """File-based logger for a single research agent invocation."""

    def __init__(self, project_id: str, instruction: str = ""):
        self._enabled = getattr(settings, "debug_log", False)
        self._start = time.monotonic()
        self._file_handler = None
        self._logger = None
        # Streaming-event state — tracks per-iteration and per-tool timings so
        # the file log shows real wall-clock costs instead of one big batch at
        # the end. _inflight_tools maps the LangGraph event run_id (or fallback
        # name#count) to the monotonic start time of that tool execution.
        self._iter_n = 0
        self._iter_llm_start: float | None = None
        self._iter_tool_calls_total = 0
        self._iter_tool_calls_done = 0
        self._inflight_tools: dict[str, tuple[float, str]] = {}
        # Loop-wide accumulators used by log_loop_complete.
        self._total_llm_seconds = 0.0
        self._total_tool_seconds = 0.0
        self._total_llm_calls = 0
        self._total_tool_calls = 0
        self._papers_added_this_run = 0

        # Disabled → leave _logger/_file_handler as None so every _write() and
        # close() is a no-op and no file is ever created (mirrors the tool /
        # editor / review loggers).
        if not self._enabled:
            return

        os.makedirs(_LOG_DIR, exist_ok=True)
        slug = _slug(project_id[:8])
        ts = datetime.now().strftime("%Y%m%d-%H%M%S")
        filename = f"{slug}-{ts}.log"
        filepath = os.path.join(_LOG_DIR, filename)

        self._logger = logging.getLogger(f"research.file.{slug}.{ts}")
        self._logger.setLevel(logging.DEBUG)
        self._logger.propagate = False

        self._file_handler = logging.FileHandler(filepath, encoding="utf-8")
        self._file_handler.setFormatter(logging.Formatter("%(message)s"))
        self._logger.addHandler(self._file_handler)

        self._write(f"{'='*80}")
        self._write(f"RESEARCH AGENT LOG — {datetime.now().isoformat()}")
        self._write(f"Project: {project_id}")
        self._write(f"Instruction: {instruction}")
        self._write(f"{'='*80}\n")

    def _ts(self) -> str:
        return f"{time.monotonic() - self._start:.1f}s"

    def _write(self, text: str):
        if self._logger:
            self._logger.info(text)

    # ── Agent Setup ──────────────────────────────────────────────────────

    def log_setup(self, model: str, user_content: str):
        self._write(f"\n[{self._ts()}] AGENT_SETUP")
        self._write(f"  Model: {model}")
        self._write(f"\n  ┌── SYSTEM PROMPT ──")
        # System prompt is constant, just note it
        self._write(f"  │ (unified research system prompt — see research_agent.py)")
        self._write(f"  └──────────────────")
        self._write(f"\n  ┌── USER CONTENT ({len(user_content)} chars) ──")
        for line in user_content.split("\n"):
            self._write(f"  │ {line}")
        self._write(f"  └──────────────────")

    # ── Tool Calls ───────────────────────────────────────────────────────

    def log_tool_call(self, tool_name: str, args: str):
        self._write(f"\n[{self._ts()}] TOOL_CALL — {tool_name}")
        try:
            parsed = json.loads(args) if isinstance(args, str) else args
            self._write(f"  Args: {json.dumps(parsed, indent=2)}")
        except (json.JSONDecodeError, TypeError):
            self._write(f"  Args: {args}")

    def log_tool_result(self, tool_name: str, result: str):
        self._write(f"\n[{self._ts()}] TOOL_RESULT — {tool_name} ({len(result)} chars)")
        # Truncate very long results but keep enough for debugging
        display = result[:3000] + ("..." if len(result) > 3000 else "")
        for line in display.split("\n"):
            self._write(f"  │ {line}")

    # ── LLM Responses ────────────────────────────────────────────────────

    def log_llm_response(self, content: str, tokens: dict):
        self._write(f"\n[{self._ts()}] LLM_RESPONSE ({len(content)} chars)")
        self._write(f"  Tokens: in={tokens.get('input_tokens', '?')} out={tokens.get('output_tokens', '?')}")
        display = content[:2000] + ("..." if len(content) > 2000 else "")
        for line in display.split("\n"):
            self._write(f"  │ {line}")

    # ── Search Events ────────────────────────────────────────────────────

    def log_search(self, query: str, results_count: int):
        self._write(f"\n[{self._ts()}] SEARCH — \"{query}\" → {results_count} results")

    def log_index(self, indexed: int, duplicates_skipped: int):
        self._write(f"  Indexed: {indexed} new papers (skipped {duplicates_skipped} duplicates)")

    def log_venue_match(self, venue: str, matched: str | None, sjr: float | None):
        if matched:
            self._write(f"  Venue match: \"{venue}\" → \"{matched}\" (SJR={sjr})")
        else:
            self._write(f"  Venue match: \"{venue}\" → no match")

    # ── ReAct iteration tracking ──────────────────────────────────────────
    #
    # The streaming caller fires these AS events arrive from astream_events,
    # so timestamps reflect actual wall-clock progression of the loop. Pair:
    #   log_iter_llm_start  → log_iter_llm_end  (one LLM "thinking" step)
    #   log_iter_tool_start → log_iter_tool_end (one tool execution)
    # End the iteration with log_iter_summary to flush per-iter accounting.

    def _summarize_args(self, args: dict | str) -> str:
        """Compact one-line arg summary suitable for grepping per-iteration logs."""
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except (json.JSONDecodeError, TypeError):
                return args[:160]
        if not isinstance(args, dict):
            return repr(args)[:160]
        parts: list[str] = []
        for k, v in args.items():
            if v is None or v == "" or v is False:
                continue
            if isinstance(v, str) and len(v) > 80:
                v = v[:77] + "..."
            parts.append(f"{k}={v!r}")
        return ", ".join(parts) or "(no args)"

    def log_iter_llm_start(self, model: str):
        self._iter_n += 1
        self._iter_llm_start = time.monotonic()
        self._iter_tool_calls_total = 0
        self._iter_tool_calls_done = 0
        self._write(f"\n{'─'*30} ITERATION {self._iter_n} {'─'*30}")
        self._write(f"[{self._ts()}] LLM_CALL_START — {model}")

    def log_iter_llm_end(self, content: str, tokens: dict, tool_calls: list[dict]):
        if self._iter_llm_start is None:
            elapsed = 0.0
        else:
            elapsed = time.monotonic() - self._iter_llm_start
        self._total_llm_seconds += elapsed
        self._total_llm_calls += 1
        self._iter_tool_calls_total = len(tool_calls or [])
        self._write(f"[{self._ts()}] LLM_CALL_END (elapsed: {elapsed:.2f}s)")
        in_tok = tokens.get("input_tokens", "?")
        out_tok = tokens.get("output_tokens", "?")
        self._write(f"  Tokens: in={in_tok} out={out_tok}")
        if content:
            preview = content[:280].replace("\n", " ")
            self._write(f"  Content ({len(content)} chars): {preview}" + ("..." if len(content) > 280 else ""))
        else:
            self._write(f"  Content: (empty — likely tool-call-only)")
        if tool_calls:
            self._write(f"  Decision: call {len(tool_calls)} tool(s)")
            for i, tc in enumerate(tool_calls, 1):
                self._write(f"    {i}. {tc.get('name', '?')}({self._summarize_args(tc.get('args', {}))})")
        else:
            self._write(f"  Decision: NO tool calls — model is exiting the loop")

    def log_iter_tool_start(self, tool_name: str, args: dict, run_id: str | None = None):
        self._iter_tool_calls_done += 1
        key = run_id or f"{tool_name}#{self._iter_tool_calls_done}"
        self._inflight_tools[key] = (time.monotonic(), tool_name)
        self._write(
            f"\n[{self._ts()}] TOOL_START — {tool_name} "
            f"(call {self._iter_tool_calls_done}/{self._iter_tool_calls_total}, iter {self._iter_n})"
        )
        self._write(f"  args: {self._summarize_args(args)}")

    def log_iter_tool_end(self, tool_name: str, result: str, run_id: str | None = None):
        key = run_id or f"{tool_name}#{self._iter_tool_calls_done}"
        started_at, _ = self._inflight_tools.pop(key, (time.monotonic(), tool_name))
        elapsed = time.monotonic() - started_at
        self._total_tool_seconds += elapsed
        self._total_tool_calls += 1
        result_str = result if isinstance(result, str) else str(result)
        self._write(
            f"[{self._ts()}] TOOL_END — {tool_name} "
            f"(elapsed: {elapsed:.2f}s, result={len(result_str)} chars)"
        )
        # Parse the structured payload search_and_index returns so the log
        # surfaces "indexed=5/50" instead of dumping raw JSON.
        try:
            parsed = json.loads(result_str)
            if isinstance(parsed, dict):
                indexed = parsed.get("indexed")
                total_found = parsed.get("total_found")
                if indexed is not None:
                    self._papers_added_this_run += int(indexed or 0)
                if indexed is not None or total_found is not None:
                    self._write(f"  result: indexed={indexed} found={total_found}")
                # Single-paper-removal tool returns {removed, title}
                elif parsed.get("removed") is not None:
                    self._write(f"  result: removed={parsed.get('removed')} title={parsed.get('title', '?')!r}")
        except (json.JSONDecodeError, TypeError, ValueError):
            pass

    def log_iter_summary(self, papers_added_this_iter: int = 0):
        """Optional per-iteration wrap-up. Caller invokes after tools have all
        finished (or after the iteration ended without tools)."""
        if self._iter_llm_start is None:
            return
        self._write(
            f"  ── iter {self._iter_n} summary: "
            f"{self._iter_tool_calls_done}/{self._iter_tool_calls_total} tools ran, "
            f"papers_added={papers_added_this_iter}"
        )

    def log_loop_complete(self):
        wall = time.monotonic() - self._start
        llm_pct = (self._total_llm_seconds / wall * 100) if wall > 0 else 0.0
        tool_pct = (self._total_tool_seconds / wall * 100) if wall > 0 else 0.0
        self._write(f"\n{'═'*70}")
        self._write(f"LOOP COMPLETE")
        self._write(f"  Iterations: {self._iter_n}")
        self._write(
            f"  LLM time: {self._total_llm_seconds:.2f}s "
            f"({self._total_llm_calls} call(s), {llm_pct:.0f}% of wall)"
        )
        self._write(
            f"  Tool time: {self._total_tool_seconds:.2f}s "
            f"({self._total_tool_calls} call(s), {tool_pct:.0f}% of wall)"
        )
        self._write(f"  Papers added this run: {self._papers_added_this_run}")
        self._write(f"  Wall time: {wall:.2f}s")
        self._write(f"{'═'*70}")

    # ── Synthesis (Phase B of hybrid) ─────────────────────────────────────

    def log_synthesis_start(self, model: str, prompt_chars: int):
        self._synth_start = time.monotonic()
        self._write(f"\n[{self._ts()}] SYNTHESIS_START — {model} (prompt={prompt_chars} chars)")

    def log_synthesis_end(self, content_len: int, input_tokens: int | str = "?", output_tokens: int | str = "?"):
        elapsed = time.monotonic() - getattr(self, "_synth_start", time.monotonic())
        self._write(
            f"[{self._ts()}] SYNTHESIS_END (elapsed: {elapsed:.2f}s, response={content_len} chars)"
        )
        self._write(f"  Tokens: in={input_tokens} out={output_tokens}")

    # ── Phase markers ────────────────────────────────────────────────────

    def log_phase(self, name: str, model: str, details: str = ""):
        self._write(f"\n[{self._ts()}] PHASE — {name} (model={model})")
        if details:
            for line in details.split("\n"):
                self._write(f"  {line}")

    # ── Final Output ─────────────────────────────────────────────────────

    def log_final(self, response_len: int, total_messages: int, tool_calls: int, llm_calls: int):
        self._write(f"\n[{self._ts()}] FINAL_OUTPUT")
        self._write(f"  Response: {response_len} chars")
        self._write(f"  Messages: {total_messages} | Tool calls: {tool_calls} | LLM calls: {llm_calls}")

    # ── Close ────────────────────────────────────────────────────────────

    def close(self):
        elapsed = time.monotonic() - self._start
        self._write(f"\n{'='*80}")
        self._write(f"RESEARCH AGENT COMPLETE — {elapsed:.1f}s total")
        self._write(f"{'='*80}")
        if self._file_handler:
            self._file_handler.flush()
            self._file_handler.close()
