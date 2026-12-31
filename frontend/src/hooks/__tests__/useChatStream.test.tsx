import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

// Each connect yields the next scripted batch, then stays open.
const api = vi.hoisted(() => ({
  batches: [] as Record<string, unknown>[][],
  fetchChatMessages: vi.fn(),
  postChatDecision: vi.fn(),
  postResearchRun: vi.fn(),
  saveChatMessage: vi.fn(),
}));

vi.mock("@/lib/api", async (orig) => ({
  ...(await orig<typeof import("@/lib/api")>()),
  ...api,
  openChatStream: async function* (_p: string, _k: string, signal?: AbortSignal) {
    yield* api.batches.shift() ?? [];
    await new Promise<void>((r) => signal?.addEventListener("abort", () => r()));
  },
}));

import { decideChatSSE, sendResearchMessageSSE, useChatStream, useResearchChatStream } from "@/hooks/useChatStream";
import { useEditorStore } from "@/store/editorStore";

const S = () => useEditorStore.getState();
const user = { id: "u", role: "user" as const, content: "q", timestamp: new Date() };
const row = (id: string, role: string, content: string) => ({ id, role, content, created_at: "2026-01-01T00:00:00Z" });

beforeEach(() => {
  vi.clearAllMocks();
  api.batches = [];
  useEditorStore.setState({
    currentProjectId: "p", messages: [user], isAgentProcessing: true, streamingContent: "", toolSteps: [],
    unifiedReview: null, researchChatMessages: [user], isResearchProcessing: true, researchStreaming: "",
    activeResearchConversationId: "c", researchHistoryVersion: 0,
  });
});

