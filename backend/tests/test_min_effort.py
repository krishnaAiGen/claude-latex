"""Min effort tier.

The tier means different things in the two modes, and both are pinned here:

* RESEARCH mode — pure chat. No classifier, no ReAct loop, no collection, no
  retrieval: one streamed completion from model knowledge alone.
* WRITING mode — chat PLUS LaTeX editing, with no literature tools. It still
  skips the classifier, but routes to `editor_agent`, which binds the file tools
  and NOT ONE citation tool (no paper_search, no collection, no deep_read).

The properties worth pinning:

1. Routing happens BEFORE anything expensive. Writing mode decides at
   `route_after_analyze` (skipping the classifier LLM call); research mode
   returns before the collection SELECT. Losing either short-circuit silently
   turns "min" back into a medium turn that pays for tools it must not use.
2. The min answer path must produce an EMPTY citations map. The client resolves
   [n] clicks against it, so a min branch that leaks the loop's citation
   machinery (or a "prune" key) produces dead links.
3. Writing-mode min must reach the editing loop with an EMPTY cite_tools list —
   that binding, not the prompt, is what makes "no external paper search" true.

Run:
    pytest backend/tests/test_min_effort.py
"""
import os
import sys
from unittest import mock

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import app.agent.nodes.research_agent as ra  # noqa: E402
from app.agent.graph import route_after_analyze  # noqa: E402
from app.config import settings  # noqa: E402


@pytest.fixture()
def unified(monkeypatch):
    monkeypatch.setattr(settings, "unified_agent", True, raising=False)


class TestRouteAfterAnalyze:
    def test_min_goes_to_the_editing_loop(self, unified):
        assert route_after_analyze({"effort": "min"}) == "editor_agent"

    def test_min_is_case_insensitive(self, unified):
        assert route_after_analyze({"effort": "MIN"}) == "editor_agent"

    def test_min_skips_the_autonomous_gather(self, unified):
        """The gather node's whole job is searching, which min does not do."""
        assert route_after_analyze(
            {"effort": "min", "edit_mode": "autonomous"}
        ) == "editor_agent"

    def test_legacy_path_keeps_min_as_pure_chat(self, monkeypatch):
        """Without the unified loop there is no node that both answers and edits."""
        monkeypatch.setattr(settings, "unified_agent", False, raising=False)
        assert route_after_analyze({"effort": "min"}) == "answer_question"

    @pytest.mark.parametrize("effort", ["medium", "max", "high", None, ""])
    def test_everything_else_takes_the_classifier(self, effort):
        assert route_after_analyze({"effort": effort}) == "parse_instruction"

    def test_missing_key_takes_the_classifier(self):
        assert route_after_analyze({}) == "parse_instruction"


class _DBTouched(RuntimeError):
    """Sentinel: the run reached the collection SELECT (i.e. NOT the min path)."""


class _NoDB:
    """AsyncSessionLocal stand-in that fails loudly if the min branch leaks past
    its early return — the SELECT is the first thing after the branch."""

    def __call__(self):
        return self

    async def __aenter__(self):
        raise _DBTouched()

    async def __aexit__(self, *a):
        return False


@pytest.fixture()
def patched(monkeypatch):
    """Patch everything the min branch is ALLOWED to touch, and booby-trap what
    it must not (DB, ReAct loop)."""
    calls: dict = {}

    async def fake_stream(model_name, system_content, user_content, ws, rlog, *, bill_source="research_agent", image_parts=None):
        calls["model"] = model_name
        calls["system"] = system_content
        calls["user"] = user_content
        calls["bill_source"] = bill_source
        calls["image_parts"] = image_parts
        return "a knowledge-only answer"

    async def fake_status(*a, **k):
        pass

    monkeypatch.setattr(ra, "_stream_synthesis", fake_stream)
    monkeypatch.setattr(ra, "_send_status", fake_status)
    monkeypatch.setattr(ra, "AsyncSessionLocal", _NoDB())
    monkeypatch.setattr(
        ra, "create_react_agent",
        mock.Mock(side_effect=AssertionError("ReAct loop must not run at min effort")),
    )
    return calls


