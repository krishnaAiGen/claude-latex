"use client";

import { useCallback, useEffect, useState } from "react";
import { Panel, Group, Separator } from "react-resizable-panels";
import { Sparkles, BookOpen, FileText, Download, Search } from "lucide-react";
import { useEditorStore } from "@/store/editorStore";
import PaperLibrary from "./PaperLibrary";
import ResearchEditor from "./ResearchEditor";
import ResearchChat from "./ResearchChat";
import ReadMode, { type IncomingSource } from "./ReadMode";
import PaperSearchPanel from "./PaperSearchPanel";
import PaperGraph from "./PaperGraph";
import ConversationTabs from "./ConversationTabs";
import ConversationSeedModal from "./ConversationSeedModal";
import { useResearchConversations } from "@/hooks/useResearchConversations";
import { useResearchChatStream } from "@/hooks/useChatStream";
import { useResearchHistory } from "@/hooks/useResearchHistory";
import { CHAT_SSE } from "@/lib/features";
import { importIntoResearchConversation, type ConversationSeed } from "@/lib/api";
import { useEntitlements } from "@/hooks/useEntitlements";

interface Props {
  projectId: string;
}

export default function ResearchModeWrapper({ projectId }: Props) {
  const [subMode, setSubMode] = useState<"research" | "search" | "read" | "visualize">("research");
  const [readingPaperId, setReadingPaperId] = useState<string | null>(null);
  // An [Sn] clicked from the research-submode chat. Held here for the hop into Read
  // mode, which is the only view that can actually show a passage.
  const [pendingSource, setPendingSource] = useState<IncomingSource | null>(null);
  const [highlightPaperId, setHighlightPaperId] = useState<string | null>(null);
  const { currentProjectName, researchPapers } = useEditorStore();
  const runningIds = useEditorStore((s) => s.runningResearchConversationIds);
  // Mounted HERE, not in the chat pane: the tab strip lives in the shared header and
  // PaperLibrary / PaperGraph / ReadMode all need the active chat too.
  const { conversations, activeId, select, create, rename, remove } =
    useResearchConversations(projectId);
  // Also here so a run keeps streaming while the user is in Read or Search.
  useResearchChatStream(CHAT_SSE);
  useResearchHistory(projectId);
  const { canUseCollections } = useEntitlements();
  // The seed dialog. `create` = New chat (nothing exists yet — cancelling leaves
  // nothing behind); `import` = bring things into an existing chat.
  const [seedDialog, setSeedDialog] = useState<{ mode: "create" | "import"; targetId?: string } | null>(null);
  const [seedBusy, setSeedBusy] = useState(false);
  const [seedError, setSeedError] = useState<string | null>(null);
  // The chat panel's ⊕ lives in ResearchChat (mounted from here AND from ReadMode),
  // so it signals through the store instead of a threaded callback.
  const newChatRequests = useEditorStore((s) => s.newChatRequests);
  const bumpResearchPapersVersion = useEditorStore((s) => s.bumpResearchPapersVersion);
  const reloadActiveConversation = useEditorStore((s) => s.bumpResearchHistoryVersion);

  // `researchPapers` is now the ACTIVE CHAT's collection, so this count follows the tab.
  const paperCount = researchPapers.length;

  // Opens INSTANTLY — no network on the click. The chat is created when the dialog is
  // confirmed, which is also what makes Cancel leave nothing behind.
  const handleNew = useCallback(() => {
    setSeedError(null);
    setSeedDialog({ mode: "create" });
  }, []);

  // ⊕ pressed in the chat panel header.
  useEffect(() => {
    if (newChatRequests > 0) handleNew();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [newChatRequests]);

  const handleSeedConfirm = useCallback(async (seed: ConversationSeed) => {
    setSeedBusy(true);
    setSeedError(null);
    try {
      if (seedDialog?.mode === "create") {
        await create({ seed: Object.keys(seed).length ? seed : undefined });
      } else if (seedDialog?.targetId) {
        await importIntoResearchConversation(projectId, seedDialog.targetId, seed);
        bumpResearchPapersVersion();
        // A copied transcript only shows after a reload of that chat's history.
        if (seed.messages_from) reloadActiveConversation();
      }
      setSeedDialog(null);
    } catch (e) {
      setSeedError(e instanceof Error ? e.message : "Something went wrong");
    } finally {
      setSeedBusy(false);
    }
  }, [seedDialog, create, projectId, bumpResearchPapersVersion, reloadActiveConversation]);

  // Confirmation happens INLINE in the tab menu (ConversationTabs), so by the time
  // this runs the user has already agreed — no window.confirm here, which used to
  // block the page and show the chat panel's empty state behind it.
  const handleDelete = useCallback(async (id: string) => {
    try {
      await remove(id);
    } catch {
      /* leave the tab in place if the delete failed */
    }
  }, [remove]);

  return (
    <div style={{ display: "flex", flexDirection: "column", width: "100%", height: "100%", overflow: "hidden" }}>
      {/* Research TopBar — breadcrumb + Research|Read toggle */}
      <header style={{
        height: 44, display: "flex", alignItems: "center", padding: "0 16px",
        borderBottom: "1px solid var(--rule)", background: "var(--bg-2)", gap: 14, flexShrink: 0,
      }}>
        {/* Breadcrumb */}
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <span style={{ color: "var(--ink-4)", fontSize: 13 }}>Research</span>
          <span style={{ color: "var(--ink-4)" }}>/</span>
          <span style={{ fontSize: 13, fontWeight: 600, color: "var(--ink)" }}>
            {currentProjectName || "Untitled"}
          </span>
        </div>

        <div style={{ flex: 1 }} />


        {/* Research | Read toggle */}
        <div style={{
          display: "inline-flex", padding: 3, gap: 2,
          border: "1px solid var(--rule)", background: "var(--bg-2)", borderRadius: 9,
        }}>
          <button
            onClick={() => setSubMode("research")}
            style={{
              appearance: "none", border: "none", cursor: "pointer",
              padding: "5px 11px", borderRadius: 6, fontSize: 11.5, fontWeight: 600,
              display: "inline-flex", alignItems: "center", gap: 5,
              background: subMode === "research" ? "var(--paper)" : "transparent",
              color: subMode === "research" ? "var(--ink)" : "var(--ink-3)",
              boxShadow: subMode === "research" ? "var(--shadow-1)" : "none",
              transition: "all .15s",
            }}
          >
            <Sparkles size={12} /> Research
          </button>
          <button
            onClick={() => setSubMode("read")}
            style={{
              appearance: "none", border: "none", cursor: "pointer",
              padding: "5px 11px", borderRadius: 6, fontSize: 11.5, fontWeight: 600,
              display: "inline-flex", alignItems: "center", gap: 5,
              background: subMode === "read" ? "var(--paper)" : "transparent",
              color: subMode === "read" ? "var(--ink)" : "var(--ink-3)",
              boxShadow: subMode === "read" ? "var(--shadow-1)" : "none",
              transition: "all .15s",
            }}
          >
            <BookOpen size={12} /> Read
          </button>
          <button
            onClick={() => setSubMode("search")}
            style={{
              appearance: "none", border: "none", cursor: "pointer",
              padding: "5px 11px", borderRadius: 6, fontSize: 11.5, fontWeight: 600,
              display: "inline-flex", alignItems: "center", gap: 5,
              background: subMode === "search" ? "var(--paper)" : "transparent",
              color: subMode === "search" ? "var(--ink)" : "var(--ink-3)",
              boxShadow: subMode === "search" ? "var(--shadow-1)" : "none",
              transition: "all .15s",
            }}
          >
            <Search size={12} /> Search
          </button>
        </div>

        <div style={{ flex: 1 }} />

        {/* Paper count + export */}
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <span style={{
            display: "inline-flex", alignItems: "center", gap: 5,
            padding: "2px 8px", borderRadius: 99, fontSize: 11, fontWeight: 500,
            background: "color-mix(in oklab, var(--accent) 8%, transparent)",
            border: "1px solid color-mix(in oklab, var(--accent) 25%, var(--rule))",
            color: "var(--accent)", fontFamily: "var(--font-mono)",
          }}>
            <FileText size={11} /> {paperCount} in this chat
          </span>
          <button className="btn ghost icon" title="Export"><Download size={14} /></button>
        </div>
      </header>

      {/* Content area */}
      {subMode === "read" ? (
        <div className="flex-1 flex overflow-hidden">

          <ReadMode
            paperId={readingPaperId}
            projectId={projectId}
            onBack={() => setSubMode("research")}
            onSelectPaper={(id) => setReadingPaperId(id)}
            incomingSource={pendingSource}
            onSourceConsumed={() => setPendingSource(null)}
          />
        </div>
      ) : subMode === "search" ? (
        <div className="flex-1 overflow-hidden">
          <PaperSearchPanel projectId={projectId} />
        </div>
      ) : subMode === "visualize" ? (
        <div className="flex-1 overflow-hidden">
          <PaperGraph projectId={projectId} />
        </div>
      ) : (
        <div className="flex-1 overflow-hidden">
          <Group orientation="horizontal">
            <Panel defaultSize={25} minSize={15}>
              <PaperLibrary
                projectId={projectId}
                highlightPaperId={highlightPaperId}
                onOpenVisualize={() => setSubMode("visualize")}
                onReadPaper={(id) => { setReadingPaperId(id); setSubMode("read"); }}
              />
            </Panel>

            <Separator
              className="w-1 transition-colors hover:bg-[var(--accent-2)]"
              style={{ backgroundColor: "var(--rule)" }}
            />

            <Panel defaultSize={50} minSize={25}>
              <ResearchEditor projectId={projectId} />
            </Panel>

            <Separator
              className="w-1 transition-colors hover:bg-[var(--accent-2)]"
              style={{ backgroundColor: "var(--rule)" }}
            />

            <Panel defaultSize={25} minSize={18}>
              {/* Tabs sit at the TOP OF THE CHAT COLUMN, browser-style — they switch
                  what this pane shows, so they belong to it rather than to the global
                  header. `position: relative` anchors the All-chats drawer to the
                  column. */}
              <div style={{ height: "100%", display: "flex", flexDirection: "column", minHeight: 0, position: "relative" }}>
                <ConversationTabs
                  projectId={projectId}
                  conversations={conversations}
                  activeId={activeId}
                  runningIds={runningIds}
                  canEdit={canUseCollections}
                  onSelect={select}
                  onRename={rename}
                  onDelete={handleDelete}
                  onImport={(id) => { setSeedError(null); setSeedDialog({ mode: "import", targetId: id }); }}
                  onNew={() => { setSeedError(null); setSeedDialog({ mode: "create" }); }}
                />
                <div style={{ flex: 1, minHeight: 0 }}>
                  <ResearchChat
                    projectId={projectId}
                    // [Sn] passage anchors were dead in this submode: only ReadMode's
                  // own ResearchChat received a handler, so a click here did nothing
                  // and you had to already be in Read mode for it to work. Now it
                  // takes you there — open the paper, switch view, jump to the page.
                  onSourceClick={(t) => {
                    if (t.paperId) setReadingPaperId(t.paperId);
                    setPendingSource(t);
                    setSubMode("read");
                  }}
                  onCitationClick={(paperId) => {
                      setHighlightPaperId(paperId);
                      // Reset after a tick so clicking the same paper again re-triggers the effect
                      setTimeout(() => setHighlightPaperId(null), 100);
                    }}
                  />
                </div>
              </div>
            </Panel>
          </Group>
        </div>
      )}

      {seedDialog && (
        <ConversationSeedModal
          projectId={projectId}
          mode={seedDialog.mode}
          targetConversationId={seedDialog.targetId}
          conversations={conversations}
          busy={seedBusy}
          error={seedError}
          onCancel={() => { setSeedDialog(null); setSeedError(null); }}
          onConfirm={handleSeedConfirm}
        />
      )}
    </div>
  );
}
