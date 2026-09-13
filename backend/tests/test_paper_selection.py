"""Multi-paper selection: scoping and seeding.

Selecting papers with /papers/ used to ROUTE — one paper went to a separate
tool-less handler, so a figure could never be drawn there and asking across
several papers was impossible. Selection now SCOPES instead: every turn runs the
normal ReAct loop, restricted to the chosen papers.

The two properties worth pinning:

1. `_conv_filter()` narrows by selection AND conversation. Losing the selection
   clause is the silent failure — "explain these three" would answer from the
   other 200 papers in the collection and still look correct.
2. The seed calls `deep_read_papers` with `questions=[task]`, which is what skips
   the question-generation LLM call. Lose that and every selected-paper turn pays
   an extra round-trip — the exact regression this design exists to avoid.

Run:
    pytest backend/tests/test_paper_selection.py
"""
import os
import sys
from unittest import mock
from uuid import UUID, uuid4

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import app.agent.nodes.research_agent as ra  # noqa: E402
import app.services.deep_read as dr  # noqa: E402


# autouse fixture, NOT setup_function: setup_function is skipped for methods inside
# a class, which left _current_project_id_ctx empty and made the seed bail at its
# own guard — two of the tests below then passed for the wrong reason.
@pytest.fixture(autouse=True)
def _run_context():
    ra._current_project_id_ctx.set("p1")
    ra._current_conversation_id_ctx.set("")
    ra._selected_paper_ids_ctx.set([])
    # The registries are module-level and keyed by run, so they leak across tests —
    # [Sn] numbering would continue from whatever the previous test registered.
    ra._reset_citation_registry("p1")


class TestCoercePaperIds:
    def test_valid_ids_become_uuids(self):
        a, b = str(uuid4()), str(uuid4())
        got = ra._coerce_paper_ids([a, b])
        assert got == [UUID(a), UUID(b)]

    def test_malformed_ids_are_dropped_not_raised(self):
        """A bad id from the wire must become 'not selected', not a 500."""
        good = str(uuid4())
        assert ra._coerce_paper_ids([good, "not-a-uuid", "", None]) == [UUID(good)]

    def test_none_and_empty(self):
        assert ra._coerce_paper_ids(None) == []
        assert ra._coerce_paper_ids([]) == []


class TestConvFilter:
    def _sql(self, clause) -> str:
        return str(clause.compile(compile_kwargs={"literal_binds": False}))

    def test_no_scope_is_permissive(self):
        """No conversation and no selection → unchanged whole-project behaviour."""
        assert self._sql(ra._conv_filter()) == "true"

    def test_selection_alone_narrows(self):
        pid = uuid4()
        ra._selected_paper_ids_ctx.set([pid])
        sql = self._sql(ra._conv_filter())
        assert "research_papers.id IN" in sql
        assert "research_conversation_papers" not in sql

    def test_conversation_alone_narrows(self):
        ra._current_conversation_id_ctx.set("c1")
        sql = self._sql(ra._conv_filter())
        assert "research_conversation_papers" in sql

    def test_selection_and_conversation_are_anded(self):
        """Both clauses must survive — a selection must not widen past the chat,
        and a chat must not widen past the selection."""
        ra._current_conversation_id_ctx.set("c1")
        ra._selected_paper_ids_ctx.set([uuid4()])
        sql = self._sql(ra._conv_filter())
        assert " AND " in sql
        assert "research_conversation_papers" in sql
        assert sql.count("research_papers.id IN") >= 1


