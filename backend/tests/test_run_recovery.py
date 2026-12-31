"""A run must always end, and the client must always be able to find out how.

Each test here is a failure that was reproduced in the browser on 2026-12-31:

* the connection dropped as a run finished → "AI is processing" forever, and the
  answer was gone after a refresh because only the browser ever saved it;
* Stop left the 50-credit hold in place, which the sweeper turned into a charge;
* a new message over a pending edit card ran up to four LLM passes to say "rejected";
* a research follow-up sent right after an answer was refused by the finished run.
"""
import asyncio
import json
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, StateGraph
from langgraph.types import interrupt

from app.agent.state import AgentState
from app.routers import chat_stream as cs
from app.routers import ws
from app.services.research_transcript import merge_server_answers
from app.services.run_state import LiveRun, RunStalled, with_stall_limit

T = "u1_p1"


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for d in (cs._run_tasks, cs._live_runs, cs._subscribers, ws._active_research_tasks, ws._research_runs):
        d.clear()
    voided = []

    async def void(rid):
        if rid:
            voided.append(rid)

    async def save(*a):
        return "saved-id"

    async def allowed(*a):
        return None

    monkeypatch.setattr(cs, "_ai_access_error", allowed)
    monkeypatch.setattr(cs, "void_reservation", void)
    monkeypatch.setattr(cs, "_save_answer", save)
    monkeypatch.setattr(cs.agent_module, "agent_graph", SimpleNamespace(), raising=False)
    return voided


async def _connect(kind="writing", project="p1"):
    """Open /chat/stream and return everything it says before going live."""
    async def connected():
        return False

    resp = await cs.chat_stream(project, SimpleNamespace(is_disconnected=connected), kind=kind, user={"id": "u1"})
    out = []
    async for chunk in resp.body_iterator:
        ev = json.loads(chunk[6:])
        if ev["type"] == "stream_ready":
            break
        out.append(ev)
    await resp.body_iterator.aclose()
    return out


def _no_interrupt(monkeypatch):
    async def aget_state(_):
        return SimpleNamespace(interrupts=[])
    monkeypatch.setattr(cs.agent_module, "agent_graph", SimpleNamespace(aget_state=aget_state), raising=False)


class TestLiveRun:
    def test_accumulates_until_the_ending(self):
        r = LiveRun()
        r.record({"type": "agent_message_delta", "content": "Hel"})
        r.record({"type": "agent_message_delta", "content": "lo"})
        r.record({"type": "tool_status", "step": "Search", "message": "x"})
        assert r.snapshot()["partial"] == "Hello" and len(r.snapshot()["steps"]) == 1
        r.record({"type": "agent_working"})
        assert (r.snapshot()["partial"], r.snapshot()["thinking"].strip(), r.snapshot()["worked"]) == ("", "Hello", True)
        r.record({"type": "agent_response"})
        r.record({"type": "tool_status", "step": "Collection", "message": "pruned"})
        assert r.ended == "answered" and r.steps == []


class TestStallLimit:
    @pytest.mark.asyncio
    async def test_silence_raises_and_closes_the_source(self):
        closed = []

        async def src():
            try:
                yield 1
                await asyncio.sleep(60)
            finally:
                closed.append(True)

        got = []
        with pytest.raises(RunStalled):
            async for x in with_stall_limit(src(), 0.05):
                got.append(x)
        assert got == [1] and closed

    @pytest.mark.asyncio
    async def test_slow_but_alive_is_left_alone(self):
        async def src():
            for i in range(5):
                await asyncio.sleep(0.02)
                yield i

        assert [x async for x in with_stall_limit(src(), 0.2)] == list(range(5))

    @pytest.mark.asyncio
    async def test_a_timeout_from_inside_is_not_relabelled(self):
        async def src():
            raise TimeoutError("db")
            yield

        with pytest.raises(TimeoutError, match="db"):
            async for _ in with_stall_limit(src(), 5):
                pass


