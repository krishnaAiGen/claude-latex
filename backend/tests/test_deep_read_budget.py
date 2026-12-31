"""The three-tier retrieval budget in services/deep_read.

These pin the arithmetic that keeps a ReAct turn from going quadratic. A loop
re-sends its whole message list on every LLM call and nothing trims history, so
the k-th read is still being paid for on call 40 — the per-turn cap is what
bounds that, and the per-paper / per-call caps are what stop a single read from
spending it all at once.

Everything hosted is stubbed: retrieval is pure numpy in production but needs an
index here, and question generation and embedding are network calls.
"""
from unittest.mock import AsyncMock

import pytest

from app.config import settings
from app.services import deep_read


KEY = "proj-under-test"


class FakePaper:
    """Enough ResearchPaper surface for deep_read_papers to treat it as readable."""

    def __init__(self, pid: str, title: str):
        self.id = pid
        self.title = title
        self.has_pdf = True
        self.full_text_source = None
        self.sections_json = '{"indexed": true}'   # already indexed → no embed call


def _chunk(paper: str, i: int, size: int) -> dict:
    return {"name": f"sec{i}", "text": f"{paper}-{i}-" + ("x" * size),
            "page_start": i, "page_end": i}


@pytest.fixture(autouse=True)
def _clean_budget():
    deep_read.reset_turn_budget(KEY)
    yield
    deep_read.reset_turn_budget(KEY)


@pytest.fixture
def stub(monkeypatch):
    """Stub the pipeline around the budget arithmetic, leaving that arithmetic real."""
    async def fake_questions(task, context=""):
        return [f"q{i}" for i in range(settings.deep_read_max_questions)]

    async def fake_embed(texts):
        return [[0.0] for _ in texts]

    async def fake_load(paper, db, *, stored_text=None, on_step=None):
        return ({"paper": paper.id}, None)

    def fake_retrieve(payload, qvec, question, page, k):
        # Unique text per (paper, question, rank) so nothing dedupes away and the
        # caps are what limit the result, not incidental overlap.
        pid = payload["paper"]
        return [], [_chunk(f"{pid}-{question}", i, 300) for i in range(k)]

    monkeypatch.setattr("app.services.question_gen.generate_questions", fake_questions)
    monkeypatch.setattr(deep_read, "_embed_texts", fake_embed)
    monkeypatch.setattr(deep_read, "load_payload", fake_load)
    monkeypatch.setattr(deep_read, "load_stored_text",
                        lambda paper, db: _async_none())
    monkeypatch.setattr(deep_read, "retrieve_sections", fake_retrieve)
    monkeypatch.setattr(settings, "rerank_enabled", False)


async def _async_none():
    return None


class TestPerPaperCap:
    """Tier 2 — one paper cannot outspend its share across its sub-questions."""

    @pytest.mark.asyncio
    async def test_single_paper_capped_at_per_paper_not_questions_times_query(self, stub):
        # 5 questions x 3 per query = 15 candidates, but one paper may keep 8.
        result = await deep_read.deep_read_papers(
            [FakePaper("p1", "Paper One")], "task", db=AsyncMock(), budget_key=KEY,
        )
        assert len(result["chunks"]) == settings.deep_read_chunks_per_paper

    @pytest.mark.asyncio
    async def test_questions_share_the_paper_budget_round_robin(self, stub):
        """Every question gets a passage before any question gets a second one.

        Draining question 1 first would let a single sub-question eat the paper's
        whole allowance, which is exactly what the round-robin exists to prevent.
        """
        result = await deep_read.deep_read_papers(
            [FakePaper("p1", "Paper One")], "task", db=AsyncMock(), budget_key=KEY,
        )
        questions = {c["text"].split("-")[1] for c in result["chunks"]}
        assert len(questions) == settings.deep_read_max_questions


class TestCallCapScalesWithPapers:
    """Tier 3 — the ceiling follows paper count instead of being a flat constant."""

    @pytest.mark.asyncio
    async def test_one_paper_gets_a_real_read(self, stub):
        result = await deep_read.deep_read_papers(
            [FakePaper("p1", "One")], "task", db=AsyncMock(), budget_key=KEY,
        )
        # The old flat cap of 12 was a 5-paper pool's ceiling; a lone attached PDF
        # should not be limited to the share it would have got in a crowd.
        assert len(result["chunks"]) == settings.deep_read_chunks_per_paper

    @pytest.mark.asyncio
    async def test_many_papers_bounded_by_hard_ceiling(self, stub):
        papers = [FakePaper(f"p{i}", f"Paper {i}") for i in range(5)]
        result = await deep_read.deep_read_papers(
            papers, "task", db=AsyncMock(), budget_key=KEY,
        )
        assert len(result["chunks"]) <= settings.deep_read_max_chunks