class TestResearchMinBranch:
    async def test_min_streams_one_toolless_completion(self, patched):
        result = await ra.run_research_agent(
            "p1", "explain the transformer architecture",
            model="deepseek/deepseek-v4-flash-0731", effort="min",
            chat_history=[{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}],
            editor_content="\\section{Intro}",
        )
        assert patched["model"] == "deepseek/deepseek-v4-flash-0731"
        assert patched["system"] == ra.MIN_CHAT_SYSTEM_PROMPT
        assert patched["bill_source"] == "research_agent_min"
        # Conversation context and user-provided editor content ARE included —
        # min is claude.ai-style chat, not amnesia.
        assert "explain the transformer architecture" in patched["user"]
        assert "Previous conversation:" in patched["user"]
        assert "\\section{Intro}" in patched["user"]
        assert result["response_message"] == "a knowledge-only answer"
        assert result["citations"] == []
        assert result["images"] == []
        assert result["sources"] == []
        assert "prune" not in result

    async def test_min_is_case_insensitive(self, patched):
        result = await ra.run_research_agent("p1", "q", model="m", effort="MIN")
        assert result["response_message"] == "a knowledge-only answer"

    async def test_hybrid_virtual_id_substitutes_synth_model(self, patched):
        """The hybrid id has no pricing row and is not directly callable — the
        min branch must bill/call the real synthesis model instead."""
        await ra.run_research_agent("p1", "q", model=ra.HYBRID_MODEL_ID, effort="min")
        assert patched["model"] == ra.SYNTH_MODEL

    @pytest.mark.parametrize("effort", ["medium", "max", "high"])
    async def test_other_tiers_still_take_the_loop_path(self, patched, effort):
        """Regression net for the normalization above the branch: every non-min
        tier (including retired "high") must proceed to the collection SELECT,
        not the min shortcut.

        `None` is no longer in this list: an unset tier now means AUTO, and the
        corpus router decides — see test_unset_effort_is_routed below."""
        with pytest.raises(_DBTouched):
            await ra.run_research_agent("p1", "q", model="m", effort=effort)
        assert "system" not in patched  # _stream_synthesis never called

    async def test_unset_effort_is_routed_not_defaulted(self, patched, monkeypatch):
        """An unset tier is the AUTO case: the corpus router picks, and a
        no-corpus question takes the tool-free path without the user having had
        to understand min/medium/max at all."""
        from app.agent.nodes import research_router

        async def fake_route(*a, **k):
            return research_router.NONE, "definition, nothing to retrieve"

        monkeypatch.setattr(research_router, "classify_corpus", fake_route)
        result = await ra.run_research_agent("p1", "what is a p-value?", model="m")
        assert result["response_message"] == "a knowledge-only answer"
        assert patched["system"] == ra.MIN_CHAT_SYSTEM_PROMPT

    async def test_the_router_never_runs_when_the_user_chose_a_tier(self, patched, monkeypatch):
        """An explicit choice is not second-guessed, and not paid for twice."""
        from app.agent.nodes import research_router

        called = {"n": 0}

        async def counting_route(*a, **k):
            called["n"] += 1
            return research_router.NONE, "x"

        monkeypatch.setattr(research_router, "classify_corpus", counting_route)
        with pytest.raises(_DBTouched):
            await ra.run_research_agent("p1", "q", model="m", effort="medium")
        assert called["n"] == 0


class TestMinAttachments:
    """Attachments at min effort — user-provided context, like uploading a file
    to claude.ai chat. PDFs inject text blocks; images swap to the vision model."""

    async def test_pdf_attachment_text_reaches_the_prompt(self, patched):
        result = await ra.run_research_agent(
            "p1", "summarize this paper", model="m", effort="min",
            attachments=[{"file_type": "pdf", "filename": "paper.pdf", "content": "novel findings about transformers"}],
        )
        assert "novel findings about transformers" in patched["user"]
        assert "Attached PDF (paper.pdf)" in patched["user"]
        # Chat-flavored guidance, not the writing-mode one (no bibkey/slides talk).
        assert "bibkey" not in patched["user"]
        assert result["citations"] == []

    async def test_image_attachment_swaps_to_vision_model(self, patched):
        from app.config import settings
        await ra.run_research_agent(
            "p1", "what is in this figure", model="deepseek/deepseek-v4-flash-0731", effort="min",
            attachments=[{"file_type": "image", "filename": "fig.png", "content": "data:image/png;base64,abc"}],
        )
        assert patched["model"] == settings.vision_model
        assert patched["image_parts"] == [{"type": "image_url", "image_url": {"url": "data:image/png;base64,abc"}}]

    async def test_no_attachments_prompt_unchanged(self, patched):
        """Regression pin: an attachment-free min turn must produce the exact
        prompt shape it did before attachments existed."""
        await ra.run_research_agent("p1", "just a question", model="m", effort="min")
        assert patched["user"] == "User question: just a question"
        assert patched["image_parts"] == []


