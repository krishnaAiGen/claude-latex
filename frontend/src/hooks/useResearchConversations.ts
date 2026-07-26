"use client";

/**
 * Owns the conversation (chat) list for the active research project.
 *
 * Mounted ONCE, in ResearchModeWrapper — the only component present in every
 * research submode — so the header tab strip, PaperLibrary, PaperGraph, ReadMode and
 * ResearchChat all read one source of truth from the store rather than each fetching
 * their own list.
 *
 * The `loadedRef` sentinel keyed on projectId mirrors useReviewChat's idiom: it makes
 * the load run exactly once per project even though the effect's deps include store
 * setters that change identity.
 */
import { useCallback, useEffect, useRef } from "react";
import {
  fetchResearchConversations,
  createResearchConversation,
  renameResearchConversation as renameApi,
  deleteResearchConversation as deleteApi,
} from "@/lib/api";
import { useEditorStore } from "@/store/editorStore";
import type { ResearchConversationData } from "@/lib/types";

/** Remembers the chat you were last in, per project. */
function storageKey(projectId: string): string {
  return `research_active_conv_${projectId}`;
}

function readRemembered(projectId: string): string | null {
  if (typeof window === "undefined") return null;
  try {
    return localStorage.getItem(storageKey(projectId));
  } catch {
    return null;
  }
}

function remember(projectId: string, conversationId: string | null): void {
  if (typeof window === "undefined") return;
  try {
    if (conversationId) localStorage.setItem(storageKey(projectId), conversationId);
    else localStorage.removeItem(storageKey(projectId));
  } catch {
    /* private mode / quota — the fallback below picks the newest chat instead */
  }
}

/** Newest by activity, falling back to creation order. */
function mostRecent(list: ResearchConversationData[]): ResearchConversationData | undefined {
  return [...list].sort((a, b) => {
    const at = a.last_message_at || a.created_at || "";
    const bt = b.last_message_at || b.created_at || "";
    return bt.localeCompare(at);
  })[0];
}

export function useResearchConversations(projectId: string | null) {
  const conversations = useEditorStore((s) => s.researchConversations);
  const activeId = useEditorStore((s) => s.activeResearchConversationId);
  const loaded = useEditorStore((s) => s.researchConversationsLoaded);
  const setConversations = useEditorStore((s) => s.setResearchConversations);
  const setActive = useEditorStore((s) => s.setActiveResearchConversation);
  const addConversation = useEditorStore((s) => s.addResearchConversation);
  const renameInStore = useEditorStore((s) => s.renameResearchConversation);
  const removeFromStore = useEditorStore((s) => s.removeResearchConversation);

  const loadedRef = useRef<string | null>(null);

  useEffect(() => {
    if (!projectId) return;
    if (loadedRef.current === projectId) return;
    loadedRef.current = projectId;

    let cancelled = false;
    (async () => {
      try {
        const { conversations: list } = await fetchResearchConversations(projectId);
        if (cancelled) return;
        setConversations(list);
        // Prefer the chat the user was last in; if it's gone (deleted elsewhere,
        // or another device), fall back to the most recently active one.
        const remembered = readRemembered(projectId);
        const pick =
          (remembered && list.find((c) => c.id === remembered)) || mostRecent(list) || null;
        if (pick) {
          setActive(pick.id);
          remember(projectId, pick.id);
        }
      } catch {
        // The list endpoint self-heals a project with no conversations, so a failure
        // here is a transport problem. Leave `loaded` false: the panes fall back to
        // project-wide reads rather than showing an empty library.
        if (!cancelled) loadedRef.current = null;
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [projectId, setConversations, setActive]);

  const select = useCallback(
    (id: string) => {
      if (!projectId || id === activeId) return;
      setActive(id);
      remember(projectId, id);
    },
    [projectId, activeId, setActive],
  );

  const create = useCallback(
    async (opts?: {
      title?: string;
      importSource?: "project" | "conversation";
      importConversationId?: string;
    }) => {
      if (!projectId) return null;
      const { conversation } = await createResearchConversation(projectId, opts);
      addConversation(conversation);
      setActive(conversation.id);
      remember(projectId, conversation.id);
      return conversation;
    },
    [projectId, addConversation, setActive],
  );

  const rename = useCallback(
    async (id: string, title: string) => {
      if (!projectId) return;
      const previous = conversations.find((c) => c.id === id)?.title;
      renameInStore(id, title); // optimistic
      try {
        const res = await renameApi(projectId, id, title);
        // The server sanitizes (trims, unwraps quotes, caps length) — adopt its value
        // so the tab matches what was actually stored.
        if (res.title && res.title !== title) renameInStore(id, res.title);
      } catch {
        if (previous !== undefined) renameInStore(id, previous);
        throw new Error("Couldn't rename this chat");
      }
    },
    [projectId, conversations, renameInStore],
  );

  const remove = useCallback(
    async (id: string) => {
      if (!projectId) return null;
      const res = await deleteApi(projectId, id);
      removeFromStore(id);
      // The backend guarantees a project always keeps at least one chat and tells us
      // which one to show next, so there's no empty-state to handle here.
      if (res.next_conversation_id) {
        setActive(res.next_conversation_id);
        remember(projectId, res.next_conversation_id);
        // It may be a chat the server just created to replace the last one.
        if (!conversations.some((c) => c.id === res.next_conversation_id)) {
          try {
            const { conversations: list } = await fetchResearchConversations(projectId);
            setConversations(list);
          } catch {
            /* the tab strip refreshes on the next project load */
          }
        }
      }
      return res;
    },
    [projectId, conversations, removeFromStore, setActive, setConversations],
  );

  return { conversations, activeId, loaded, select, create, rename, remove };
}