class TestTurnBudget:
    """Tier 4 — the bound that linearises a multi-read turn."""

    @pytest.mark.asyncio
    async def test_spend_accumulates_across_calls(self, stub):
        before = deep_read.turn_budget_remaining(KEY)
        await deep_read.deep_read_papers(
            [FakePaper("p1", "One")], "task", db=AsyncMock(), budget_key=KEY,
        )
        mid = deep_read.turn_budget_remaining(KEY)
        await deep_read.deep_read_papers(
            [FakePaper("p2", "Two")], "task", db=AsyncMock(), budget_key=KEY,
        )
        assert before > mid > deep_read.turn_budget_remaining(KEY)

    @pytest.mark.asyncio
    async def test_exhausted_budget_reports_itself_not_an_empty_result(self, stub, monkeypatch):
        monkeypatch.setattr(settings, "deep_read_turn_char_budget", 10)
        deep_read.reset_turn_budget(KEY)
        await deep_read.deep_read_papers(
            [FakePaper("p1", "One")], "task", db=AsyncMock(), budget_key=KEY,
        )
        result = await deep_read.deep_read_papers(
            [FakePaper("p2", "Two")], "task", db=AsyncMock(), budget_key=KEY,
        )
        # "Ran out" and "these papers don't cover it" demand opposite responses
        # from the model, so they must never be indistinguishable.
        assert result["chunks"] == []
        assert result["budget_exhausted"] is True

    @pytest.mark.asyncio
    async def test_partial_budget_still_returns_best_passages(self, stub, monkeypatch):
        # ~1.5k chars fits a few of this fixture's chunks but not a full paper.
        monkeypatch.setattr(settings, "deep_read_turn_char_budget", 1500)
        deep_read.reset_turn_budget(KEY)
        result = await deep_read.deep_read_papers(
            [FakePaper("p1", "One")], "task", db=AsyncMock(), budget_key=KEY,
        )
        # A read that indexed a paper and paid for a rerank must not come back
        # empty over a few hundred characters.
        assert 0 < len(result["chunks"]) < settings.deep_read_chunks_per_paper

    @pytest.mark.asyncio
    async def test_charges_serialized_size_not_just_text(self, stub):
        """Metadata is ~11% of a real chunk and used to ride free."""
        result = await deep_read.deep_read_papers(
            [FakePaper("p1", "One")], "task", db=AsyncMock(), budget_key=KEY,
        )
        spent = settings.deep_read_turn_char_budget - deep_read.turn_budget_remaining(KEY)
        text_only = sum(len(c["text"]) for c in result["chunks"])
        assert spent > text_only


class TestPerCallReserve:
    """A first broad read must not be able to swallow the whole turn."""

    @pytest.mark.asyncio
    async def test_one_call_cannot_spend_the_whole_budget(self, stub):
        papers = [FakePaper(f"p{i}", f"Paper {i}") for i in range(5)]
        await deep_read.deep_read_papers(
            papers, "task", db=AsyncMock(), budget_key=KEY,
        )
        left = deep_read.turn_budget_remaining(KEY)
        # Room must survive for the follow-up reads — an agent whose second call
        # always returns empty is an agent that starts answering from memory.
        assert left >= deep_read._paper_cost()

    @pytest.mark.asyncio
    async def test_reserve_leaves_room_for_many_successive_reads(self, stub):
        papers = [FakePaper(f"p{i}", f"Paper {i}") for i in range(5)]
        got = []
        for _ in range(4):
            r = await deep_read.deep_read_papers(
                papers, "task", db=AsyncMock(), budget_key=KEY,
            )
            got.append(len(r["chunks"]))
        assert all(n > 0 for n in got), f"a follow-up read came back empty: {got}"

    @pytest.mark.asyncio
    async def test_reset_restores_a_full_budget(self, stub):
        await deep_read.deep_read_papers(
            [FakePaper("p1", "One")], "task", db=AsyncMock(), budget_key=KEY,
        )
        assert deep_read.turn_budget_remaining(KEY) < settings.deep_read_turn_char_budget
        deep_read.reset_turn_budget(KEY)
        assert deep_read.turn_budget_remaining(KEY) == settings.deep_read_turn_char_budget

    @pytest.mark.asyncio
    async def test_budgets_are_isolated_per_run(self, stub):
        await deep_read.deep_read_papers(
            [FakePaper("p1", "One")], "task", db=AsyncMock(), budget_key=KEY,
        )
        assert deep_read.turn_budget_remaining("another-project") == \
            settings.deep_read_turn_char_budget


class TestBudgetNote:
    """The remaining-budget sentence rides on the tool RESULT, not the prompt."""

    def test_exhausted_note_tells_the_model_to_stop_and_write(self):
        deep_read._turn_spend[KEY] = settings.deep_read_turn_char_budget
        note = deep_read.budget_note(KEY)
        assert "spent" in note.lower() or "last" in note.lower()
        assert "memory" in note.lower()   # must forbid filling the gap

    def test_healthy_note_reports_remaining_reads(self):
        deep_read.reset_turn_budget(KEY)
        note = deep_read.budget_note(KEY).lower()
        assert "paper(s) can be read" in note
        # Steering, not just a number: the note has to say how to spend it.
        assert "relevance" in note
