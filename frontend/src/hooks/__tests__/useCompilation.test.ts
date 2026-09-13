/**
 * useCompilation.compile() — the {content, file_path} snapshot coherence rules.
 *
 * The compile_request frame must never pair one file's text with another
 * file's path (the FileEditReviewBanner setActiveFile+compile same-tick race),
 * must let the server resolve the target when a media file is open, and must
 * error locally when no file is open at all (post-delete empty project).
 */
import { beforeEach, describe, expect, it } from "vitest";
import { renderHook, act } from "@testing-library/react";

import { useCompilation } from "@/hooks/useCompilation";
import { editorViewRef, editorBoundPathRef } from "@/hooks/useDocument";
import { activeWebSocket } from "@/hooks/useWebSocket";
import { useEditorStore } from "@/store/editorStore";

const PRISTINE = useEditorStore.getState();

class FakeWebSocket {
  readyState = WebSocket.OPEN;
  sent: string[] = [];
  send(frame: string) {
    this.sent.push(frame);
  }
}

function fakeEditor(doc: string) {
  return { state: { doc: { toString: () => doc } } } as never;
}

let ws: FakeWebSocket;

beforeEach(() => {
  localStorage.clear();
  useEditorStore.setState(PRISTINE, true);
  useEditorStore.setState({ currentProjectId: "p1" });
  ws = new FakeWebSocket();
  activeWebSocket.current = ws as never;
  editorViewRef.current = null;
  editorBoundPathRef.current = null;
});

const lastFrame = () => JSON.parse(ws.sent.at(-1)!);

describe("compile() snapshot coherence", () => {
  it("sends content when the mounted editor is bound to the active file", () => {
    useEditorStore.setState({ activeFilePath: "main.tex" });
    editorViewRef.current = fakeEditor("\\documentclass{article}live");
    editorBoundPathRef.current = "main.tex";

    const { result } = renderHook(() => useCompilation());
    act(() => result.current.compile());

    expect(lastFrame()).toEqual({
      type: "compile_request",
      file_path: "main.tex",
      content: "\\documentclass{article}live",
      clean: false,
    });
  });

  it("asks for a hard compile only when told to", () => {
    // `clean` wipes the server's build cache and redownloads the project, so it
    // must never ride along on an ordinary compile — including the one wired to
    // an onClick, where the handler receives a MouseEvent as its argument.
    useEditorStore.setState({ activeFilePath: "main.tex" });
    editorViewRef.current = fakeEditor("x");
    editorBoundPathRef.current = "main.tex";

    const { result } = renderHook(() => useCompilation());

    act(() => result.current.compile());
    expect(lastFrame().clean).toBe(false);

    act(() => (result.current.compile as (e: unknown) => void)({ type: "click" }));
    expect(lastFrame().clean).toBe(false);

    act(() => result.current.compile({ clean: true }));
    expect(lastFrame().clean).toBe(true);
  });

  it("omits content when the editor is bound to a DIFFERENT file (review-banner race)", () => {
    // setActiveFile("other.tex") ran this tick; the editor still shows main.tex.
    useEditorStore.setState({ activeFilePath: "other.tex" });
    editorViewRef.current = fakeEditor("main.tex's text");
    editorBoundPathRef.current = "main.tex";

    const { result } = renderHook(() => useCompilation());
    act(() => result.current.compile());

    const frame = lastFrame();
    expect(frame.file_path).toBe("other.tex");
    expect(frame.content).toBeNull();
  });

  it("omits content and file_path for a media file (server resolves primary)", () => {
    useEditorStore.setState({ activeFilePath: "figure.gif" });
    editorViewRef.current = null;
    editorBoundPathRef.current = null;

    const { result } = renderHook(() => useCompilation());
    act(() => result.current.compile());

    const frame = lastFrame();
    expect(frame.file_path).toBeNull();
    expect(frame.content).toBeNull();
  });

  it("errors locally without sending when no file is open", () => {
    useEditorStore.setState({ activeFilePath: "" });

    const { result } = renderHook(() => useCompilation());
    act(() => result.current.compile());

    expect(ws.sent).toHaveLength(0);
    expect(useEditorStore.getState().compilationStatus).toBe("error");
  });

  it("errors when the socket is not open", () => {
    useEditorStore.setState({ activeFilePath: "main.tex" });
    ws.readyState = WebSocket.CLOSED;

    const { result } = renderHook(() => useCompilation());
    act(() => result.current.compile());

    expect(ws.sent).toHaveLength(0);
    expect(useEditorStore.getState().compilationStatus).toBe("error");
  });
});
