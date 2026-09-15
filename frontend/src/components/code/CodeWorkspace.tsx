"use client";

/**
 * The code-mode workspace: file tree, editor, terminal, agent chat.
 *
 * Every panel reads from the sandbox through the backend, so the whole thing
 * is gated on the sandbox being ready. Starting one is a cold container boot,
 * which is why that state is surfaced explicitly rather than hidden behind a
 * spinner that looks like a hang.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { FileCode, FolderOpen, Play, RefreshCw, Square, Terminal as TerminalIcon } from "lucide-react";

import CodeChat from "@/components/code/CodeChat";
import CodeTerminal from "@/components/code/CodeTerminal";
import {
  type CodeFile,
  type SandboxState,
  execCommand,
  getSandbox,
  listFiles,
  readFile,
  startSandbox,
  stopSandbox,
  writeFile,
} from "@/lib/codeApi";

interface Props {
  projectId: string;
  projectName?: string;
}

export default function CodeWorkspace({ projectId, projectName }: Props) {
  const [sandbox, setSandbox] = useState<SandboxState>({ status: "stopped" });
  const [booting, setBooting] = useState(false);
  const [files, setFiles] = useState<CodeFile[]>([]);
  const [openPath, setOpenPath] = useState<string | null>(null);
  const [content, setContent] = useState("");
  const [dirty, setDirty] = useState(false);
  const [bottomTab, setBottomTab] = useState<"terminal" | "output">("terminal");
  const [output, setOutput] = useState("");
  const [error, setError] = useState<string | null>(null);
  const ready = sandbox.status === "ready";

  const refreshFiles = useCallback(async () => {
    if (!ready) return;
    try {
      setFiles(await listFiles(projectId));
    } catch {
      /* a transient tree refresh failure is not worth interrupting the user */
    }
  }, [projectId, ready]);

  // Boot the sandbox on open. This is the expensive step — a cold container —
  // so it runs once and the UI reports progress rather than blocking silently.
  useEffect(() => {
    let cancelled = false;
    (async () => {
      setBooting(true);
      setError(null);
      try {
        const existing = await getSandbox(projectId);
        const state = existing.status === "ready" ? existing : await startSandbox(projectId);
        if (!cancelled) setSandbox(state);
      } catch (err) {
        if (!cancelled) setError((err as Error).message);
      } finally {
        if (!cancelled) setBooting(false);
      }
    })();
    return () => { cancelled = true; };
  }, [projectId]);

  useEffect(() => { void refreshFiles(); }, [refreshFiles]);

  const open = async (path: string) => {
    try {
      const text = await readFile(projectId, path);
      setOpenPath(path);
      setContent(text);
      setDirty(false);
      setError(null);
    } catch (err) {
      setError((err as Error).message);
    }
  };

  const save = useCallback(async () => {
    if (!openPath || !dirty) return;
    try {
      await writeFile(projectId, openPath, content);
      setDirty(false);
      void refreshFiles();
    } catch (err) {
      setError((err as Error).message);
    }
  }, [projectId, openPath, content, dirty, refreshFiles]);

  // Ctrl/Cmd-S saves, because a code editor that only saves on blur loses work.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key === "s") {
        e.preventDefault();
        void save();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [save]);

  const run = async () => {
    if (!openPath) return;
    setBottomTab("output");
    setOutput(`$ running ${openPath}…\n`);
    const command = commandFor(openPath);
    if (!command) {
      setOutput(`No run command is configured for ${openPath}.`);
      return;
    }
    try {
      const result = await execCommand(projectId, command, 120);
      setOutput(
        `$ ${command}\n${result.stdout}${result.stderr}` +
        (result.timed_out ? "\n[timed out]" : `\n[exit ${result.exit_code}]`),
      );
    } catch (err) {
      setOutput(`Failed to run: ${(err as Error).message}`);
    }
  };

  const tree = useMemo(() => groupByFolder(files), [files]);

  if (booting || (!ready && !error)) {
    return (
      <div className="flex h-full items-center justify-center bg-[var(--bg)]">
        <div className="text-center">
          <RefreshCw className="mx-auto h-5 w-5 animate-spin text-[var(--ink-3)]" />
          <p className="mt-3 text-sm text-[var(--ink-2)]">Starting your sandbox…</p>
          <p className="mt-1 text-xs text-[var(--ink-3)]">
            First start takes a few seconds while the container boots.
          </p>
        </div>
      </div>
    );
  }

  if (error && !ready) {
    return (
      <div className="flex h-full items-center justify-center bg-[var(--bg)] p-6">
        <div className="max-w-md text-center">
          <p className="text-sm text-red-300">Couldn&apos;t start the sandbox</p>
          <p className="mt-2 text-xs text-[var(--ink-3)]">{error}</p>
          <button
            onClick={() => window.location.reload()}
            className="mt-4 rounded bg-[var(--accent)] px-3 py-1.5 text-xs font-medium text-white"
          >
            Try again
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="flex h-full bg-[var(--bg)] text-[var(--ink-2)]">
      {/* file tree */}
      <aside className="flex w-56 shrink-0 flex-col border-r border-[var(--rule)]">
        <div className="flex items-center justify-between border-b border-[var(--rule)] px-3 py-2">
          <span className="flex items-center gap-1.5 text-xs font-medium text-[var(--ink-2)]">
            <FolderOpen className="h-3.5 w-3.5" />
            {projectName ?? "Files"}
          </span>
          <button onClick={refreshFiles} title="Refresh" className="text-[var(--ink-3)] hover:text-[var(--ink-2)]">
            <RefreshCw className="h-3 w-3" />
          </button>
        </div>
        <div className="flex-1 overflow-y-auto py-1">
          {files.length === 0 && (
            <p className="px-3 py-2 text-[11px] text-[var(--ink-4)]">
              Empty project. Ask the agent to scaffold something.
            </p>
          )}
          {tree.map(([folder, entries]) => (
            <div key={folder}>
              {folder && (
                <p className="px-3 pt-2 text-[10px] font-medium uppercase tracking-wide text-[var(--ink-4)]">
                  {folder}
                </p>
              )}
              {entries.map((file) => (
                <button
                  key={file.path}
                  onClick={() => open(file.path)}
                  className={`flex w-full items-center gap-1.5 px-3 py-1 text-left text-[11px] hover:bg-[var(--bg-2)] ${
                    openPath === file.path ? "bg-[var(--bg-2)] text-[var(--ink)]" : "text-[var(--ink-3)]"
                  }`}
                >
                  <FileCode className="h-3 w-3 shrink-0 text-[var(--ink-4)]" />
                  <span className="truncate">{file.path.split("/").pop()}</span>
                </button>
              ))}
            </div>
          ))}
        </div>
        <button
          onClick={async () => { await stopSandbox(projectId); setSandbox({ status: "stopped" }); }}
          className="flex items-center gap-1.5 border-t border-[var(--rule)] px-3 py-2 text-[11px] text-[var(--ink-3)] hover:text-[var(--ink-2)]"
        >
          <Square className="h-3 w-3" /> Stop sandbox
        </button>
      </aside>

      {/* editor + bottom panel */}
      <main className="flex min-w-0 flex-1 flex-col">
        <div className="flex items-center gap-2 border-b border-[var(--rule)] px-3 py-1.5">
          <span className="truncate font-mono text-[11px] text-[var(--ink-3)]">
            {openPath ?? "No file open"}
            {dirty && <span className="ml-1 text-amber-400">●</span>}
          </span>
          <div className="ml-auto flex items-center gap-1.5">
            <button
              onClick={save}
              disabled={!dirty}
              className="rounded px-2 py-0.5 text-[11px] text-[var(--ink-2)] hover:bg-[var(--bg-3)] disabled:opacity-30"
            >
              Save
            </button>
            <button
              onClick={run}
              disabled={!openPath}
              className="flex items-center gap-1 rounded bg-[var(--bg-3)] px-2 py-0.5 text-[11px] text-[var(--ink-2)] hover:bg-[var(--bg-3)] disabled:opacity-30"
            >
              <Play className="h-3 w-3" /> Run
            </button>
          </div>
        </div>

        <textarea
          value={content}
          onChange={(e) => { setContent(e.target.value); setDirty(true); }}
          spellCheck={false}
          placeholder={openPath ? "" : "Select a file to edit"}
          className="min-h-0 flex-1 resize-none bg-[var(--bg)] p-3 font-mono text-xs leading-relaxed text-[var(--ink-2)] focus:outline-none"
        />

        <div className="h-56 shrink-0 border-t border-[var(--rule)]">
          <div className="flex items-center gap-1 border-b border-[var(--rule)] px-2">
            {(["terminal", "output"] as const).map((tab) => (
              <button
                key={tab}
                onClick={() => setBottomTab(tab)}
                className={`flex items-center gap-1 px-2.5 py-1.5 text-[11px] capitalize ${
                  bottomTab === tab
                    ? "border-b border-[var(--accent)] text-[var(--ink)]"
                    : "text-[var(--ink-3)] hover:text-[var(--ink-2)]"
                }`}
              >
                {tab === "terminal" && <TerminalIcon className="h-3 w-3" />}
                {tab}
              </button>
            ))}
          </div>
          <div className="h-[calc(100%-29px)]">
            {/* Kept mounted so switching tabs does not kill the shell session. */}
            <div className={bottomTab === "terminal" ? "h-full" : "hidden"}>
              <CodeTerminal projectId={projectId} active={ready} />
            </div>
            {bottomTab === "output" && (
              <pre className="h-full overflow-auto bg-[var(--bg)] p-3 font-mono text-[11px] text-[var(--ink-2)]">
                {output || "Run a file to see its output."}
              </pre>
            )}
          </div>
        </div>
      </main>

      {/* agent */}
      <aside className="w-80 shrink-0 border-l border-[var(--rule)]">
        <CodeChat projectId={projectId} ready={ready} onFilesChanged={refreshFiles} />
      </aside>
    </div>
  );
}

/** Group a flat path list into one section per directory. */
function groupByFolder(files: CodeFile[]): [string, CodeFile[]][] {
  const groups = new Map<string, CodeFile[]>();
  for (const file of files) {
    const slash = file.path.lastIndexOf("/");
    const folder = slash === -1 ? "" : file.path.slice(0, slash);
    const bucket = groups.get(folder);
    if (bucket) bucket.push(file);
    else groups.set(folder, [file]);
  }
  return [...groups.entries()].sort(([a], [b]) => a.localeCompare(b));
}

/** How to run a file, by extension. Unknown types get no Run button action. */
function commandFor(path: string): string | null {
  const quoted = `'${path.replace(/'/g, "'\\''")}'`;
  if (path.endsWith(".py")) return `python3 ${quoted}`;
  if (path.endsWith(".js") || path.endsWith(".mjs")) return `node ${quoted}`;
  if (path.endsWith(".ts")) return `node --experimental-strip-types ${quoted}`;
  if (path.endsWith(".sh")) return `bash ${quoted}`;
  if (path.endsWith(".go")) return `go run ${quoted}`;
  return null;
}