class TestSeedSelectedPapers:
    async def test_no_selection_does_no_work(self):
        with mock.patch("app.services.deep_read.deep_read_papers") as dr:
            assert await ra._seed_selected_papers("anything") == ""
        dr.assert_not_called()

    async def test_seed_skips_question_generation(self):
        """`questions=[task]` is the whole latency argument — assert it explicitly."""
        pid = uuid4()
        ra._selected_paper_ids_ctx.set([pid])

        captured = {}

        async def fake_deep_read(rows, task, db, **kwargs):
            captured.update(kwargs)
            captured["task"] = task
            return {"chunks": [{
                "paper_id": str(pid), "paper_title": "A Paper",
                "section": "Method", "pages": [4, 5], "text": "We fine-tune…",
            }], "skipped": []}

        paper = mock.Mock()
        with mock.patch.object(ra, "AsyncSessionLocal", _fake_session([paper])), \
             mock.patch("app.services.deep_read.deep_read_papers", fake_deep_read):
            out = await ra._seed_selected_papers("how does it train?")

        assert captured["questions"] == ["how does it train?"]
        assert captured["task"] == "how does it train?"
        assert captured["max_papers"] == 1     # the user named them; read them all
        assert "We fine-tune" in out
        assert "Method" in out and "p.4" in out
        assert "do NOT call deep_read again" in out

    async def test_unreadable_papers_are_declared(self):
        pid = uuid4()
        ra._selected_paper_ids_ctx.set([pid])

        async def fake_deep_read(rows, task, db, **kwargs):
            return {
                "chunks": [{"paper_id": str(pid), "paper_title": "A", "section": "",
                            "pages": [], "text": "text"}],
                "skipped": [{"title": "Abstract Only Paper", "reason": "no PDF"}],
            }

        with mock.patch.object(ra, "AsyncSessionLocal", _fake_session([mock.Mock()])), \
             mock.patch("app.services.deep_read.deep_read_papers", fake_deep_read):
            out = await ra._seed_selected_papers("q")

        assert "Abstract Only Paper" in out
        assert "rather than inventing" in out

    async def test_retrieval_failure_degrades_to_empty(self):
        """Seeding is an optimisation — it must never be what breaks a run."""
        ra._selected_paper_ids_ctx.set([uuid4()])

        async def boom(*a, **k):
            raise RuntimeError("embedding provider down")

        with mock.patch.object(ra, "AsyncSessionLocal", _fake_session([mock.Mock()])), \
             mock.patch("app.services.deep_read.deep_read_papers", boom):
            assert await ra._seed_selected_papers("q") == ""

    async def test_no_chunks_returns_empty_block(self):
        ra._selected_paper_ids_ctx.set([uuid4()])

        async def empty(*a, **k):
            return {"chunks": [], "skipped": []}

        with mock.patch.object(ra, "AsyncSessionLocal", _fake_session([mock.Mock()])), \
             mock.patch("app.services.deep_read.deep_read_papers", empty):
            assert await ra._seed_selected_papers("q") == ""


def _fake_session(rows):
    """Minimal AsyncSessionLocal stand-in whose execute() yields `rows`."""
    class _Result:
        def scalars(self):
            return self

        def all(self):
            return rows

    class _Session:
        async def execute(self, *a, **k):
            return _Result()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

    return lambda: _Session()


class TestSourceRegistry:
    def test_numbering_is_continuous_across_calls(self):
        """The seed and every deep_read share one [Sn] space, so a single map
        resolves the whole answer."""
        first = ra._register_sources("p1", [
            {"paper_id": "a", "paper_title": "A", "section": "M", "pages": [3, 4], "text": "x"},
            {"paper_id": "a", "paper_title": "A", "section": "R", "pages": [7, 7], "text": "y"},
        ])
        second = ra._register_sources("p1", [
            {"paper_id": "b", "paper_title": "B", "section": "I", "pages": [1, 1], "text": "z"},
        ])
        assert [n for n, _ in first] == [1, 2]
        assert [n for n, _ in second] == [3]

    def test_translates_deep_read_vocabulary_to_anchor_vocabulary(self):
        """deep_read says section/pages; build_answer_sources wants name/page_start."""
        [(n, entry)] = ra._register_sources("p1", [
            {"paper_id": "a", "paper_title": "A Paper", "section": "Method",
             "pages": [4, 5], "text": "body"},
        ])
        assert n == 1
        assert entry == {
            "paper_id": "a", "paper_title": "A Paper",
            "name": "Method", "text": "body", "page_start": 4,
        }

    def test_missing_pages_becomes_none(self):
        [(_, entry)] = ra._register_sources("p1", [
            {"paper_id": "a", "paper_title": "A", "section": "", "pages": [], "text": "t"},
        ])
        assert entry["page_start"] is None

    def test_reset_clears_the_registry(self):
        ra._register_sources("p1", [{"paper_id": "a", "paper_title": "A",
                                     "section": "", "pages": [], "text": "t"}])
        ra._reset_citation_registry("p1")
        assert ra._source_registry[ra._rk("p1")] == {}


