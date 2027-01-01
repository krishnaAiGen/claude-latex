"""Speed review: one call, held to the venue's bar. No network."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessageChunk

from app.review import pipeline, speed_review as sr, venue_lookup
from app.review.agents.base import TokenTracker
from app.review.pipeline import _verdict_from_score
from app.services import document_store

PAPER = (Path(__file__).parent / "planted.tex").read_text()


def check(score, *weaknesses):
    return {"score": score, "verdict": "ok", "strengths": [{"significance": "major", "title": "T", "body": "B"}],
            "weaknesses": list(weaknesses)}


def weakness(id, severity="minor", quote="Hyperparameters were tuned to give the best test accuracy"):
    return {"id": id, "severity": severity, "title": f"title {id}", "section": "Method", "quote": quote,
            "body": "b", "fix": "f", "fixability": "easy", "confidence": 0.9}


def reply(**change):
    return {
        "venue_bar": {"level": "solid", "expects": "Sound work."},
        "novelty": check(3.0, weakness("N1")), "soundness": check(2.0, weakness("S1", "major")),
        "rigor": check(2.5), "clarity": check(3.5, weakness("C1", "nit")),
        "reviewers": [{"id": "R1", "role": "Domain expert", "score": s, "confidence": 0.8, "summary": "s",
                       "for": "f", "against": "a", "questions": ["q"]} for s in (3.0, 2.4, 3.4)],
        "meta": {"overall": 2.9, "confidence": 0.7, "summary": "s", "strengths": ["x"], "weaknesses": ["y"],
                 "actionPlan": [{"label": "Must fix", "items": ["S1", "S1", "ZZ"]}], "acceptance_criteria": ["do it"]},
        **change,
    }


class FakeLLM:
    def __init__(self, text, usage=True, error=None):
        self.text, self.usage, self.error, self.extra_body, self.stream_usage = text, usage, error, None, False

    async def astream(self, messages):
        for i in range(0, len(self.text), 50):
            yield AIMessageChunk(content=self.text[i:i + 50])
        if self.error:
            raise self.error
        if self.usage and self.stream_usage:
            yield AIMessageChunk(content="", usage_metadata={"input_tokens": 900, "output_tokens": 300, "total_tokens": 1200})


async def run(monkeypatch, *llms, venue="PLOS ONE"):
    queue, used, events, tracker = list(llms), [], [], TokenTracker()
    monkeypatch.setattr(sr, "build_chat_llm", lambda model, **kw: used.append(model) or queue.pop(0))

    async def on_event(e):
        events.append(e)
    try:
        result = await sr.run_speed_review(PAPER, venue, "topic", on_event, tracker, _verdict_from_score)
    except RuntimeError as e:
        result = e
    return SimpleNamespace(result=result, events=events, used=used, calls=tracker.calls)


async def test_one_call_gives_checks_reviewers_and_meta(monkeypatch):
    r = await run(monkeypatch, FakeLLM(json.dumps(reply())))
    assert len(r.used) == 1
    assert [f.severity for f in r.result.findings] == ["major", "minor", "nit"]
    assert [f.id for f in r.result.findings] == ["F1", "F2", "F3"]
    assert [x.score for x in r.result.meta.reviewers] == [3.0, 2.4, 3.4]
    # The plan follows the new ids, lists each once, and leaves no finding out.
    assert [g["items"] for g in r.result.meta.actionPlan] == [["F1"], ["F2", "F3"]]
    assert r.calls == [{"source": "speed_review", "model": r.used[0], "prompt_tokens": 900, "completion_tokens": 300}]


async def test_progress_follows_the_reply(monkeypatch):
    r = await run(monkeypatch, FakeLLM(json.dumps(reply())))
    done = [e["agent"] for e in r.events if e["type"] == "agent_done"]
    assert done == ["novelty", "soundness", "rigor", "clarity"]
    kinds = [e["type"] for e in r.events]
    assert kinds.index("reviewers_start") < kinds.index("reviewers_done") < kinds.index("meta_start")
    assert [e["pct"] for e in r.events] == sorted(e["pct"] for e in r.events)


@pytest.mark.parametrize("scores,said,critical,want", [
    ((2.0, 2.5, 3.0), 4.4, 0, 3.0),   # cannot be above every reviewer
    ((2.0, 2.5, 3.0), 1.0, 0, 2.0),   # nor below
    ((3.0, 3.5, 4.0), 3.8, 1, 2.5),   # a critical weakness caps it
    ((3.0, 3.5, 4.0), 3.8, 2, 2.0),
])
async def test_overall_score_is_kept_honest(monkeypatch, scores, said, critical, want):
    full = reply(rigor=check(2.0, *(weakness(f"R{i}", "critical") for i in range(critical))))
    for reviewer, s in zip(full["reviewers"], scores):
        reviewer["score"] = s
    full["meta"]["overall"] = said
    r = await run(monkeypatch, FakeLLM(json.dumps(full)))
    assert r.result.meta.overall == want
    assert r.result.meta.verdict == _verdict_from_score(want)


async def test_a_quote_the_paper_does_not_contain_is_not_shown(monkeypatch):
    full = reply(rigor=check(2.0, weakness("R1", quote="We trained on ten thousand hospital records from 2019")))
    r = await run(monkeypatch, FakeLLM(json.dumps(full)))
    quotes = {f.title: f.quote for f in r.result.findings}
    assert quotes["title R1"] == "" and quotes["title S1"]


def test_quotes_survive_macros_citations_and_gaps():
    src = sr._squash(r"\mistral{} surpasses Llama 2 across all metrics, and we use attention~\citep{x2023} (GQA) for speed.")
    assert sr._is_quoted("Mistral surpasses Llama 2 across all metrics", src)
    assert sr._is_quoted("we use attention (GQA) for speed", src)
    assert sr._is_quoted("surpasses Llama 2 ... (GQA) for speed", src)
    assert not sr._is_quoted("we prove a lower bound on the regret of any algorithm", src)


@pytest.mark.parametrize("first", [
    FakeLLM("I cannot do that."),
    FakeLLM(json.dumps(reply())[:900]),
    FakeLLM("", error=ConnectionError("down")),
    FakeLLM(json.dumps({k: (check(2.0, weakness("X", quote="words nobody wrote in this paper at all")) if k in sr.CHECKS else v)
                        for k, v in reply().items()})),
])
async def test_a_bad_reply_is_tried_once_on_the_other_model(monkeypatch, first):
    r = await run(monkeypatch, first, FakeLLM(json.dumps(reply())))
    assert r.used == [sr.settings.speed_review_model, sr.settings.fallback_model]
    assert r.result.meta.overall == 2.9


async def test_two_bad_replies_fail_plainly_and_are_still_billed(monkeypatch):
    r = await run(monkeypatch, FakeLLM("no", usage=False), FakeLLM("no", usage=False))
    assert "try again" in str(r.result)
    assert len(r.calls) == 2 and all(c["prompt_tokens"] > 0 for c in r.calls)


@pytest.mark.parametrize("raw,want", [
    (r'{"novelty": {"verdict": "uses \alpha and \beta, \nabla f"}}', r"uses \alpha and \beta, \nabla f"),
    (r'{"novelty": {"verdict": "two\nlines \\gamma"}}', "two\nlines \\gamma"),
    ('```json\n{"novelty": {"verdict": "x",}}\n```', "x"),
])
def test_latex_inside_json(raw, want):
    assert sr.read_parts(raw)["novelty"]["verdict"] == want


# The rankings are kept out of git, so a fresh checkout does not have them.
@pytest.mark.skipif(not (venue_lookup._CSV_PATH.exists() and venue_lookup._CORE_PATH.exists()), reason="no venue rankings here")
@pytest.mark.parametrize("venue,level", [
    ("NeurIPS 2026", "flagship"), ("Nature", "flagship"), ("Annals of Mathematics", "flagship"),
    ("ACL", "flagship"), ("PLOS ONE", "solid"), ("Journal of Biosciences", "solid"),
    ("ICML Workshop on AI for Science", "workshop"), ("my university thesis", "unknown"),
    ("Acta Informatica Malaysia", "unknown"),
])
def test_the_bar_follows_the_venue(venue, level):
    assert sr.venue_standing(venue).level == level
    assert sr.BARS[level] in sr.build_prompt(PAPER, venue, "t")


def test_the_paper_is_sent_whole_without_comment_lines():
    prompt = sr.build_prompt("% old draft\n" + PAPER + "\nkept 50\\% of it", "PLOS ONE", "t")
    assert "old draft" not in prompt and "ready for clinical use" in prompt and "50\\%" in prompt


def test_an_empty_shell_is_not_a_paper():
    assert sr.has_text(PAPER)
    assert not sr.has_text(r"\documentclass{article}\title{Adam}\begin{document}\input{body}\end{document}")


def test_the_paper_is_read_from_all_its_files(monkeypatch):
    files = {"main.tex": "A \\input{sec/a} % \\input{old}\n\\include{missing} \\input{main} \\input{../../x/main}",
             "sec/a.tex": "in-a \\input{sec/b}", "sec/b.tex": "in-b", "old.tex": "OLD"}
    monkeypatch.setattr(document_store, "list_files", lambda u, p: [{"path": n, "size": len(t)} for n, t in files.items()])
    monkeypatch.setattr(document_store, "read_file_text", lambda u, p, path: files[path])
    text = document_store.read_whole_paper("u", "p")
    assert text == "A in-a in-b % \\input{old}\n\\include{missing} \\input{main} \\input{../../x/main}"


async def test_a_finished_review_is_marked_done_and_never_cached(monkeypatch):
    row = SimpleNamespace(status="pending", progress_pct=0)

    class Session:
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def get(self, *a): return row
        async def commit(self): pass

    class Redis:
        async def publish(self, *a): pass
        async def aclose(self): pass
        async def close(self): pass

    async def nothing(*a, **k): return None
    async def connect(*a, **k): return Redis()

    def no_cache(*a, **k): raise AssertionError("a speed review must not use the cache")

    monkeypatch.setattr(pipeline, "AsyncSessionLocal", Session)
    monkeypatch.setattr(pipeline.aioredis, "from_url", connect)
    monkeypatch.setattr(pipeline.asyncio, "sleep", nothing)
    monkeypatch.setattr(pipeline, "_build_chat_index", nothing)
    monkeypatch.setattr(pipeline, "_cache_slug", no_cache)
    monkeypatch.setattr("app.services.usage_tracker.record_usage", nothing)
    monkeypatch.setattr(sr, "build_chat_llm", lambda model, **kw: FakeLLM(json.dumps(reply())))
    await pipeline.run_review_pipeline("r", "p", "u", PAPER, "PLOS ONE", "t", "speed")
    assert (row.status, row.progress_pct) == ("done", 100)
    assert len(json.loads(row.meta_json)["reviewers"]) == 3


async def test_the_pdf_has_the_reviewers_and_survives_markup(monkeypatch):
    """Model text with < and & used to break the PDF writer's own markup."""
    import fitz

    from app.routers import review as router
    from app.services import auth

    result = sr.assemble(reply(soundness=check(2.0, {**weakness("S1"), "title": "p < 0.05 & <b>n"})), PAPER, _verdict_from_score)
    row = SimpleNamespace(
        venue="Science & Tech", mode="speed", benchmarks_json="[]", meta_json=json.dumps(result.meta.model_dump()),
        findings_json=json.dumps([f.model_dump() for f in result.findings]),
        strengths_json=json.dumps([s.model_dump() for s in result.strengths]),
        scores_json=json.dumps({k: v.model_dump() for k, v in result.scores.items()}),
        user_id="u", plan="pro", topic="t", created_at=None, project_id="p", id="r",
    )

    class Db:
        async def get(self, *a): return row

    async def user(*a): return row
    monkeypatch.setattr(auth, "decode_token", lambda t: {"sub": "u"})
    monkeypatch.setattr(auth, "get_user_by_id", user)
    response = await router.export_review_pdf("p", "r", token="t", db=Db())
    data = response.body if hasattr(response, "body") else b"".join([c async for c in response.body_iterator])
    text = "\n".join(page.get_text() for page in fitz.open(stream=data, filetype="pdf"))
    assert "Reviewer Reports" in text and "Domain expert" in text
    assert "p < 0.05 & <b>n" in text
    assert "References" not in text
