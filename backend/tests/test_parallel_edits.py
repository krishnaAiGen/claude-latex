"""Several edits proposed in one step wait for approval together."""
import asyncio
import operator
from typing import Annotated, TypedDict

import pytest
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, Send, interrupt

from app.routers import ws as ws_mod


class State(TypedDict, total=False):
    log: Annotated[list, operator.add]
    n: int
    response_message: str


def _graph(edits: int):
    """An agent inside a node, as in the real graph, asking for `edits` approvals at once."""
    def tool(state):
        answer = interrupt({"edit_id": f"e{state['n']}", "file_path": "main.tex"})
        return {"log": [f"e{state['n']} {answer['edit_id']} {answer['decision']}"]}

    agent = StateGraph(State)
    agent.add_node("tool", tool)
    agent.add_conditional_edges(START, lambda _: [Send("tool", {"n": i}) for i in range(edits)])
    agent.add_edge("tool", END)
    agent = agent.compile()

    async def node(_):
        return {"log": (await agent.ainvoke({"log": []}))["log"], "response_message": "done"}

    graph = StateGraph(State)
    graph.add_node("node", node)
    graph.add_edge(START, "node")
    graph.add_edge("node", END)
    return graph.compile(checkpointer=MemorySaver())


class _Socket:
    async def send_text(self, text):
        pass


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    async def nothing(*args, **kwargs):
        return None
    monkeypatch.setattr(ws_mod, "broadcast_to_project", nothing)


CONFIG = {"configurable": {"thread_id": "t"}}


@pytest.mark.parametrize("edits", [1, 3])
def test_autonomous_mode_applies_them_all(edits):
    async def main():
        graph = _graph(edits)
        pending, _ = await ws_mod._drive_run(_Socket(), graph, {"log": []}, CONFIG, "p", auto_accept=True)
        assert pending is None
        return (await graph.aget_state(CONFIG)).values["log"]
    log = asyncio.run(main())
    assert sorted(log) == [f"e{i} e{i} accept" for i in range(edits)]


def test_manual_mode_asks_about_each_and_keeps_the_answers_apart():
    async def main():
        graph = _graph(3)
        pending, _ = await ws_mod._drive_run(_Socket(), graph, {"log": []}, CONFIG, "p")
        asked = []
        while pending is not None:
            asked.append(pending["edit_id"])
            decision = "reject" if pending["edit_id"] == "e1" else "accept"
            pending, _ = await ws_mod._drive_run(
                _Socket(), graph, Command(resume={"decision": decision, "edit_id": pending["edit_id"]}), CONFIG, "p")
        return asked, (await graph.aget_state(CONFIG)).values["log"]
    asked, log = asyncio.run(main())
    assert sorted(asked) == ["e0", "e1", "e2"]
    assert sorted(log) == ["e0 e0 accept", "e1 e1 reject", "e2 e2 accept"]


def test_abandoning_a_turn_clears_every_waiting_edit():
    async def main():
        graph = _graph(5)
        pending, _ = await ws_mod._drive_run(_Socket(), graph, {"log": []}, CONFIG, "p")
        await ws_mod._drain_reject(_Socket(), graph, CONFIG, pending["edit_id"])
        return (await graph.aget_state(CONFIG)).values["log"]
    assert sorted(asyncio.run(main())) == [f"e{i} e{i} reject" for i in range(5)]
