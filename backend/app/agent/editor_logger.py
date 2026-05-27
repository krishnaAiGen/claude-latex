"""Per-project file logger for editor mode (modify_latex node).

One file per project lives at logs/editor/{project_id}.log and is appended to
across sessions.  Each invocation opens a clearly delimited block so you can
grep by timestamp or instruction.

Enable with EDITOR_LOG=true in .env (off by default to avoid disk fill in prod).
"""
from __future__ import annotations

import logging
import os
import time
from datetime import datetime
from typing import TYPE_CHECKING

from app.config import settings

if TYPE_CHECKING:
    from app.services.udiff import ApplyResult, Hunk

_LOG_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "logs", "editor"
)

_SEP = "=" * 80
_SUB = "─" * 60


class EditorLogger:
    """Append-mode logger for one editor invocation inside a project file."""

    def __init__(self, project_id: str, instruction: str, model: str):
        self._enabled: bool = getattr(settings, "editor_log", False)
        self._start = time.monotonic()
        self._fh: logging.FileHandler | None = None
        self._log: logging.Logger | None = None
        self._project_id = project_id

        if not self._enabled:
            return

        os.makedirs(_LOG_DIR, exist_ok=True)
        filepath = os.path.join(_LOG_DIR, f"{project_id}.log")

        # Use a unique logger name per call to avoid handler accumulation.
        name = f"editor.{project_id}.{int(time.monotonic() * 1000)}"
        self._log = logging.getLogger(name)
        self._log.setLevel(logging.DEBUG)
        self._log.propagate = False

        self._fh = logging.FileHandler(filepath, mode="a", encoding="utf-8")
        self._fh.setFormatter(logging.Formatter("%(message)s"))
        self._log.addHandler(self._fh)

        self._w(_SEP)
        self._w(f"EDITOR SESSION — {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        self._w(f"Project : {project_id}")
        self._w(f"Model   : {model}")
        self._w(f"Query   : {instruction}")
        self._w(_SEP)

    # ── Internal helpers ────────────────────────────────────────────────────

    def _w(self, line: str = "") -> None:
        if self._log:
            self._log.info(line)

    def _ts(self) -> str:
        return f"{time.monotonic() - self._start:.2f}s"

    def _block(self, title: str, text: str, max_lines: int = 300) -> None:
        lines = text.split("\n")
        truncated = len(lines) > max_lines
        if truncated:
            lines = lines[:max_lines]
        self._w(f"  ┌── {title} ({len(text)} chars) {'[truncated]' if truncated else ''}")
        for l in lines:
            self._w(f"  │ {l}")
        self._w(f"  └{_SUB[:58]}")

    # ── Scope / context ─────────────────────────────────────────────────────

    def log_scope(self, scope: str, sections: list[str], include_preamble: bool, doc_context: str) -> None:
        self._w(f"\n[{self._ts()}] SCOPE")
        self._w(f"  Scope     : {scope}")
        self._w(f"  Sections  : {sections or '(all)'}")
        self._w(f"  Preamble  : {include_preamble}")
        self._w(f"  Doc chars : {len(doc_context)}")
        self._block("DOCUMENT CONTEXT SENT TO LLM", doc_context)

    # ── Primary LLM call ────────────────────────────────────────────────────

    def log_llm_call(self, model: str, is_continuation: bool = False, has_papers: bool = False) -> None:
        self._w(f"\n[{self._ts()}] LLM_CALL")
        self._w(f"  Model         : {model}")
        self._w(f"  Continuation  : {is_continuation}")
        self._w(f"  Prior papers  : {has_papers}")

    def log_llm_response(self, response_text: str, tokens: dict, finish_reason: str) -> None:
        self._w(f"\n[{self._ts()}] LLM_RESPONSE")
        self._w(f"  Tokens      : in={tokens.get('input_tokens','?')} out={tokens.get('output_tokens','?')}")
        self._w(f"  Finish      : {finish_reason}")
        self._w(f"  Truncated   : {finish_reason == 'length'}")
        self._block("RAW LLM OUTPUT", response_text)

    # ── Udiff parse ─────────────────────────────────────────────────────────

    def log_parsed_hunks(self, hunks: list[Hunk]) -> None:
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

    # ── Apply cascade ───────────────────────────────────────────────────────

    def log_apply_result(self, result: ApplyResult, pass_name: str = "primary") -> None:
        self._w(f"\n[{self._ts()}] APPLY_CASCADE  pass={pass_name}")
        self._w(f"  Applied : {len(result.applied)}   Failed : {len(result.failed)}")
        self._w(f"  Tiers   : {result.tier_counts}")
        for hunk, tier in result.applied:
            self._w(f"  ✓ [{tier:16s}] {(hunk.pre_lines[0] if hunk.pre_lines else '')[:60]!r}")
        for hunk in result.failed:
            self._w(f"  ✗ [FAILED         ] {(hunk.pre_lines[0] if hunk.pre_lines else '')[:60]!r}")
            self._w(f"      pre_lines : {hunk.pre_lines}")
            self._w(f"      Hint: the context above does not appear in the document")

    # ── Strategy 2 fallback ─────────────────────────────────────────────────

    def log_fallback_start(self, fallback_model: str, n_failed: int, post_doc: str) -> None:
        self._w(f"\n[{self._ts()}] FALLBACK_START")
        self._w(f"  Fallback model : {fallback_model}")
        self._w(f"  Failed hunks   : {n_failed}")
        self._block("POST-PARTIAL-APPLICATION DOCUMENT (sent to fallback LLM)", post_doc, max_lines=150)

    def log_fallback_response(self, response_text: str, tokens: dict) -> None:
        self._w(f"\n[{self._ts()}] FALLBACK_RESPONSE")
        self._w(f"  Tokens : in={tokens.get('input_tokens','?')} out={tokens.get('output_tokens','?')}")
        self._block("FALLBACK LLM OUTPUT", response_text)

    # ── Two-strike escalation ───────────────────────────────────────────────

    def log_two_strike(self, still_failed: int, message_shown: str) -> None:
        self._w(f"\n[{self._ts()}] TWO_STRIKE_ESCALATION")
        self._w(f"  Hunks still failed : {still_failed}")
        self._w(f"  Message shown to user:")
        for l in message_shown.split("\n"):
            self._w(f"    {l}")

    # ── Final result ────────────────────────────────────────────────────────

    def log_result(self, changed: bool, hunks_primary: int, hunks_fallback: int,
                   hunks_failed: int, fallback_fired: bool) -> None:
        self._w(f"\n[{self._ts()}] RESULT")
        self._w(f"  Changed          : {'YES ✓' if changed else 'NO  ✗'}")
        self._w(f"  Hunks primary    : {hunks_primary}")
        self._w(f"  Hunks fallback   : {hunks_fallback}")
        self._w(f"  Hunks failed     : {hunks_failed}")
        self._w(f"  Fallback fired   : {fallback_fired}")

    def log_error(self, msg: str) -> None:
        self._w(f"\n[{self._ts()}] ERROR  {msg}")

    # ── ReAct / tool-agent path ─────────────────────────────────────────────

    def log_react_input(self, system_prompt: str, user_content: str) -> None:
        self._w(f"\n[{self._ts()}] REACT_INPUT")
        self._block("SYSTEM PROMPT", system_prompt, max_lines=60)
        self._block("USER CONTENT (sent to ReAct agent)", user_content)

    def log_react_messages(self, messages: list) -> None:
        import json as _json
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
                    parsed = _json.loads(content)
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

    # ── Close ───────────────────────────────────────────────────────────────

    def close(self) -> None:
        elapsed = time.monotonic() - self._start
        self._w(f"\n{_SEP}")
        self._w(f"EDITOR SESSION COMPLETE — {elapsed:.2f}s")
        self._w(f"{_SEP}\n\n")
        if self._fh:
            self._fh.flush()
            self._fh.close()
            self._log.removeHandler(self._fh)  # type: ignore[union-attr]
