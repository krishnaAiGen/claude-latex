"use client";

import { useState, useCallback, useRef, useEffect } from "react";
import { useRouter } from "next/navigation";
import { CODE_MODE_ENABLED } from "@/lib/features";
import {
  Plus, Trash2, Loader2, X, Search, LogOut, Sun, Moon,
  BookOpen, PenLine, MessageSquare, Settings, ChevronDown, Clock, Check, Upload, Sparkles, FileText, PlayCircle, Headset, Pencil, Presentation, Users, Terminal,
} from "lucide-react";
import { useEditorStore } from "@/store/editorStore";
import { useEntitlements } from "@/hooks/useEntitlements";
import { createProject, deleteProject, updateProject, uploadForReview, fetchUsage, fetchDashboardStats } from "@/lib/api";
import { startSandbox } from "@/lib/codeApi";
import { useProjects, useReviewProjects } from "@/lib/hooks/useApi";
import type { Project, ReviewProject } from "@/lib/types";
import Tour from "@/components/tour/Tour";
import { LOCAL_MODE } from "@/lib/env";
import TutorialVideoModal from "@/components/TutorialVideoModal";
import SupportModal from "@/components/SupportModal";
import CommunityModal from "@/components/CommunityButtons";
import { COMMUNITY_PROMPT_KEY } from "@/lib/community";

// ─── Constants ────────────────────────────────────────────────────────────────

type DashMode = "writing" | "research" | "review" | "code";
// What a writing project produces. A deck is still a writing project — same
// editor, same compile — so this is orthogonal to DashMode.
type ProjectKind = "paper" | "ppt";

const MODE_META = {
  writing: { label: "Writing", noun: "project", accent: "var(--accent)", blurb: "LaTeX drafts, preprints, slide decks, and working manuscripts." },
  research: { label: "Research", noun: "collection", accent: "var(--accent-2)", blurb: "Reading lists, literature reviews, and annotated libraries." },
  review: { label: "Review", noun: "venue", accent: "var(--accent-3)", blurb: "Assigned conferences, journals, and rebuttal rounds." },
  code: { label: "Code", noun: "workspace", accent: "var(--accent-2)", blurb: "Sandboxed repositories an agent can read, run, and edit." },
} as const;

// Stats are fetched dynamically — see useDashboardStats in the component

const BAR_COLORS = ["var(--accent)", "var(--accent-2)", "var(--accent-3)"];
const GLYPHS = ["∫", "Σ", "∇"];

const HERO_TEXT: Record<DashMode, { pre: string; em: string; post: string }> = {
  writing: { pre: "Back to the ", em: "manuscript", post: ", " },
  research: { pre: "What are you ", em: "reading", post: " today?" },
  review: { pre: "Your ", em: "review queue", post: " awaits." },
  code: { pre: "What are we ", em: "building", post: " today?" },
};