class TestReconnect:
    @pytest.mark.asyncio
    async def test_run_that_finished_while_away_is_reported_over(self, monkeypatch):
        _no_interrupt(monkeypatch)
        assert await _connect() == [{"type": "run_status", "in_progress": False, "awaiting_review": False}]

    @pytest.mark.asyncio
    async def test_mid_run_replays_progress(self, monkeypatch):
        _no_interrupt(monkeypatch)
        cs._start_segment(T, asyncio.sleep(5))
        await cs._PublisherWS(T).send_text(json.dumps({"type": "agent_message_delta", "content": "half"}))
        (status,) = await _connect()
        assert status["in_progress"] and status["partial"] == "half"
        await cs._cancel_segment(T)

    @pytest.mark.asyncio
    async def test_ending_already_sent_counts_as_over(self, monkeypatch):
        """The task outlives its terminal event; in that gap the event is already gone."""
        _no_interrupt(monkeypatch)
        cs._start_segment(T, asyncio.sleep(5))
        await cs._PublisherWS(T).send_text(json.dumps({"type": "agent_response", "message": "x"}))
        (status,) = await _connect()
        assert status["in_progress"] is False
        await cs._cancel_segment(T)

    @pytest.mark.asyncio
    async def test_research_reports_live_and_ended(self):
        ws._research_runs["p1:a"], ws._research_runs["p1:b"] = LiveRun("u1"), LiveRun("u1")
        ws._research_runs["p1:b"].record({"type": "research_chat_response"})
        ws._active_research_tasks["p1:a"] = asyncio.create_task(asyncio.sleep(5))
        status = (await _connect("research"))[-1]
        assert list(status["runs"]) == ["a"] and status["ended"] == {"b": "answered"}
        ws._active_research_tasks["p1:a"].cancel()

    @pytest.mark.asyncio
    async def test_research_text_is_not_shown_to_other_people(self, monkeypatch):
        """Neither to someone without access, nor as "your run is live" to a collaborator."""
        run = ws._research_runs["p1:a"] = LiveRun("owner")
        run.record({"type": "agent_message_delta", "content": "secret"})
        ws._active_research_tasks["p1:a"] = asyncio.create_task(asyncio.sleep(5))
        nothing = [{"type": "run_status", "runs": {}, "ended": {}}]
        assert await _connect("research") == nothing

        run.user_id = "u1"  # their own old run, but their access has since been removed

        async def denied(*a):
            return object()

        monkeypatch.setattr(cs, "_ai_access_error", denied)
        assert await _connect("research") == nothing
        ws._active_research_tasks["p1:a"].cancel()

    def test_a_finished_run_keeps_no_text(self):
        run = LiveRun("u1")
        run.record({"type": "agent_message_delta", "content": "x" * 1000})
        run.record({"type": "research_chat_response"})
        assert run.ended == "answered" and run.text == "" and run.steps == []


class TestSegmentLifecycle:
    async def _segment(self, monkeypatch, drive, rid="hold"):
        monkeypatch.setattr(cs, "_drive_run", drive)
        q = cs._subscribe(T)
        cs._start_segment(T, cs._run_segment(T, "p1", "u1", "u1", rid, {}, {}))
        return q

    @pytest.mark.asyncio
    async def test_stop_releases_the_credit_hold(self, monkeypatch, clean):
        async def drive(*a, **k):
            await asyncio.sleep(60)

        await self._segment(monkeypatch, drive)
        await asyncio.sleep(0)
        await cs._cancel_segment(T)
        assert clean == ["hold"] and T not in cs._run_tasks

    @pytest.mark.asyncio
    async def test_stalled_run_ends_with_an_explanation(self, monkeypatch, clean):
        async def drive(*a, **k):
            raise RunStalled("x")

        q = await self._segment(monkeypatch, drive)
        ev = await asyncio.wait_for(q.get(), 2)
        assert ev["code"] == "run_stalled" and "try again" in ev["message"]
        await asyncio.sleep(0.01)
        assert clean == ["hold"]

    @pytest.mark.asyncio
    async def test_a_dying_segment_does_not_unregister_its_successor(self, monkeypatch):
        async def drive(*a, **k):
            await asyncio.sleep(60)

        await self._segment(monkeypatch, drive)
        await asyncio.sleep(0)
        old = cs._run_tasks[T]
        cs._start_segment(T, asyncio.sleep(5))
        new = cs._run_tasks[T]
        old.cancel()
        await asyncio.wait({old})
        assert cs._run_tasks[T] is new
        new.cancel()


