"use client";

/**
 * The code-mode workspace shell.
 *
 * Owns the state every panel reads — sandbox lifecycle, open files, git status,
 * the agent stream — and lays them out as an IDE. Panels stay presentational so
 * there is one place to reason about what is stale and what is live.
 *
 * Everything is gated on the sandbox being ready. Starting one is a cold
 * container boot, so that state is surfaced explicitly rather than hidden
 * behind a spinner that is indistinguishable from a hang.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { CircleAlert, Loader2, Play, Save } from "lucide-react";

import { getStoredUser } from "@/lib/auth";
import {
  type Chat,
  type CodeFile,
  type CodeProject,
  type SandboxState,
  type SandboxStats,
  type VcsFileDiff,
  type VcsFileStatus,
  closeChat,
  createChat,
  createCodeProject,
  createFolder,
  deleteFile,
  disconnectComputer,
  downloadProject,
  errorText,
  execCommand,
  getSandbox,
  listChats,
  listCodeProjects,
  listFiles,
  listModels,
  readFile,
  readRawFile,
  saveBlob,
  renameFile,
  sandboxStats,
  setAgentMode,
  startSandbox,
  stopSandbox,
  suggestCode,
  vcsDiff,
  vcsStatus,
  writeFile,
} from "@/lib/codeApi";
import { useCodeAgent } from "@/lib/hooks/useCodeAgent";
import { cleanPath, isInside, movedPath, toProjectPath } from "@/lib/codePaths";
import { setCodeTheme, useCodeTheme } from "@/lib/codeTheme";

import CodeAgentPanel from "./CodeAgentPanel";
import CodeChatTabs, { type ChatTab } from "./CodeChatTabs";
import CodeBottomPanel, { type BottomSection } from "./CodeBottomPanel";
import CodeConnectDialog, { CopyableCommand, RECONNECT_COMMAND } from "./CodeConnectDialog";
import CodeDialog, { type DialogRequest } from "./CodeDialog";
import CodeEditorPane, { type OpenTab, languageLabel, loadLanguage } from "./CodeEditorPane";
import { isBinary, isPicture, loadView, viewOf } from "./views";
import CodeExplorer from "./CodeExplorer";
import CodeMenuBar, { type Menu } from "./CodeMenuBar";
import CodeRail, { type RailView } from "./CodeRail";
import CodeStatusBar from "./CodeStatusBar";
import CodeTopBar from "./CodeTopBar";
import PaneResizer, { Pane } from "./PaneResizer";
import "./code-mode.css";

interface Props {
  projectId: string;
  projectName?: string;
}

/** How often the resource meters refresh. Each poll costs a ~1s Docker read. */
const STATS_INTERVAL_MS = 5000;
const OFFLINE_POLL_MS = 3000;
/** How long a file fetched ahead is trusted, and the largest worth fetching. */
const PEEK_MS = 5000;
const PEEK_BYTES = 300_000;

const EDIT_TOOLS = new Set(["write", "edit"]);

/** A per-project choice, remembered in this browser. */
function useRemembered(key: string, fallback: string): [string, (value: string) => void] {
  const [value, setValue] = useState(() => {
    try {
      return window.localStorage.getItem(key) ?? fallback;
    } catch {
      return fallback; // storage may be unavailable (private mode)
    }
  });
  const set = useCallback((next: string) => {
    setValue(next);
    try {
      window.localStorage.setItem(key, next);
    } catch {
      /* not persisting is not worth surfacing */
    }
  }, [key]);
  return [value, set];
}

/** Remounted when the project moves between the cloud and a computer: the files
    and the conversation are different ones, so nothing should carry over. */
export default function CodeWorkspace(props: Props) {
  const [moves, setMoves] = useState(0);
  const onMoved = useCallback(() => setMoves((n) => n + 1), []);
  return <Workspace key={moves} {...props} onMoved={onMoved} />;
}

