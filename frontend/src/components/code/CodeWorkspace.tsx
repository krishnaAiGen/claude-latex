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
import { Loader2, Play, RefreshCw, Save, Square } from "lucide-react";

import { getStoredUser } from "@/lib/auth";
import {
  type CodeFile,
  type CodeProject,
  type SandboxState,
  type SandboxStats,
  type VcsFileDiff,
  type VcsFileStatus,
  createCodeProject,
  execCommand,
  getSandbox,
  listCodeProjects,
  listFiles,
  listModels,
  readFile,
  sandboxStats,
  sendMessage,
  startSandbox,
  stopSandbox,
  vcsDiff,
  vcsStatus,
  writeFile,
  interrupt,
} from "@/lib/codeApi";
import { useCodeAgent } from "@/lib/hooks/useCodeAgent";

import CodeAgentPanel from "./CodeAgentPanel";
import CodeBottomPanel from "./CodeBottomPanel";
import CodeEditorPane, { type OpenTab, languageLabel } from "./CodeEditorPane";
import CodeExplorer from "./CodeExplorer";
import CodeRail, { type RailView } from "./CodeRail";
import CodeStatusBar from "./CodeStatusBar";
import CodeTopBar from "./CodeTopBar";
import "./code-mode.css";

interface Props {
  projectId: string;
  projectName?: string;
}

/** How often the resource meters refresh. Each poll costs a ~1s Docker read. */
const STATS_INTERVAL_MS = 5000;