class TestAbandonedProposal:
    @pytest.mark.asyncio
    async def test_ends_the_turn_without_running_the_agent(self):
        calls = []

        async def editor_agent(state):
            calls.append(1)
            interrupt({"edit_id": "e1", "file_path": "main.tex"})
            return {"response_message": "done"}

        g = StateGraph(AgentState)
        g.add_node("editor_agent", editor_agent)
        g.set_entry_point("editor_agent")
        g.add_edge("editor_agent", END)
        graph = g.compile(checkpointer=InMemorySaver())
        cfg = {"configurable": {"thread_id": "t"}}
        await graph.ainvoke({"messages": [HumanMessage("add a table")]}, cfg)
        assert (await graph.aget_state(cfg)).interrupts and calls == [1]

        await cs._abandon_proposal(graph, cfg, "p1", {"file_path": "main.tex"})

        snap = await graph.aget_state(cfg)
        assert not snap.interrupts and snap.next == ()
        assert calls == [1]  # no LLM pass spent on it
        assert [type(m) for m in snap.values["messages"]] == [HumanMessage, AIMessage]


class TestResearchTranscript:
    U1, A1 = {"role": "user", "content": "q1"}, {"role": "assistant", "content": "a1", "mid": "m1"}
    U2 = {"role": "user", "content": "q2"}

    def test_client_that_missed_the_answer_cannot_erase_it(self):
        assert merge_server_answers([self.U1, self.U2], [self.U1, self.A1]) == [self.U1, self.A1, self.U2]

    def test_no_duplicate_when_client_has_it(self):
        assert merge_server_answers([self.U1, self.A1], [self.U1, self.A1]) == [self.U1, self.A1]
        old_client = {"role": "assistant", "content": "a1"}
        assert merge_server_answers([self.U1, old_client], [self.U1, self.A1]) == [self.U1, old_client]


class TestResearchSlot:
    @pytest.mark.asyncio
    async def test_follow_up_waits_for_tidying_instead_of_being_refused(self, monkeypatch):
        """Delivered answer + still-running prune must not read as 'run in progress'."""
        run = ws._research_runs["p1:c"] = LiveRun()
        run.record({"type": "research_chat_response"})

        async def prune():
            await asyncio.sleep(0.05)
            ws._active_research_tasks.pop("p1:c", None)

        ws._active_research_tasks["p1:c"] = asyncio.create_task(prune())
        sent = []

        async def send_text(s):
            sent.append(json.loads(s))

        async def quota(*a, **k):
            return False, 0, "exhausted", None, "u1"

        monkeypatch.setattr("app.services.usage_tracker.check_quota", quota)
        await ws._spawn_research_task(SimpleNamespace(send_text=send_text), "u1", "p1", None, conversation_id="c")
        assert [e.get("code") for e in sent] == ["out_of_credits"]  # got past the in-flight guard

    @pytest.mark.asyncio
    async def test_two_quick_sends_start_one_run(self, monkeypatch):
        started, sent = [], []

        async def send_text(s):
            sent.append(json.loads(s))

        async def quota(*a, **k):
            await asyncio.sleep(0.02)  # the gap between the slot check and registering
            return True, 0, None, None, "u1"

        async def void(*a):
            return None

        async def runner():
            started.append(1)
            await asyncio.sleep(5)

        monkeypatch.setattr("app.services.usage_tracker.check_quota", quota)
        monkeypatch.setattr("app.services.usage_tracker.void_reservation", void)
        sock = SimpleNamespace(send_text=send_text)
        await asyncio.gather(*(
            ws._spawn_research_task(sock, "u1", "p1", runner, conversation_id="c") for _ in range(2)
        ))
        await asyncio.sleep(0)
        assert started == [1]
        assert [e["code"] for e in sent if e["type"] == "error"] == ["research_in_progress"]
        ws._active_research_tasks["p1:c"].cancel()


