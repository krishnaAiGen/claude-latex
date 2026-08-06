// The active-skill chip must survive typing: a skill is account-wide and sticky, so
// once picked it stays until the user turns it off — composing a message never clears
// it, and neither does a catalog read that races the save (the reported "it vanishes
// a second later" bug: the read returns pre-save truth and used to win).
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, waitFor, act } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return {
    ...actual,
    getSkills: vi.fn(),
    setActiveSkill: vi.fn(),
    fetchResearchProjects: vi.fn().mockResolvedValue({ projects: [] }),
    fetchAllResearchPapers: vi.fn().mockResolvedValue({ papers: [] }),
    uploadChatAttachment: vi.fn(),
  };
});
vi.mock("@/hooks/useEntitlements", () => ({
  useEntitlements: () => ({ canUseCollections: true, canUseAI: true }),
}));
vi.mock("@/components/chat/VoiceInputButton", () => ({ default: () => null }));

import ChatInput from "@/components/ChatInput";
import { useEditorStore } from "@/store/editorStore";
import { getSkills, setActiveSkill } from "@/lib/api";

const SKILL_NAME = "ATS Résumé + Cover Letter";
const GLOBALS = [
  { id: "global:ats-resume", name: SKILL_NAME, description: "", prompt: "", kind: "global" as const },
];

// Stands in for the server: getSkills() reports whatever the last *settled* save wrote.
let serverActiveId: string | null = null;

const chip = () => screen.queryByText(new RegExp(`Skill: ${SKILL_NAME.slice(0, 12)}`));

describe("active skill chip in the writing composer", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    serverActiveId = null;
    useEditorStore.setState({ activeSkill: null });
    vi.mocked(getSkills).mockImplementation(async () =>
      ({ globals: GLOBALS, user: [], active_skill_id: serverActiveId }) as Awaited<ReturnType<typeof getSkills>>,
    );
    vi.mocked(setActiveSkill).mockImplementation(async (id) => { serverActiveId = id; });
  });

  const pickSkill = async (user: ReturnType<typeof userEvent.setup>) => {
    const box = screen.getByRole("textbox");
    await user.type(box, "/skills ");
    await waitFor(() => expect(screen.getByText(SKILL_NAME)).toBeTruthy());
    await user.click(screen.getByText(SKILL_NAME));
    await waitFor(() => expect(chip()).toBeTruthy());
    return box;
  };

  it("stays visible while the user types the rest of the message", async () => {
    const user = userEvent.setup();
    render(<ChatInput onSend={() => {}} onStop={() => {}} />);

    const box = await pickSkill(user);
    await user.type(box, "Here is the job description: Senior Engineer, 5 yrs...");
    expect(chip()).toBeTruthy();

    // A later hydration read (another component mounting) agrees with the server.
    await act(async () => { await useEditorStore.getState().refreshActiveSkill(); });
    expect(chip()).toBeTruthy();
  });

  it("survives a catalog read that races the still-pending save", async () => {
    const user = userEvent.setup();
    // Hold the save open so the read below can only see pre-save server truth.
    let settleSave: () => void;
    vi.mocked(setActiveSkill).mockImplementation(
      (id) => new Promise<void>((resolve) => { settleSave = () => { serverActiveId = id; resolve(); }; }),
    );

    render(<ChatInput onSend={() => {}} onStop={() => {}} />);
    const box = await pickSkill(user);

    // Something mounts and hydrates mid-save (this is what used to blank the chip).
    await act(async () => { await useEditorStore.getState().refreshActiveSkill(); });
    expect(chip()).toBeTruthy();

    await act(async () => { settleSave!(); await Promise.resolve(); });
    await user.type(box, "job description text");
    expect(chip()).toBeTruthy();
  });

  it("clears when the user turns the skill off", async () => {
    const user = userEvent.setup();
    render(<ChatInput onSend={() => {}} onStop={() => {}} />);
    await pickSkill(user);

    await user.click(screen.getByTitle("Turn off this skill"));
    await waitFor(() => expect(chip()).toBeNull());
    expect(serverActiveId).toBeNull();
  });
});
