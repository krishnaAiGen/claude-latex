// Shared writing-mode multi-chat actions used by ChatListPanel, the ChatPanel
// header menu, and the message fork context menu. Each keeps the Zustand store
// and the server in sync, then activates the resulting chat.
import { useEditorStore } from "@/store/editorStore";
import { createChat, deleteChat, renameChat, forkChat } from "@/lib/api";

export async function newWritingChat(
  projectId: string,
  opts?: { title?: string; collectionRefs?: { project_id: string; paper_id?: string }[] },
): Promise<void> {
  // Optimistic: switch to an empty placeholder instantly, then reconcile with the
  // server id when the POST returns. A new chat has no history, so the UI is
  // immediately usable; the load/stream effects skip "temp-" ids until reconciled.
  const tempId = `temp-${crypto.randomUUID()}`;
  const s = useEditorStore.getState();
  s.addWritingChat({
    id: tempId,
    mode: "writing",
    title: opts?.title ?? "New chat",
    collectionRefs: opts?.collectionRefs ?? null,
    pending: true,
  });
  s.setActiveWritingChatId(tempId);

  try {
    const chat = await createChat(projectId, {
      mode: "writing",
      title: opts?.title,
      collection_refs: opts?.collectionRefs,
    });
    const s2 = useEditorStore.getState();
    s2.removeWritingChat(tempId);
    s2.addWritingChat(chat);
    if (s2.activeWritingChatId === tempId) s2.setActiveWritingChatId(chat.id);
  } catch (e) {
    const s2 = useEditorStore.getState();
    s2.removeWritingChat(tempId);
    if (s2.activeWritingChatId === tempId) {
      const first = s2.writingChats.find((c) => !c.pending);
      s2.setActiveWritingChatId(first ? first.id : null);
    }
    console.error("Failed to create chat", e);
  }
}

export async function forkWritingChat(projectId: string, chatId: string, messageId: string): Promise<void> {
  const chat = await forkChat(projectId, chatId, messageId);
  const s = useEditorStore.getState();
  s.addWritingChat(chat);
  s.setActiveWritingChatId(chat.id);
}

export async function deleteWritingChat(projectId: string, chatId: string): Promise<void> {
  await deleteChat(projectId, chatId);
  const s = useEditorStore.getState();
  const remaining = s.writingChats.filter((c) => c.id !== chatId);
  s.removeWritingChat(chatId);
  if (s.activeWritingChatId === chatId) {
    if (remaining.length > 0) {
      s.setActiveWritingChatId(remaining[0].id);
    } else {
      // No chats left — lazily create a fresh default.
      await newWritingChat(projectId, { title: "Chat 1" });
    }
  }
}

export async function renameWritingChat(projectId: string, chatId: string, title: string): Promise<void> {
  const clean = title.trim();
  if (!clean) return;
  useEditorStore.getState().updateWritingChat(chatId, { title: clean });
  await renameChat(projectId, chatId, clean).catch(() => {});
}
