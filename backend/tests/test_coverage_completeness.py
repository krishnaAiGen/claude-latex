"""Coverage completeness gate (makes the safety net verifiably comprehensive).

The point of the editor-mode net is that the UNHIT combinations are covered, not
just the ones someone happened to try. This test enforces that: it enumerates the
inbound WebSocket frames the server actually handles, and fails if an editor-mode
frame is neither exercised by a test nor explicitly logged as covered elsewhere
(E2E / manual QA). When someone adds a new frame, this test goes red until they
decide how it's tested — no silent gaps.

Run:
    pytest backend/tests/test_coverage_completeness.py
"""
import glob
import inspect
import os
import re
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import app.routers.ws as ws  # noqa: E402

TESTS_DIR = os.path.dirname(__file__)


def _handled_frames() -> set[str]:
    """Every inbound frame the ws handler dispatches on (`msg_type == "..."`)."""
    src = inspect.getsource(ws)
    return set(re.findall(r'msg_type == "([a-z_]+)"', src))


# Frames that belong to the editor (writing) mode surface. These MUST be covered.
EDITOR_FRAMES = {
    "compile_request",
    "edit_decision",
    "paraphrase_request",
    "cancel_chat",
    "awareness_update",
    "subscribe_collab",
    "get_chat_status",
}

# Frames that belong to other modes (research / review). Out of scope for the
# editor net — listed so the "no uncatalogued frame" check below is meaningful.
OTHER_MODE_FRAMES = {
    "research_chat_message",
    "review_chat_message",
    "stop_research",
    "get_research_status",
    "answer_now",
    "answer_from_collection",
}

# Editor frames whose behavior is guarded by a higher layer rather than a Python
# unit test. Keep this list SHORT and justified — it is the audited seam of the
# net, not a dumping ground.
COVERED_ELSEWHERE = {
    "edit_decision": "L4 Playwright accept/reject journey + test_approval_guard gate semantics",
    "awareness_update": "L4 collaboration presence journey (Yjs awareness has no pure-Python surface)",
    "subscribe_collab": "L4 collaboration journey (opens the Yjs channel)",
    "paraphrase_request": "L1 QA matrix (paraphrase accept/reject) — add L2 when the node is unit-extractable",
    "get_chat_status": "L4 reconnect journey — re-surfaces a pending card after a "
    "network drop but must NOT resurrect a Stop-cancelled proposal "
    "(_cancelled_proposals); needs the live graph/checkpoint stack",
}


def _test_corpus() -> str:
    """Concatenated source of every test file — used to check a frame is referenced."""
    out = []
    for path in glob.glob(os.path.join(TESTS_DIR, "test_*.py")):
        if os.path.basename(path) == "test_coverage_completeness.py":
            continue
        with open(path, encoding="utf-8") as f:
            out.append(f.read())
    return "\n".join(out)


def test_every_editor_frame_is_covered():
    corpus = _test_corpus()
    gaps = []
    for frame in sorted(EDITOR_FRAMES):
        referenced = f'"{frame}"' in corpus or f"'{frame}'" in corpus
        if not referenced and frame not in COVERED_ELSEWHERE:
            gaps.append(frame)
    assert not gaps, (
        "Editor-mode WS frames with NO test coverage and not logged in "
        f"COVERED_ELSEWHERE: {gaps}. Add a test or record where it's covered."
    )


def test_no_uncatalogued_editor_frame():
    """If ws.py grows a new inbound frame, force a coverage decision: it must be
    classified as an editor frame (and covered) or an other-mode frame."""
    handled = _handled_frames()
    catalogued = EDITOR_FRAMES | OTHER_MODE_FRAMES
    uncatalogued = handled - catalogued
    assert not uncatalogued, (
        f"New inbound WS frame(s) not catalogued: {sorted(uncatalogued)}. "
        "Add each to EDITOR_FRAMES (and cover it) or OTHER_MODE_FRAMES."
    )


def test_catalogued_editor_frames_still_exist():
    """Guard against the reverse rot: an EDITOR_FRAME we think we cover was
    renamed/removed in ws.py, so its 'coverage' is now meaningless."""
    handled = _handled_frames()
    stale = EDITOR_FRAMES - handled
    assert not stale, (
        f"EDITOR_FRAMES no longer handled by ws.py: {sorted(stale)}. "
        "Remove them from the catalogue (and drop dead tests)."
    )