# ── Writing mode: chat + editing, no literature tools ────────────────────────


class _FakeReact:
    def __init__(self, captured: dict):
        self._captured = captured

    async def ainvoke(self, payload, *a, **k):
        # The corpus/catalog rides in the HUMAN turn, not the system prompt, so
        # both have to be captured to prove nothing leaked.
        msg = payload["messages"][0]
        self._captured["human"] = (
            msg.content if isinstance(msg.content, str) else str(msg.content)
        )
        return {"messages": []}


@pytest.fixture()
def editor_run(monkeypatch):
    """Run the real editor_agent node against a fake LLM/loop and capture what it
    bound. Everything patched here is infrastructure (LLM, DB, constraints); the
    tool selection under test is the node's own."""
    import app.agent.nodes.editor_agent as ea
    import app.agent.nodes.tool_agent as ta
    from app.services import constraints as _constraints

    captured: dict = {}

    def fake_create_react_agent(llm, tools, prompt=None, **kwargs):
        captured["tools"] = [t.name for t in tools]
        captured["system"] = prompt.content if prompt is not None else ""
        return _FakeReact(captured)

    async def fake_index(project_id, limit=200):
        # Deliberately NON-empty: at medium this becomes the catalog + get_papers,
        # so a min run that leaks it would show up here.
        captured["index_loaded"] = True
        return [{"id": "C1", "title": "Attention Is All You Need", "year": 2017}]

    async def fake_constraints_load(owner_id, project_id):
        return ""

    monkeypatch.setattr(ea, "create_react_agent", fake_create_react_agent)
    monkeypatch.setattr(ea, "_build_llm", lambda model, **k: object())
    monkeypatch.setattr(ta, "_load_project_index", fake_index)
    monkeypatch.setattr(_constraints, "load", fake_constraints_load)

    async def _run(**over):
        state = {
            "user_id": "u1", "project_id": "p1", "messages": [],
            "user_instruction": "tighten the intro", "active_file_path": "main.tex",
            "latex_content": "\\section{Intro}", "model": "m",
            "effort": "min", "edit_mode": "manual",
        }
        state.update(over)
        await ea.editor_agent(state)
        return captured

    return _run


class TestWritingMinToolset:
    _CITE_TOOLS = {"paper_search", "get_papers", "collection_bibtex", "deep_read"}

    async def test_min_binds_no_literature_tool(self, editor_run):
        cap = await editor_run()
        assert set(cap["tools"]) & self._CITE_TOOLS == set()

    async def test_min_keeps_the_editing_tools(self, editor_run):
        """The point of the tier is that editing still works."""
        cap = await editor_run()
        for needed in ("edit_file", "apply_patch", "create_file", "read_file",
                       "grep", "check_references", "compile_check"):
            assert needed in cap["tools"], needed

    async def test_min_never_loads_the_paper_index(self, editor_run):
        """The catalog is the expensive half of the prompt — min must not pay for
        a corpus it has no tool to query."""
        cap = await editor_run()
        assert "index_loaded" not in cap

    async def test_a_collection_reference_does_not_reopen_the_corpus(self, editor_run):
        cap = await editor_run(collection_refs=[{"project_id": "p2"}])
        assert set(cap["tools"]) & self._CITE_TOOLS == set()
        assert "COLLECTION CATALOG" not in cap["human"]

    async def test_min_prompt_states_the_limit(self, editor_run):
        cap = await editor_run()
        assert "Depth: MIN" in cap["system"]
        assert "never write a \\cite key or a BibTeX entry from your own memory" \
            in cap["system"]

    async def test_medium_still_binds_the_collection(self, editor_run):
        """Guard rail on the branch above: the other tiers are untouched."""
        cap = await editor_run(effort="medium")
        assert "get_papers" in cap["tools"]
        assert "deep_read" not in cap["tools"]  # abstracts only at medium

    async def test_max_still_binds_deep_read(self, editor_run):
        cap = await editor_run(effort="max")
        assert "deep_read" in cap["tools"]

    async def test_autonomous_min_gets_no_papers(self, editor_run):
        """The gather node is skipped at min, so a stale corpus must not sneak in
        through checkpointed state either."""
        cap = await editor_run(
            edit_mode="autonomous",
            search_papers=[{"title": "Some Paper", "authors": "X", "year": 2020}],
        )
        assert "Some Paper" not in cap["human"]
        assert "Depth: MIN" in cap["system"]