class TestAccess:
    @pytest.mark.asyncio
    async def test_a_removed_collaborator_cannot_accept_or_run(self, monkeypatch):
        denied = SimpleNamespace(status_code=403)

        async def deny(*a):
            return denied

        monkeypatch.setattr(cs, "_ai_access_error", deny)
        u = {"id": "u1"}
        assert await cs.chat_decision("p1", cs.ChatDecisionBody(edit_id="e", decision="accept"), user=u) is denied
        body = cs.ResearchRunBody(content="q")
        assert await cs.research_chat_run("p1", body, user=u) is denied
        assert await cs.research_chat_answer_from_collection("p1", body, user=u) is denied
        assert await cs.research_chat_stop("p1", None, user=u) is denied
        assert await cs.research_chat_answer_now("p1", None, user=u) is denied


class TestTranscriptStorage:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("code,writes", [("NoSuchKey", 1), ("SlowDown", 0)])
    async def test_a_failed_read_never_erases_the_chat(self, monkeypatch, code, writes):
        from botocore.exceptions import ClientError
        from app.routers import research
        from app.services import research_transcript as rt

        class _DB:
            async def __aenter__(self):
                async def get(*a):
                    return SimpleNamespace(user_id="u1")
                return SimpleNamespace(get=get)

            async def __aexit__(self, *a):
                return False

        async def no_default(*a):
            return None

        async def read(key):
            raise ClientError({"Error": {"Code": code}}, "GetObject")

        written = []

        async def write(*a):
            written.append(a)

        monkeypatch.setattr(rt, "AsyncSessionLocal", _DB)
        monkeypatch.setattr(rt.convs, "get_default", no_default)
        monkeypatch.setattr(research, "aget_object_bytes", read)
        monkeypatch.setattr("app.services.s3_store.aput_object_bytes", write)
        mid = await rt.record_answer("p1", "c", "q", {"response_message": "a"})
        assert len(written) == writes and bool(mid) == bool(writes)


class TestBilling:
    @pytest.mark.asyncio
    async def test_a_stopped_run_bills_the_calls_it_completed_once(self, monkeypatch):
        from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
        from app.services import usage_tracker as ut

        billed = []

        async def track(category, source, model, message, **k):
            await asyncio.sleep(0.01)
            billed.append(message.content)

        monkeypatch.setattr(ut, "track_llm_response", track)
        calls = ut.CallCollector()
        llm = GenericFakeChatModel(messages=iter([AIMessage("one"), AIMessage("two")]), callbacks=[calls])

        async def agent():
            try:
                await llm.ainvoke("a")
                await llm.ainvoke("b")
                await asyncio.sleep(5)
            finally:
                await calls.bill("writing", "editor_agent", "m")

        task = asyncio.create_task(agent())
        await asyncio.sleep(0.05)
        task.cancel()
        await asyncio.wait({task})
        await calls.bill("writing", "editor_agent", "m")
        assert billed == ["one", "two"]