// Last-activity label for a project card. Lists are ordered by `updated_at`, so
// showing the creation date instead (as these cards used to) made the ordering
// look arbitrary — a project edited today sat above one "created" more recently.
// Recent work reads as "2h ago"; anything older falls back to a plain date.
function lastActive(iso: string | undefined): string {
  if (!iso) return "";
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return "";
  const mins = Math.floor((Date.now() - then) / 60000);
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins}m ago`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `${hrs}h ago`;
  const days = Math.floor(hrs / 24);
  if (days < 7) return `${days}d ago`;
  return new Date(iso).toLocaleDateString("en-US", { month: "short", day: "numeric" });
}

const CREATE_PLACEHOLDER: Record<DashMode, string> = {
  writing: "Title of your paper\u2026",
  research: "Name your collection\u2026",
  review: "Venue or assignment\u2026",
  code: "Name your workspace\u2026",
};

// Writing mode's placeholder depends on which kind the user picked from the
// New project menu; the other two modes have no kind.
const KIND_PLACEHOLDER: Record<ProjectKind, string> = {
  paper: "Title of your paper\u2026",
  ppt: "Title of your presentation\u2026",
};

const KIND_META: Record<ProjectKind, { label: string; Icon: React.ElementType; blurb: string }> = {
  paper: { label: "Paper", Icon: FileText, blurb: "An article-class LaTeX manuscript" },
  ppt: { label: "PPT", Icon: Presentation, blurb: "A beamer slide deck, written in LaTeX" },
};

// Eyebrow label on a project card/row. Writing projects show what they PRODUCE
// (Paper vs PPT) rather than the tab they live in \u2014 the tab is already visible
// above the list, the kind isn't. Projects created before the ppt feature have
// no `kind` and are papers.
function projectLabel(p: Project): string {
  if (p.source === "research") return "Research";
  if (p.source === "review") return "Review";
  return p.kind === "ppt" ? "PPT" : "Paper";
}

// Keep long titles inside their card: clamp to two lines with an ellipsis and
// break otherwise-unbreakable strings so a long name never escapes the box.
const TITLE_CLAMP = {
  display: "-webkit-box",
  WebkitLineClamp: 2,
  WebkitBoxOrient: "vertical",
  overflow: "hidden",
  overflowWrap: "anywhere",
} as const;

// ─── Inline rename field ────────────────────────────────────────────────────────
// A rounded text input flanked by circular save / cancel controls. Shared by the
// grid card and the list row so the rename UX is identical in both views. Enter
// saves, Escape cancels; the spinner shows while the rename is in flight.
function RenameField({
  initial, fontSize = 22, onSubmit, onCancel,
}: {
  initial: string; fontSize?: number;
  onSubmit: (name: string) => void | Promise<void>; onCancel: () => void;
}) {
  const [name, setName] = useState(initial);
  const [saving, setSaving] = useState(false);

  const submit = async () => {
    const next = name.trim();
    if (!next || next === initial) { onCancel(); return; }
    setSaving(true);
    try { await onSubmit(next); }
    catch { /* parent surfaces the error toast; keep the field open to retry */ }
    finally { setSaving(false); }
  };

  return (
    <div style={{ display: "flex", alignItems: "center", gap: 6 }} onClick={e => e.stopPropagation()}>
      <input
        autoFocus
        value={name}
        onChange={e => setName(e.target.value)}
        onKeyDown={e => {
          if (e.key === "Enter") submit();
          if (e.key === "Escape") onCancel();
        }}
        disabled={saving}
        style={{
          flex: 1, minWidth: 0,
          fontFamily: "var(--font-serif)", fontSize, lineHeight: 1.15, letterSpacing: "-0.01em",
          color: "var(--ink)", background: "var(--paper)",
          border: "1.5px solid var(--accent)", borderRadius: 12,
          padding: "2px 12px", outline: "none",
        }}
      />
      <button
        type="button"
        className="btn ghost icon sm"
        style={{ borderRadius: "50%", color: "var(--ok)", flexShrink: 0 }}
        title="Save"
        onClick={submit}
        disabled={saving}
      >
        {saving ? <Loader2 size={13} className="animate-spin" /> : <Check size={13} />}
      </button>
      <button
        type="button"
        className="btn ghost icon sm"
        style={{ borderRadius: "50%", color: "var(--ink-3)", flexShrink: 0 }}
        title="Cancel"
        onClick={onCancel}
        disabled={saving}
      >
        <X size={13} />
      </button>
    </div>
  );
}

// ─── Writing Project Card ──────────────────────────────────────────────────────

function WritingCard({
  project, index, onOpen, onDelete, onRename, deleting,
}: {
  project: Project; index: number;
  onOpen: () => void; onDelete: () => void; onRename?: (name: string) => void | Promise<void>; deleting: boolean;
}) {
  const [confirming, setConfirming] = useState(false);
  const [renaming, setRenaming] = useState(false);
  const glyph = GLYPHS[index % 3];
  const color = BAR_COLORS[index % 3];
  // Fake writing stats derived from project (real stats need backend support)
  const pages = 10 + (index * 4 % 20);
  const words = 1000 + (index * 1230 % 7000);
  const eqns = 5 + (index * 7 % 40);
  const pct = 22 + (index * 17 % 79);

  return (
    <div
      className="card rise"
      style={{
        padding: 18, cursor: "pointer", position: "relative", overflow: "hidden",
        animationDelay: `${index * 40}ms`,
      }}
      onClick={onOpen}
      onMouseEnter={e => {
        e.currentTarget.style.borderColor = "color-mix(in oklab, var(--ink) 25%, var(--rule))";
        e.currentTarget.style.boxShadow = "var(--shadow-2)";
      }}
      onMouseLeave={e => {
        e.currentTarget.style.borderColor = "var(--rule)";
        e.currentTarget.style.boxShadow = "var(--shadow-1)";
      }}
    >
      {/* Decorative glyph watermark */}
      <div style={{
        position: "absolute", right: -20, top: -10,
        fontFamily: "var(--font-serif)", fontSize: 110,
        color: `color-mix(in oklab, ${color} 14%, transparent)`,
        lineHeight: 1, userSelect: "none", pointerEvents: "none",
      }}>
        {glyph}
      </div>

      {/* Mode label. Used to read "Writing" unconditionally — so a research
          or review project shown via this same card (e.g. under "Shared with
          me") was mis-labeled. Pick the label from project.source so the same
          card body adapts across tabs. */}
      <div style={{ fontSize: 11, color: "var(--ink-3)", fontFamily: "var(--font-mono)", letterSpacing: ".06em", textTransform: "uppercase" }}>
        {projectLabel(project)}
      </div>
      {onRename && renaming ? (
        <div style={{ margin: "6px 0 4px" }}>
          <RenameField
            initial={project.name}
            onCancel={() => setRenaming(false)}
            onSubmit={async (name) => { await onRename(name); setRenaming(false); }}
          />
        </div>
      ) : (
        <h3 style={{ fontFamily: "var(--font-serif)", fontSize: 22, lineHeight: 1.15, margin: "6px 0 4px", letterSpacing: "-0.01em", color: "var(--ink)", WebkitTextStroke: "0.3px", ...TITLE_CLAMP }}>
          {project.name}
        </h3>
      )}

      {/* Metrics — only meaningful for writing-mode projects. Research and
          review have different success measures; hide the writing stats
          rather than render misleading numbers. */}
      {(!project.source || project.source === "writing") && (
        <div style={{ fontSize: 12, color: "var(--ink-4)", display: "flex", gap: 8, fontFamily: "var(--font-mono)" }}>
          <span>{pages}p</span><span>·</span>
          <span>{words.toLocaleString()} words</span><span>·</span>
          <span>{eqns} eqns</span>
        </div>
      )}

      {/* Progress bar — same gating as metrics: "Draft progress" only makes
          sense for writing projects. */}
      {(!project.source || project.source === "writing") && (
        <div style={{ marginTop: 14 }}>
          <div style={{ display: "flex", justifyContent: "space-between", fontSize: 11, color: "var(--ink-3)", marginBottom: 5 }}>
            <span>Draft progress</span><span>{pct}%</span>
          </div>
          <div style={{ height: 4, background: "var(--bg-2)", borderRadius: 4, overflow: "hidden" }}>
            <div style={{ height: "100%", width: `${pct}%`, background: `linear-gradient(90deg, ${color}, var(--accent-2))`, borderRadius: 4, transition: "width .4s" }} />
          </div>
        </div>
      )}

      {/* Bottom row */}
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginTop: 14, paddingTop: 12, borderTop: "1px dashed var(--rule)" }}>
        <div style={{ fontSize: 12, color: "var(--ink-3)", display: "flex", alignItems: "center", gap: 6 }}>
          <Clock size={11} />
          <span title={`Created ${new Date(project.created_at).toLocaleDateString()}`}>
            {lastActive(project.updated_at || project.created_at)}
          </span>
        </div>
        <div style={{ display: "flex", gap: 4 }}>
          {onRename && !confirming && !renaming && (
            <button
              className="btn ghost icon sm"
              title="Rename"
              onClick={e => { e.stopPropagation(); setRenaming(true); }}
            >
              <Pencil size={12} />
            </button>
          )}
          {confirming ? (
            <>
              <button
                className="btn sm"
                style={{ background: "var(--err)", borderColor: "var(--err)", color: "white", gap: 4, fontSize: 11 }}
                onClick={e => { e.stopPropagation(); onDelete(); }}
                disabled={deleting}
              >
                {deleting ? <Loader2 size={12} className="animate-spin" /> : <Trash2 size={12} />}
                {deleting ? "Deleting…" : "Confirm"}
              </button>
              <button
                className="btn ghost sm"
                style={{ fontSize: 11 }}
                onClick={e => { e.stopPropagation(); setConfirming(false); }}
                disabled={deleting}
              >
                Cancel
              </button>
            </>
          ) : (
            <button
              className="btn ghost icon sm"
              style={{ color: "var(--err)" }}
              title="Delete"
              onClick={e => { e.stopPropagation(); setConfirming(true); }}
            >
              <Trash2 size={12} />
            </button>
          )}
          <button
            className="btn sm"
            onClick={e => { e.stopPropagation(); onOpen(); }}
            style={{ gap: 4 }}
          >
            Open <span style={{ fontSize: 13 }}>→</span>
          </button>
        </div>
      </div>
    </div>
  );
}

// ─── Writing Project Row (list view) ──────────────────────────────────────────

function WritingRow({
  project, index, onOpen, onDelete, onRename, deleting,
}: {
  project: Project; index: number;
  onOpen: () => void; onDelete: () => void; onRename?: (name: string) => void | Promise<void>; deleting: boolean;
}) {
  const [confirming, setConfirming] = useState(false);
  const [renaming, setRenaming] = useState(false);
  const color = BAR_COLORS[index % 3];
  const pages = 10 + (index * 4 % 20);
  const words = 1000 + (index * 1230 % 7000);
  const pct = 22 + (index * 17 % 79);

  return (
    <div
      className="rise"
      style={{
        display: "grid", gridTemplateColumns: "2fr 1fr 1fr auto",
        gap: 16, alignItems: "center", padding: "14px 18px",
        borderBottom: "1px solid var(--rule)", cursor: "pointer",
        animationDelay: `${index * 30}ms`,
        transition: "background .12s",
      }}
      onClick={onOpen}
      onMouseEnter={e => { e.currentTarget.style.background = "color-mix(in oklab, var(--ink) 2%, transparent)"; }}
      onMouseLeave={e => { e.currentTarget.style.background = "transparent"; }}
    >
      <div style={{ minWidth: 0 }}>
        <div style={{ fontSize: 11, color: "var(--ink-3)", fontFamily: "var(--font-mono)", letterSpacing: ".06em", textTransform: "uppercase" }}>{projectLabel(project)}</div>
        {onRename && renaming ? (
          <RenameField
            initial={project.name}
            onCancel={() => setRenaming(false)}
            onSubmit={async (name) => { await onRename(name); setRenaming(false); }}
          />
        ) : (
          <div style={{ fontFamily: "var(--font-serif)", fontSize: 22, lineHeight: 1.15, letterSpacing: "-0.01em", color: "var(--ink)", WebkitTextStroke: "0.3px", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{project.name}</div>
        )}
      </div>
      <div style={{ fontSize: 13, color: "var(--ink-3)", fontFamily: "var(--font-mono)" }}>{pages}p · {words.toLocaleString()} w</div>
      <div>
        <div style={{ fontSize: 11, color: "var(--ink-3)", marginBottom: 3 }}>{pct}% drafted</div>
        <div style={{ height: 3, background: "var(--bg-2)", borderRadius: 3 }}>
          <div style={{ height: "100%", width: `${pct}%`, background: `linear-gradient(90deg, ${color}, var(--accent-2))`, borderRadius: 3 }} />
        </div>
      </div>
      <div style={{ display: "flex", gap: 4 }}>
        {onRename && !confirming && !renaming && (
          <button
            className="btn ghost icon sm"
            title="Rename"
            onClick={e => { e.stopPropagation(); setRenaming(true); }}
          >
            <Pencil size={12} />
          </button>
        )}
        {confirming ? (
          <>
            <button
              className="btn sm"
              style={{ background: "var(--err)", borderColor: "var(--err)", color: "white", gap: 4, fontSize: 11 }}
              onClick={e => { e.stopPropagation(); onDelete(); }}
              disabled={deleting}
            >
              {deleting ? <Loader2 size={12} className="animate-spin" /> : <Trash2 size={12} />}
              {deleting ? "Deleting…" : "Confirm"}
            </button>
            <button className="btn ghost sm" style={{ fontSize: 11 }} disabled={deleting} onClick={e => { e.stopPropagation(); setConfirming(false); }}>
              Cancel
            </button>
          </>
        ) : (
          <button
            className="btn ghost icon sm"
            style={{ color: "var(--err)" }}
            onClick={e => { e.stopPropagation(); setConfirming(true); }}
          >
            <Trash2 size={12} />
          </button>
        )}
        <button className="btn sm" onClick={e => { e.stopPropagation(); onOpen(); }}>
          Open <span style={{ fontSize: 13 }}>→</span>
        </button>
      </div>
    </div>
  );
}

// ─── Dashboard Page ────────────────────────────────────────────────────────────

export default function DashboardPage() {
  const router = useRouter();
  const { user, logout, theme, toggleTheme, token } = useEditorStore();
  // Plan limits for the "New Project" button. Free: 4, Plus: 10 (total owned
  // across all modes). Pro/Unlimited: no cap. Backend enforces all of these;
  // the dashboard surfaces the limit visually so users don't get a 403 surprise.
  const { plan } = useEntitlements();
  const projectCaps: Record<string, number | null> = {
    free: 4,
    plus: 10,
    pro: null,
    unlimited: null,
  };
  const projectCap = projectCaps[plan] ?? null;

  // Onboarding gate: bounce to landing so HeroAuthCard's inline completion step
  // can finish the user's profile. The /onboarding page has been removed.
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

  // First-run product tour: server flag is the source of truth; localStorage is
  // a same-browser suppressor so we don't flash the tour while the post-dismiss
  // /auth/tour-seen response is in flight.
  const [tourDismissed, setTourDismissed] = useState(false);
  // Tutorial video modal — toggled from the header button and the tour's last step.
  const [tutorialOpen, setTutorialOpen] = useState(false);
  const [supportOpen, setSupportOpen] = useState(false);

  // Community group invite. Two ways in: the header button (any time), and a
  // one-time prompt for a newly registered user — shown BEFORE the product tour
  // so the first thing a new signup sees is the invitation to join the group,
  // not a walkthrough they'll click past. Suppressed by localStorage once
  // dismissed; there's no server flag for it, so it can reappear in a new browser.
  const [communityOpen, setCommunityOpen] = useState(false);
  const [communityPromptDismissed, setCommunityPromptDismissed] = useState(false);
  const communityPrompt =
    !!user &&
    user.onboarding_completed === true &&
    user.has_seen_tour === false &&
    !communityPromptDismissed &&
    (typeof window === "undefined" || localStorage.getItem(COMMUNITY_PROMPT_KEY) !== "1");

  const closeCommunity = useCallback(() => {
    setCommunityOpen(false);
    // Only the auto-prompt burns the one-time flag; opening it from the header
    // button later must not suppress a prompt the user hasn't seen yet.
    if (communityPrompt) {
      try {
        localStorage.setItem(COMMUNITY_PROMPT_KEY, "1");
      } catch {
        // Storage disabled — the prompt reappears next load. Harmless.
      }
      setCommunityPromptDismissed(true);
    }
  }, [communityPrompt]);

  const showTour =
    !!user &&
    user.onboarding_completed === true &&
    user.has_seen_tour === false &&
    !tourDismissed &&
    // Hold the tour until the community prompt is out of the way — two modals
    // stacked on first load is a mess.
    !communityPrompt &&
    (typeof window === "undefined" || localStorage.getItem("tour_seen_v1") !== "1");

  const [activeMode, setActiveMode] = useState<DashMode>(() => {
    if (typeof window !== "undefined") {
      const saved = sessionStorage.getItem("dash_tab");
      if (saved === "research" || saved === "writing" || saved === "review") return saved;
    }
    return "research";
  });
  const [view, setView] = useState<"grid" | "list">("grid");
  const [filter, setFilter] = useState("");
  const [creating, setCreating] = useState(false);

  // Dashboard stats
  const [dashStats, setDashStats] = useState<{
    research: { papers: number; conversations: number; notes: number };
    writing: { words: number; conversations: number };
    review: { reviewed: number };
  } | null>(null);

  useEffect(() => {
    fetchDashboardStats().then(setDashStats).catch(() => {});
  }, []);
  const [newName, setNewName] = useState("");
  // Which kind the New project menu selected. Only read in writing mode.
  const [newKind, setNewKind] = useState<ProjectKind>("paper");
  const [kindMenuOpen, setKindMenuOpen] = useState(false);
  const kindMenuRef = useRef<HTMLDivElement>(null);
  const { data: projData, isLoading: projLoading } = useProjects();
  const { data: revProjData, isLoading: revProjLoading } = useReviewProjects();
  const projects: Project[] = projData?.projects ?? [];
  const sharedProjects: Project[] = projData?.shared_projects ?? [];
  const reviewProjects: ReviewProject[] = revProjData ?? [];
  // Writing & research tabs only render the owned/shared projects list; the
  // review tab additionally renders the separately-fetched review-projects list.
  // Gating each mode on just what it shows means the writing tab no longer waits
  // on the slower /api/review-projects request before it can paint.
  const writingLoading = projLoading;
  const reviewLoading = projLoading || revProjLoading;

  const [userMenuOpen, setUserMenuOpen] = useState(false);
  const userMenuRef = useRef<HTMLDivElement>(null);

  // Close user menu on outside click
  useEffect(() => {
    const handler = (e: MouseEvent) => {
      if (userMenuRef.current && !userMenuRef.current.contains(e.target as Node)) setUserMenuOpen(false);
    };
    document.addEventListener("mousedown", handler);
    return () => document.removeEventListener("mousedown", handler);
  }, []);

  // Close the New project kind menu on outside click
  useEffect(() => {
    const handler = (e: MouseEvent) => {
      if (kindMenuRef.current && !kindMenuRef.current.contains(e.target as Node)) setKindMenuOpen(false);
    };
    document.addEventListener("mousedown", handler);
    return () => document.removeEventListener("mousedown", handler);
  }, []);

  const [creatingLoading, setCreatingLoading] = useState(false);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [confirmingReviewDeleteId, setConfirmingReviewDeleteId] = useState<string | null>(null);
  const [toast, setToast] = useState<string | null>(null);
  const [pickerProjectId, setPickerProjectId] = useState<string>("");
  const [uploading, setUploading] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);

  // Pre-warm code sandboxes on hover intent: the container starts booting
  // while the user is still deciding/navigating, so /code/<id> opens against
  // a warm sandbox instead of paying the cold start behind a spinner. The
  // start endpoint is idempotent; the dwell timer keeps a scroll across the
  // grid from starting containers; once per project per page load.
  const prewarmedSandboxes = useRef<Set<string>>(new Set());
  const prewarmTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const prewarmSandbox = useCallback((id: string) => {
    if (prewarmedSandboxes.current.has(id)) return;
    prewarmedSandboxes.current.add(id);
    startSandbox(id).catch(() => prewarmedSandboxes.current.delete(id));
  }, []);

  const showToast = (msg: string) => {
    setToast(msg);
    setTimeout(() => setToast(null), 2500);
  };

  const handleCreate = useCallback(async () => {
    const name = newName.trim();
    if (!name) return;
    setCreatingLoading(true);
    try {
      // `kind` is only meaningful for writing projects — the backend ignores it
      // otherwise and stores "paper".
      await createProject(
        name,
        undefined,
        activeMode === "research" ? "research"
          : activeMode === "code" ? "code" : "writing",
        activeMode === "writing" ? newKind : undefined,
      );
      setNewName(""); setCreating(false);
      showToast(`${newKind === "ppt" && activeMode === "writing" ? "Deck" : "Project"} "${name}" created`);
    } catch (e) {
      const err = e as Error & { status?: number };
      // 403 = project cap hit (Free: 4, Plus: 10). Surface the backend message.
      showToast(err.status === 403 ? "You've hit your max projects — upgrade to add more." : "Failed to create");
    }
    finally { setCreatingLoading(false); }
  }, [newName, activeMode, newKind]);

  const handleDelete = useCallback(async (id: string, name: string) => {
    setDeletingId(id);
    try {
      await deleteProject(id);
      showToast(`"${name}" deleted`);
    } catch { showToast("Failed to delete"); }
    finally { setDeletingId(null); }
  }, []);

  // Rename a project. Rethrow on failure so the inline editor stays open for a
  // retry (the card closes itself only after the await resolves).
  const handleRename = useCallback(async (id: string, name: string) => {
    try {
      await updateProject(id, name);
      showToast(`Renamed to "${name}"`);
    } catch (e) {
      const err = e as Error & { status?: number };
      showToast(err.status === 403 ? "You can only rename your own projects." : "Failed to rename");
      throw e;
    }
  }, []);

  const handleFileUpload = useCallback(async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setUploading(true);
    try {
      const { project_id } = await uploadForReview(file);
      showToast(`"${file.name}" uploaded — starting review`);
      setCreating(false);
      router.push(`/editor/${project_id}?mode=review&start=1`);
    } catch (err) {
      showToast(err instanceof Error ? err.message : "Upload failed");
    } finally {
      setUploading(false);
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  }, [router]);

  const meta = MODE_META[activeMode];
  const hero = HERO_TEXT[activeMode];

  const dash = dashStats;
  const fmt = (n: number) => n.toLocaleString();
  const statsCards: [string, string, string][] = activeMode === "research"
    ? [
        ["Papers", dash ? fmt(dash.research.papers) : "—", "indexed"],
        ["Conversations", dash ? fmt(dash.research.conversations) : "—", "total"],
        ["Notes", dash ? fmt(dash.research.notes) : "—", "written"],
      ]
    : activeMode === "writing"
    ? [
        ["Words", dash ? fmt(dash.writing.words) : "—", "across projects"],
        ["Conversations", dash ? fmt(dash.writing.conversations) : "—", "total"],
      ]
    : [
        ["Reviewed", dash ? fmt(dash.review.reviewed) : "—", "by agent"],
      ];

  // Writing shows writing projects, Research shows research collections, Review shows review projects + writing projects
  const researchProjects = projects.filter(p => p.source === "research");
  const codeProjects = projects.filter(p => p.source === "code");
  const rawList = activeMode === "writing"
    ? projects.filter(p => !p.source || p.source === "writing")
    : activeMode === "research"
    ? researchProjects
    : activeMode === "code"
    ? codeProjects
    : [];
  const visible = rawList.filter(p => p.name.toLowerCase().includes(filter.toLowerCase()));
  const visibleReviewProjects = reviewProjects.filter((rp: ReviewProject) =>
    rp.name.toLowerCase().includes(filter.toLowerCase()) ||
    (rp.latest_venue || "").toLowerCase().includes(filter.toLowerCase())
  );
  const visibleWritingForReview = projects.filter(p =>
    p.name.toLowerCase().includes(filter.toLowerCase())
  );

  const tabCounts: Record<DashMode, number> = {
    writing: projects.length,
    research: researchProjects.length,
    review: reviewProjects.length + projects.length,
    code: codeProjects.length,
  };

  const userName = user?.name || user?.email?.split("@")[0] || "you";
  const userInitials = (user?.name || user?.email || "U").slice(0, 2).toUpperCase();

  const tabConfig: { id: DashMode; Icon: React.ElementType }[] = [
    { id: "research", Icon: BookOpen },
    { id: "writing", Icon: PenLine },
    { id: "review", Icon: MessageSquare },
    // Only where the backend can actually serve it — see CODE_MODE_ENABLED.
    ...(CODE_MODE_ENABLED ? [{ id: "code" as const, Icon: Terminal }] : []),
  ];

  return (
    <div className="min-h-screen paper-bg" style={{ display: "flex", flexDirection: "column", height: "100vh", overflow: "hidden" }}>

      {/* Rate us banner — shows until user submits a review */}
      {user && user.has_reviewed === false && (
        <div
          style={{
            background: "color-mix(in oklab, var(--warn) 10%, var(--bg))",
            borderBottom: "1px solid color-mix(in oklab, var(--warn) 20%, var(--rule))",
            padding: "6px 20px",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            gap: 8,
            fontSize: 12,
            color: "var(--ink-2)",
          }}
        >
          <span>Enjoying Sagitra? We&apos;d love your feedback.</span>
          <button
            onClick={() => router.push("/settings#review")}
            style={{
              background: "none",
              border: "1px solid var(--warn)",
              borderRadius: 4,
              color: "var(--warn)",
              fontSize: 11,
              fontWeight: 600,
              padding: "2px 8px",
              cursor: "pointer",
            }}
          >
            Rate us
          </button>
        </div>
      )}

      {/* ── Header ── */}
      <header style={{
        position: "sticky", top: 0, zIndex: 20,
        borderBottom: "1px solid var(--rule)",
        background: "color-mix(in oklab, var(--bg) 70%, transparent)",
        backdropFilter: "blur(10px)",
      }}>
        <div style={{ maxWidth: 1240, margin: "0 auto", padding: "0 28px", height: 56, display: "flex", alignItems: "center", gap: 16 }}>
          {/* Brand */}
          <div className="mark" style={{ flexShrink: 0 }}>
            <div className="mark-glyph" style={{ width: 24, height: 24, borderRadius: 7, fontSize: 16 }}>
              <span>S</span>
            </div>
            <span style={{ fontFamily: "var(--font-serif)", fontSize: 16, color: "var(--ink-2)" }}>
              Sagitra
            </span>
          </div>
          <div className="chip" style={{ background: "transparent", fontSize: 12 }}>Workspace · Personal</div>

          <div style={{ flex: 1 }} />

          {/* Search */}
          <div style={{ position: "relative" }}>
            <Search size={13} style={{ position: "absolute", left: 10, top: "50%", transform: "translateY(-50%)", color: "var(--ink-4)", pointerEvents: "none" }} />
            <input
              value={filter}
              onChange={e => setFilter(e.target.value)}
              placeholder={`Search ${meta.label.toLowerCase()}\u2026`}
              style={{
                width: 240, height: 32, paddingLeft: 30, paddingRight: 40,
                background: "var(--bg-2)", border: "1px solid var(--rule)",
                borderRadius: "var(--r)", color: "var(--ink)", fontSize: 13,
                fontFamily: "var(--font-ui)", outline: "none",
              }}
            />
            <span className="kbd" style={{ position: "absolute", right: 8, top: "50%", transform: "translateY(-50%)", fontSize: 10 }}>⌘K</span>
          </div>

          {!LOCAL_MODE && (
          <button
            className="btn ghost sm"
            title="Watch the tutorial video"
            data-tour-id="tutorial-button"
            onClick={() => setTutorialOpen(true)}
            style={{ gap: 5, fontSize: 12, color: "var(--ink-3)" }}
          >
            <PlayCircle size={13} /> Tutorial
          </button>
          )}

          {/* Docs */}
          <button
            className="btn ghost sm"
            title="Documentation"
            data-tour-id="docs-button"
            onClick={() => router.push("/docs")}
            style={{ gap: 5, fontSize: 12, color: "var(--ink-3)" }}
          >
            <FileText size={13} /> Docs
          </button>

          {!LOCAL_MODE && (
          <>
          {/* Community */}
          <button
            className="btn ghost sm"
            title="Join the WhatsApp or Discord group"
            onClick={() => setCommunityOpen(true)}
            style={{ gap: 5, fontSize: 12, color: "var(--ink-3)" }}
          >
            <Users size={13} /> Community
          </button>

          {/* Support */}
          <button
            className="btn ghost sm"
            title="Contact support"
            onClick={() => setSupportOpen(true)}
            style={{ gap: 5, fontSize: 12, color: "var(--ink-3)" }}
          >
            <Headset size={13} /> Support
          </button>
          </>
          )}

          {/* Theme */}
          <button onClick={toggleTheme} className="btn ghost icon" title="Toggle theme">
            {(theme === "obsidian" || theme === "dusk") ? <Sun size={14} style={{ color: "var(--warn)" }} /> : <Moon size={14} style={{ color: "var(--ink-3)" }} />}
          </button>

          {/* User menu dropdown. Locally there is no account, only settings. */}
          {LOCAL_MODE && (
            <button className="btn ghost sm" onClick={() => router.push("/settings")} style={{ gap: 5, fontSize: 12, color: "var(--ink-3)" }}>
              <Settings size={13} /> Settings
            </button>
          )}
          {user && !LOCAL_MODE && (
            <div style={{ position: "relative" }} ref={userMenuRef}>
              <button
                onClick={() => setUserMenuOpen(!userMenuOpen)}
                style={{ display: "flex", alignItems: "center", gap: 8, background: "none", border: "none", cursor: "pointer", padding: "4px 0" }}
              >
                <div style={{
                  width: 26, height: 26, borderRadius: "50%",
                  background: "conic-gradient(from 210deg, var(--accent), var(--accent-2), var(--accent-3), var(--accent))",
                  display: "grid", placeItems: "center", color: "white",
                  fontSize: 11, fontWeight: 700, flexShrink: 0,
                }}>
                  {userInitials}
                </div>
                <span style={{ fontSize: 13, fontWeight: 600, color: "var(--ink)" }}>{userName}</span>
                <ChevronDown size={13} style={{ color: "var(--ink-3)" }} />
              </button>

              {userMenuOpen && (
                <div
                  className="card animate-fadeIn"
                  style={{ position: "absolute", right: 0, top: "100%", marginTop: 4, width: 220, padding: 0, zIndex: 50 }}
                >
                  {/* User info */}
                  <div style={{ padding: "10px 14px", borderBottom: "1px solid var(--rule)" }}>
                    <div style={{ fontSize: 13, fontWeight: 600, color: "var(--ink)" }}>{userName}</div>
                    <div style={{ fontSize: 11, color: "var(--ink-3)", marginTop: 1, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                      {user.email}
                    </div>
                  </div>

                  {/* Credits section */}
                  <div style={{ borderBottom: "1px solid var(--rule)" }}>
                    <button
                      onClick={() => { setUserMenuOpen(false); router.push("/settings"); }}
                      className="w-full flex items-center gap-2 px-3 py-2 text-xs transition-colors"
                      style={{ background: "transparent", border: "none", cursor: "pointer", color: "var(--ink)" }}
                      onMouseEnter={e => e.currentTarget.style.background = "color-mix(in oklab, var(--ink) 5%, transparent)"}
                      onMouseLeave={e => e.currentTarget.style.background = "transparent"}
                    >
                      <Sparkles size={13} style={{ color: "var(--accent)" }} />
                      <span style={{ flex: 1, textAlign: "left" }}>Credits & Coupon</span>
                    </button>
                  </div>

                  {/* Actions */}
                  <div style={{ padding: 4 }}>
                    <button
                      onClick={() => { setUserMenuOpen(false); router.push("/settings"); }}
                      className="w-full flex items-center gap-2 px-3 py-2 text-xs rounded"
                      style={{ background: "transparent", border: "none", cursor: "pointer", color: "var(--ink)" }}
                      onMouseEnter={e => e.currentTarget.style.background = "color-mix(in oklab, var(--ink) 5%, transparent)"}
                      onMouseLeave={e => e.currentTarget.style.background = "transparent"}
                    >
                      <Settings size={13} style={{ color: "var(--ink-3)" }} />
                      Account Settings
                    </button>
                    <button
                      onClick={() => { setUserMenuOpen(false); logout(); router.push("/login"); }}
                      className="w-full flex items-center gap-2 px-3 py-2 text-xs rounded"
                      style={{ background: "transparent", border: "none", cursor: "pointer", color: "var(--err)" }}
                      onMouseEnter={e => e.currentTarget.style.background = "color-mix(in oklab, var(--err) 8%, transparent)"}
                      onMouseLeave={e => e.currentTarget.style.background = "transparent"}
                    >
                      <LogOut size={13} />
                      Sign Out
                    </button>
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      </header>

      {/* ── Tab bar ── */}
      <nav style={{ borderBottom: "1px solid var(--rule)", background: "var(--bg)", position: "sticky", top: 56, zIndex: 10 }}>
        <div style={{ maxWidth: 1240, margin: "0 auto", padding: "0 28px", display: "flex", alignItems: "stretch" }}>
          {tabConfig.map(({ id, Icon }) => {
            const m = MODE_META[id];
            const active = activeMode === id;
            return (
              <button
                key={id}
                data-tour-id={`${id}-tab`}
                onClick={() => { setActiveMode(id); sessionStorage.setItem("dash_tab", id); setCreating(false); setNewName(""); }}
                style={{
                  border: "none", background: "transparent", cursor: "pointer",
                  display: "flex", alignItems: "center", gap: 10,
                  padding: "14px 18px",
                  color: active ? "var(--ink)" : "var(--ink-3)",
                  fontSize: 14, fontWeight: 600, letterSpacing: "-0.005em",
                  borderBottom: active ? `2px solid ${m.accent}` : "2px solid transparent",
                  marginBottom: -1, transition: "color .14s",
                }}
                onMouseEnter={e => { if (!active) e.currentTarget.style.color = "var(--ink)"; }}
                onMouseLeave={e => { if (!active) e.currentTarget.style.color = "var(--ink-3)"; }}
              >
                <span style={{ color: active ? m.accent : "currentColor", display: "grid", placeItems: "center" }}>
                  <Icon size={15} />
                </span>
                {m.label}
                <span style={{
                  fontFamily: "var(--font-mono)", fontSize: 11,
                  padding: "2px 7px", borderRadius: 999,
                  background: active ? `color-mix(in oklab, ${m.accent} 14%, transparent)` : "var(--bg-2)",
                  color: active ? m.accent : "var(--ink-3)",
                  border: `1px solid ${active ? `color-mix(in oklab, ${m.accent} 30%, transparent)` : "var(--rule)"}`,
                }}>
                  {tabCounts[id]}
                </span>
              </button>
            );
          })}
          <div style={{ flex: 1 }} />
          <div style={{ display: "flex", alignItems: "center", color: "var(--ink-4)", fontSize: 12, fontFamily: "var(--font-mono)", letterSpacing: ".06em" }}>
            ⌘1 · ⌘2 · ⌘3
          </div>
        </div>
      </nav>

      {/* Scrollable content area */}
      <div style={{ flex: 1, overflowY: "auto" }}>

        {/* ── Hero ── */}
        <section style={{ padding: "36px 28px 14px", maxWidth: 1240, margin: "0 auto", width: "100%" }}>
          <div style={{ display: "grid", gridTemplateColumns: "1.3fr 1fr", gap: 32, alignItems: "end" }}>
            {/* Left: heading */}
            <div>
              <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 14 }}>
                <span style={{ width: 6, height: 6, borderRadius: 2, background: meta.accent, flexShrink: 0 }} />
                <span style={{ fontSize: 11, color: "var(--ink-3)", fontFamily: "var(--font-mono)", letterSpacing: ".08em", textTransform: "uppercase" }}>
                  {meta.label.toLowerCase()} · {new Date().toLocaleString("en-US", { month: "short", year: "numeric" })}
                </span>
              </div>
              <h1 style={{ fontFamily: "var(--font-serif)", fontSize: 52, lineHeight: 1.0, margin: 0, letterSpacing: "-0.02em", color: "var(--ink)" }}>
                {hero.pre}
                <em style={{ fontStyle: "italic", color: meta.accent }}>{hero.em}</em>
                {hero.post}
                {activeMode === "writing" && <span>{userName}.</span>}
              </h1>
              <p style={{ color: "var(--ink-3)", fontSize: 15, maxWidth: 580, marginTop: 10 }}>
                {meta.blurb}{" "}
                {activeMode === "writing" && (
                  <>You have <strong style={{ color: "var(--ink)" }}>{projects.length} active {projects.length === 1 ? meta.noun : meta.noun + "s"}</strong>.</>
                )}
              </p>
            </div>

            {/* Right: stats */}
            <div style={{ display: "grid", gridTemplateColumns: `repeat(${statsCards.length}, 1fr)`, gap: 12 }}>
              {statsCards.map(([k, v, s]) => (
                <div key={k} className="card" style={{ padding: 14 }}>
                  <div style={{ fontSize: 11, color: "var(--ink-3)", fontFamily: "var(--font-mono)", letterSpacing: ".08em", textTransform: "uppercase" }}>{k}</div>
                  <div style={{ fontFamily: "var(--font-serif)", fontSize: 28, letterSpacing: "-0.01em", marginTop: 2, color: "var(--ink)" }}>{v}</div>
                  <div style={{ fontSize: 11, color: "var(--ink-4)", marginTop: 1 }}>{s}</div>
                </div>
              ))}
            </div>
          </div>
        </section>

        {/* ── Toolbar row ── */}
        <section style={{ padding: "10px 28px 6px", maxWidth: 1240, margin: "0 auto", width: "100%", display: "flex", alignItems: "center", justifyContent: "space-between", gap: 14 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <h2 style={{ margin: 0, fontSize: 13, color: "var(--ink-2)", fontWeight: 600, letterSpacing: ".04em", textTransform: "uppercase", fontFamily: "var(--font-mono)" }}>
              Your {meta.label.toLowerCase()} {meta.noun}s
            </h2>
            <span className="chip">{activeMode === "review" ? visibleReviewProjects.length : visible.length}</span>
          </div>
          <div style={{ display: "flex", gap: 8 }}>
            {/* Grid/List toggle */}
            <div style={{ display: "flex", background: "var(--bg-2)", borderRadius: 8, padding: 3, gap: 2 }}>
              {(["grid", "list"] as const).map(v => (
                <button
                  key={v}
                  onClick={() => setView(v)}
                  className="btn ghost sm"
                  style={{
                    background: view === v ? "var(--bg)" : "transparent",
                    boxShadow: view === v ? "0 1px 2px rgba(0,0,0,.08)" : "none",
                    textTransform: "capitalize", fontSize: 12,
                  }}
                >
                  {v}
                </button>
              ))}
            </div>
            {(() => {
              // Cap is per-OWNED project, so count owned (filter shared out).
              // `projects` already excludes shared in this view per the upstream
              // hook; see useProjects. If the cap is null the button never disables.
              const ownedCount = projects.length;
              const atCap = projectCap !== null && ownedCount >= projectCap;
              const tooltip = atCap
                ? `Your ${plan.charAt(0).toUpperCase() + plan.slice(1)} plan allows ${projectCap} projects. Upgrade to Pro for unlimited.`
                : undefined;
              return (
                <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                  {atCap && (
                    <span style={{ fontSize: 12, color: "var(--danger, #c0392b)", fontWeight: 600 }}>
                      You&apos;ve hit your max projects ({projectCap}) — upgrade to add more.
                    </span>
                  )}
                  {/* Writing mode creates two kinds of project, so its CTA is a
                      menu: picking an item both sets the kind and opens the
                      inline name field. Research and review have exactly one
                      kind each and keep the plain button. */}
                  {activeMode === "writing" ? (
                    <div ref={kindMenuRef} style={{ position: "relative" }}>
                      <button
                        className="btn sm"
                        data-tour-id="new-project-cta"
                        disabled={atCap}
                        title={tooltip}
                        aria-haspopup="menu"
                        aria-expanded={kindMenuOpen}
                        onClick={() => setKindMenuOpen(o => !o)}
                        style={{
                          background: meta.accent,
                          borderColor: meta.accent,
                          color: "white",
                          gap: 5,
                          opacity: atCap ? 0.5 : 1,
                          cursor: atCap ? "not-allowed" : "pointer",
                        }}
                      >
                        <Plus size={13} /> New {meta.noun}
                        <ChevronDown size={13} style={{ transform: kindMenuOpen ? "rotate(180deg)" : "none", transition: "transform .15s" }} />
                      </button>
                      {kindMenuOpen && (
                        <div
                          role="menu"
                          className="card"
                          style={{
                            position: "absolute", top: "calc(100% + 6px)", right: 0, zIndex: 30,
                            width: 250, padding: 5, boxShadow: "var(--shadow-2)",
                          }}
                        >
                          {(["paper", "ppt"] as const).map(k => {
                            const km = KIND_META[k];
                            return (
                              <button
                                key={k}
                                role="menuitem"
                                className="btn ghost sm"
                                onClick={() => {
                                  setNewKind(k);
                                  setKindMenuOpen(false);
                                  setCreating(true);
                                }}
                                style={{
                                  width: "100%", justifyContent: "flex-start", alignItems: "flex-start",
                                  gap: 9, padding: "8px 9px", textAlign: "left",
                                }}
                              >
                                <km.Icon size={15} style={{ color: meta.accent, flexShrink: 0, marginTop: 1 }} />
                                <span style={{ display: "flex", flexDirection: "column", gap: 1, minWidth: 0 }}>
                                  <span style={{ fontSize: 13, fontWeight: 600, color: "var(--ink)" }}>New {km.label}</span>
                                  <span style={{ fontSize: 11, color: "var(--ink-4)", whiteSpace: "normal", lineHeight: 1.3 }}>{km.blurb}</span>
                                </span>
                              </button>
                            );
                          })}
                        </div>
                      )}
                    </div>
                  ) : (
                    <button
                      className="btn sm"
                      data-tour-id="new-project-cta"
                      disabled={atCap}
                      title={tooltip}
                      onClick={() => { setCreating(true); if (activeMode === "review" && projects.length > 0) setPickerProjectId(projects[0].id); }}
                      style={{
                        background: meta.accent,
                        borderColor: meta.accent,
                        color: "white",
                        gap: 5,
                        opacity: atCap ? 0.5 : 1,
                        cursor: atCap ? "not-allowed" : "pointer",
                      }}
                    >
                      <Plus size={13} /> New {meta.noun}
                    </button>
                  )}
                </div>
              );
            })()}
          </div>
        </section>

        {/* ── Create row ── */}
        {creating && activeMode !== "review" && (
          <section style={{ padding: "8px 28px", maxWidth: 1240, margin: "0 auto", width: "100%" }}>
            <div className="card rise" style={{ display: "flex", alignItems: "center", gap: 10, padding: 14, borderColor: meta.accent }}>
              {activeMode === "research" ? <BookOpen size={16} style={{ color: meta.accent, flexShrink: 0 }} />
                : activeMode === "writing" && newKind === "ppt" ? <Presentation size={16} style={{ color: meta.accent, flexShrink: 0 }} />
                : <PenLine size={16} style={{ color: meta.accent, flexShrink: 0 }} />}
              <input
                autoFocus
                className="input"
                value={newName}
                onChange={e => setNewName(e.target.value)}
                placeholder={activeMode === "writing" ? KIND_PLACEHOLDER[newKind] : CREATE_PLACEHOLDER[activeMode]}
                style={{ flex: 1, height: 36, fontSize: 13 }}
                onKeyDown={e => {
                  if (e.key === "Enter") handleCreate();
                  if (e.key === "Escape") { setCreating(false); setNewName(""); }
                }}
              />
              <button
                className="btn sm"
                onClick={handleCreate}
                disabled={creatingLoading || !newName.trim()}
                style={{ background: meta.accent, borderColor: meta.accent, color: "white", gap: 5 }}
              >
                {creatingLoading ? <Loader2 size={13} className="animate-spin" /> : <Check size={13} />}
                {creatingLoading ? "Creating\u2026" : "Create"}
              </button>
              <button className="btn ghost sm" onClick={() => { setCreating(false); setNewName(""); }}>
                <X size={13} /> Cancel
              </button>
            </div>
          </section>
        )}

        {/* Review mode: project picker + file upload */}
        {creating && activeMode === "review" && (
          <section style={{ padding: "8px 28px", maxWidth: 1240, margin: "0 auto", width: "100%" }}>
            <div className="card rise" style={{ padding: 16, borderColor: "var(--accent-3)" }}>
              <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 10 }}>
                <MessageSquare size={16} style={{ color: "var(--accent-3)", flexShrink: 0 }} />
                <span style={{ fontSize: 13, fontWeight: 600, color: "var(--ink-2)" }}>Upload a paper for review</span>
                <div style={{ flex: 1 }} />
                <button className="btn ghost sm" onClick={() => setCreating(false)} style={{ gap: 4 }}>
                  <X size={13} /> Cancel
                </button>
              </div>

              {/* File upload */}
              <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                <input
                  ref={fileInputRef}
                  type="file"
                  accept=".tex,.pdf"
                  onChange={handleFileUpload}
                  disabled={uploading}
                  style={{ display: "none" }}
                />
                <button
                  className="btn ghost sm"
                  onClick={() => fileInputRef.current?.click()}
                  disabled={uploading}
                  style={{ gap: 6, flex: 1, justifyContent: "center", padding: "12px 16px", border: "1px dashed var(--rule)", borderRadius: 8 }}
                >
                  <Upload size={14} />
                  <span style={{ fontSize: 13 }}>Choose .tex or .pdf file</span>
                </button>
                {uploading && (
                  <div style={{ display: "flex", alignItems: "center", gap: 6, color: "var(--ink-3)", fontSize: 12 }}>
                    <Loader2 size={13} className="animate-spin" /> Uploading…
                  </div>
                )}
              </div>
              <p style={{ fontSize: 11, color: "var(--ink-4)", marginTop: 8 }}>
                Upload a file to create a project and start a review. To review an existing project, open it from the Review/Writing tab and switch to review mode.
              </p>
            </div>
          </section>
        )}

        {/* ── Main content ── */}
        <section style={{ padding: "12px 28px 60px", maxWidth: 1240, margin: "0 auto", width: "100%" }}>

          {/* Loading skeletons */}
          {writingLoading && activeMode !== "review" && (
            <div style={{ display: "grid", gridTemplateColumns: view === "grid" ? "repeat(auto-fill, minmax(300px, 1fr))" : "1fr", gap: 16 }}>
              {[1, 2, 3].map(i => (
                <div key={i} className="card" style={{ padding: 20 }}>
                  <div className="skeleton" style={{ height: 12, width: "40%", marginBottom: 10 }} />
                  <div className="skeleton" style={{ height: 20, width: "80%", marginBottom: 14 }} />
                  <div className="skeleton" style={{ height: 10, width: "55%" }} />
                </div>
              ))}
            </div>
          )}

          {/* Research projects */}
          {/* Code: sandboxed workspaces. Opens /code/<id>, NOT the LaTeX editor —
              a code project has no .tex and no compile; it has a container. */}
          {!writingLoading && activeMode === "code" && (() => {
            if (visible.length === 0) return (
              <div className="card" style={{ textAlign: "center", padding: "60px 24px" }}>
                <div style={{
                  width: 56, height: 56, borderRadius: "var(--r-lg)", margin: "0 auto 16px",
                  background: "conic-gradient(from 210deg, var(--accent-2), var(--accent), var(--accent-3), var(--accent-2))",
                  display: "grid", placeItems: "center", fontSize: 26, fontFamily: "var(--font-mono, monospace)", color: "white",
                }}>{"</>"}</div>
                <p style={{ fontSize: 16, fontWeight: 600, color: "var(--ink)", marginBottom: 6 }}>No workspaces yet</p>
                <p style={{ fontSize: 13, color: "var(--ink-3)" }}>
                  Create one to get a sandboxed environment you can build in by describing what you want.
                </p>
              </div>
            );
            return (
              <div style={{ display: "grid", gridTemplateColumns: view === "grid" ? "repeat(auto-fill, minmax(240px, 1fr))" : "1fr", gap: 12 }}>
                {visible.map((p) => (
                  <div
                    key={p.id}
                    className="card"
                    onClick={() => { prewarmSandbox(p.id); router.push(`/code/${p.id}`); }}
                    style={{ padding: 16, cursor: "pointer", transition: "box-shadow .15s", position: "relative" }}
                    onMouseEnter={(e) => {
                      e.currentTarget.style.boxShadow = "var(--shadow-2)";
                      if (prewarmTimer.current) clearTimeout(prewarmTimer.current);
                      prewarmTimer.current = setTimeout(() => prewarmSandbox(p.id), 150);
                    }}
                    onMouseLeave={(e) => {
                      e.currentTarget.style.boxShadow = "";
                      if (prewarmTimer.current) { clearTimeout(prewarmTimer.current); prewarmTimer.current = null; }
                    }}
                  >
                    <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 8 }}>
                      <Terminal size={15} style={{ color: "var(--accent-2)", flexShrink: 0 }} />
                      <span style={{ fontSize: 14, fontWeight: 600, color: "var(--ink)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                        {p.name}
                      </span>
                    </div>
                    <div style={{ fontSize: 11, color: "var(--ink-3)" }}>{lastActive(p.updated_at)}</div>
                    <button
                      className="btn ghost sm"
                      title="Delete workspace"
                      onClick={(e) => { e.stopPropagation(); handleDelete(p.id, p.name); }}
                      disabled={deletingId === p.id}
                      style={{ position: "absolute", top: 10, right: 10, padding: "2px 6px" }}
                    >
                      <Trash2 size={12} />
                    </button>
                  </div>
                ))}
              </div>
            );
          })()}

          {!writingLoading && activeMode === "research" && (() => {
            if (visible.length === 0) return (
              <div className="card" style={{ textAlign: "center", padding: "60px 24px" }}>
                <div style={{
                  width: 56, height: 56, borderRadius: "var(--r-lg)", margin: "0 auto 16px",
                  background: "conic-gradient(from 210deg, var(--accent-2), var(--accent-3), var(--accent), var(--accent-2))",
                  display: "grid", placeItems: "center", fontSize: 28, fontFamily: "var(--font-serif)", color: "white",
                }}>Σ</div>
                <p style={{ fontSize: 16, fontWeight: 600, color: "var(--ink)", marginBottom: 6 }}>No research collections yet</p>
                <p style={{ fontSize: 13, color: "var(--ink-3)" }}>
                  Create a collection to start indexing papers and brainstorming ideas.
                </p>
              </div>
            );
            return (
              <div style={{ display: "grid", gridTemplateColumns: view === "grid" ? "repeat(auto-fill, minmax(240px, 1fr))" : "1fr", gap: 12 }}>
                {visible.map((p) => (
                  <div
                    key={p.id}
                    className="card"
                    onClick={() => router.push(`/editor/${p.id}?mode=research`)}
                    style={{ padding: 16, cursor: "pointer", transition: "box-shadow .15s", position: "relative" }}
                    onMouseEnter={(e) => (e.currentTarget.style.boxShadow = "var(--shadow-2)")}
                    onMouseLeave={(e) => (e.currentTarget.style.boxShadow = "")}
                  >
                    {renamingId === p.id ? (
                      <div style={{ marginBottom: 8 }}>
                        <RenameField
                          initial={p.name}
                          fontSize={14}
                          onCancel={() => setRenamingId(null)}
                          onSubmit={async (name) => { await handleRename(p.id, name); setRenamingId(null); }}
                        />
                      </div>
                    ) : (
                      <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 8 }}>
                        <BookOpen size={16} style={{ color: "var(--accent-2)", flexShrink: 0 }} />
                        <span style={{ fontSize: 14, fontWeight: 600, color: "var(--ink)", flex: 1, minWidth: 0, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{p.name}</span>
                      </div>
                    )}
                    <div style={{ fontSize: 11, color: "var(--ink-4)", fontFamily: "var(--font-mono)", marginBottom: 10 }}>
                      {lastActive(p.updated_at || p.created_at)}
                    </div>
                    <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                      {renamingId !== p.id && (
                        <button
                          onClick={(e) => { e.stopPropagation(); setRenamingId(p.id); }}
                          className="btn ghost icon sm"
                          title="Rename collection"
                        >
                          <Pencil size={12} />
                        </button>
                      )}
                      <button
                        onClick={(e) => { e.stopPropagation(); handleDelete(p.id, p.name); }}
                        className="btn ghost icon sm"
                        style={{ color: "var(--err)" }}
                        title="Delete collection"
                      >
                        {deletingId === p.id ? <Loader2 size={12} className="animate-spin" /> : <Trash2 size={12} />}
                      </button>
                      <button
                        className="btn sm"
                        onClick={(e) => { e.stopPropagation(); router.push(`/editor/${p.id}?mode=research`); }}
                        style={{ gap: 4 }}
                      >
                        Open <span style={{ fontSize: 13 }}>→</span>
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            );
          })()}

          {/* Writing: empty state */}
          {!writingLoading && activeMode === "writing" && projects.length === 0 && (
            <div className="card" style={{ textAlign: "center", padding: "60px 24px" }}>
              <div style={{
                width: 56, height: 56, borderRadius: "var(--r-lg)", margin: "0 auto 16px",
                background: "conic-gradient(from 210deg, var(--accent), var(--accent-2), var(--accent-3), var(--accent))",
                display: "grid", placeItems: "center", fontSize: 28, fontFamily: "var(--font-serif)", color: "white",
              }}>∫</div>
              <p style={{ fontSize: 16, fontWeight: 600, color: "var(--ink)", marginBottom: 6 }}>No drafts yet</p>
              <p style={{ fontSize: 13, color: "var(--ink-3)", marginBottom: 20 }}>
                Start your first LaTeX document with AI assistance.
              </p>
              <button onClick={() => setCreating(true)} className="btn sm" style={{ background: "var(--accent)", borderColor: "var(--accent)", color: "white", gap: 5 }}>
                <Plus size={13} /> New project
              </button>
            </div>
          )}

          {/* Writing: no filter results */}
          {!writingLoading && activeMode === "writing" && projects.length > 0 && visible.length === 0 && filter && (
            <div className="card" style={{ padding: "60px 20px", textAlign: "center" }}>
              <div style={{ fontFamily: "var(--font-serif)", fontSize: 28 }}>No projects match &ldquo;{filter}&rdquo;.</div>
              <div style={{ color: "var(--ink-3)", marginTop: 6 }}>Try another name, or start a new one.</div>
            </div>
          )}

          {/* Writing: cards */}
          {!writingLoading && activeMode === "writing" && visible.length > 0 && (
            view === "grid" ? (
              <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(300px, 1fr))", gap: 16 }}>
                {visible.map((p, i) => (
                  <WritingCard
                    key={p.id} project={p} index={i}
                    onOpen={() => router.push(`/editor/${p.id}`)}
                    onDelete={() => handleDelete(p.id, p.name)}
                    onRename={(name) => handleRename(p.id, name)}
                    deleting={deletingId === p.id}
                  />
                ))}
              </div>
            ) : (
              <div className="card" style={{ overflow: "hidden", padding: 0 }}>
                {visible.map((p, i) => (
                  <WritingRow
                    key={p.id} project={p} index={i}
                    onOpen={() => router.push(`/editor/${p.id}`)}
                    onDelete={() => handleDelete(p.id, p.name)}
                    onRename={(name) => handleRename(p.id, name)}
                    deleting={deletingId === p.id}
                  />
                ))}
              </div>
            )
          )}

          {/* Review tab: loading skeletons */}
          {reviewLoading && activeMode === "review" && (
            <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
              {[1, 2, 3].map(i => (
                <div key={i} className="card" style={{ padding: 20 }}>
                  <div className="skeleton" style={{ height: 12, width: "30%", marginBottom: 10 }} />
                  <div className="skeleton" style={{ height: 20, width: "65%", marginBottom: 10 }} />
                  <div className="skeleton" style={{ height: 10, width: "45%" }} />
                </div>
              ))}
            </div>
          )}

          {/* Review tab: empty state (both sections empty) */}
          {!reviewLoading && activeMode === "review" && reviewProjects.length === 0 && projects.length === 0 && (
            <div className="card fadein" style={{ padding: "60px 20px", textAlign: "center" }}>
              <div style={{ fontFamily: "var(--font-serif)", fontSize: 28, color: "var(--ink)" }}>No projects yet.</div>
              <div style={{ color: "var(--ink-3)", marginTop: 6, fontSize: 14 }}>
                Upload a paper or create one in Writing to get started with AI-powered reviews.
              </div>
            </div>
          )}

          {/* Review tab: uploaded for review section */}
          {!reviewLoading && activeMode === "review" && visibleReviewProjects.length > 0 && (
            <div>
              <h2 style={{ fontSize: 13, fontWeight: 600, color: "var(--ink-2)", marginBottom: 16, fontFamily: "var(--font-mono)", letterSpacing: ".04em", textTransform: "uppercase" }}>
                Uploaded for review
                <span style={{ fontSize: 11, color: "var(--ink-4)", marginLeft: 8 }}>{visibleReviewProjects.length}</span>
              </h2>
            </div>
          )}
          {!reviewLoading && activeMode === "review" && visibleReviewProjects.length > 0 && (
            <div style={{ display: view === "grid" ? "grid" : "flex", gridTemplateColumns: view === "grid" ? "repeat(auto-fill, minmax(300px, 1fr))" : undefined, flexDirection: view === "grid" ? undefined : "column", gap: view === "grid" ? 16 : 12 }}>
              {visibleReviewProjects.map((rp: ReviewProject, i: number) => {
                const statusColor = rp.latest_status === "done" ? "var(--ok)" : rp.latest_status === "error" ? "var(--err)" : rp.latest_status ? "var(--warn)" : "var(--ink-4)";
                const verdictColors: Record<string, string> = {
                  strong_accept: "var(--ok)", accept: "var(--ok)", weak_accept: "var(--ok)",
                  borderline: "var(--warn)",
                  weak_reject: "var(--err)", reject: "var(--err)", strong_reject: "var(--err)",
                };
                const verdictColor = rp.latest_verdict ? (verdictColors[rp.latest_verdict] ?? "var(--ink-3)") : "var(--ink-3)";
                return (
                  <div
                    key={rp.id}
                    className="card rise"
                    style={{ padding: 18, cursor: "pointer", animationDelay: `${i * 40}ms` }}
                    onClick={() => router.push(`/editor/${rp.id}?mode=review`)}
                    onMouseEnter={e => { e.currentTarget.style.borderColor = "color-mix(in oklab, var(--accent-3) 40%, var(--rule))"; }}
                    onMouseLeave={e => { e.currentTarget.style.borderColor = "var(--rule)"; }}
                  >
                    <div style={{ display: "flex", alignItems: "flex-start", justifyContent: "space-between", gap: 12 }}>
                      <div style={{ flex: 1, minWidth: 0 }}>
                        <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 4 }}>
                          {rp.latest_venue && (
                            <span className="chip" style={{ fontSize: 10, background: "color-mix(in oklab, var(--accent-3) 12%, transparent)", color: "var(--accent-3)", borderColor: "transparent", fontFamily: "var(--font-mono)" }}>
                              {rp.latest_venue}
                            </span>
                          )}
                          <span className="chip" style={{ fontSize: 10, fontFamily: "var(--font-mono)" }}>
                            {rp.review_count === 0 ? "no reviews" : `${rp.review_count} review${rp.review_count > 1 ? "s" : ""}`}
                          </span>
                        </div>
                        {renamingId === rp.id ? (
                          <div style={{ margin: "0 0 4px" }}>
                            <RenameField
                              initial={rp.name}
                              onCancel={() => setRenamingId(null)}
                              onSubmit={async (name) => { await handleRename(rp.id, name); setRenamingId(null); }}
                            />
                          </div>
                        ) : (
                          <h3 style={{ fontFamily: "var(--font-serif)", fontSize: 22, lineHeight: 1.15, margin: "0 0 4px", color: "var(--ink)", letterSpacing: "-0.01em", WebkitTextStroke: "0.3px", ...TITLE_CLAMP }}>
                            {rp.name}
                          </h3>
                        )}
                        <div style={{ fontSize: 12, color: "var(--ink-4)", fontFamily: "var(--font-mono)", display: "flex", gap: 10 }}>
                          <span style={{ display: "flex", alignItems: "center", gap: 4 }}>
                            <span style={{ width: 6, height: 6, borderRadius: "50%", background: statusColor, flexShrink: 0 }} />
                            {rp.latest_status || "uploaded"}
                          </span>
                          <span>·</span>
                          <span title={`Created ${new Date(rp.created_at).toLocaleDateString()}`}><Clock size={10} style={{ display: "inline", verticalAlign: "middle" }} /> {lastActive(rp.updated_at || rp.created_at)}</span>
                        </div>
                      </div>
                      <div style={{ display: "flex", flexDirection: "column", alignItems: "flex-end", gap: 8, flexShrink: 0 }}>
                        {rp.latest_verdict && rp.latest_overall !== null && (
                          <div style={{ textAlign: "right" }}>
                            <div style={{ fontFamily: "var(--font-serif)", fontSize: 28, color: verdictColor, lineHeight: 1 }}>
                              {rp.latest_overall.toFixed(1)}
                            </div>
                            <div style={{ fontSize: 10, color: verdictColor, fontFamily: "var(--font-mono)", letterSpacing: ".04em", marginTop: 2 }}>
                              {rp.latest_verdict.replace("_", " ")}
                            </div>
                          </div>
                        )}
                        {confirmingReviewDeleteId === rp.id ? (
                          <div style={{ display: "flex", gap: 4 }}>
                            <button
                              className="btn sm"
                              style={{ background: "var(--err)", borderColor: "var(--err)", color: "white", gap: 4, fontSize: 11 }}
                              onClick={e => { e.stopPropagation(); setConfirmingReviewDeleteId(null); handleDelete(rp.id, rp.name); }}
                              disabled={deletingId === rp.id}
                            >
                              {deletingId === rp.id ? <Loader2 size={12} className="animate-spin" /> : <Trash2 size={12} />}
                              {deletingId === rp.id ? "Deleting…" : "Confirm"}
                            </button>
                            <button
                              className="btn ghost sm"
                              style={{ fontSize: 11 }}
                              onClick={e => { e.stopPropagation(); setConfirmingReviewDeleteId(null); }}
                            >
                              Cancel
                            </button>
                          </div>
                        ) : (
                          <div style={{ display: "flex", gap: 4 }}>
                            {renamingId !== rp.id && (
                              <button
                                className="btn ghost icon sm"
                                title="Rename"
                                onClick={e => { e.stopPropagation(); setRenamingId(rp.id); }}
                              >
                                <Pencil size={12} />
                              </button>
                            )}
                            <button
                              className="btn ghost icon sm"
                              style={{ color: "var(--err)" }}
                              title="Delete"
                              onClick={e => { e.stopPropagation(); setConfirmingReviewDeleteId(rp.id); }}
                            >
                              <Trash2 size={12} />
                            </button>
                            <button
                              className="btn sm"
                              onClick={e => { e.stopPropagation(); router.push(`/editor/${rp.id}?mode=review`); }}
                              style={{ gap: 4 }}
                            >
                              Open <span style={{ fontSize: 13 }}>→</span>
                            </button>
                          </div>
                        )}
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          )}

          {/* Review tab: from writing section */}
          {!reviewLoading && activeMode === "review" && visibleWritingForReview.length > 0 && (
            <div style={{ marginTop: visibleReviewProjects.length > 0 ? 40 : 0 }}>
              <h2 style={{ fontSize: 13, fontWeight: 600, color: "var(--ink-2)", marginBottom: 16, fontFamily: "var(--font-mono)", letterSpacing: ".04em", textTransform: "uppercase" }}>
                From writing
                <span style={{ fontSize: 11, color: "var(--ink-4)", marginLeft: 8 }}>{visibleWritingForReview.length}</span>
              </h2>
              <div style={{ display: view === "grid" ? "grid" : "flex", gridTemplateColumns: view === "grid" ? "repeat(auto-fill, minmax(300px, 1fr))" : undefined, flexDirection: view === "grid" ? undefined : "column", gap: view === "grid" ? 16 : 12 }}>
                {visibleWritingForReview.map((p, i) => (
                  <WritingCard
                    key={p.id}
                    project={p}
                    index={i}
                    onOpen={() => router.push(`/editor/${p.id}?mode=review`)}
                    onDelete={() => { }}
                    deleting={false}
                  />
                ))}
              </div>
            </div>
          )}

          {/* Shared with me — filtered by the current mode tab. A research-mode
              project shared with me appears under the research tab; review-mode
              under the review tab; writing-mode (or legacy null-source) under
              writing. Without this filter, all shared projects bled into the
              writing tab regardless of their actual mode. */}
          {(() => {
            if (projLoading) return null;
            const sharedForCurrentMode = sharedProjects.filter((p) => {
              const src = (p as Project & { source?: string }).source || "writing";
              return src === activeMode;
            });
            if (sharedForCurrentMode.length === 0) return null;
            // Match grid metrics to the OWNED projects in the current tab:
            // research uses a tighter 240px grid (matches the owned research
            // listing above); writing/review use the wider 300px grid.
            const gridColumns = activeMode === "research"
              ? "repeat(auto-fill, minmax(240px, 1fr))"
              : "repeat(auto-fill, minmax(300px, 1fr))";
            return (
              <div style={{ marginTop: 40 }}>
                <h2 style={{ fontSize: 13, fontWeight: 600, color: "var(--ink-2)", marginBottom: 16, fontFamily: "var(--font-mono)", letterSpacing: ".04em", textTransform: "uppercase" }}>
                  Shared with me
                  <span style={{ fontSize: 11, color: "var(--ink-4)", marginLeft: 8 }}>{sharedForCurrentMode.length}</span>
                </h2>
                <div style={{ display: "grid", gridTemplateColumns: view === "grid" ? gridColumns : "1fr", gap: activeMode === "research" ? 12 : 16 }}>
                  {sharedForCurrentMode.map((p, i) => {
                    // Carry the project's source through `?mode=` so the editor
                    // page routes to the right UI (otherwise the editor defaults
                    // to writing for missing modes).
                    const sharedSource = (p as Project & { source?: string }).source;
                    const modeSuffix = sharedSource && sharedSource !== "writing"
                      ? `?mode=${sharedSource}`
                      : "";
                    const openShared = () => router.push(`/editor/${p.id}${modeSuffix}`);
                    const role = (p as Project & { role?: string }).role || "editor";
                    const roleChip = (
                      <span className="chip" style={{
                        fontSize: 9, fontFamily: "var(--font-mono)",
                        background: "color-mix(in oklab, var(--accent) 12%, transparent)",
                        borderColor: "transparent", color: "var(--accent)",
                        textTransform: "uppercase", letterSpacing: ".05em",
                      }}>
                        {role}
                      </span>
                    );

                    // Research-mode shared card — matches the owned research
                    // collection card style above (line ~868). Smaller, with
                    // BookOpen + name + date, no fake metrics / progress bar,
                    // and an "Open" button instead of the writing card's
                    // delete confirm flow (invitees can't delete others'
                    // projects anyway).
                    if (activeMode === "research") {
                      return (
                        <div
                          key={p.id}
                          className="card"
                          onClick={openShared}
                          style={{ padding: 16, cursor: "pointer", transition: "box-shadow .15s", position: "relative" }}
                          onMouseEnter={(e) => (e.currentTarget.style.boxShadow = "var(--shadow-2)")}
                          onMouseLeave={(e) => (e.currentTarget.style.boxShadow = "")}
                        >
                          <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 8 }}>
                            <BookOpen size={16} style={{ color: "var(--accent-2)" }} />
                            <span style={{ fontSize: 14, fontWeight: 600, color: "var(--ink)", flex: 1 }}>{p.name}</span>
                            {roleChip}
                          </div>
                          <div style={{ fontSize: 11, color: "var(--ink-4)", fontFamily: "var(--font-mono)", marginBottom: 10 }}>
                            {lastActive(p.updated_at || p.created_at)}
                          </div>
                          <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                            <button
                              className="btn sm"
                              onClick={(e) => { e.stopPropagation(); openShared(); }}
                              style={{ gap: 4 }}
                            >
                              Open <span style={{ fontSize: 13 }}>→</span>
                            </button>
                          </div>
                        </div>
                      );
                    }

                    // Writing (and legacy null-source) and review — keep using
                    // the existing WritingCard which already adapts its label
                    // via project.source. Role chip floats top-right so it
                    // doesn't collide with the mode label that sits top-left
                    // inside the card padding.
                    return view === "grid" ? (
                      <div key={p.id} style={{ position: "relative" }}>
                        <WritingCard
                          project={p} index={i}
                          onOpen={openShared}
                          onDelete={() => { }}
                          deleting={false}
                        />
                        <span style={{ position: "absolute", top: 10, right: 10, zIndex: 1 }}>{roleChip}</span>
                      </div>
                    ) : (
                      <WritingRow
                        key={p.id} project={p} index={i}
                        onOpen={openShared}
                        onDelete={() => { }}
                        deleting={false}
                      />
                    );
                  })}
                </div>
              </div>
            );
          })()}
        </section>

      </div>{/* end scrollable content */}

      {/* ── Toast ── */}
      {toast && <div className="toast animate-fadeIn">{toast}</div>}

      {/* Community invite — auto-prompts once for a new signup (ahead of the
          tour), and opens on demand from the header button after that. */}
      {(communityOpen || communityPrompt) && (
        <CommunityModal
          onClose={closeCommunity}
          title={communityPrompt ? "Welcome — join the community" : "Join the community"}
          subtitle={
            communityPrompt
              ? "Before you start: hop into the group for updates, help and workshop announcements."
              : "Get updates, ask questions, and meet other researchers using Sagitra."
          }
        />
      )}

      {/* First-run product tour — auto-shows once for new users */}
      {showTour && <Tour onClose={() => setTourDismissed(true)} />}

      {/* Tutorial video modal */}
      {tutorialOpen && <TutorialVideoModal onClose={() => setTutorialOpen(false)} />}

      {/* Support modal */}
      {supportOpen && <SupportModal onClose={() => setSupportOpen(false)} />}
    </div>
  );
}