export default function CodeWorkspace({ projectId, projectName }: Props) {
  const router = useRouter();

  const [sandbox, setSandbox] = useState<SandboxState>({ status: "stopped" });
  const [booting, setBooting] = useState(true);
  const [bootError, setBootError] = useState<string | null>(null);
  const ready = sandbox.status === "ready";

  const [files, setFiles] = useState<CodeFile[]>([]);
  const [changes, setChanges] = useState<VcsFileStatus[]>([]);
  const [branch, setBranch] = useState<string | null>(null);
  const [diffs, setDiffs] = useState<Map<string, VcsFileDiff>>(new Map());
  const [stats, setStats] = useState<SandboxStats | null>(null);

  const [tabs, setTabs] = useState<OpenTab[]>([]);
  const [activePath, setActivePath] = useState<string | null>(null);
  const [showDiff, setShowDiff] = useState(true);
  const [cursor, setCursor] = useState<{ line: number; col: number } | null>(null);

  const [railView, setRailView] = useState<RailView>("files");
  const [bottomCollapsed, setBottomCollapsed] = useState(false);
  const [output, setOutput] = useState("");
  const [toast, setToast] = useState<string | null>(null);

  const [projects, setProjects] = useState<CodeProject[]>([]);
  const [models, setModels] = useState<{ id: string; label: string }[]>([]);
  const [model, setModel] = useState("");
  const [autonomous, setAutonomous] = useState(false);
  const [turnStartedAt, setTurnStartedAt] = useState<number | null>(null);
  const [now, setNow] = useState(() => Date.now());

  const agent = useCodeAgent(projectId, ready);

  // ── boot ────────────────────────────────────────────────────────────────
  useEffect(() => {
    let cancelled = false;
    setBooting(true);
    setBootError(null);
    (async () => {
      try {
        const existing = await getSandbox(projectId);
        const state = existing.status === "ready" ? existing : await startSandbox(projectId);
        if (!cancelled) setSandbox(state);
      } catch (err) {
        if (!cancelled) setBootError((err as Error).message);
      } finally {
        if (!cancelled) setBooting(false);
      }
    })();
    return () => { cancelled = true; };
  }, [projectId]);

  useEffect(() => {
    void listCodeProjects().then(setProjects).catch(() => { /* tabs are a nicety */ });
  }, []);

  useEffect(() => {
    void listModels(projectId)
      .then((r) => { setModels(r.models); setModel((m) => m || r.default); })
      .catch(() => { /* picker stays empty */ });
  }, [projectId]);

  // ── workspace data ──────────────────────────────────────────────────────
  const refreshTree = useCallback(async () => {
    if (!ready) return;
    const [fileList, status, patches] = await Promise.allSettled([
      listFiles(projectId), vcsStatus(projectId), vcsDiff(projectId),
    ]);
    if (fileList.status === "fulfilled") setFiles(fileList.value);
    if (status.status === "fulfilled") {
      setChanges(status.value.files);
      setBranch(status.value.branch);
    }
    if (patches.status === "fulfilled") {
      setDiffs(new Map(patches.value.map((d) => [d.file, d])));
    }
  }, [projectId, ready]);

  useEffect(() => { void refreshTree(); }, [refreshTree]);

  // The agent edits files directly in the sandbox, so the tree goes stale
  // whenever a tool settles or a turn ends.
  const settledTools = agent.items.filter(
    (i) => i.kind === "tool" && i.status !== "running",
  ).length;
  useEffect(() => { void refreshTree(); }, [settledTools, agent.running, refreshTree]);

  // Belt and braces: poll while the agent is working. Refreshing purely on
  // tool-settled events assumes every write is attributable to a tool we saw
  // settle, and a missed event leaves the tree quietly wrong — which looks
  // like the agent silently failing.
  useEffect(() => {
    if (!agent.running || !ready) return;
    const timer = setInterval(() => { void refreshTree(); }, 4000);
    return () => clearInterval(timer);
  }, [agent.running, ready, refreshTree]);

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
  const openFile = useCallback(async (path: string) => {
    setActivePath(path);
    if (tabs.some((t) => t.path === path)) return;
    try {
      const content = await readFile(projectId, path);
      setTabs((prev) =>
        prev.some((t) => t.path === path) ? prev : [...prev, { path, content, dirty: false }]);
    } catch (err) {
      setToast((err as Error).message);
      setActivePath((p) => (p === path ? null : p));
    }
  }, [projectId, tabs]);

  const closeTab = useCallback((path: string) => {
    setTabs((prev) => {
      const remaining = prev.filter((t) => t.path !== path);
      setActivePath((current) =>
        current === path ? (remaining.at(-1)?.path ?? null) : current);
      return remaining;
    });
  }, []);

  const editTab = useCallback((path: string, content: string) => {
    setTabs((prev) =>
      prev.map((t) => (t.path === path ? { ...t, content, dirty: true } : t)));
  }, []);

  // Reload an open file when the agent changes it underneath us, but never
  // while the user has unsaved edits — that would silently discard their work.
  const changeKey = changes.map((c) => `${c.file}:${c.additions}:${c.deletions}`).join("|");
  const tabsRef = useRef(tabs);
  tabsRef.current = tabs;
  useEffect(() => {
    if (!ready) return;
    let cancelled = false;
    (async () => {
      for (const tab of tabsRef.current) {
        if (tab.dirty) continue;
        try {
          const fresh = await readFile(projectId, tab.path);
          if (cancelled) return;
          setTabs((prev) => prev.map((t) =>
            t.path === tab.path && !t.dirty && t.content !== fresh
              ? { ...t, content: fresh }
              : t));
        } catch {
          /* the file may have been deleted; the tree refresh will show that */
        }
      }
    })();
    return () => { cancelled = true; };
  }, [changeKey, projectId, ready]);

  const activeTab = tabs.find((t) => t.path === activePath) ?? null;

  const save = useCallback(async () => {
    if (!activeTab?.dirty) return;
    try {
      await writeFile(projectId, activeTab.path, activeTab.content);
      setTabs((prev) => prev.map((t) =>
        t.path === activeTab.path ? { ...t, dirty: false } : t));
      void refreshTree();
    } catch (err) {
      setToast((err as Error).message);
    }
  }, [projectId, activeTab, refreshTree]);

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

  useEffect(() => {
    if (!toast) return;
    const timer = setTimeout(() => setToast(null), 5000);
    return () => clearTimeout(timer);
  }, [toast]);

  const run = useCallback(async () => {
    if (!activePath) return;
    const command = commandFor(activePath);
    if (!command) {
      setOutput(`No run command is configured for ${activePath}.`);
      setBottomCollapsed(false);
      return;
    }
    setBottomCollapsed(false);
    setOutput(`$ ${command}\n…`);
    try {
      const result = await execCommand(projectId, command, 120);
      setOutput(
        `$ ${command}\n${result.stdout}${result.stderr}` +
        (result.timed_out ? "\n[timed out]" : `\n[exit ${result.exit_code}]`),
      );
    } catch (err) {
      setOutput(`Failed to run: ${(err as Error).message}`);
    }
  }, [projectId, activePath]);

  // ── agent ───────────────────────────────────────────────────────────────
  const send = useCallback((text: string) => {
    agent.markRunning();
    setTurnStartedAt(Date.now());
    void sendMessage(projectId, text, autonomous ? "autonomous" : "manual")
      .then((res) => agent.syncSession(res.session_id))
      .catch((err) => {
        setToast((err as Error).message);
        agent.markStopped();
      });
  }, [projectId, autonomous, agent]);

  const stop = useCallback(() => {
    void interrupt(projectId).finally(() => agent.markStopped());
  }, [projectId, agent]);

  const newProject = useCallback(() => {
    const name = window.prompt("Name your new code project");
    if (!name?.trim()) return;
    void createCodeProject(name.trim())
      .then((p) => router.push(`/code/${p.id}`))
      .catch((err) => setToast((err as Error).message));
  }, [router]);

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

  // ── gates ───────────────────────────────────────────────────────────────
  if (booting || (!ready && !bootError)) {
    return (
      <div className="code-root flex h-full items-center justify-center">
        <div className="text-center">
          <Loader2 className="mx-auto h-5 w-5 animate-spin" style={{ color: "var(--c-acc)" }} />
          <p className="mt-3 text-[13px]" style={{ color: "var(--c-ink)" }}>
            Starting your sandbox…
          </p>
          <p className="mt-1 text-[11.5px]" style={{ color: "var(--c-faint)" }}>
            First start takes a few seconds while the container boots.
          </p>
        </div>
      </div>
    );
  }

  if (bootError && !ready) {
    return (
      <div className="code-root flex h-full items-center justify-center p-6">
        <div className="max-w-md text-center">
          <p className="text-[13px]" style={{ color: "var(--c-red)" }}>
            Couldn&apos;t start the sandbox
          </p>
          <p className="mt-2 text-[11.5px]" style={{ color: "var(--c-dim)" }}>{bootError}</p>
          <button
            onClick={() => window.location.reload()}
            className="mt-4 rounded px-3 py-1.5 text-[12px] font-semibold"
            style={{ background: "var(--c-acc)", color: "#fff" }}
          >
            Try again
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="code-root flex h-full flex-col">
      <CodeTopBar
        projects={tabProjects}
        activeId={projectId}
        agentRunning={agent.running}
        needsApproval={agent.pending.length > 0}
        elapsedLabel={elapsedLabel}
        models={models}
        model={model}
        onModelChange={setModel}
        onNewProject={newProject}
        userInitials={userInitials}
      />

      <div className="flex min-h-0 flex-1">
        <CodeRail view={railView} onChange={setRailView} changeCount={changes.length} />

        <CodeExplorer
          view={railView}
          projectName={projectName ?? "workspace"}
          branch={branch}
          files={files}
          changes={changes}
          openPath={activePath}
          onOpen={openFile}
          stats={stats}
          sandboxStatus={sandbox.status}
        />

        <main className="flex min-w-0 flex-1 flex-col">
          <div className="flex min-h-0 flex-1 flex-col">
            <CodeEditorPane
              tabs={tabs}
              activePath={activePath}
              diffs={diffs}
              showDiff={showDiff}
              agentEditing={agent.running}
              onSelect={setActivePath}
              onClose={closeTab}
              onChange={editTab}
              onToggleDiff={() => setShowDiff((v) => !v)}
              onCursor={setCursor}
              actions={
                <>
                  <button
                    onClick={save}
                    disabled={!activeTab?.dirty}
                    className="flex items-center gap-1 rounded px-1.5 py-1 text-[10.5px] disabled:opacity-30"
                    style={{ color: "var(--c-dim)" }}
                    title="Save (⌘S)"
                  >
                    <Save className="h-3 w-3" />
                  </button>
                  <button
                    onClick={run}
                    disabled={!activePath}
                    className="flex items-center gap-1 rounded px-1.5 py-1 text-[10.5px] disabled:opacity-30"
                    style={{ color: "var(--c-dim)" }}
                    title="Run this file"
                  >
                    <Play className="h-3 w-3" />
                  </button>
                  <button
                    onClick={() => void refreshTree()}
                    className="flex items-center gap-1 rounded px-1.5 py-1 text-[10.5px]"
                    style={{ color: "var(--c-dim)" }}
                    title="Refresh the workspace"
                  >
                    <RefreshCw className="h-3 w-3" />
                  </button>
                  <button
                    onClick={async () => {
                      await stopSandbox(projectId);
                      setSandbox({ status: "stopped" });
                    }}
                    className="flex items-center gap-1 rounded px-1.5 py-1 text-[10.5px]"
                    style={{ color: "var(--c-faint)" }}
                    title="Stop the sandbox"
                  >
                    <Square className="h-3 w-3" />
                  </button>
                </>
              }
            />
          </div>

          <CodeBottomPanel
            projectId={projectId}
            ready={ready}
            output={output}
            collapsed={bottomCollapsed}
            onToggleCollapsed={() => setBottomCollapsed((v) => !v)}
          />
        </main>

        <CodeAgentPanel
          items={agent.items}
          pending={agent.pending}
          running={agent.running}
          streamError={agent.streamError}
          todos={agent.todos}
          modelLabel={models.find((m) => m.id === model)?.label ?? "model"}
          files={files}
          ready={ready}
          autonomous={autonomous}
          onAutonomousChange={setAutonomous}
          onSend={send}
          onStop={stop}
          onAnswer={agent.answer}
          onOpenFile={openFile}
        />
      </div>

      <CodeStatusBar
        sandboxStatus={sandbox.status}
        branch={branch}
        changeCount={changes.length}
        cursor={cursor}
        language={languageLabel(activePath)}
        contextTokens={null}
        contextWindow={null}
      />

      {toast && (
        <div
          className="fixed bottom-10 left-1/2 z-50 -translate-x-1/2 rounded-lg border px-3 py-2 text-[12px] shadow-xl"
          style={{ background: "var(--c-elev)", borderColor: "var(--c-red)", color: "var(--c-ink)" }}
        >
          {toast}
        </div>
      )}
    </div>
  );
}

/** How to run a file, by extension. Unknown types get no run command. */
function commandFor(path: string): string | null {
  const quoted = `'${path.replace(/'/g, "'\\''")}'`;
  if (path.endsWith(".py")) return `python3 ${quoted}`;
  if (path.endsWith(".js") || path.endsWith(".mjs")) return `node ${quoted}`;
  if (path.endsWith(".ts")) return `node --experimental-strip-types ${quoted}`;
  if (path.endsWith(".sh")) return `bash ${quoted}`;
  if (path.endsWith(".go")) return `go run ${quoted}`;
  return null;
}