function Workspace({ projectId, projectName, onMoved }: Props & { onMoved: () => void }) {
  const router = useRouter();

  const [sandbox, setSandbox] = useState<SandboxState>({ status: "stopped" });
  const [booting, setBooting] = useState(true);
  const [bootError, setBootError] = useState<string | null>(null);
  const ready = sandbox.status === "ready";
  // The project runs on a computer that is off. Its files can still be read,
  // from the copy kept in the cloud; nothing can be changed or run.
  const offline = sandbox.status === "offline";

  const [files, setFiles] = useState<CodeFile[]>([]);
  const [dirs, setDirs] = useState<string[]>([]);
  const [filesLoaded, setFilesLoaded] = useState(false);
  const [filesError, setFilesError] = useState<string | null>(null);
  const [changes, setChanges] = useState<VcsFileStatus[]>([]);
  const [branch, setBranch] = useState<string | null>(null);
  const [diffs, setDiffs] = useState<Map<string, VcsFileDiff>>(new Map());
  const [stats, setStats] = useState<SandboxStats | null>(null);

  const [tabs, setTabs] = useState<OpenTab[]>([]);
  const [activePath, setActivePath] = useState<string | null>(null);
  /** A file that was clicked and is still loading. */
  const [opening, setOpening] = useState<string | null>(null);
  const wantedRef = useRef<string | null>(null);
  const peeked = useRef(new Map<string, { at: number; content: Promise<LoadedFile> }>());
  // Off by default: most opens are "read the file", and the inline diff makes
  // first-time users think the agent broke their file. One click brings it back.
  const [showDiff, setShowDiff] = useState(false);
  const [cursor, setCursor] = useState<{ line: number; col: number } | null>(null);

  const [railView, setRailView] = useState<RailView>("files");
  const [bottomCollapsed, setBottomCollapsed] = useState(false);
  const [bottomSection, setBottomSection] = useState<BottomSection>("terminal");
  const [output, setOutput] = useState("");
  const [figures, setFigures] = useState<{ path: string; stamp: string }[]>([]);
  const [programRunning, setProgramRunning] = useState(false);
  const [dialog, setDialog] = useState<DialogRequest | null>(null);
  const [toast, setToast] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ text: string; busy?: boolean } | null>(null);
  const [suggesting, setSuggesting] = useRemembered("code.suggest", "on");

  // Pane sizes, persisted per browser. Double-clicking a divider resets.

  const isDark = useCodeTheme() === "dark";

  const [projects, setProjects] = useState<CodeProject[]>([]);
  const [models, setModels] = useState<{ id: string; label: string }[]>([]);
  const [chosenModel, setModel] = useRemembered(`code.model.${projectId}`, "");
  const [defaultModel, setDefaultModel] = useState("");
  // A remembered model may since have been withdrawn.
  const model = models.some((m) => m.id === chosenModel) ? chosenModel : defaultModel;
  // Auto by default — the agent works in a disposable sandbox, so the cost of
  // an unwanted edit is low and the permission-prompt friction is high.
  const [cloudMode, setCloudMode] = useRemembered(`code.mode.${projectId}`, "auto");
  // On a real computer the reasoning is reversed, so asking is the default and
  // a choice made for the sandbox does not carry over.
  const [computerMode, setComputerMode] = useRemembered(`code.mode.computer.${projectId}`, "manual");
  const { computer } = sandbox;
  const [mode, setMode] = computer ? [computerMode, setComputerMode] : [cloudMode, setCloudMode];
  const autonomous = mode === "auto";
  const [connecting, setConnecting] = useState(false);
  const [turnStartedAt, setTurnStartedAt] = useState<number | null>(null);
  const [now, setNow] = useState(() => Date.now());

  // Several agents can work on the project, each in its own chat. One is on
  // screen; the rest carry on, and the feed says what they are up to.
  const [chats, setChats] = useState<Chat[]>([]);
  const [rememberedChat, setRememberedChat] = useRemembered(`code.chat.${projectId}`, "");
  const chatId = (chats.find((c) => c.id === rememberedChat) ?? chats[0])?.id ?? "";
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const setDraft = useCallback((update: (prev: string) => string) => {
    setDrafts((all) => ({ ...all, [chatId]: update(all[chatId] ?? "") }));
  }, [chatId]);

  const agent = useCodeAgent(projectId, chatId, ready, {
    autonomous,
    onStopped: (status) => setSandbox((prev) => ({ ...prev, status })),
  });

  // Listed again whenever the feed reports different ones: opened or closed in
  // another window, or named after their first message.
  const chatsKey = agent.chats.map((c) => `${c.id}:${c.title}`).join("|");
  useEffect(() => {
    if (!ready) return;
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const load = () => {
      listChats(projectId)
        .then((list) => { if (!cancelled) setChats(list); })
        .catch(() => { if (!cancelled) timer = setTimeout(load, 3000); });
    };
    load();
    return () => { cancelled = true; clearTimeout(timer); };
  }, [projectId, ready, chatsKey]);

  const chatTabs = useMemo<ChatTab[]>(() => chats.map((chat, i) => {
    const status = agent.chats.find((c) => c.id === chat.id);
    const shown = chat.id === chatId;
    return {
      id: chat.id,
      name: chat.title || `Chat ${i + 1}`,
      running: shown ? agent.running : !!status?.active,
      asking: shown ? agent.permissions.length + agent.questions.length > 0 : !!status?.asking,
    };
  }), [chats, chatId, agent.chats, agent.running, agent.permissions.length, agent.questions.length]);

  // ── boot ────────────────────────────────────────────────────────────────
  // Start, then poll. The start POST is not trusted to be the answer: it can
  // time out at a proxy while the sandbox keeps booting server-side, so the
  // status poll — cheap and idempotent — is the source of truth. A warm
  // sandbox exits the loop on the first poll.
  const bootRun = useRef(0);
  const boot = useCallback(async () => {
    const run = ++bootRun.current;
    const current = () => run === bootRun.current;
    const POLL_MS = 1500;
    const DEADLINE_MS = 90_000;
    setBooting(true);
    setBootError(null);
    const finish = (state: SandboxState | null, error?: string) => {
      if (!current()) return;
      if (state) setSandbox(state);
      if (error) setBootError(error);
      setBooting(false);
    };

    try {
      const existing = await getSandbox(projectId);
      // An offline computer can only be started from that computer.
      if (existing.status === "ready" || existing.status === "offline") return finish(existing);
    } catch {
      /* status probe failed — the start call below is the real attempt */
    }

    let startError: string | null = null;
    try {
      const state = await startSandbox(projectId);
      if (state.status === "ready") return finish(state);
    } catch (err) {
      // Keep it: if polling also never sees the sandbox come up, this is
      // the most informative message we have.
      startError = errorText(err);
    }

    const deadline = Date.now() + (startError ? 10_000 : DEADLINE_MS);
    while (current() && Date.now() < deadline) {
      await new Promise((r) => setTimeout(r, POLL_MS));
      if (!current()) return;
      try {
        const state = await getSandbox(projectId);
        if (state.status === "ready" || state.status === "offline") return finish(state);
        if (state.status === "error") {
          return finish(null, state.error || startError || "The sandbox failed to start.");
        }
      } catch {
        /* transient poll failure — keep polling until the deadline */
      }
    }
    finish(null, startError || "It did not become ready in time.");
  }, [projectId]);

  useEffect(() => {
    void boot();
    const runs = bootRun;
    return () => { runs.current += 1; };
  }, [boot]);

  // Someone else is restarting it: wait for that instead of offering to start.
  useEffect(() => {
    if (sandbox.status === "starting") void boot();
  }, [sandbox.status, boot]);

  // Pick up again by itself once the computer is back.
  useEffect(() => {
    if (sandbox.status !== "offline") return;
    let cancelled = false;
    const timer = setInterval(() => {
      getSandbox(projectId)
        .then((state) => { if (!cancelled && state.status !== "offline") setSandbox(state); })
        .catch(() => { /* still waiting */ });
    }, OFFLINE_POLL_MS);
    return () => { cancelled = true; clearInterval(timer); };
  }, [sandbox.status, projectId]);

  useEffect(() => {
    void listCodeProjects().then(setProjects).catch(() => { /* tabs are a nicety */ });
  }, []);

  useEffect(() => {
    void listModels(projectId)
      .then((r) => { setModels(r.models); setDefaultModel(r.default); })
      .catch(() => { /* picker stays empty */ });
  }, [projectId]);

  // ── workspace data ──────────────────────────────────────────────────────
  // One refresh at a time. A request made during one runs another after it,
  // so a slow, older listing can never overwrite a newer one.
  const refreshing = useRef<{ again: boolean } | null>(null);
  const refreshTree = useCallback(async () => {
    peeked.current.clear();
    if (!ready && !offline) return;
    if (refreshing.current) { refreshing.current.again = true; return; }
    const turn = { again: true };
    refreshing.current = turn;
    try {
      while (turn.again) {
        turn.again = false;
        const [listing, status, patches] = await Promise.allSettled([
          listFiles(projectId), vcsStatus(projectId), vcsDiff(projectId),
        ]);
        if (listing.status === "fulfilled") {
          setFiles(listing.value.files);
          setDirs(listing.value.dirs);
          setFilesLoaded(true);
          setFilesError(null);
        } else {
          setFilesError(errorText(listing.reason));
        }
        if (status.status === "fulfilled") {
          setChanges(status.value.files);
          setBranch(status.value.branch);
        }
        if (patches.status === "fulfilled") {
          setDiffs(new Map(patches.value.map((d) => [d.file, d])));
        }
      }
    } finally {
      refreshing.current = null;
    }
  }, [projectId, ready, offline]);

  // `filesVersion` moves when anything touches the workspace — the agent, a
  // terminal, a running program, a collaborator. `settledTools` is the same
  // news about the agent's own edits, a second or two sooner.
  const { filesVersion, settledTools } = agent;
  useEffect(() => { void refreshTree(); }, [refreshTree, filesVersion, settledTools]);

  useEffect(() => {
    if (!ready) return;
    let cancelled = false;
    const tick = () => {
      void sandboxStats(projectId)
        .then((s) => { if (!cancelled) setStats(s); })
        .catch(() => { /* meters simply show — */ });
    };
    tick();
    const timer = setInterval(tick, STATS_INTERVAL_MS);
    return () => { cancelled = true; clearInterval(timer); };
  }, [projectId, ready]);

  // Elapsed-time label for the active tab, ticking only while a turn runs.
  useEffect(() => {
    if (!agent.running) { setTurnStartedAt(null); return; }
    setTurnStartedAt((prev) => prev ?? Date.now());
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [agent.running]);

  const elapsedLabel = useMemo(() => {
    if (!agent.running || !turnStartedAt) return undefined;
    const secs = Math.max(0, Math.floor((now - turnStartedAt) / 1000));
    return secs < 60 ? `${secs}s` : `${Math.floor(secs / 60)}m`;
  }, [agent.running, turnStartedAt, now]);

  // ── files ───────────────────────────────────────────────────────────────
  const tabsRef = useRef(tabs);
  const filesRef = useRef(files);
  useEffect(() => { tabsRef.current = tabs; filesRef.current = files; });

  /** Files fetched ahead of a likely click. Dropped as soon as anything changes. */
  const fetchFile = useCallback((path: string) => {
    const known = peeked.current.get(path);
    if (known && Date.now() - known.at < PEEK_MS) return known.content;
    const content = loadFile(projectId, path);
    peeked.current.set(path, { at: Date.now(), content });
    content.catch(() => peeked.current.delete(path));
    return content;
  }, [projectId]);

  const peekFile = useCallback((path: string) => {
    const size = filesRef.current.find((f) => f.path === path)?.size ?? Infinity;
    if (size > PEEK_BYTES || tabsRef.current.some((t) => t.path === path)) return;
    fetchFile(path).catch(() => { /* said if it is really opened */ });
    void loadLanguage(path);
    void loadView(path);
  }, [fetchFile]);

  const showTab = useCallback((path: string) => {
    wantedRef.current = null;
    setOpening(null);
    setActivePath(path);
  }, []);

  const showAsCode = useCallback((path: string, asCode: boolean) => {
    setTabs((prev) => prev.map((t) => (t.path === path ? { ...t, asCode } : t)));
  }, []);
  const readRaw = useCallback((path: string) => readRawFile(projectId, path), [projectId]);
  const downloadOne = useCallback((path: string) => {
    readRaw(path)
      .then((blob) => saveBlob(blob, path.split("/").pop() ?? "file"))
      .catch((err) => setToast(`Couldn't download it. ${errorText(err)}`));
  }, [readRaw]);

  // What is on screen stays until the next file is ready to replace it.
  // Switching first left an empty editor there for a moment.
  const openFile = useCallback(async (rawPath: string, withChanges = false, asCode = withChanges) => {
    const path = toProjectPath(rawPath, filesRef.current);
    const show = () => {
      if (withChanges) setShowDiff(true);
      if (asCode) showAsCode(path, true);
      showTab(path);
    };
    if (tabsRef.current.some((t) => t.path === path)) { show(); return; }
    wantedRef.current = path;
    setOpening(path);
    try {
      const [file] = await Promise.all([fetchFile(path), loadLanguage(path), loadView(path)]);
      setTabs((prev) =>
        prev.some((t) => t.path === path)
          ? prev : [...prev, {
            path, ...file, saved: file.content, dirty: false, stamp: stampOf(filesRef.current, path),
          }]);
      if (wantedRef.current === path) show(); // unless another was clicked since
    } catch (err) {
      const message = errorText(err);
      const name = path.split("/").pop();
      setToast(
        message === "file too large" ? `${name} is too large to open here.`
          : message === "not found" ? `${name} no longer exists.`
              : message);
      if (wantedRef.current === path) { wantedRef.current = null; setOpening(null); }
    }
  }, [fetchFile, showTab, showAsCode]);

  const openPaper = useCallback((path: string) => {
    setShowDiff(false); // a new file is all "added"
    void openFile(path);
  }, [openFile]);

  const openChange = useCallback((path: string) => void openFile(path, true), [openFile]);

  const dropTab = useCallback((path: string) => {
    const remaining = tabsRef.current.filter((t) => t.path !== path);
    setTabs((prev) => prev.filter((t) => t.path !== path));
    setActivePath((current) => (current === path ? remaining.at(-1)?.path ?? null : current));
  }, []);

  const closeTab = useCallback((path: string) => {
    if (!tabsRef.current.find((t) => t.path === path)?.dirty) { dropTab(path); return; }
    setDialog({
      title: "Close without saving?",
      body: `Your changes to ${path} will be lost.`,
      confirmLabel: "Close without saving",
      danger: true,
      onConfirm: () => dropTab(path),
    });
  }, [dropTab]);

  const editTab = useCallback((path: string, content: string) => {
    setTabs((prev) =>
      prev.map((t) => (t.path === path && t.content !== content
        ? { ...t, content, dirty: content !== t.saved } : t)));
  }, []);

  // Follow open files as they change on disk. With unsaved edits the file is
  // left alone and flagged, since either version might be the one to keep.
  useEffect(() => {
    if (!ready) return;
    let cancelled = false;
    for (const { path, viewOnly } of tabsRef.current) {
      if (viewOnly) continue;
      void readFile(projectId, path).then((disk) => {
        if (cancelled) return;
        setTabs((prev) => prev.map((t) => {
          if (t.path !== path || t.saved === disk) return t;
          if (t.content === disk) return { ...t, saved: disk, dirty: false, conflict: undefined };
          return t.dirty
            ? { ...t, conflict: disk }
            : { ...t, content: disk, saved: disk };
        }));
      }).catch((err) => {
        // Deleted elsewhere: nothing left to show, unless there are edits.
        if (cancelled || errorText(err) !== "not found") return;
        if (!tabsRef.current.find((t) => t.path === path)?.dirty) dropTab(path);
      });
    }
    return () => { cancelled = true; };
  }, [filesVersion, settledTools, projectId, ready, dropTab]);

  // The same for pictures and the like, which are only fetched again if changed.
  useEffect(() => {
    if (!ready || !filesLoaded) return;
    for (const { path, viewOnly, stamp } of tabsRef.current) {
      if (!viewOnly) continue;
      const latest = stampOf(files, path);
      if (latest === stamp) continue;
      if (!latest) { dropTab(path); continue; }
      void loadFile(projectId, path).then((file) => {
        setTabs((prev) => prev.map((t) => (t.path === path ? { ...t, ...file, saved: file.content, stamp: latest } : t)));
      }).catch(() => { /* tried again at the next change */ });
    }
  }, [files, filesLoaded, projectId, ready, dropTab]);

  const resolveConflict = useCallback((path: string, keepMine: boolean) => {
    setTabs((prev) => prev.map((t) => {
      if (t.path !== path || t.conflict === undefined) return t;
      return keepMine
        ? { ...t, saved: t.conflict, conflict: undefined }
        : { ...t, content: t.conflict, saved: t.conflict, dirty: false, conflict: undefined };
    }));
  }, []);

  // With nothing open, show the file the agent just wrote.
  const lastWrite = agent.items.findLast((i) =>
    i.kind === "tool" && i.status === "success" && EDIT_TOOLS.has(i.name));
  const lastWriteId = lastWrite?.id;
  const shownWrite = useRef({ chatId: "", id: "" });
  useEffect(() => {
    if (!lastWriteId || shownWrite.current.id === lastWriteId || lastWrite?.kind !== "tool") return;
    const first = shownWrite.current.chatId !== chatId && !agent.running;
    shownWrite.current = { chatId, id: lastWriteId };
    const path = lastWrite.input.filePath ?? lastWrite.input.path;
    // `first` is the stored conversation loading, not something happening now.
    if (!first && typeof path === "string" && tabsRef.current.length === 0) void openFile(path);
  }, [chatId, lastWriteId, lastWrite, agent.running, openFile]);

  const activeTab = tabs.find((t) => t.path === activePath) ?? null;

  const saveTabs = useCallback(async (wanted: OpenTab[]) => {
    for (const { path, content } of wanted) {
      try {
        await writeFile(projectId, path, content);
        // Typing may have continued while it saved; that part is still unsaved.
        setTabs((prev) => prev.map((t) => (t.path === path
          ? { ...t, saved: content, dirty: t.content !== content, conflict: undefined } : t)));
      } catch (err) {
        setToast(`Couldn't save ${path}. ${errorText(err)}`);
        return false;
      }
    }
    void refreshTree();
    return true;
  }, [projectId, refreshTree]);

  const save = useCallback(async () => {
    if (activeTab?.dirty) await saveTabs([activeTab]);
  }, [activeTab, saveTabs]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "s") {
        e.preventDefault();
        void save();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [save]);

  const suggest = useCallback(
    (path: string, before: string, after: string, signal: AbortSignal) =>
      suggestCode(projectId, path, before, after, signal),
    [projectId],
  );

  const download = useCallback(async () => {
    const unsaved = tabsRef.current.filter((t) => t.dirty);
    if (unsaved.length && !offline && !(await saveTabs(unsaved))) return;
    setNotice({ text: "Preparing your files…", busy: true });
    try {
      const leftOut = await downloadProject(projectId, projectName ?? "project");
      const reason = computer ? "very large, or secrets such as .env" : "very large";
      setNotice(leftOut ? {
        text: `Downloaded, without ${leftOut} ${leftOut === 1 ? "file" : "files"} (${reason}).`,
      } : null);
    } catch (err) {
      setNotice(null);
      setToast(`Couldn't download the project. ${errorText(err)}`);
    }
  }, [projectId, projectName, computer, offline, saveTabs]);

  useEffect(() => {
    if (!notice || notice.busy) return;
    const timer = setTimeout(() => setNotice(null), 7000);
    return () => clearTimeout(timer);
  }, [notice]);

  const anyDirty = tabs.some((t) => t.dirty);
  useEffect(() => {
    if (!anyDirty) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [anyDirty]);

  useEffect(() => {
    if (!toast) return;
    const timer = setTimeout(() => setToast(null), 5000);
    return () => clearTimeout(timer);
  }, [toast]);

  // ── file operations ─────────────────────────────────────────────────────
  const newFile = useCallback((dir?: string) => setDialog({
    title: "New file",
    input: {
      label: "New file name", value: dir ? `${dir}/` : "", placeholder: "main.py",
      hint: "Use “/” to put it in a folder, like src/main.py",
    },
    confirmLabel: "Create",
    onConfirm: async (name) => {
      const path = cleanPath(name);
      await writeFile(projectId, path, "", true);
      void refreshTree();
      void openFile(path, false, true); // empty: nothing to preview yet
    },
  }), [projectId, refreshTree, openFile]);

  const newFolder = useCallback((dir?: string) => setDialog({
    title: "New folder",
    input: { label: "New folder name", value: dir ? `${dir}/` : "", placeholder: "src" },
    confirmLabel: "Create",
    onConfirm: async (name) => {
      await createFolder(projectId, cleanPath(name));
      void refreshTree();
    },
  }), [projectId, refreshTree]);

  const renamePath = useCallback((from: string) => setDialog({
    title: "Rename or move",
    input: { label: "Rename to", value: from, hint: "Change the folder part to move it" },
    confirmLabel: "Rename",
    onConfirm: async (name) => {
      const to = cleanPath(name);
      if (to === from) return;
      if (isInside(to, from)) throw new Error("A folder can't be moved into itself.");
      await renameFile(projectId, from, to);
      // Open files keep their tabs, and any unsaved edits in them.
      setTabs((prev) => prev.map((t) => ({ ...t, path: movedPath(t.path, from, to) })));
      setActivePath((p) => p && movedPath(p, from, to));
      void refreshTree();
    },
  }), [projectId, refreshTree]);

  const deletePath = useCallback((path: string, isDir: boolean) => setDialog({
    title: `Delete ${path.split("/").pop()}?`,
    body: isDir
      ? `The folder ${path} and everything in it will be deleted. This can't be undone.`
      : `${path} will be deleted. This can't be undone.`,
    confirmLabel: "Delete",
    danger: true,
    onConfirm: async () => {
      await deleteFile(projectId, path);
      for (const tab of tabsRef.current) if (isInside(tab.path, path)) dropTab(tab.path);
      void refreshTree();
    },
  }), [projectId, dropTab, refreshTree]);

  const run = useCallback(async () => {
    if (!activePath || programRunning) return;
    const command = commandFor(activePath);
    setBottomCollapsed(false);
    setBottomSection("output");
    if (!command) {
      setOutput(
        `Files like ${activePath.split("/").pop()} can't be run directly.\n` +
        "Run works with .py, .js, .mjs, .ts, .sh and .go files. For anything else, use the terminal.",
      );
      return;
    }
    // Run what is on the screen, not what was last saved.
    if (activeTab?.dirty && !(await saveTabs([activeTab]))) return;
    setOutput(`$ ${command}\n`);
    setFigures([]);
    setProgramRunning(true);
    const before = filesRef.current;
    try {
      const result = await execCommand(projectId, command, RUN_TIMEOUT_SECONDS);
      const printed = `${result.stdout}${result.stderr}`;
      const made = await listFiles(projectId).then((r) => r.files, () => []);
      setFigures(made
        .filter((f) => isPicture(f.path)
          && (stampOf(made, f.path) !== stampOf(before, f.path) || printed.includes(`Saved figure to ${f.path}\n`)))
        .slice(0, 12)
        .map((f) => ({ path: f.path, stamp: `${stampOf(made, f.path)} ${Date.now()}` })));
      setOutput(
        `$ ${command}\n${printed}${printed && !printed.endsWith("\n") ? "\n" : ""}` +
        (result.timed_out
          ? `[stopped after ${RUN_TIMEOUT_SECONDS / 60} minutes — use the terminal for programs that keep running]`
          : result.exit_code === 0 ? "[finished]" : `[failed, exit code ${result.exit_code}]`),
      );
    } catch (err) {
      setOutput(`$ ${command}\nCouldn't run it. ${errorText(err)}`);
    } finally {
      setProgramRunning(false);
      void refreshTree();
    }
  }, [projectId, activePath, activeTab, programRunning, saveTabs, refreshTree]);

  const stopSandboxNow = useCallback(async () => {
    try {
      await stopSandbox(projectId);
      setSandbox({ status: "stopped" });
    } catch (err) {
      setToast(`Couldn't stop the sandbox. ${errorText(err)}`);
    }
  }, [projectId]);

  const restartSandbox = useCallback(async () => {
    setBooting(true);
    try {
      await stopSandbox(projectId);
      setSandbox({ status: "stopped" });
    } catch (err) {
      setBooting(false);
      setToast(`Couldn't restart the sandbox. ${errorText(err)}`);
      return;
    }
    await boot();
  }, [projectId, boot]);

  // ── the user's own computer ─────────────────────────────────────────────
  const connectComputer = useCallback(async () => {
    // The files are copied from the disk, so unsaved edits would be left behind.
    const unsaved = tabsRef.current.filter((t) => t.dirty);
    if (unsaved.length && ready && !(await saveTabs(unsaved))) return;
    setConnecting(true);
  }, [ready, saveTabs]);

  const switchToCloud = useCallback(() => setDialog({
    title: "Use the cloud instead?",
    body: "The project will run in its cloud sandbox again, with the latest copy of your files. "
      + "Very large files and secrets such as .env stay only on your computer. "
      + "Nothing on your computer is deleted. The conversation on it isn't carried over.",
    confirmLabel: "Use the cloud",
    onConfirm: async () => {
      await disconnectComputer(projectId);
      onMoved();
    },
  }), [projectId, onMoved]);

  // ── menu bar ────────────────────────────────────────────────────────────
  const menus: Menu[] = useMemo(() => [
    {
      name: "File",
      items: [
        { label: "New File…", onSelect: () => newFile() },
        { label: "New Folder…", onSelect: () => newFolder() },
        "divider",
        { label: "Save", keys: "⌘S", disabled: !activeTab?.dirty, onSelect: () => void save() },
        { label: "Save All", disabled: !anyDirty, onSelect: () => void saveTabs(tabs.filter((t) => t.dirty)) },
        "divider",
        { label: "Rename File…", disabled: !activePath, onSelect: () => { if (activePath) renamePath(activePath); } },
        { label: "Delete File…", disabled: !activePath, onSelect: () => { if (activePath) deletePath(activePath, false); } },
        "divider",
        { label: "Close Tab", disabled: !activePath, onSelect: () => { if (activePath) closeTab(activePath); } },
        "divider",
        { label: "Download as ZIP", disabled: notice?.busy, onSelect: () => void download() },
      ],
    },
    {
      name: "View",
      items: [
        { label: bottomCollapsed ? "Show Terminal" : "Hide Terminal", onSelect: () => setBottomCollapsed((v) => !v) },
        { label: showDiff ? "Hide Changes in Editor" : "Show Changes in Editor", onSelect: () => setShowDiff((v) => !v) },
        { label: suggesting === "on" ? "Turn Off AI Suggestions" : "Turn On AI Suggestions", onSelect: () => setSuggesting(suggesting === "on" ? "off" : "on") },
        "divider",
        { label: isDark ? "Switch to Light Theme" : "Switch to Dark Theme", onSelect: () => setCodeTheme(isDark ? "light" : "dark") },
      ],
    },
    {
      name: "Run",
      items: [
        { label: "Run Active File", disabled: !activePath || programRunning, onSelect: () => void run() },
        "divider",
        ...(computer ? [
          { label: "Move to Another Computer…", onSelect: () => void connectComputer() },
          { label: "Use the Cloud Instead…", onSelect: switchToCloud },
        ] : [
          { label: "Use My Computer…", onSelect: () => void connectComputer() },
          { label: "Restart Sandbox", onSelect: () => void restartSandbox() },
          { label: "Stop Sandbox", onSelect: () => void stopSandboxNow() },
        ]),
      ],
    },
  ], [
    activeTab?.dirty, anyDirty, tabs, activePath, bottomCollapsed, showDiff, isDark,
    programRunning, newFile, newFolder, save, saveTabs, renamePath, deletePath,
    closeTab, run, download, notice?.busy, suggesting, setSuggesting, restartSandbox, stopSandboxNow, computer,
    connectComputer, switchToCloud,
  ]);

  // ── agent ───────────────────────────────────────────────────────────────
  const { send: sendToAgent, stop: stopAgent, unqueue: unqueueFromAgent } = agent;
  const send = useCallback(async (text: string) => {
    try {
      // The agent reads the disk, so unsaved edits would be invisible to it.
      const unsaved = tabsRef.current.filter((t) => t.dirty && t.conflict === undefined);
      if (unsaved.length && !(await saveTabs(unsaved))) return false;
      await sendToAgent(text, model);
      return true;
    } catch (err) {
      setToast(`Your message wasn't sent. ${errorText(err)}`);
      return false;
    }
  }, [sendToAgent, model, saveTabs]);

  const stop = useCallback(() => {
    stopAgent()
      // Back into the message box, so nothing is sent unasked or lost.
      .then((unsent) => {
        if (unsent.length) setDraft((draft) => [...unsent, draft].filter(Boolean).join("\n\n"));
      })
      .catch((err) => setToast(`Couldn't stop the agent. ${errorText(err)}`));
  }, [stopAgent, setDraft]);

  const unqueue = useCallback((messageId: string) => {
    unqueueFromAgent(messageId).catch((err) => setToast(errorText(err)));
  }, [unqueueFromAgent]);

  const newChat = useCallback(async () => {
    try {
      const chat = await createChat(projectId);
      setRememberedChat(chat.id);
      setChats(await listChats(projectId));
    } catch (err) {
      setToast(errorText(err));
    }
  }, [projectId, setRememberedChat]);

  const removeChat = useCallback((id: string) => {
    const tab = chatTabs.find((c) => c.id === id);
    if (!tab) return;
    const close = async () => {
      try {
        await closeChat(projectId, id);
        setChats(await listChats(projectId));
      } catch (err) {
        setToast(`Couldn't close the chat. ${errorText(err)}`);
      }
    };
    // Nothing has been said in it, so there is nothing to lose.
    if (!chats.find((c) => c.id === id)?.title && !tab.running && (id !== chatId || !agent.items.length)) {
      void close();
      return;
    }
    setDialog({
      title: `Close “${tab.name}”?`,
      body: `${tab.running ? "Its agent will be stopped and the" : "The"} conversation will be deleted. Your files stay as they are.`,
      confirmLabel: "Close chat",
      danger: true,
      onConfirm: close,
    });
  }, [projectId, chatTabs, chats, chatId, agent.items.length]);

  const applyMode = useCallback((auto: boolean) => {
    setMode(auto ? "auto" : "manual");
    // Applies to every run in progress too, including any request now on screen.
    setAgentMode(projectId, auto).catch((err) => setToast(errorText(err)));
  }, [setMode, projectId]);

  const changeMode = useCallback((auto: boolean) => {
    if (!auto || !computer) { applyMode(auto); return; }
    setDialog({
      title: `Let the agent act on ${computer.name} without asking?`,
      body: "It will run commands on your real computer on its own, including installing software, "
        + "using the internet and changing files outside the project folder.",
      confirmLabel: "Allow without asking",
      danger: true,
      onConfirm: () => applyMode(true),
    });
  }, [applyMode, computer]);

  // In auto mode an approval should never reach the screen. One that does has
  // lost its approver (the server restarted), so ask for a new one.
  const stranded = autonomous && agent.permissions.length > 0;
  useEffect(() => {
    if (stranded) setAgentMode(projectId, true).catch(() => { /* the card is still there to click */ });
  }, [stranded, projectId]);

  const newProject = useCallback(() => setDialog({
    title: "New code project",
    input: { label: "Project name", placeholder: "My project" },
    confirmLabel: "Create",
    onConfirm: async (name) => {
      const project = await createCodeProject(name);
      router.push(`/code/${project.id}`);
    },
  }), [router]);

  const userInitials = useMemo(() => {
    const user = getStoredUser();
    const source = user?.name || user?.email || "";
    const initials = source
      .split(/[\s@._-]+/).filter(Boolean).slice(0, 2)
      .map((p) => p[0]?.toUpperCase() ?? "").join("");
    return initials || "?";
  }, []);

  const tabProjects = useMemo(() => {
    const known = projects.map((p) => ({ id: p.id, name: p.name }));
    // The current project may not be in the list yet (just created, or shared).
    return known.some((p) => p.id === projectId)
      ? known
      : [{ id: projectId, name: projectName ?? "Project" }, ...known];
  }, [projects, projectId, projectName]);

  const dialogs = (
    <>
      {connecting && (
        <CodeConnectDialog
          projectId={projectId}
          pairedAt={computer?.paired_at}
          onConnected={onMoved}
          onClose={() => setConnecting(false)}
        />
      )}
      {dialog && <CodeDialog request={dialog} onClose={() => setDialog(null)} />}
    </>
  );

  // ── gates ───────────────────────────────────────────────────────────────
  if (booting) {
    return (
      <div className="code-root flex h-full items-center justify-center">
        <div className="c-fade text-center">
          <Loader2 className="mx-auto h-5 w-5 animate-spin" style={{ color: "var(--c-acc)" }} />
          <p className="mt-4 text-[14px] font-medium">
            {computer ? "Connecting…" : "Starting your sandbox…"}
          </p>
          <p className="mt-1 text-[12.5px]" style={{ color: "var(--c-faint)" }}>
            First start takes a few seconds while the container boots.
          </p>
        </div>
      </div>
    );
  }

  if (!ready && !offline) {
    return (
      <div className="code-root relative flex h-full items-center justify-center p-6">
        <div className="max-w-md text-center">
          <p className="text-[15px] font-semibold">
            {bootError ? "Couldn't start the sandbox" : "The sandbox is stopped"}
          </p>
          <p className="mt-2 text-[13px] leading-relaxed" style={{ color: "var(--c-dim)" }}>
            {bootError
              ?? "Sandboxes stop when they aren't being used. Your files and conversation are kept."}
          </p>
          <div className="mt-4 flex justify-center gap-2">
            <button
              onClick={() => void boot()}
              className="c-btn-main"
            >
              {bootError ? "Try again" : "Start sandbox"}
            </button>
            <button
              onClick={() => setConnecting(true)}
              className="c-btn"
            >
              Use my computer
            </button>
            <button
              onClick={() => router.push("/dashboard")}
              className="c-btn"
            >
              All projects
            </button>
          </div>
        </div>
        {dialogs}
      </div>
    );
  }

  return (
    <div className="code-root relative flex h-full flex-col">
      <CodeTopBar
        projects={tabProjects}
        activeId={projectId}
        agentRunning={chatTabs.some((c) => c.running)}
        needsApproval={chatTabs.some((c) => c.asking)}
        elapsedLabel={elapsedLabel}
        menus={<CodeMenuBar menus={menus} />}
        models={models}
        model={model}
        onModelChange={setModel}
        onNewProject={newProject}
        userInitials={userInitials}
      />

      {offline && (
        <div
          role="status"
          className="c-rise mx-3 mb-2 flex flex-none flex-wrap items-center gap-x-4 gap-y-2 rounded-xl px-4 py-3 text-[13px]"
          style={{ background: "var(--c-elev)" }}
        >
          <div className="min-w-[240px] flex-1">
            <p className="font-semibold">{computer?.name ?? "Your computer"} isn&apos;t connected</p>
            <p style={{ color: "var(--c-dim)" }}>
              You can read the last copy of your files. To edit, run or chat, run this on that computer:
            </p>
          </div>
          <div className="min-w-[320px] flex-1">
            <CopyableCommand command={RECONNECT_COMMAND} label="Copy command" />
          </div>
          <button
            onClick={() => setConnecting(true)}
            className="c-btn"
          >
            Connect with a code
          </button>
          <button
            onClick={switchToCloud}
            className="c-btn"
          >
            Use the cloud instead
          </button>
        </div>
      )}

      <div className="flex min-h-0 flex-1">
        <CodeRail view={railView} onChange={setRailView} changeCount={changes.length} />

        <Pane name="explorer" className="min-h-0">
          <CodeExplorer
            view={railView}
            files={files}
            dirs={dirs}
            loaded={filesLoaded}
            error={filesError}
            changes={changes}
            openPath={opening ?? activePath}
            onOpen={railView === "git" ? openChange : openFile}
            onPeek={peekFile}
            onNewFile={newFile}
            onNewFolder={newFolder}
            onRename={renamePath}
            onDelete={deletePath}
            onRefresh={() => void refreshTree()}
            stats={stats}
            sandboxStatus={sandbox.status}
            computer={computer}
            onUseComputer={() => void connectComputer()}
          />
        </Pane>

        <PaneResizer pane="explorer" />

        <main className="c-sheet flex min-w-0 flex-1 flex-col">
          <div className="flex min-h-0 flex-1 flex-col">
            <CodeEditorPane
              tabs={tabs}
              activePath={activePath}
              diffs={diffs}
              showDiff={showDiff}
              agentEditing={agent.running}
              readOnly={offline}
              onSelect={showTab}
              onClose={closeTab}
              onChange={editTab}
              onToggleDiff={() => setShowDiff((v) => !v)}
              onCursor={setCursor}
              onResolveConflict={resolveConflict}
              onNewFile={() => newFile()}
              onAsCode={showAsCode}
              readRaw={readRaw}
              onDownload={downloadOne}
              suggest={suggesting === "on" && ready ? suggest : null}
              actions={
                <>
                  <button
                    onClick={() => void save()}
                    disabled={!activeTab?.dirty || !ready}
                    className="c-hover flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-[12.5px] disabled:opacity-40"
                    style={{ color: "var(--c-dim)" }}
                    title="Save (⌘S)"
                  >
                    <Save className="h-3.5 w-3.5" /> Save
                  </button>
                  {!(activePath && viewOf(activePath)) && <button
                    onClick={() => void run()}
                    disabled={!activePath || programRunning || !ready}
                    className="c-btn-main ml-1"
                    title="Run this file"
                  >
                    {programRunning
                      ? <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      : <Play className="h-3.5 w-3.5" />}
                    {programRunning ? "Running" : "Run"}
                  </button>}
                </>
              }
            />
          </div>

          {!bottomCollapsed && !offline && (
            <PaneResizer pane="bottom" invert />
          )}
          {!offline && <Pane name="bottom" collapsed={bottomCollapsed ? 44 : undefined}><CodeBottomPanel
            projectId={projectId}
            ready={ready}
            output={output}
            figures={figures}
            onOpenFile={openFile}
            readRaw={readRaw}
            running={programRunning}
            section={bottomSection}
            onSection={setBottomSection}
            collapsed={bottomCollapsed}
            onToggleCollapsed={() => setBottomCollapsed((v) => !v)}
          /></Pane>}
        </main>

        <PaneResizer pane="agent" invert />

        <Pane name="agent" className="min-h-0 pr-2">
          <CodeAgentPanel
            key={chatId}
            projectId={projectId}
            tabs={(
              <CodeChatTabs
                chats={chatTabs}
                activeId={chatId}
                ready={ready}
                onSelect={setRememberedChat}
                onNew={() => void newChat()}
                onClose={removeChat}
              />
            )}
            items={agent.items}
            waitingMessages={agent.waitingMessages}
            draft={drafts[chatId] ?? ""}
            setDraft={setDraft}
            permissions={agent.permissions}
            questions={agent.questions}
            running={agent.running}
            waiting={agent.waiting}
            connectionError={agent.connectionError}
            todos={agent.todos}
            files={files}
            ready={ready && !!chatId}
            autonomous={autonomous}
            onAutonomousChange={changeMode}
            onSend={send}
            onStop={stop}
            onUnqueue={unqueue}
            onAnswer={(id, reply) => {
              agent.answerPermission(id, reply).catch((err) => setToast(errorText(err)));
            }}
            onAnswerQuestion={(id, answers) => {
              agent.answerAgentQuestion(id, answers).catch((err) => setToast(errorText(err)));
            }}
            onOpenFile={openChange}
            onOpenPaper={openPaper}
            onFilesChanged={refreshTree}
            onError={setToast}
          />
        </Pane>
      </div>

      <CodeStatusBar
        sandboxStatus={sandbox.status}
        computerName={computer?.name}
        branch={branch}
        changeCount={changes.length}
        cursor={cursor}
        language={languageLabel(activePath)}
        contextTokens={agent.contextTokens}
      />

      {dialogs}

      {notice && !toast && (
        <div
          role="status"
          className="c-pop fixed inset-x-0 bottom-12 z-50 mx-auto flex w-fit max-w-[min(560px,90vw)] items-center gap-2.5 px-4 py-2.5 text-[13px]"
        >
          {notice.busy && <Loader2 className="h-4 w-4 flex-none animate-spin" style={{ color: "var(--c-acc)" }} />}
          {notice.text}
        </div>
      )}

      {toast && (
        <div
          role="alert"
          className="c-pop fixed inset-x-0 bottom-12 z-50 mx-auto flex w-fit max-w-[min(560px,90vw)] items-center gap-2.5 px-4 py-2.5 text-[13px]"
        >
          <CircleAlert className="h-4 w-4 flex-none" style={{ color: "var(--c-red)" }} />
          {toast}
        </div>
      )}
    </div>
  );
}

const RUN_TIMEOUT_SECONDS = 120;

/** How to run a file, by extension. Unknown types get no run command. */
type LoadedFile = Pick<OpenTab, "content" | "blob" | "viewOnly">;

/** A file in the form it will be shown in. */
async function loadFile(projectId: string, path: string): Promise<LoadedFile> {
  if (isBinary(path)) return { content: "", blob: await readRawFile(projectId, path), viewOnly: true };
  try {
    return { content: await readFile(projectId, path) };
  } catch (err) {
    const problem = errorText(err);
    if (problem === "binary file") return { content: "", viewOnly: true };
    // Too much to edit, but a table or a notebook can still be looked at.
    if (problem === "file too large" && ["table", "notebook"].includes(viewOf(path) ?? "")) {
      return { content: await (await readRawFile(projectId, path)).text(), viewOnly: true };
    }
    throw err;
  }
}

/** Changes when the file does. */
function stampOf(files: CodeFile[], path: string): string | undefined {
  const file = files.find((f) => f.path === path);
  return file && `${file.size}:${file.mtime}`;
}

function commandFor(path: string): string | null {
  const quoted = `'${path.replace(/'/g, "'\\''")}'`;
  if (path.endsWith(".py")) return `python3 ${quoted}`;
  if (path.endsWith(".js") || path.endsWith(".mjs")) return `node ${quoted}`;
  if (path.endsWith(".ts")) return `node --experimental-strip-types ${quoted}`;
  if (path.endsWith(".sh")) return `bash ${quoted}`;
  if (path.endsWith(".go")) return `go run ${quoted}`;
  return null;
}