class TestResolveAnswerSources:
    async def test_no_markers_resolves_nothing(self):
        ra._register_sources("p1", [{"paper_id": "a", "paper_title": "A",
                                     "section": "", "pages": [1], "text": "t"}])
        assert await ra._resolve_answer_sources("p1", "An answer with no markers.") == []

    async def test_groups_by_paper_and_stamps_paper_id(self):
        """Each PDF is opened once, and every source carries the paper to open."""
        ra._register_sources("p1", [
            {"paper_id": "aaa", "paper_title": "A", "section": "M", "pages": [2], "text": "t1"},
            {"paper_id": "bbb", "paper_title": "B", "section": "R", "pages": [9], "text": "t2"},
        ])
        fetched = []

        async def fake_get(key):
            fetched.append(key)
            return b"%PDF-fake"

        def fake_build(pdf_bytes, chunks_by_n, answer_text):
            return [{"n": n, "marker": f"[S{n}]", "page": 1, "page_exact": True,
                     "quote": "q", "section": "", "match": "sentence"}
                    for n in chunks_by_n]

        with mock.patch("app.services.s3_store.aget_object_bytes", fake_get), \
             mock.patch("app.services.paper_indexer.build_answer_sources", fake_build):
            out = await ra._resolve_answer_sources("p1", "claim [S1] and claim [S2]")

        assert sorted(fetched) == ["research/pdfs/aaa.pdf", "research/pdfs/bbb.pdf"]
        assert [(s["n"], s["paper_id"]) for s in out] == [(1, "aaa"), (2, "bbb")]
        assert {s["paper_title"] for s in out} == {"A", "B"}

    async def test_unused_markers_are_not_resolved(self):
        ra._register_sources("p1", [
            {"paper_id": "aaa", "paper_title": "A", "section": "", "pages": [1], "text": "t"},
            {"paper_id": "bbb", "paper_title": "B", "section": "", "pages": [1], "text": "t"},
        ])
        seen = {}

        async def fake_get(key):
            return b"%PDF"

        def fake_build(pdf_bytes, chunks_by_n, answer_text):
            seen.update(chunks_by_n)
            return []

        with mock.patch("app.services.s3_store.aget_object_bytes", fake_get), \
             mock.patch("app.services.paper_indexer.build_answer_sources", fake_build):
            await ra._resolve_answer_sources("p1", "only cites [S2]")

        assert list(seen) == [2]

    async def test_paper_without_pdf_is_skipped_not_fatal(self):
        """A full-text-only paper has no page to jump to; its [n] still works."""
        ra._register_sources("p1", [
            {"paper_id": "aaa", "paper_title": "A", "section": "", "pages": [1], "text": "t"},
        ])

        async def missing(key):
            raise FileNotFoundError(key)

        with mock.patch("app.services.s3_store.aget_object_bytes", missing):
            assert await ra._resolve_answer_sources("p1", "cites [S1]") == []

    async def test_resolution_failure_is_swallowed(self):
        ra._register_sources("p1", [
            {"paper_id": "aaa", "paper_title": "A", "section": "", "pages": [1], "text": "t"},
        ])

        async def fake_get(key):
            return b"%PDF"

        def boom(*a, **k):
            raise RuntimeError("corrupt pdf")

        with mock.patch("app.services.s3_store.aget_object_bytes", fake_get), \
             mock.patch("app.services.paper_indexer.build_answer_sources", boom):
            assert await ra._resolve_answer_sources("p1", "cites [S1]") == []

    async def test_hallucinated_marker_is_ignored(self):
        """The model inventing [S99] must not resolve to someone else's passage."""
        ra._register_sources("p1", [
            {"paper_id": "aaa", "paper_title": "A", "section": "", "pages": [1], "text": "t"},
        ])
        g = mock.AsyncMock()
        with mock.patch("app.services.s3_store.aget_object_bytes", g):
            assert await ra._resolve_answer_sources("p1", "cites [S99]") == []
        g.assert_not_called()


