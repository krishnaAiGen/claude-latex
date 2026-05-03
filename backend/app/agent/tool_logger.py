"""Detailed per-invocation logger for tool agent — same pattern as ReviewLogger.

Logs to backend/logs/tools/{project_id_short}-{timestamp}.log
Enable with TOOL_LOG=true in .env
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from datetime import datetime

from app.config import settings

_LOG_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "logs", "tools")


def _slug(text: str, max_len: int = 30) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()
    return s[:max_len]


class ToolLogger:
    """File-based logger for a single tool_agent invocation."""

    def __init__(self, project_id: str, instruction: str = ""):
        self._enabled = getattr(settings, "tool_log", False)
        self._start = time.monotonic()
        self._file_handler = None
        self._logger = None

        if not self._enabled:
            return

        os.makedirs(_LOG_DIR, exist_ok=True)
        slug = _slug(project_id[:8])
        ts = datetime.now().strftime("%Y%m%d-%H%M%S")
        filename = f"{slug}-{ts}.log"
        filepath = os.path.join(_LOG_DIR, filename)

        self._logger = logging.getLogger(f"tool.file.{project_id[:8]}.{ts}")
        self._logger.setLevel(logging.DEBUG)
        self._logger.propagate = False

        self._file_handler = logging.FileHandler(filepath, encoding="utf-8")
        self._file_handler.setFormatter(logging.Formatter("%(message)s"))
        self._logger.addHandler(self._file_handler)

        self._write(f"{'='*80}")
        self._write(f"TOOL AGENT LOG — {datetime.now().isoformat()}")
        self._write(f"Project: {project_id}")
        self._write(f"Instruction: {instruction}")
        self._write(f"{'='*80}\n")

    def _ts(self) -> str:
        return f"{time.monotonic() - self._start:.1f}s"

    def _write(self, text: str):
        if self._logger:
            self._logger.info(text)

    # ── Search ──────────────────────────────────────────────────────────────

    def log_search_start(self, query: str, venue: str | None, num_results: int):
        self._write(f"\n[{self._ts()}] GOOGLE_SCHOLAR_SEARCH")
        self._write(f"  Query: \"{query}\"")
        self._write(f"  Venue: {venue or '(any)'}")
        self._write(f"  Max results: {num_results}")

    def log_search_results(self, papers: list[dict]):
        self._write(f"  Results: {len(papers)} papers")
        for i, p in enumerate(papers, 1):
            self._write(f"  {i}. \"{p.get('title', '?')}\"")
            self._write(f"     Authors: {p.get('authors', '?')}")
            self._write(f"     Year: {p.get('year', '?')} | Venue: {p.get('venue', '?')} | Citations: {p.get('citations', 0)}")
            snippet = p.get("snippet", "")
            if snippet:
                self._write(f"     Snippet: {snippet}")

    def log_search_error(self, error: str):
        self._write(f"  ERROR: {error}")

    # ── Semantic Scholar ────────────────────────────────────────────────────

    def log_enrich_start(self, count: int):
        self._write(f"\n[{self._ts()}] SEMANTIC_SCHOLAR_ENRICH — {count} papers")

    def log_enrich_result(self, title: str, abstract: str | None, link: str | None):
        status = "✓" if abstract else "✗"
        self._write(f"  {status} \"{title}\"")
        if abstract:
            self._write(f"    Abstract: {abstract}")
        if link:
            self._write(f"    Link: {link}")

    def log_enrich_summary(self, enriched: int, total: int):
        self._write(f"  Enriched: {enriched}/{total} papers with abstracts")

    # ── LLM Calls ──────────────────────────────────────────────────────────

    def log_llm_call(self, round_num: int, model: str):
        self._write(f"\n[{self._ts()}] LLM_CALL — Round {round_num}")
        self._write(f"  Model: {model}")

    def log_llm_prompt(self, system_prompt: str, user_content: str):
        self._write(f"\n  ┌── SYSTEM PROMPT ──")
        for line in system_prompt.split("\n"):
            self._write(f"  │ {line}")
        self._write(f"  └──────────────────")
        self._write(f"\n  ┌── USER CONTENT ({len(user_content)} chars) ──")
        for line in user_content.split("\n"):
            self._write(f"  │ {line}")
        self._write(f"  └──────────────────")

    def log_llm_response(self, content: str, tokens: dict, tool_calls: list | None = None):
        self._write(f"\n  ┌── LLM RESPONSE ({len(content)} chars) ──")
        self._write(f"  │ Tokens: in={tokens.get('input_tokens', '?')} out={tokens.get('output_tokens', '?')}")
        for line in content.split("\n"):
            self._write(f"  │ {line}")
        self._write(f"  └──────────────────")
        if tool_calls:
            self._write(f"  Tool calls: {len(tool_calls)}")
            for tc in tool_calls:
                self._write(f"    → {tc.get('name', '?')}({json.dumps(tc.get('args', {}))})")

    # ── Tool Execution ─────────────────────────────────────────────────────

    def log_tool_call(self, name: str, args: dict):
        self._write(f"\n[{self._ts()}] TOOL_EXECUTION — {name}")
        self._write(f"  Args: {json.dumps(args, indent=2)}")

    def log_tool_result(self, name: str, result: str):
        self._write(f"  Result ({len(result)} chars):")
        for line in result.split("\n"):
            self._write(f"  │ {line}")

    # ── Final Output ───────────────────────────────────────────────────────

    def log_final_output(self, papers_count: int, has_patches: bool, response_len: int):
        self._write(f"\n[{self._ts()}] FINAL_OUTPUT")
        self._write(f"  Papers collected: {papers_count}")
        self._write(f"  Has SEARCH/REPLACE patches: {has_patches}")
        self._write(f"  Response length: {response_len} chars")

    def log_patches(self, patches: str):
        self._write(f"\n  ┌── PATCHES ──")
        for line in patches.split("\n"):
            self._write(f"  │ {line}")
        self._write(f"  └──────────────────")

    # ── Fallback ───────────────────────────────────────────────────────────

    def log_fallback(self, original_model: str, fallback_model: str, reason: str):
        self._write(f"\n[{self._ts()}] FALLBACK")
        self._write(f"  From: {original_model}")
        self._write(f"  To: {fallback_model}")
        self._write(f"  Reason: {reason}")

    # ── Close ──────────────────────────────────────────────────────────────

    def close(self):
        elapsed = time.monotonic() - self._start
        self._write(f"\n{'='*80}")
        self._write(f"TOOL AGENT COMPLETE — {elapsed:.1f}s total")
        self._write(f"{'='*80}")
        if self._file_handler:
            self._file_handler.flush()
            self._file_handler.close()
