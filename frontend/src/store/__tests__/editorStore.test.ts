/**
 * Unit tests for the editor store's core state machines (editor-mode Areas A, B, C).
 *
 * Zustand stores are plain functions, so these run without rendering. They lock:
 *  - the active-file default + setter (the surface behind the "app kept looking
 *    for main.tex" bug — see FileSidebar delete handling),
 *  - the review accept/reject state machine (what an Accept/Reject card drives),
 *  - the edit-mode + auto-accept flags.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";

// Mock only the two skill endpoints the active-skill actions hit; keep the rest of
// the api module real so the review-mode tests (which use startReview) are untouched.
vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, getSkills: vi.fn(), setActiveSkill: vi.fn() };
});

import { useEditorStore } from "@/store/editorStore";
import { getSkills, setActiveSkill } from "@/lib/api";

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

describe("retargetAfterDelete (Area A — delete stays deleted)", () => {
  it("retargets to the surviving primary when the active file is deleted", () => {
    s().setActiveFile("main.tex");
    s().setLatexContent("ghost content");
    s().retargetAfterDelete("main.tex", "chapter1.tex");
    expect(s().activeFilePath).toBe("chapter1.tex");
    expect(s().latexContent).toBe("");
    expect(s().savedContent).toBe("");
    expect(s().isDirty).toBe(false);
  });

  it("retargets when the active file lives inside a deleted folder", () => {
    s().setActiveFile("chapters/intro.tex");
    s().retargetAfterDelete("chapters", "main.tex");
    expect(s().activeFilePath).toBe("main.tex");
  });

  it("does not overmatch on path prefixes", () => {
    s().setActiveFile("chapters/intro.tex");
    s().retargetAfterDelete("chap", "main.tex");
    expect(s().activeFilePath).toBe("chapters/intro.tex");
  });

  it("leaves an unrelated active file untouched", () => {
    s().setActiveFile("chapter1.tex");
    s().setLatexContent("keep me");
    s().retargetAfterDelete("figures/plot.png", "main.tex");
    expect(s().activeFilePath).toBe("chapter1.tex");
    expect(s().latexContent).toBe("keep me");
  });

  it("empties the active path when no .tex survives", () => {
    s().setActiveFile("main.tex");
    s().retargetAfterDelete("main.tex", null);
    expect(s().activeFilePath).toBe("");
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

describe("active skill selection race (stale refresh must not clobber a newer pick)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(setActiveSkill).mockResolvedValue(undefined);
  });

  it("a pick made while refreshActiveSkill() is in flight survives the stale response", async () => {
    // getSkills() resolves LATE with the OLD server truth (no active skill).
    let resolveGet: (v: { globals: never[]; user: never[]; active_skill_id: string | null }) => void;
    vi.mocked(getSkills).mockReturnValue(
      new Promise((r) => { resolveGet = r; }) as ReturnType<typeof getSkills>,
    );

    // 1) Refresh starts (e.g. EditorSettingsMenu mount) — getSkills still pending.
    const refreshP = s().refreshActiveSkill();

    // 2) User picks a skill mid-flight (optimistic set + resolved PATCH).
    await s().applyActiveSkill({ id: "global:new", name: "New Skill" });
    expect(s().activeSkill).toEqual({ id: "global:new", name: "New Skill" });

    // 3) The stale getSkills() from step 1 finally resolves with the old value.
    resolveGet!({ globals: [], user: [], active_skill_id: null });
    await refreshP;

    // The fresh pick must still stand — the stale read is dropped.
    expect(s().activeSkill).toEqual({ id: "global:new", name: "New Skill" });
  });

  it("refreshActiveSkill() still applies server truth when no newer pick raced it", async () => {
    vi.mocked(getSkills).mockResolvedValue({
      globals: [{ id: "global:x", name: "X", description: "", prompt: "", kind: "global" }],
      user: [],
      active_skill_id: "global:x",
    } as Awaited<ReturnType<typeof getSkills>>);

    await s().refreshActiveSkill();
    expect(s().activeSkill).toEqual({ id: "global:x", name: "X" });
  });

  it("concurrent refreshActiveSkill() callers share one getSkills() request", async () => {
    // Several components hydrate the chip/label on mount; they must not each fetch.
    vi.mocked(getSkills).mockResolvedValue({
      globals: [{ id: "global:x", name: "X", description: "", prompt: "", kind: "global" }],
      user: [],
      active_skill_id: "global:x",
    } as Awaited<ReturnType<typeof getSkills>>);

    await Promise.all([s().refreshActiveSkill(), s().refreshActiveSkill(), s().refreshActiveSkill()]);
    expect(getSkills).toHaveBeenCalledTimes(1);
    expect(s().activeSkill).toEqual({ id: "global:x", name: "X" });

    // The in-flight latch is released once settled — a later refresh still reads.
    await s().refreshActiveSkill();
    expect(getSkills).toHaveBeenCalledTimes(2);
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

describe("effort tiers", () => {
  it("defaults writing to medium and research to auto", () => {
    expect(s().writingEffort).toBe("medium");
    // Research defaults to AUTO: the corpus router picks per question. The three
    // manual tiers conflate "which corpus" with "how deep", so none of them can
    // say "use my papers, don't search the web" — and "medium" sent even a
    // thank-you to the live web. Writing mode has no equivalent router yet.
    expect(s().researchEffort).toBe("auto");
  });

  it("setWritingEffort('min') updates state and persists to localStorage", () => {
    s().setWritingEffort("min");
    expect(s().writingEffort).toBe("min");
    expect(localStorage.getItem("writingEffort")).toBe("min");
  });

  it("setResearchEffort('min') updates state and persists to localStorage", () => {
    s().setResearchEffort("min");
    expect(s().researchEffort).toBe("min");
    expect(localStorage.getItem("researchEffort")).toBe("min");
  });

  it("persists both depths under distinct keys", () => {
    /** One control, one behaviour: a depth chosen in either mode must survive a
     * reload, and neither mode may overwrite the other's choice. */
    s().setWritingEffort("max");
    s().setResearchEffort("min");
    expect(localStorage.getItem("writingEffort")).toBe("max");
    expect(localStorage.getItem("researchEffort")).toBe("min");
  });
});