class TestSelectionDisablesAcquisition:
    """A selected-paper question must not go shopping.

    Observed before this: "explain this paper" seeded 3 passages correctly, then ran
    the planner, then fired five external searches and indexed 60 new papers into the
    collection. Scoping READS via _conv_filter did nothing about it — search_and_index
    fetches from Scholar/OpenAlex, which no SQL predicate can reach.
    """

    def test_selection_toolset_has_no_acquisition_tools(self):
        names = {t.name for t in ra.SELECTION_TOOLS}
        assert "search_and_index" not in names, "external acquisition is still bound"
        assert "remove_paper_from_collection" not in names
        assert names == {"search_collection", "get_collection_summary"}

    def test_selection_toolset_is_a_replacement_not_an_extension(self):
        """It must REPLACE TOOLS — extending it would keep search_and_index."""
        default = {t.name for t in ra.TOOLS}
        assert "search_and_index" in default          # the default loop still searches
        assert not {t.name for t in ra.SELECTION_TOOLS} - default   # strict subset

    def test_selection_prompt_forbids_searching(self):
        p = ra.SELECTION_PROMPT.lower()
        assert "no search tools" in p
        assert "do not add anything to the collection" in p
        # And it must say what to do when the papers fall short, or the model will
        # improvise its way back to searching.
        assert "cannot answer" in p

    def test_deep_read_and_images_still_compose_with_the_selection_toolset(self):
        """The selection drops acquisition, not capability."""
        combined = {t.name for t in ra.SELECTION_TOOLS + ra.DEEP_READ_TOOLS + ra.IMAGE_TOOLS}
        assert "deep_read" in combined
        assert "generate_illustration" in combined


class TestPlannerSkippedOnSelection:
    def test_planner_is_guarded_by_the_selection(self):
        """The planner's output is a search_plan; with papers named there is nothing
        to plan, and running it costs the very LLM call the seed exists to save.
        (The guard also skips on an active research skill — same exclusivity logic,
        pinned separately in test_research_skills.py.)"""
        import inspect

        src = inspect.getsource(ra.run_research_agent)
        guard = next(
            line for line in src.splitlines()
            if line.strip() == "if not _selected_paper_ids_ctx.get() and not skill_prompt:"
        )
        assert guard  # present
        # generate_response_spec must sit INSIDE that guard (deeper indentation).
        planner_line = next(
            line for line in src.splitlines() if "spec = await generate_response_spec(" in line
        )
        guard_indent = len(guard) - len(guard.lstrip())
        assert len(planner_line) - len(planner_line.lstrip()) > guard_indent

    def test_collection_context_does_not_tell_a_selection_to_search(self):
        src = inspect_source_of_run()
        # The "search for papers NOT already in this list" nudge must be unreachable
        # when a selection exists — it lives in the else-branch now.
        assert "Search for papers NOT already in this list" in src   # still there for normal runs
        assert "elif _selected_paper_ids_ctx.get():" in src          # ...but bypassed


def inspect_source_of_run() -> str:
    import inspect
    return inspect.getsource(ra.run_research_agent)


