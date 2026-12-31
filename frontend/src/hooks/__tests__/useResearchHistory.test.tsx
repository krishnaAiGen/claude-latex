import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({ fetchResearchChatHistory: vi.fn(), saveResearchChatHistory: vi.fn() }));
vi.mock("@/lib/api", async (orig) => ({ ...(await orig<typeof import("@/lib/api")>()), ...api }));

import { useResearchHistory } from "@/hooks/useResearchHistory";
import { useEditorStore } from "@/store/editorStore";
import type { ChatMessageData } from "@/lib/types";

const S = () => useEditorStore.getState();
const msg = (id: string, role: "user" | "assistant", content: string, mid?: string): ChatMessageData =>
  ({ id, role, content, mid, timestamp: new Date() });
const row = (role: string, content: string, mid?: string) => ({ role, content, mid, timestamp: "2026-01-01T00:00:00Z" });
const shown = () => S().researchChatMessages.map((m) => m.content);

beforeEach(() => {
  vi.clearAllMocks();
  api.saveResearchChatHistory.mockResolvedValue(undefined);
  useEditorStore.setState({
    currentProjectId: "p", activeResearchConversationId: "c", researchHistoryVersion: 0,
    researchChatMessages: [msg("u", "user", "q")], isResearchProcessing: true, researchStreaming: "half",
  });
});
afterEach(() => vi.useRealTimers());

describe("coming back to a research chat", () => {
  it("re-selecting the open chat keeps its messages and its live run", () => {
    S().setActiveResearchConversation("c");
    expect(shown()).toEqual(["q"]);
    expect(S().isResearchProcessing).toBe(true);
    expect(S().researchStreaming).toBe("half");
  });

  it("keeps a just-sent question the saved copy doesn't have yet", async () => {
    api.fetchResearchChatHistory.mockResolvedValue({ messages: [row("user", "old"), row("assistant", "old a")] });
    renderHook(() => useResearchHistory("p"));
    await waitFor(() => expect(shown()).toEqual(["old", "old a", "q"]));
  });

  it("keeps an answer that arrives while the transcript is loading", async () => {
    let land!: (v: unknown) => void;
    api.fetchResearchChatHistory.mockReturnValue(new Promise((r) => { land = r; }));
    renderHook(() => useResearchHistory("p"));
    act(() => { S().addResearchChatMessage(msg("a", "assistant", "answer", "m1")); S().setResearchProcessing(false); });
    await waitFor(() => expect(api.fetchResearchChatHistory).toHaveBeenCalled());
    await act(async () => land({ messages: [row("user", "q")] }));
    expect(shown()).toEqual(["q", "answer"]);
  });

  it("doesn't show that answer twice when the transcript has it too", async () => {
    let land!: (v: unknown) => void;
    api.fetchResearchChatHistory.mockReturnValue(new Promise((r) => { land = r; }));
    renderHook(() => useResearchHistory("p"));
    act(() => S().addResearchChatMessage(msg("a", "assistant", "answer", "m1")));
    await waitFor(() => expect(api.fetchResearchChatHistory).toHaveBeenCalled());
    await act(async () => land({ messages: [row("user", "q"), row("assistant", "answer", "m1")] }));
    expect(shown()).toEqual(["q", "answer"]);
  });

  it("never saves over a transcript it couldn't read, and retries the read", async () => {
    vi.useFakeTimers();
    api.fetchResearchChatHistory.mockRejectedValueOnce(new Error("down"))
      .mockResolvedValue({ messages: [row("user", "old"), row("assistant", "old a")] });
    renderHook(() => useResearchHistory("p"));
    await act(() => vi.advanceTimersByTimeAsync(1500));
    act(() => S().addResearchChatMessage(msg("x", "assistant", "new")));
    await act(() => vi.advanceTimersByTimeAsync(400));
    expect(api.saveResearchChatHistory).not.toHaveBeenCalled();
    await act(() => vi.advanceTimersByTimeAsync(2500));
    expect(shown()).toEqual(["old", "old a", "q", "new"]);
    expect(api.saveResearchChatHistory.mock.calls.at(-1)?.[1]).toHaveLength(4);
  });
});
