/**
 * Unit tests for the editor store's core state machines (editor-mode Areas A, B, C).
 *
 * Zustand stores are plain functions, so these run without rendering. They lock:
 *  - the active-file default + setter (the surface behind the "app kept looking
 *    for main.tex" bug — see FileSidebar delete handling),
 *  - the review accept/reject state machine (what an Accept/Reject card drives),
 *  - the edit-mode + auto-accept flags.
 */
import { beforeEach, describe, expect, it } from "vitest";
import { useEditorStore } from "@/store/editorStore";

// Snapshot the pristine store state once, restore before each test so cases
// don't bleed into each other.
const PRISTINE = useEditorStore.getState();

beforeEach(() => {
  // setEditMode persists to localStorage (jsdom shares it across tests), so clear
  // it too — otherwise one test's toggle leaks into the next test's "default".
  localStorage.clear();
  useEditorStore.setState(PRISTINE, true);
});

const s = () => useEditorStore.getState();

describe("active file (Area A/B)", () => {
  it("defaults to main.tex", () => {
    // Documents the historical default. The retarget-on-delete behavior lives in
    // FileSidebar; this pins the store's starting point that made the bug visible.
    expect(s().activeFilePath).toBe("main.tex");
  });

  it("setActiveFile switches the active path exactly once", () => {
    s().setActiveFile("chapter1.tex");
    expect(s().activeFilePath).toBe("chapter1.tex");
    s().setActiveFile("sections/intro.tex");
    expect(s().activeFilePath).toBe("sections/intro.tex");
  });

  it("setFileTree replaces the tree", () => {
    const tree = [{ type: "file", path: "a.tex", name: "a.tex" } as never];
    s().setFileTree(tree);
    expect(s().fileTree).toBe(tree);
  });
});

describe("review accept/reject state machine (Area C)", () => {
  const ORIGINAL = "\\section{Intro}\nold body\n";
  const PROPOSED = "\\section{Intro}\nnew body\n";

  beforeEach(() => {
    useEditorStore.setState({ latexContent: ORIGINAL, savedContent: ORIGINAL });
  });

  it("startReview enters review mode and locks the editor", () => {
    s().startReview(PROPOSED, "pdf://x", ORIGINAL);
    expect(s().reviewMode).toBe(true);
    expect(s().pendingLatex).toBe(PROPOSED);
    expect(s().originalLatex).toBe(ORIGINAL);
    expect(s().editorReadOnly).toBe(true);
  });

  it("acceptReview promotes the proposal and unlocks", () => {
    s().startReview(PROPOSED, "pdf://x", ORIGINAL);
    s().acceptReview();
    expect(s().latexContent).toBe(PROPOSED);
    expect(s().savedContent).toBe(PROPOSED);
    expect(s().reviewMode).toBe(false);
    expect(s().pendingLatex).toBeNull();
    expect(s().editorReadOnly).toBe(false);
  });

  it("rejectReview discards the proposal and restores editability", () => {
    s().startReview(PROPOSED, "pdf://x", ORIGINAL);
    s().rejectReview();
    // The live buffer is unchanged (the proposal never merged).
    expect(s().latexContent).toBe(ORIGINAL);
    expect(s().reviewMode).toBe(false);
    expect(s().pendingLatex).toBeNull();
    expect(s().editorReadOnly).toBe(false);
  });

  it("accept then a fresh reject do not leak stale pending state", () => {
    s().startReview(PROPOSED, "pdf://x", ORIGINAL);
    s().acceptReview();
    s().startReview("\\section{Intro}\nthird\n", null, s().latexContent);
    s().rejectReview();
    expect(s().pendingLatex).toBeNull();
    expect(s().originalLatex).toBeNull();
    expect(s().reviewMode).toBe(false);
  });
});

describe("edit-mode + auto-accept flags (Area C)", () => {
  it("toggles editMode and persists it to localStorage", () => {
    // Default is "autonomous" (localStorage-backed); toggling writes through.
    expect(s().editMode).toBe("autonomous");
    s().setEditMode("manual");
    expect(s().editMode).toBe("manual");
    expect(localStorage.getItem("editMode")).toBe("manual");
  });

  it("toggles autoAcceptEdits", () => {
    expect(s().autoAcceptEdits).toBe(false);
    s().setAutoAcceptEdits(true);
    expect(s().autoAcceptEdits).toBe(true);
  });
});
