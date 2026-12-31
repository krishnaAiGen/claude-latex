"use client";

import { useCallback, useEffect, useRef } from "react";
import { fetchResearchChatHistory, saveResearchChatHistory } from "@/lib/api";
import { mergeHistory } from "@/lib/mergeHistory";
import { useEditorStore } from "@/store/editorStore";
import type { ChatMessageData } from "@/lib/types";

type Payload = Parameters<typeof saveResearchChatHistory>[1];

// The latest save, so a load that follows it (leaving the project and coming straight
// back) reads the transcript after that save rather than before it.
let _lastSave: Promise<unknown> = Promise.resolve();
const save = (projectId: string, payload: Payload, conversationId: string) => {
  _lastSave = saveResearchChatHistory(projectId, payload, conversationId);
};

/**
 * Loads and autosaves the open research chat's transcript.
 *
 * Mounted in ResearchModeWrapper, NOT in the chat pane: the pane unmounts on every
 * Research / Read / Search switch, and reloading there wiped the question and any
 * answer that landed during the fetch.
 */
export function useResearchHistory(projectId: string): void {
  const activeConversationId = useEditorStore((s) => s.activeResearchConversationId);
  // Bumped when the transcript changed underneath us (copied chat, missed answer).
  const version = useEditorStore((s) => s.researchHistoryVersion);
  const messages = useEditorStore((s) => s.researchChatMessages);

  const saveTimerRef = useRef<ReturnType<typeof setTimeout>>(undefined);
  // Which transcript is on screen. Saving before it has loaded would overwrite the
  // stored chat with only the newest messages.
  const loadedRef = useRef<string | null>(null);
  // What a debounced save would have written, so leaving mid-debounce still persists it.
  const pendingRef = useRef<{ projectId: string; conversationId: string; payload: Payload } | null>(null);

  const flush = useCallback(() => {
    clearTimeout(saveTimerRef.current);
    const p = pendingRef.current;
    pendingRef.current = null;
    if (p) save(p.projectId, p.payload, p.conversationId);
  }, []);

  useEffect(() => {
    if (!activeConversationId) return; // wait for the conversation list to resolve
    flush();
    loadedRef.current = null;
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const before = useEditorStore.getState().researchChatMessages;

    const load = async (retryIn: number) => {
      try {
        await _lastSave;
        const { messages: rows } = await fetchResearchChatHistory(projectId, activeConversationId);
        if (cancelled) return;
        const fetched: ChatMessageData[] = rows.map((m) => ({
          id: crypto.randomUUID(),
          role: m.role as "user" | "assistant",
          content: m.content,
          timestamp: new Date(m.timestamp),
          citations: m.citations,   // restore [n]→paperId map so old citations still resolve
          toolSteps: m.toolSteps,   // restore frozen timeline from stopped/paused messages
          images: m.images,         // generated illustrations (the figure: refs in content)
          mid: m.mid,
          sources: m.sources,       // [Sn] anchors — without these the markers go inert
        }));
        const s = useEditorStore.getState();
        loadedRef.current = `${projectId}:${activeConversationId}:${version}`;
        s.setResearchChatMessages(
          mergeHistory(fetched, before, s.researchChatMessages, s.isResearchProcessing),
        );
      } catch {
        if (!cancelled) timer = setTimeout(() => load(Math.min(retryIn * 2, 30_000)), retryIn);
      }
    };
    void load(2000);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [projectId, activeConversationId, version, flush]);

  // Autosave (debounced).
  useEffect(() => {
    if (!activeConversationId || messages.length === 0) return;
    if (loadedRef.current !== `${projectId}:${activeConversationId}:${version}`) return;
    const payload = messages.map((m) => ({
      role: m.role,
      content: m.content,
      timestamp: m.timestamp instanceof Date ? m.timestamp.toISOString() : String(m.timestamp),
      ...(m.mid ? { mid: m.mid } : {}),
      ...(m.citations && m.citations.length > 0 ? { citations: m.citations } : {}),
      ...(m.toolSteps && m.toolSteps.length > 0 ? { toolSteps: m.toolSteps } : {}),
      ...(m.images && m.images.length > 0 ? { images: m.images } : {}),
      ...(m.sources && m.sources.length > 0 ? { sources: m.sources } : {}),
    }));
    pendingRef.current = { projectId, conversationId: activeConversationId, payload };
    clearTimeout(saveTimerRef.current);
    saveTimerRef.current = setTimeout(flush, 1000);
  }, [projectId, activeConversationId, version, messages, flush]);

  // Leaving the project entirely.
  useEffect(() => flush, [flush]);
}
