"""Detailed per-invocation logger for research agent.

Logs to backend/logs/research/{project_id_short}-{timestamp}.log
Always enabled (no env flag needed — research mode is less frequent than tool_agent).
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from datetime import datetime


_LOG_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "logs", "research")


def _slug(text: str, max_len: int = 30) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()
    return s[:max_len]


class ResearchLogger:
    """File-based logger for a single research agent invocation."""

    def __init__(self, project_id: str, instruction: str = ""):
        self._start = time.monotonic()
        self._file_handler = None
        self._logger = None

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