class TestSmallJsonCallsDoNotReason:
    """Tiny max_tokens + chain-of-thought = truncated JSON = the slow fallback path."""

    def test_classifier(self):
        from app.agent.nodes.parse_instruction import llm
        assert llm.extra_body["reasoning"] == {"enabled": False}

    @pytest.mark.asyncio
    async def test_router(self, monkeypatch):
        from app.agent.nodes import research_router as rr
        seen = {}

        async def create(**kw):
            seen.update(kw)
            msg = SimpleNamespace(content='{"corpus":"none","why":"definition"}')
            return SimpleNamespace(choices=[SimpleNamespace(message=msg)], usage=None)

        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        monkeypatch.setattr(rr, "AsyncOpenAI", lambda **k: client)
        monkeypatch.setattr(rr.settings, "openrouter_api_key", "k")
        res = await rr.classify_corpus("What is a p-value?", model="deepseek/deepseek-v4-flash-0731")
        assert res[0] == "none" and seen["extra_body"]["reasoning"] == {"enabled": False}


class TestStalledProvider:
    """OpenRouter keep-alives hold a dead request open; nothing else notices."""

    def _llm(self, monkeypatch, script):
        from langchain_openai import ChatOpenAI
        from app.services.llm import build_chat_llm
        attempts = []

        async def astream(self, *a, **k):
            attempts.append(1)
            for step in script[len(attempts) - 1]:
                if isinstance(step, Exception):
                    raise step
                yield step

        monkeypatch.setattr(ChatOpenAI, "_astream", astream)
        return build_chat_llm("deepseek/deepseek-v4-flash-0731", max_tokens=10), attempts

    @pytest.mark.asyncio
    async def test_silent_call_is_retried_once(self, monkeypatch):
        from langchain_openai.chat_models._client_utils import StreamChunkTimeoutError as Stall
        llm, attempts = self._llm(monkeypatch, [[Stall(1)], ["ok"]])
        assert [c async for c in llm._astream([])] == ["ok"] and len(attempts) == 2

    @pytest.mark.asyncio
    async def test_no_retry_once_text_was_shown(self, monkeypatch):
        from langchain_openai.chat_models._client_utils import StreamChunkTimeoutError as Stall
        llm, attempts = self._llm(monkeypatch, [["half", Stall(1)], ["dup"]])
        with pytest.raises(Stall):
            async for _ in llm._astream([]):
                pass
        assert len(attempts) == 1

    def test_thinking_is_always_bounded(self):
        from app.services.openrouter_extras import openrouter_extra_body as body
        m = "deepseek/deepseek-v4-flash-0731"
        assert body(m)["reasoning"] == {"effort": "low"}
        assert body(m, reasoning=True)["reasoning"] == {"effort": "medium"}
        assert body(m, reasoning=False)["reasoning"] == {"enabled": False}
        assert "reasoning" not in body("openai/gpt-4o")


@pytest.mark.asyncio
async def test_a_429_holds_back_the_whole_queue(monkeypatch):
    import time
    from app.services import paper_search as ps
    monkeypatch.setattr(ps, "_ss_throttle_lock", asyncio.Lock())
    monkeypatch.setattr(ps, "_ss_last_request_time", time.monotonic())
    t0 = time.monotonic()
    times = []

    async def other():
        await asyncio.sleep(0.05)
        await ps._ss_throttle()
        times.append(time.monotonic() - t0)

    await asyncio.gather(ps._ss_cooldown(), other())
    assert times[0] >= 1.9