describe("writing: reconnecting", () => {
  it("shows the answer that landed while the stream was down", async () => {
    api.batches = [[{ type: "run_status", in_progress: false }]];
    api.fetchChatMessages.mockResolvedValue({ messages: [row("1", "user", "q"), row("2", "assistant", "a")] });
    renderHook(() => useChatStream(true));
    await waitFor(() => expect(S().isAgentProcessing).toBe(false));
    expect(S().messages.at(-1)?.content).toBe("a");
  });

  it("says so when the run ended with no answer", async () => {
    api.batches = [[{ type: "run_status", in_progress: false }]];
    api.fetchChatMessages.mockResolvedValue({ messages: [row("1", "user", "q")] });
    renderHook(() => useChatStream(true));
    await waitFor(() => expect(S().isAgentProcessing).toBe(false));
    expect(S().messages.at(-1)?.content).toMatch(/didn't finish/);
  });

  it("resumes a live run after a refresh", async () => {
    useEditorStore.setState({ isAgentProcessing: false });
    api.batches = [[{ type: "run_status", in_progress: true, partial: "half", steps: [{ step: "Read", message: "m" }] }]];
    renderHook(() => useChatStream(true));
    await waitFor(() => expect(S().isAgentProcessing).toBe(true));
    expect(S().streamingContent).toBe("half");
    expect(S().toolSteps).toHaveLength(1);
  });

  it("doesn't re-save or duplicate an answer the server already stored", async () => {
    const done = { type: "agent_response", message: "a", message_id: "2" };
    api.batches = [[done, done]];
    renderHook(() => useChatStream(true));
    await waitFor(() => expect(S().isAgentProcessing).toBe(false));
    expect(S().messages.filter((m) => m.id === "2")).toHaveLength(1);
    expect(api.saveChatMessage).not.toHaveBeenCalled();
  });
});

describe("writing: the model's working-out", () => {
  const review = { type: "edit_review", edit_id: "e", tool: "edit_file", file_path: "main.tex", diff: [], original: "", proposed: "" };
  const run = async (...events: Record<string, unknown>[]) => {
    useEditorStore.getState().clearStreamingContent();
    api.batches = [[...events, { type: "tool_status", message: "end" }]];
    renderHook(() => useChatStream(true));
    await waitFor(() => expect(S().toolSteps).toHaveLength(1));
  };
  const say = (content: string) => ({ type: "agent_message_delta", content });

  it("leaves the chat once it turns out to be a step, and stays readable", async () => {
    await run(say("The user means Table IX."), { type: "agent_working" }, say("Now compile."), { type: "agent_working" }, say("Done."));
    expect(S().streamingContent).toBe("Done.");
    expect(S().streamingReasoning.trim()).toBe("The user means Table IX.\n\nNow compile.");
  });

  it("puts a short explanation above the edit card, once", async () => {
    await run(say("I'll rename the section."), { type: "agent_working" }, review, review);
    expect(S().messages.map((m) => m.content)).toEqual(["q", "I'll rename the section."]);
  });

  it("keeps a long one in the box", async () => {
    await run(say("Wait, let me re-read. ".repeat(30)), { type: "agent_working" }, review);
    expect(S().messages).toHaveLength(1);
    expect(S().streamingReasoning).toContain("Wait, let me re-read.");
  });
});

describe("writing: accept / reject", () => {
  const card = { editId: "e", tool: "edit_file", filePath: "main.tex", diff: [], original: "", proposed: "" };

  it("puts the card back when the decision never reached the server", async () => {
    useEditorStore.setState({ unifiedReview: card as never, isAgentProcessing: false });
    api.postChatDecision.mockRejectedValue(new TypeError("Failed to fetch"));
    await decideChatSSE("p", "e", "accept");
    expect(S().unifiedReview?.editId).toBe("e");
    expect(S().isAgentProcessing).toBe(false);
  });

  it("releases the spinner when the edit was already decided", async () => {
    api.postChatDecision.mockResolvedValue("stale");
    api.fetchChatMessages.mockResolvedValue({ messages: [row("1", "user", "q"), row("2", "assistant", "a")] });
    await decideChatSSE("p", "e", "accept");
    await waitFor(() => expect(S().isAgentProcessing).toBe(false));
  });
});

describe("writing: two tabs", () => {
  const card = { editId: "e", tool: "edit_file", filePath: "main.tex", diff: [], original: "", proposed: "" };

  it("clears the card and follows the run when another tab decided", async () => {
    useEditorStore.setState({ unifiedReview: card as never, isAgentProcessing: false });
    api.batches = [[{ type: "edit_decided", edit_id: "e" }]];
    renderHook(() => useChatStream(true));
    await waitFor(() => expect(S().unifiedReview).toBeNull());
    expect(S().isAgentProcessing).toBe(true);
  });

  it("doesn't call a live run lost when the click came second", async () => {
    useEditorStore.setState({ unifiedReview: card as never, isAgentProcessing: false });
    api.postChatDecision.mockResolvedValue("resumed");
    await decideChatSSE("p", "e", "accept");
    expect(S().isAgentProcessing).toBe(true);
    expect(S().messages).toHaveLength(1);
  });

  it("doesn't claim the request failed when only the reload did", async () => {
    api.batches = [[{ type: "run_status", in_progress: false }]];
    api.fetchChatMessages.mockRejectedValue(new TypeError("Failed to fetch"));
    renderHook(() => useChatStream(true));
    await waitFor(() => expect(S().isAgentProcessing).toBe(false));
    expect(S().messages.at(-1)?.content).toMatch(/couldn't load the result/);
  });
});

describe("research", () => {
  it("shows a run in progress after a refresh, once the chat is known", async () => {
    useEditorStore.setState({ isResearchProcessing: false, activeResearchConversationId: null });
    const status = { type: "run_status", runs: { c: { partial: "half", steps: [] } }, ended: {} };
    api.batches = [[status], [status]];
    renderHook(() => useResearchChatStream(true));
    await waitFor(() => expect(api.batches).toHaveLength(1));
    act(() => S().setActiveResearchConversation("c"));
    await waitFor(() => expect(S().isResearchProcessing).toBe(true));
    expect(S().researchStreaming).toBe("half");
  });

  it("opening another chat mid-run leaves it unlocked and empty", async () => {
    api.batches = [[{ type: "agent_message_delta", conversation_id: "c", content: "from the first chat" }]];
    renderHook(() => useResearchChatStream(true));
    await waitFor(() => expect(api.batches).toHaveLength(0));
    act(() => S().setActiveResearchConversation("new"));
    await new Promise((r) => setTimeout(r, 150));
    expect(S().isResearchProcessing).toBe(false);
    expect(S().researchStreaming).toBe("");
  });

  it("reloads the transcript when the answer was missed", async () => {
    api.batches = [[{ type: "run_status", runs: {}, ended: { c: "answered" } }]];
    renderHook(() => useResearchChatStream(true));
    await waitFor(() => expect(S().isResearchProcessing).toBe(false));
    expect(S().researchHistoryVersion).toBe(1);
  });

  it("doesn't lock this chat because a sibling chat is running", async () => {
    api.batches = [[{ type: "error", code: "research_in_progress", conversation_id: "c", busy_conversation_id: "other", message: "busy" }]];
    renderHook(() => useResearchChatStream(true));
    await waitFor(() => expect(S().isResearchProcessing).toBe(false));
    expect(S().researchChatMessages.at(-1)?.content).toBe("busy");
  });

  it("tells the user when the question was never sent", async () => {
    api.postResearchRun.mockRejectedValue(new TypeError("Failed to fetch"));
    await sendResearchMessageSSE("p", "q");
    expect(S().isResearchProcessing).toBe(false);
    expect(S().researchChatMessages.at(-1)?.content).toMatch(/Couldn't start/);
  });
});

describe("in a hidden browser tab", () => {
  it("keeps adding text even though no frames run", async () => {
    const raf = vi.spyOn(window, "requestAnimationFrame").mockReturnValue(1); // never fires
    const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(true);
    api.batches = [[{ type: "agent_message_delta", content: "one " }, { type: "agent_message_delta", content: "two" }]];
    renderHook(() => useChatStream(true));
    await waitFor(() => expect(S().streamingContent).toBe("one two"));
    raf.mockRestore();
    hidden.mockRestore();
  });
});
