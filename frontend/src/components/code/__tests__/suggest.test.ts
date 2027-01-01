import { EditorState } from "@codemirror/state";
import { EditorView } from "@codemirror/view";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { type Suggest, suggestions } from "../suggest";

// jsdom has no layout, which scrolling the cursor into view asks for.
Range.prototype.getClientRects = () => [] as unknown as DOMRectList;

let view: EditorView;
let ask: ReturnType<typeof vi.fn<Suggest>>;
let on: boolean;

function open(doc: string, at = doc.length) {
  view = new EditorView({
    state: EditorState.create({ doc, selection: { anchor: at }, extensions: [suggestions(() => (on ? ask : null))] }),
    parent: document.body,
  });
}
function type(text: string) {
  const { head } = view.state.selection.main;
  view.dispatch({ changes: { from: head, insert: text }, selection: { anchor: head + text.length }, userEvent: "input.type" });
}
const press = (key: string) => view.contentDOM.dispatchEvent(
  new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true }));
const ghost = () => view.dom.querySelector(".cm-ghost")?.firstChild?.textContent ?? null;
const pause = () => vi.advanceTimersByTimeAsync(400);

beforeEach(() => { vi.useFakeTimers(); on = true; ask = vi.fn<Suggest>(async () => "turn x"); });
afterEach(() => { view.destroy(); vi.useRealTimers(); });

describe("suggestions while typing", () => {
  it("appear after a pause, and Tab takes them", async () => {
    open("def f(x):\n    r");
    type("e");
    expect(ask).not.toHaveBeenCalled();
    await pause();
    expect(ghost()).toBe("turn x");
    expect(view.state.doc.toString()).toBe("def f(x):\n    re");
    press("Tab");
    expect(view.state.doc.toString()).toBe("def f(x):\n    return x");
    expect(ghost()).toBeNull();
    await pause();
    expect(ask).toHaveBeenCalledTimes(1); // taking one doesn't ask for the next
  });

  it("stay while you type what they say, and go when you don't", async () => {
    open("def f(x):\n    r");
    type("e");
    await pause();
    type("tu");
    expect(ghost()).toBe("rn x");
    type("!");
    expect(ghost()).toBeNull();
  });

  it("go on Escape or when the cursor moves", async () => {
    open("return");
    type("s");
    await pause();
    press("Escape");
    expect(ghost()).toBeNull();
    type("s");
    await pause();
    expect(ghost()).not.toBeNull();
    view.dispatch({ selection: { anchor: 0 } });
    expect(ghost()).toBeNull();
  });

  it("are dropped if they arrive after more typing", async () => {
    let answer: (text: string) => void = () => {};
    ask.mockImplementationOnce(() => new Promise((r) => { answer = r; }));
    open("return");
    type(" ");
    await pause();
    type("y");
    answer("x + 1");
    await vi.advanceTimersByTimeAsync(0);
    expect(ghost()).toBeNull();
  });

  it("are not asked for in the middle of a word, or when turned off", async () => {
    open("return value", 8);
    type("x");
    await pause();
    expect(ask).not.toHaveBeenCalled();
    view.destroy();
    on = false;
    open("return");
    type("x");
    await pause();
    expect(ask).not.toHaveBeenCalled();
  });
});