class TestAnswerNow:
    """The tools check the flag, but only when one starts — a click while the model
    was thinking did nothing for as long as it kept thinking."""

    async def _run(self, monkeypatch, narration):
        from unittest.mock import MagicMock
        from app.agent.nodes import research_agent as ra

        class _DB:
            async def __aenter__(self):
                result = MagicMock()
                result.scalar.return_value = 0
                result.scalars.return_value.all.return_value = []
                result.all.return_value = []

                async def execute(*a, **k):
                    return result
                return SimpleNamespace(execute=execute)

            async def __aexit__(self, *a):
                return False

        seen = {"events": 0, "closed": False}

        class _Agent:
            async def astream_events(self, *a, **k):
                try:
                    yield {"event": "on_chat_model_start"}
                    for ch in narration:
                        yield {"event": "on_chat_model_stream", "data": {"chunk": AIMessage(ch)}}
                    ra.set_answer_now_flag(ra._rk("p1"))  # keyed to the chat
                    for _ in range(50):
                        seen["events"] += 1
                        yield {"event": "on_chat_model_stream", "data": {"chunk": AIMessage("")}}
                finally:
                    seen["closed"] = True

        async def synth(**k):
            assert k["conversation_id"] == "c1"  # else it reads every chat's papers
            return {"response_message": "written from what we have"}

        async def noop(*a, **k):
            return None

        async def send_text(s):
            pass

        monkeypatch.setattr(ra, "AsyncSessionLocal", _DB)
        monkeypatch.setattr(ra, "create_react_agent", lambda *a, **k: _Agent())
        monkeypatch.setattr(ra, "synthesize_from_collection", synth)
        monkeypatch.setattr(ra, "_send_status", noop)
        monkeypatch.setattr(ra.settings, "research_auto_corpus", False)
        tok = ws.ws_ctx.set(SimpleNamespace(send_text=send_text))
        try:
            return await ra.run_research_agent("p1", "q", model="deepseek/deepseek-v4-flash-0731", effort="medium", conversation_id="c1"), seen
        finally:
            ws.ws_ctx.reset(tok)
            ra.clear_answer_now_flag(ra._rk("p1"))

    @pytest.mark.asyncio
    async def test_takes_effect_while_the_model_is_thinking(self, monkeypatch):
        result, seen = await self._run(monkeypatch, ["Let me search."])
        assert result["response_message"] == "written from what we have"
        assert seen == {"events": 1, "closed": True}

    @pytest.mark.asyncio
    async def test_does_not_restart_an_answer_already_being_written(self, monkeypatch):
        _, seen = await self._run(monkeypatch, ["x" * 300, "y" * 300])
        assert seen["events"] == 50


class TestDeepReadTransactions:
    """A max-depth run lost its whole answer: PDFs were looked up one by one inside an
    open transaction, and Postgres drops those after 60s."""

    @pytest.mark.asyncio
    async def test_pdfs_are_fetched_together_with_no_transaction_open(self, monkeypatch):
        import time
        from unittest import mock
        from app.services import deep_read as dr

        in_tx = []

        class DB:
            open = True

            async def commit(self):
                self.open = False

        db = DB()

        async def slot(d, pid):
            d.open = True
            return True, "pro", None

        async def resolve(doi, title):
            in_tx.append(db.open)
            await asyncio.sleep(0.1)

        async def none(*a):
            return None

        monkeypatch.setattr("app.services.pdf_quota.pdf_slot_available", slot)
        monkeypatch.setattr("app.services.openalex_pdf.resolve_pdf_url", resolve)
        monkeypatch.setattr("app.services.arxiv_pdf.resolve_arxiv_pdf", none)
        papers = [mock.Mock(has_pdf=False, full_text_source=None, title=f"P{i}") for i in range(4)]
        t0 = time.monotonic()
        assert len(await dr.ensure_readable(papers, db)) == 4
        assert in_tx == [False] * 4 and time.monotonic() - t0 < 0.3

    @pytest.mark.asyncio
    async def test_parallel_indexing_never_overlaps_commits(self, monkeypatch):
        from app.services import paper_indexer as pi
        busy, overlaps = [0], []

        class DB:
            async def commit(self):
                busy[0] += 1
                overlaps.append(busy[0] > 1)
                await asyncio.sleep(0.01)
                busy[0] -= 1

        db = DB()
        await asyncio.gather(*(pi._index_sections(SimpleNamespace(id=i), [], db) for i in range(3)))
        assert overlaps == [False] * 3
