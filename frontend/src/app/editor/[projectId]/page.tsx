"use client";

import { useEffect, useState, useRef } from "react";
import { useParams, useSearchParams, useRouter } from "next/navigation";
import { Loader2, BookMarked } from "lucide-react";
import {
  Panel,
  Group,
  Separator,
} from "react-resizable-panels";
import { useEditorStore } from "@/store/editorStore";
import EditorPanel from "@/components/EditorPanel";
import PdfPreviewPanel from "@/components/PdfPreviewPanel";
import ChatPanel from "@/components/ChatPanel";
import FileSidebar from "@/components/FileSidebar";
import Toolbar from "@/components/Toolbar";
import StatusBar from "@/components/StatusBar";
import PullBanner from "@/components/PullBanner";
import HistoryPanel from "@/components/HistoryPanel";
import CommentsPanel from "@/components/CommentsPanel";
import OutlinePanel from "@/components/OutlinePanel";
import ActivityBar from "@/components/ActivityBar";
import SourceControlPanel from "@/components/SourceControlPanel";
import WritingPaperIndexPanel from "@/components/WritingPaperIndexPanel";
import ReviewModeWrapper from "@/components/review/ReviewModeWrapper";
import ResearchModeWrapper from "@/components/research/ResearchModeWrapper";
import ReviewChat from "@/components/review/ReviewChat";
import { ReviewAgentsPanel, ReviewFindingsPanel, ReviewBenchmarksPanel } from "@/components/review/ReviewSidebarPanels";
import { fetchDocument, fetchUsage } from "@/lib/api";
import { SOURCE_CONTROL_ENABLED } from "@/lib/features";
import { useEntitlements } from "@/hooks/useEntitlements";
import { WebSocketProvider } from "@/components/WebSocketProvider";

// fetch project metadata including role, name, mode, owner plan, and a
// boolean for whether the owner has spendable credits. Mode + owner_plan
// + owner_has_credits flow into editorStore so useEntitlements can resolve
// the (role × mode × owner billing) capability matrix without an extra
// request. The has-credits flag matters for pre-migration coupon-holders
// whose plan is "free" but credits_limit > 0 — they're still a valid AI
// biller and shouldn't see the UI as locked.
async function fetchProjectMeta(projectId: string): Promise<{
  role: "owner" | "editor" | "commenter" | "viewer";
  name: string;
  source: string | null;
  kind: string | null;
  ownerPlan: string | null;
  ownerHasCredits: boolean;
}> {
  const token = typeof window !== "undefined" ? localStorage.getItem("academic_os_token") : null;
  const fallback = { role: "viewer" as const, name: "", source: null, kind: null, ownerPlan: null, ownerHasCredits: false };
  if (!token) return fallback;
  const res = await fetch(
    `${process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000"}/api/projects/${projectId}`,
    { headers: { Authorization: `Bearer ${token}` } }
  );
  if (!res.ok) return fallback;
  const data = await res.json();
  return {
    role: data.project?.role || "owner",
    name: data.project?.name || data.project?.title || "",
    source: data.project?.source ?? null,
    // Projects created before the ppt feature have no kind — they're papers.
    kind: data.project?.kind ?? "paper",
    ownerPlan: data.project?.owner_plan ?? null,
    ownerHasCredits: Boolean(data.project?.owner_has_credits),
  };
}

