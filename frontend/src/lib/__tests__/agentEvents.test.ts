import { describe, expect, it } from "vitest";

import { EMPTY_AGENT, friendlyAgentError, reduceAgent, replayAgent, type AgentState, withQueue } from "@/lib/agentEvents";
import type { AgentEvent } from "@/lib/codeApi";

const ev = (type: string, data: Record<string, unknown>, seq?: number) =>
  ({
    type: type.includes(".v2.") || type.startsWith("workspace") ? type : `session.next.${type}`,
    data,
    ...(seq != null ? { durable: { seq } } : {}),
  }) as unknown as AgentEvent;

const run = (events: AgentEvent[], from: AgentState = EMPTY_AGENT) =>
  events.reduce((s, e, i) => reduceAgent(s, e, 10_000 + i), from);

const admitted = (id: string, text: string, seq: number, delivery?: string) =>
  ev("prompt.admitted", { messageID: id, prompt: { text }, delivery }, seq);
const said = (message: string, text: string, seq: number) =>
  ev("text.ended", { assistantMessageID: message, textID: "text-0", text }, seq);
const snapshot = (active: boolean, extra = {}) =>
  ev("workspace.state", { active, files: "v1", permissions: [], questions: [], ...extra });
const texts = (s: AgentState) => s.items.map((i) => ("text" in i ? i.text : i.kind));

describe("reduceAgent", () => {
  it("keeps every reply, though all use the same textID", () => {
    const s = run([admitted("a", "one", 1), said("m1", "first", 2), admitted("b", "two", 3), said("m2", "second", 4)]);
    expect(texts(s)).toEqual(["one", "first", "two", "second"]);
  });

  it("streams deltas, and ignores one that arrives after the finished text", () => {
    const delta = (d: string) => ev("text.delta", { assistantMessageID: "m", textID: "text-0", delta: d });
    let s = run([delta("he"), delta("llo")]);
    expect(texts(s)).toEqual(["hello"]);
    s = run([said("m", "hello!", 2), delta("lo")], s);
    expect(texts(s)).toEqual(["hello!"]);
  });

  it("ignores events history already delivered", () => {
    const s = run([admitted("a", "one", 1), said("m", "x", 2)]);
    expect(run([said("m", "stale", 2)], s)).toBe(s);
  });

  it("stays busy between the steps of a turn", () => {
    const started = run([admitted("a", "go", 1), ev("step.started", {}, 2)]);
    const mid = run([ev("step.ended", { finish: "tool-calls" }, 3)], started);
    expect(mid.running).toBe(true);
    expect(run([ev("step.ended", { finish: "stop" }, 4)], mid).running).toBe(false);
  });

  it("closes out a turn that goes quiet, but not on a single idle snapshot", () => {
    const busy = run([admitted("a", "go", 1), ev("tool.called", { callID: "c", tool: "bash", input: {} }, 2)]);
    const once = run([snapshot(false)], busy);
    expect(once.running).toBe(true);
    const twice = run([snapshot(false)], once);
    expect(twice.running).toBe(false);
    expect(twice.items.at(-1)).toMatchObject({ kind: "tool", status: "failed" });
  });

  it("says so when the agent stops without replying", () => {
    const s = run([admitted("a", "go", 1), snapshot(false), snapshot(false)]);
    expect(s.items.at(-1)).toMatchObject({ kind: "error" });
  });

  it("shows open requests from a snapshot, and does not revive answered ones", () => {
    const ask = { id: "p1", action: "bash", resources: [] };
    const s = run([admitted("a", "go", 1), snapshot(true, { permissions: [ask] })]);
    expect(s.permissions).toHaveLength(1);
    const answered = run([ev("permission.v2.replied", { requestID: "p1" })], s);
    expect(run([snapshot(true, { permissions: [ask] })], answered).permissions).toHaveLength(0);
  });

  it("moves a queued message after the turn it waited for", () => {
    const s = run([
      admitted("a", "one", 1), admitted("b", "two", 2, "queue"), said("m", "first", 3),
      ev("prompted", { messageID: "b" }, 4),
    ]);
    expect(texts(s)).toEqual(["one", "first", "two"]);
  });

  it("keeps waiting messages out of the conversation until the agent gets them", () => {
    const queue = { rev: 3, items: [{ id: "q1", text: "two" }] };
    const held = run([admitted("a", "one", 1), snapshot(true, { queue })]);
    expect(texts(held)).toEqual(["one"]);
    expect(held.queue.items).toHaveLength(1);

    const sent = run([admitted("b", "two", 2)], held);
    expect(texts(sent)).toEqual(["one", "two"]);
    expect(sent.queue.items).toHaveLength(0);
    // A snapshot from a moment earlier must not bring it back.
    expect(run([snapshot(true, { queue })], sent).queue.items).toHaveLength(0);
  });

  it("keeps a waiting message that has not reached the server yet", () => {
    const local = { ...EMPTY_AGENT, queue: { rev: 1, items: [{ id: "local:1", text: "new" }] } };
    const next = withQueue(local, { rev: 2, items: [{ id: "q1", text: "old" }] });
    expect(next.queue.items.map((i) => i.text)).toEqual(["old", "new"]);
  });

  it("ends the turn with a readable message when a step fails", () => {
    const s = run([
      admitted("a", "go", 1),
      ev("step.failed", { error: { message: 'Provider request failed with HTTP 402: {"error":{"message":"Out of credits"}}' } }, 2),
    ]);
    expect(s.running).toBe(false);
    expect(s.items.at(-1)).toMatchObject({ kind: "error", message: "Out of credits" });
  });
});

describe("replayAgent", () => {
  it("marks the missing start of a reply still being written", () => {
    const s = replayAgent([admitted("a", "go", 1), ev("text.started", { assistantMessageID: "m", textID: "text-0" }, 2)]);
    expect(s.running).toBe(false);
    expect(texts(run([ev("text.delta", { assistantMessageID: "m", textID: "text-0", delta: "end" })], s))).toEqual(["go", "… end"]);
    expect(texts(run([said("m", "whole", 3)], s))).toEqual(["go", "whole"]);
  });
});

it("explains provider errors in plain words", () => {
  expect(friendlyAgentError("Provider request failed with HTTP 500: <html>")).toMatch(/500/);
  expect(friendlyAgentError("Invalid sagittra/openai-compatible-chat stream event")).toMatch(/stopped responding/);
});