class TestAutonomousLiteratureParity:
    """Autonomous binds the SAME literature tools manual does, at the same tier.

    Autonomous used to bind none of them and rely entirely on the one-shot
    `autonomous_gather` pre-search, which meant it could not follow up on a gap the
    up-front plan missed, could not read inside a PDF at Max, and ignored a
    /research collection the user had explicitly scoped the turn to. Both modes now
    go through `_resolve_citation_context`, so the tiers cannot drift — that shared
    resolver is what these tests actually pin.

    Min is the deliberate exception and stays covered above: no literature tool in
    either mode.
    """

    _COLLECTION = [{
        "is_full_collection": True,
        "project_name": "my-refs",
        "papers": [
            {"id": "uuid-1", "title": "Deep Residual Learning", "year": 2016,
             "authors": "He et al.", "abstract": "Residual nets."},
        ],
    }]

    @pytest.mark.parametrize("effort", ["medium", "max"])
    async def test_same_tools_as_manual_on_the_index_path(self, editor_run, effort):
        manual = set((await editor_run(effort=effort, edit_mode="manual"))["tools"])
        auto = set((await editor_run(effort=effort, edit_mode="autonomous"))["tools"])
        assert manual - auto == {"ask_user"}  # nobody is there to answer
        assert auto <= manual

    @pytest.mark.parametrize("effort", ["medium", "max"])
    async def test_same_tools_as_manual_on_the_closed_corpus_path(self, editor_run, effort):
        kw = {"effort": effort, "collection_refs": self._COLLECTION}
        manual = set((await editor_run(edit_mode="manual", **kw))["tools"])
        auto = set((await editor_run(edit_mode="autonomous", **kw))["tools"])
        assert manual - auto == {"ask_user"}
        assert auto <= manual

    async def test_autonomous_medium_binds_search_and_collection(self, editor_run):
        cap = await editor_run(effort="medium", edit_mode="autonomous")
        for needed in ("paper_search", "get_papers", "collection_bibtex"):
            assert needed in cap["tools"], needed
        assert "deep_read" not in cap["tools"]  # abstracts only at medium

    async def test_autonomous_max_binds_deep_read(self, editor_run):
        cap = await editor_run(effort="max", edit_mode="autonomous")
        assert "deep_read" in cap["tools"]

    async def test_closed_corpus_still_withholds_paper_search(self, editor_run):
        """A /research mention scopes autonomous the same way it scopes manual:
        the collection is the only admissible corpus, so no web search."""
        cap = await editor_run(
            effort="medium", edit_mode="autonomous", collection_refs=self._COLLECTION,
        )
        assert "get_papers" in cap["tools"]
        assert "paper_search" not in cap["tools"]
        # "ask whether to widen" is unanswerable with nobody watching — the note
        # has to redirect that to the summary instead.
        assert "cannot ask the user anything mid-turn" in cap["system"]

    async def test_pregathered_papers_are_not_framed_as_a_closed_corpus(self, editor_run):
        """The pre-gather is still injected — it is the head start that keeps
        autonomous cheap — but it must not talk the loop out of its own tools."""
        cap = await editor_run(
            effort="medium", edit_mode="autonomous",
            search_papers=[{"title": "Some Paper", "authors": "X", "year": 2020}],
        )
        assert "Some Paper" in cap["human"]
        assert "cite ONLY these" not in cap["human"]
        assert "NOT a closed corpus" in cap["human"]
        assert "read them BEFORE reaching for a tool" in cap["system"]

    async def test_autonomous_reports_the_medium_depth_limit(self, editor_run):
        """Bound literature tools pull in the shared depth note, which is what
        stops the loop writing method detail it only ever saw an abstract of."""
        cap = await editor_run(effort="medium", edit_mode="autonomous")
        assert "ABSTRACTS ONLY this turn" in cap["system"]