export default function EditorPage() {
  const params = useParams();
  const searchParams = useSearchParams();
  const router = useRouter();
  const projectId = params.projectId as string;
  const {
    sidebarOpen,
    currentProjectId,
    setCurrentProjectId,
    myRole,
    setMyRole,
    setCurrentProjectName,
    setCurrentProjectMeta,
    currentProjectSource,
    leftTab,
    setLeftTab,
    setSidebarOpen,
    comments,
    isDirty,
    appMode,
    setAppMode,
    setReviewProjectId,
    setReviewPhase,
    token,
    user,
  } = useEditorStore();
  // Collections (Research mode + Paper Index) are editor+ only.
  const { canUseCollections } = useEntitlements();

  const [sidebarWidth, setSidebarWidth] = useState(248);
  const sidebarResizing = useRef(false);

  // Onboarding gate: HeroAuthCard on "/" handles the inline completion step.
  useEffect(() => {
    if (user && user.onboarding_completed === false) router.push("/");
  }, [user, router]);

  // Credit gate: redirect to /settings if no coupon redeemed
  useEffect(() => {
    if (!token) return;
    fetchUsage().then((u) => {
      if (!u.has_credits && !u.is_unlimited) router.push("/settings");
    }).catch(() => {});
  }, [token, router]);

  // Set the current project when page loads
  useEffect(() => {
    if (currentProjectId !== projectId) {
      setCurrentProjectId(projectId);
    }
  }, [projectId, currentProjectId, setCurrentProjectId]);

  // Load role, name, mode, owner plan, and owner credit-flag on mount. These
  // feed useEntitlements so AI / compile / comment affordances reflect the
  // correct (role × mode × owner billing) gate without an extra round-trip.
  // owner_has_credits matters for pre-migration coupon-holders whose plan
  // is "free" but credits_limit > 0 — they're still a valid AI biller.
  useEffect(() => {
    // Clear the role first so `myRole === null` reliably means "loading for THIS
    // project" — avoids both a first-paint flash and a stale prior-project role
    // leaking across SPA navigation (role-gated UI keys off this).
    setMyRole(null);
    fetchProjectMeta(projectId).then(({ role, name, source, kind, ownerPlan, ownerHasCredits }) => {
      setMyRole(role);
      if (name) setCurrentProjectName(name);
      setCurrentProjectMeta(source, ownerPlan, ownerHasCredits, kind);
    });
  }, [projectId, setMyRole, setCurrentProjectName, setCurrentProjectMeta]);

  // Sync appMode. The URL `?mode=` param wins (so deep-links + the dashboard's
  // owned-project links work). When the URL has no mode param, fall back to
  // the project's own `source` from the backend — this fixes the case where
  // a shared research/review project is opened via a link that doesn't carry
  // `?mode=`, which would otherwise default to writing and render the wrong
  // UI (and call writing-only endpoints like /draft and /files/main.tex,
  // producing 403s for the invitee).
  //
  // The Zustand store persists across SPA navigation, so without resetting
  // we'd also leak the previous project's mode into the next one opened.
  useEffect(() => {
    const mode = searchParams.get("mode");
    if (mode === "review") {
      setAppMode("review");
      // Scope review mode to this project so ReviewSetup skips the redundant
      // project picker. `start=1` (set by the dashboard upload flow) lands the
      // user straight on setup instead of the empty history list.
      setReviewProjectId(projectId);
      if (searchParams.get("start") === "1") setReviewPhase("setup");
    }
    else if (mode === "research") setAppMode("research");
    else if (mode === "writing") setAppMode("writing");
    else if (currentProjectSource === "review") setAppMode("review");
    else if (currentProjectSource === "research") setAppMode("research");
    else if (currentProjectSource === "writing") setAppMode("writing");
    // else: source not loaded yet — wait for fetchProjectMeta to populate it
    // and the effect to re-fire. We deliberately don't default to "writing"
    // before the project metadata arrives.
  }, [searchParams, setAppMode, currentProjectSource, projectId, setReviewProjectId, setReviewPhase]);

  // Show loader until store is synced with URL param
  if (currentProjectId !== projectId) {
    return (
      <div className="h-screen flex items-center justify-center" style={{ backgroundColor: "var(--bg)" }}>
        <div className="flex flex-col items-center gap-3 animate-fadeIn">
          <Loader2 size={32} className="animate-spin" style={{ color: "var(--accent)" }} />
          <p className="text-sm" style={{ color: "var(--ink-3)" }}>Loading project...</p>
        </div>
      </div>
    );
  }

  // Research mode: own clean layout — no sidebar, no writing/review tabs.
  // Collections are editor+ only, so commenters/viewers get a locked notice
  // instead of the research workspace (mirrors the backend 403 on research endpoints).
  // One WebSocketProvider wraps BOTH branches so the socket survives mode
  // switches (the ternary swaps children; the provider stays mounted). It sits
  // just above the editor tree — below the project-id gate — so its connect
  // effect runs AFTER the collab providers register (React runs child effects
  // before parent effects), which is what makes onopen see the providers and
  // sync immediately instead of racing them.
  return (
    <WebSocketProvider>
      {appMode === "research" ? (
      <div className="h-screen flex flex-col">
        <Toolbar />
        <div className="flex-1 flex overflow-hidden">
          {canUseCollections ? (
            <ResearchModeWrapper projectId={projectId} />
          ) : myRole === null ? (
            // Role not resolved yet — show a spinner instead of flashing the
            // "editors only" notice before we know the caller's actual role.
            <div className="flex-1 flex items-center justify-center">
              <Loader2 size={28} className="animate-spin" style={{ color: "var(--accent)" }} />
            </div>
          ) : (
            <div className="flex-1 flex flex-col items-center justify-center gap-3 text-center" style={{ padding: 24 }}>
              <BookMarked size={28} style={{ color: "var(--ink-4)" }} />
              <p className="text-sm" style={{ color: "var(--ink-2)", maxWidth: 360 }}>
                Research collections are available to editors only. Ask the project owner for editor access to view this collection.
              </p>
            </div>
          )}
        </div>
      </div>
      ) : (
    <div className="h-screen flex flex-col">
      <Toolbar />

      <div className="flex-1 flex overflow-hidden">
        {/* ActivityBar + tabbed sidebar */}
        <aside
          style={{
            display: "flex",
            borderRight: "1px solid var(--rule)",
            background: "var(--bg-2)",
            overflow: "hidden",
            minWidth: 0,
            flexShrink: 0,
          }}
        >
          <ActivityBar
            tab={leftTab}
            setTab={setLeftTab}
            sidebarOpen={sidebarOpen}
            setSidebarOpen={setSidebarOpen}
            unreadComments={comments.filter((c) => !c.resolved).length}
            uncommittedCount={isDirty ? 1 : 0}
            appMode={appMode}
          />
          {sidebarOpen && (
            <div style={{ display: "flex", width: sidebarWidth }}>
              <div
                style={{
                  flex: 1,
                  borderLeft: "1px solid var(--rule)",
                  display: "flex",
                  flexDirection: "column",
                  overflow: "hidden",
                  minWidth: 0,
                }}
              >
                {/* Writing mode panels */}
                {appMode !== "review" && leftTab === "files"    && <FileSidebar />}
                {appMode !== "review" && leftTab === "comments" && <CommentsPanel projectId={projectId} />}
                {appMode !== "review" && leftTab === "outline"  && <OutlinePanel />}
                {SOURCE_CONTROL_ENABLED && appMode !== "review" && leftTab === "source"   && <SourceControlPanel projectId={projectId} />}
                {SOURCE_CONTROL_ENABLED && appMode !== "review" && leftTab === "history"  && <HistoryPanel projectId={projectId} />}
                {appMode !== "review" && leftTab === "papers"   && canUseCollections && <WritingPaperIndexPanel projectId={projectId} />}
                {/* Review mode panels */}
                {appMode === "review" && leftTab === "review-agents"     && <ReviewAgentsPanel />}
                {appMode === "review" && leftTab === "review-findings"   && <ReviewFindingsPanel />}
                {appMode === "review" && leftTab === "review-benchmarks" && <ReviewBenchmarksPanel />}
              </div>
              {/* Resize handle */}
              <div
                style={{ width: 4, cursor: "col-resize", flexShrink: 0, background: "transparent" }}
                onMouseEnter={e => { e.currentTarget.style.background = "color-mix(in oklab, var(--accent) 30%, transparent)"; }}
                onMouseLeave={e => { if (!sidebarResizing.current) e.currentTarget.style.background = "transparent"; }}
                onMouseDown={e => {
                  e.preventDefault();
                  sidebarResizing.current = true;
                  const startX = e.clientX;
                  const startW = sidebarWidth;
                  const onMove = (ev: MouseEvent) => setSidebarWidth(Math.max(180, Math.min(500, startW + (ev.clientX - startX))));
                  const onUp = () => { sidebarResizing.current = false; document.removeEventListener("mousemove", onMove); document.removeEventListener("mouseup", onUp); };
                  document.addEventListener("mousemove", onMove);
                  document.addEventListener("mouseup", onUp);
                }}
              />
            </div>
          )}
        </aside>

        {appMode === "review" ? (
          /* Review layout: ReviewModeWrapper + ReviewChat */
          <div style={{ flex: 1, display: "flex", overflow: "hidden" }}>
            <ReviewModeWrapper projectId={projectId} />
            <div style={{ borderLeft: "1px solid var(--rule)", flexShrink: 0, display: "flex", flexDirection: "column", overflow: "hidden" }}>
              <ReviewChat />
            </div>
          </div>
        ) : (
          /* Writing layout: Editor + PDF + Chat */
          <div className="flex-1 flex flex-col overflow-hidden">
            <PullBanner projectId={projectId} />
            <div className="flex-1 overflow-hidden">
              <Group orientation="horizontal">
                <Panel defaultSize={35} minSize={20}>
                  <EditorPanel />
                </Panel>

                <Separator
                  className="w-1 transition-colors hover:bg-[var(--accent)]"
                  style={{ backgroundColor: "var(--rule)" }}
                />

                <Panel defaultSize={35} minSize={20}>
                  <PdfPreviewPanel />
                </Panel>

                <Separator
                  className="w-1 transition-colors hover:bg-[var(--accent)]"
                  style={{ backgroundColor: "var(--rule)" }}
                />

                <Panel defaultSize={30} minSize={20}>
                  <ChatPanel />
                </Panel>
              </Group>
            </div>
          </div>
        )}
      </div>

      <StatusBar />
    </div>
      )}
    </WebSocketProvider>
  );
}