class TestEnsureReadable:
    """A selected paper with no stored PDF should get one fetch attempt.

    Papers added from a Scholar/OpenAlex search carry an abstract and no PDF, so
    deep_read skipped them and the answer came back abstract-level — precisely the
    wrong outcome when the user pointed AT that paper.
    """

    def _paper(self, *, has_pdf=False, full_text=None, title="A Paper"):
        p = mock.Mock()
        p.has_pdf = has_pdf
        p.full_text_source = full_text
        p.title = title
        p.doi = "10.1/x"
        p.id = "pid-1"
        p.project_id = "proj-1"
        return p

    async def test_readable_papers_are_left_alone(self):
        db = mock.AsyncMock()
        with mock.patch("app.services.openalex_pdf.resolve_pdf_url") as r:
            assert await dr.ensure_readable([self._paper(has_pdf=True)], db) == []
        r.assert_not_called()

    async def test_fetches_and_marks_the_paper_readable(self):
        db = mock.AsyncMock()
        paper = self._paper()

        with mock.patch("app.services.pdf_quota.pdf_slot_available",
                        mock.AsyncMock(return_value=(True, "plus", 50))), \
             mock.patch("app.services.openalex_pdf.resolve_pdf_url",
                        mock.AsyncMock(return_value="https://oa/x.pdf")), \
             mock.patch("app.services.openalex_pdf.is_openalex_content_url", lambda u: True), \
             mock.patch("app.services.openalex_pdf.download_pdf",
                        mock.AsyncMock(return_value=b"%PDF-1.7 body")), \
             mock.patch("app.services.s3_store.aput_object_bytes", mock.AsyncMock()) as put:
            still = await dr.ensure_readable([paper], db)

        assert still == []
        assert paper.has_pdf is True
        put.assert_awaited_once()
        assert put.await_args[0][0] == "research/pdfs/pid-1.pdf"

    async def test_quota_exhaustion_stops_fetching(self):
        """Auto-fetch must not mint free quota — it goes through the same gate as
        the upload/fetch endpoints."""
        db = mock.AsyncMock()
        paper = self._paper()

        with mock.patch("app.services.pdf_quota.pdf_slot_available",
                        mock.AsyncMock(return_value=(False, "free", 10))), \
             mock.patch("app.services.openalex_pdf.resolve_pdf_url") as resolve:
            still = await dr.ensure_readable([paper], db)

        resolve.assert_not_called()
        assert still == ["A Paper"]
        assert paper.has_pdf is False

    async def test_no_pdf_found_degrades_quietly(self):
        db = mock.AsyncMock()
        paper = self._paper()

        with mock.patch("app.services.pdf_quota.pdf_slot_available",
                        mock.AsyncMock(return_value=(True, "plus", 50))), \
             mock.patch("app.services.openalex_pdf.resolve_pdf_url",
                        mock.AsyncMock(return_value=None)), \
             mock.patch("app.services.arxiv_pdf.resolve_arxiv_pdf",
                        mock.AsyncMock(return_value=None)):
            still = await dr.ensure_readable([paper], db)

        assert still == ["A Paper"]
        assert paper.has_pdf is False

    async def test_non_pdf_response_is_rejected(self):
        """A 200 that returns an HTML paywall page must not be stored as a PDF."""
        db = mock.AsyncMock()
        paper = self._paper()

        with mock.patch("app.services.pdf_quota.pdf_slot_available",
                        mock.AsyncMock(return_value=(True, "plus", 50))), \
             mock.patch("app.services.openalex_pdf.resolve_pdf_url",
                        mock.AsyncMock(return_value="https://oa/x")), \
             mock.patch("app.services.openalex_pdf.is_openalex_content_url", lambda u: True), \
             mock.patch("app.services.openalex_pdf.download_pdf",
                        mock.AsyncMock(return_value=b"<html>paywall</html>")), \
             mock.patch("app.services.s3_store.aput_object_bytes", mock.AsyncMock()) as put:
            still = await dr.ensure_readable([paper], db)

        put.assert_not_called()
        assert still == ["A Paper"]
        assert paper.has_pdf is False

    async def test_fetch_failure_is_not_fatal(self):
        db = mock.AsyncMock()
        paper = self._paper()

        with mock.patch("app.services.pdf_quota.pdf_slot_available",
                        mock.AsyncMock(return_value=(True, "plus", 50))), \
             mock.patch("app.services.openalex_pdf.resolve_pdf_url",
                        mock.AsyncMock(side_effect=RuntimeError("network"))):
            still = await dr.ensure_readable([paper], db)

        assert still == ["A Paper"]


class TestSilentToolsNowStream:
    def test_every_research_tool_emits_status(self):
        """A tool that runs invisibly looks like a hang. Audited by AST because a
        grep over the module body can't tell which function a call belongs to."""
        import ast
        import inspect
        import textwrap

        delegating = {"search_and_index", "deep_read"}  # emit via helpers/on_step
        missing = []
        for t in ra.TOOLS + ra.DEEP_READ_TOOLS + ra.IMAGE_TOOLS + ra.SELECTION_TOOLS:
            fn = getattr(t, "func", None) or getattr(t, "coroutine", None)
            if fn is None or fn.__name__ in delegating:
                continue
            tree = ast.parse(textwrap.dedent(inspect.getsource(fn)))
            emits = any(
                isinstance(n, ast.Call)
                and ((isinstance(n.func, ast.Name) and n.func.id == "_send_status")
                     or (isinstance(n.func, ast.Attribute) and n.func.attr == "_send_status"))
                for n in ast.walk(tree)
            )
            if not emits:
                missing.append(fn.__name__)
        assert not missing, f"tools run with no visible step: {missing}"


