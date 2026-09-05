// Multi-file attach: selecting several files uploads them sequentially, one
// failing file surfaces an inline error WITHOUT aborting the rest, and the
// per-message cap (MAX_CHAT_ATTACHMENTS) is enforced with a visible message
// rather than silently dropping the extras.
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return {
    ...actual,
    getSkills: vi.fn().mockResolvedValue({ globals: [], user: [], active_skill_id: null }),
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
import { uploadChatAttachment, MAX_CHAT_ATTACHMENTS } from "@/lib/api";
import type { ChatAttachment } from "@/lib/types";

const pdf = (name: string) => new File(["%PDF-fake"], name, { type: "application/pdf" });

const uploaded = (name: string): ChatAttachment => ({
  attachment_id: `id-${name}`,
  filename: name,
  file_type: "pdf",
  content: "text",
  size_bytes: 9,
});

const fileInput = () =>
  document.querySelector('input[type="file"]') as HTMLInputElement;

describe("multi-file attach in the writing composer", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    useEditorStore.setState({ currentProjectId: "p1" });
  });

  it("uploads several files and one failure doesn't abort the rest", async () => {
    const user = userEvent.setup();
    vi.mocked(uploadChatAttachment).mockImplementation(async (_pid, file) => {
      if (file.name === "bad.pdf") throw new Error("File too large. Max: 20MB");
      return uploaded(file.name);
    });

    render(<ChatInput onSend={() => {}} onStop={() => {}} />);
    await user.upload(fileInput(), [pdf("a.pdf"), pdf("bad.pdf"), pdf("c.pdf")]);

    // Both good files become chips; the bad one is named in the inline error.
    await waitFor(() => expect(screen.getByText("a.pdf")).toBeTruthy());
    expect(screen.getByText("c.pdf")).toBeTruthy();
    expect(screen.queryByText("bad.pdf", { exact: false })).toBeTruthy();
    expect(screen.getByText(/Couldn't attach/)).toBeTruthy();
    expect(screen.getByText(/File too large/)).toBeTruthy();
    expect(uploadChatAttachment).toHaveBeenCalledTimes(3);
    // Input cleared so re-selecting the same files fires onChange again.
    expect(fileInput().value).toBe("");
  });

  it("caps at MAX_CHAT_ATTACHMENTS and reports the overflow", async () => {
    const user = userEvent.setup();
    vi.mocked(uploadChatAttachment).mockImplementation(async (_pid, file) => uploaded(file.name));

    render(<ChatInput onSend={() => {}} onStop={() => {}} />);
    const seven = Array.from({ length: 7 }, (_, i) => pdf(`f${i}.pdf`));
    await user.upload(fileInput(), seven);

    await waitFor(() =>
      expect(uploadChatAttachment).toHaveBeenCalledTimes(MAX_CHAT_ATTACHMENTS),
    );
    expect(screen.getByText(`f${MAX_CHAT_ATTACHMENTS - 1}.pdf`)).toBeTruthy();
    expect(screen.getByText(new RegExp(`limit of ${MAX_CHAT_ATTACHMENTS} files`))).toBeTruthy();
  });
});