class TestDeepReadFetchesOnDemand:
    """The fetch lives in deep_read_papers, so EVERY caller gets it.

    This is the Max-mode gap: `deep_read` on a paper with no stored PDF used to
    report "abstract only" and stop. A PDF that exists but was never indexed always
    worked — load_payload indexes lazily on first read — so only the missing-PDF
    case needed fixing.
    """

    async def test_deep_read_papers_tries_to_make_papers_readable_first(self):
        called = {}

        async def spy(papers, db, *, on_step=None):
            called["n"] = len(papers)
            return []

        paper = mock.Mock()
        paper.has_pdf = False
        paper.full_text_source = None
        paper.title = "Abstract Only"

        with mock.patch.object(dr, "ensure_readable", spy):
            out = await dr.deep_read_papers([paper], "task", mock.AsyncMock())

        assert called["n"] == 1, "deep_read_papers must attempt a fetch before skipping"
        # Still unreadable after the (stubbed) attempt → reported, not silently dropped.
        assert out["chunks"] == []
        assert out["skipped"] and "abstract only" in out["skipped"][0]["reason"]

    async def test_a_paper_made_readable_is_no_longer_skipped(self):
        paper = mock.Mock()
        paper.has_pdf = False
        paper.full_text_source = None
        paper.title = "Fetchable"

        async def fetches(papers, db, *, on_step=None):
            papers[0].has_pdf = True          # what a successful fetch does
            return []

        with mock.patch.object(dr, "ensure_readable", fetches), \
             mock.patch.object(dr, "turn_budget_remaining", lambda k: 0):
            out = await dr.deep_read_papers([paper], "task", mock.AsyncMock())

        # It got past the readability gate — it is no longer in `skipped`.
        assert out["skipped"] == []


class TestDepthIsChosenNotInferred:
    """Depth follows the effort tier ALONE, in both modes.

    Earlier versions force-bound deep_read whenever papers were selected, and
    otherwise auto-enabled it if the chat happened to contain an indexed paper — so
    the same question could be fast or slow depending on history the user couldn't
    see. Every deep read costs seconds (embedding, rerank, first-touch index), so
    it is now a choice.
    """

    def test_research_binds_deep_read_only_at_max(self):
        import inspect
        src = inspect.getsource(ra.run_research_agent)
        assert 'deep_ok = effort == "max"' in src
        # The two removed heuristics must not creep back.
        assert "papers explicitly selected" not in src
        assert "indexed papers present" not in src

    def test_research_seed_depth_follows_the_tier(self):
        import inspect
        src = inspect.getsource(ra.run_research_agent)
        assert "_seed_selected_papers(user_instruction) if deep_ok" in src
        assert "_seed_selected_abstracts()" in src

    def test_writing_binds_deep_read_only_at_max(self):
        import inspect
        from app.agent.nodes import editor_agent as ea
        src = inspect.getsource(ea.editor_agent)
        assert '_effort = (state.get("effort") or "").lower()' in src
        assert 'deep = _effort == "max"' in src
        # deep_read must never be in an unconditional tool list any more.
        for line in src.splitlines():
            if "cite_tools = [" in line:
                assert "deep_read" not in line, f"deep_read bound unconditionally: {line.strip()}"

    def test_writing_medium_declares_its_depth(self):
        from app.agent.nodes import editor_agent as ea
        note = ea._MEDIUM_DEPTH_NOTE.lower()
        assert "abstracts only" in note
        assert "max" in note   # tells the user how to get more


class TestAbstractSeed:
    async def test_returns_nothing_without_a_selection(self):
        assert await ra._seed_selected_abstracts() == ""

    async def test_lists_abstracts_and_states_the_limit(self):
        pid = uuid4()
        ra._selected_paper_ids_ctx.set([pid])
        paper = mock.Mock()
        paper.id = pid
        paper.title = "A Paper"
        paper.abstract = "We propose a thing."

        with mock.patch.object(ra, "AsyncSessionLocal", _fake_session([paper])):
            out = await ra._seed_selected_abstracts()

        assert "A Paper" in out and "We propose a thing." in out
        assert "reading abstracts, not the papers" in out
        assert "Max effort" in out          # the way out is named
        assert "[1]" in out                 # citation number assigned

    async def test_missing_abstract_is_declared_not_blank(self):
        pid = uuid4()
        ra._selected_paper_ids_ctx.set([pid])
        paper = mock.Mock()
        paper.id = pid
        paper.title = "No Abstract"
        paper.abstract = None

        with mock.patch.object(ra, "AsyncSessionLocal", _fake_session([paper])):
            out = await ra._seed_selected_abstracts()

        assert "(no abstract stored)" in out

    async def test_db_failure_degrades_to_empty(self):
        ra._selected_paper_ids_ctx.set([uuid4()])

        def boom():
            raise RuntimeError("db down")

        with mock.patch.object(ra, "AsyncSessionLocal", boom):
            assert await ra._seed_selected_abstracts() == ""


class TestStreamMatchesFinalAnswer:
    """What streams must be what gets kept — and nothing may be dropped.

    The loop opens a NEW AI message around every tool call. A model that writes a
    section, generates a figure, then keeps writing therefore produces two
    content-bearing messages. Keeping only the last one dropped everything written
    before the tool call: the answer visibly restarted from the middle.

    An earlier attempt fixed the SYMPTOM from the other side — clearing the stream
    buffer on each new model call so it matched that truncated final. That made the
    two agree by throwing the same content away twice. Accumulating instead makes
    them agree by keeping it, and the stream needs no reset at all.
    """

    def test_final_content_keeps_every_ai_message(self):
        import inspect
        src = inspect.getsource(ra.run_research_agent)
        assert 'final_content = "\\n\\n".join(' in src, "the answer must accumulate, not take the last"
        # The old last-message-wins extraction must not come back.
        assert "for m in reversed(messages):" not in src

    def test_no_stream_reset_is_emitted(self):
        """With accumulation, resetting the buffer would delete real answer text."""
        import inspect
        src = inspect.getsource(ra.run_research_agent)
        assert "agent_message_reset" not in src

    def test_illustrations_are_reattached_after_accumulation(self):
        """The figure safety net must run on the WHOLE answer, or a tag placed in
        an early message would look unreferenced and get appended twice."""
        import inspect
        src = inspect.getsource(ra.run_research_agent)
        acc = src.index('final_content = "\\n\\n".join(')
        reattach = src.index("_append_unreferenced_illustrations(project_id, final_content)")
        assert acc < reattach


class TestIllustrationPerTurnCap:
    """A turn may draw at most `image_gen_max_per_turn` illustrations (~$0.04 each).

    Counted as ATTEMPTS, not successes: the registry only records what was stored,
    so a run that keeps failing would otherwise retry — and pay — without limit.
    """

    async def _draw(self):
        return await ra.generate_illustration.ainvoke({"description": "a diagram", "caption": ""})

    async def test_stops_at_the_cap(self, monkeypatch):
        monkeypatch.setattr(ra.settings, "image_gen_max_per_turn", 2)
        calls = {"n": 0}

        async def fake_generate(prompt, **kw):
            calls["n"] += 1
            raise RuntimeError("should not be reached past the cap")

        ra._illustration_attempts[ra._rk("p1")] = 2
        with mock.patch("app.services.image_gen.generate", fake_generate):
            out = await self._draw()

        assert calls["n"] == 0, "the cap must be checked BEFORE spending"
        assert "limit reached" in out
        assert "Do not call generate_illustration again" in out

    async def test_attempts_are_counted_even_when_generation_fails(self, monkeypatch):
        """A failed render still cost an API call — it must consume budget, or a
        failing loop retries forever."""
        monkeypatch.setattr(ra.settings, "image_gen_max_per_turn", 5)
        from app.services import image_gen as ig

        async def boom(prompt, **kw):
            raise ig.ImageGenUnavailable("provider down")

        with mock.patch("app.services.image_gen.generate", boom):
            await self._draw()

        assert ra._illustration_attempts[ra._rk("p1")] == 1

    def test_reset_refills_the_budget(self):
        ra._illustration_attempts[ra._rk("p1")] = 5
        ra._reset_citation_registry("p1")
        assert ra._illustration_attempts[ra._rk("p1")] == 0
