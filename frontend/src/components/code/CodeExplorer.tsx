"use client";

/**
 * Explorer panel: branch chip, a VS Code-style file tree (folder + per-type
 * file icons, indent guides, git badges), and live sandbox resource meters.
 *
 * The supervisor returns a flat path list, so the tree is assembled here.
 * Folder open/closed state is local and keyed by path, which means a refresh
 * (the agent writing a file, say) does not collapse what the user expanded.
 */
import { useEffect, useMemo, useState } from "react";
import {
  ChevronDown, ChevronRight, CopyMinus, FilePlus2, FolderPlus,
  Folder, FolderOpen, Laptop, MoreHorizontal, RefreshCw, Search,
  FileCode2, FileJson2, FileText, FileTerminal, FileCog, FileType2, File as FileIcon,
  type LucideIcon,
} from "lucide-react";

import type { CodeFile, SandboxState, SandboxStats, VcsFileStatus } from "@/lib/codeApi";

import { isInside, parentDir } from "@/lib/codePaths";

import type { RailView } from "./CodeRail";

interface Props {
  view: RailView;
  projectName: string;
  branch: string | null;
  files: CodeFile[];
  dirs: string[];
  /** The list has been fetched at least once, so "empty" can be believed. */
  loaded: boolean;
  /** Why the list could not be refreshed, if it couldn't. */
  error: string | null;
  changes: VcsFileStatus[];
  openPath: string | null;
  onOpen: (path: string) => void;
  onNewFile: (dir?: string) => void;
  onNewFolder: (dir?: string) => void;
  onRename: (path: string) => void;
  onDelete: (path: string, isDir: boolean) => void;
  onRefresh: () => void;
  stats: SandboxStats | null;
  sandboxStatus: string;
  /** Set when the project runs on the user's own computer. */
  computer?: SandboxState["computer"];
  onUseComputer: () => void;
}

interface TreeNode {
  name: string;
  path: string;
  isDir: boolean;
  children: Map<string, TreeNode>;
}

function buildTree(files: string[], dirs: string[]): TreeNode {
  const root: TreeNode = { name: "", path: "", isDir: true, children: new Map() };
  const add = (full: string, isDir: boolean) => {
    const parts = full.split("/");
    let node = root;
    parts.forEach((part, i) => {
      let next = node.children.get(part);
      if (!next) {
        next = {
          name: part, path: parts.slice(0, i + 1).join("/"),
          isDir: isDir || i < parts.length - 1, children: new Map(),
        };
        node.children.set(part, next);
      }
      node = next;
    });
  };
  for (const dir of dirs) add(dir, true);
  for (const file of files) add(file, false);
  return root;
}

/** Directories first, then files, each alphabetical — the usual IDE ordering. */
function sortedChildren(node: TreeNode): TreeNode[] {
  return [...node.children.values()].sort((a, b) => {
    if (a.isDir !== b.isDir) return a.isDir ? -1 : 1;
    return a.name.localeCompare(b.name);
  });
}

/** Per-language file icons, VS Code-style: a shaped glyph in the language's colour. */
const FILE_ICONS: Record<string, { icon: LucideIcon; tint: string }> = {
  ts: { icon: FileCode2, tint: "var(--c-acc)" },
  tsx: { icon: FileCode2, tint: "var(--c-acc)" },
  js: { icon: FileCode2, tint: "var(--c-amber)" },
  jsx: { icon: FileCode2, tint: "var(--c-amber)" },
  mjs: { icon: FileCode2, tint: "var(--c-amber)" },
  cjs: { icon: FileCode2, tint: "var(--c-amber)" },
  py: { icon: FileCode2, tint: "var(--c-green)" },
  go: { icon: FileCode2, tint: "var(--c-blue)" },
  rs: { icon: FileCode2, tint: "var(--c-orange)" },
  css: { icon: FileType2, tint: "var(--c-violet)" },
  html: { icon: FileCode2, tint: "var(--c-orange)" },
  tex: { icon: FileType2, tint: "var(--c-violet)" },
  json: { icon: FileJson2, tint: "var(--c-amber)" },
  yml: { icon: FileCog, tint: "var(--c-blue)" },
  yaml: { icon: FileCog, tint: "var(--c-blue)" },
  toml: { icon: FileCog, tint: "var(--c-blue)" },
  env: { icon: FileCog, tint: "var(--c-amber)" },
  gitignore: { icon: FileCog, tint: "var(--c-dim)" },
  md: { icon: FileText, tint: "var(--c-blue)" },
  txt: { icon: FileText, tint: "var(--c-dim)" },
  sh: { icon: FileTerminal, tint: "var(--c-green)" },
  bash: { icon: FileTerminal, tint: "var(--c-green)" },
};

function iconFor(name: string): { icon: LucideIcon; tint: string } {
  // ".env" / ".gitignore" style dotfiles key off their suffix too.
  const ext = name.toLowerCase().split(".").pop() ?? "";
  return FILE_ICONS[ext] ?? { icon: FileIcon, tint: "var(--c-dim)" };
}

const STATUS_BADGE_COLOR: Record<string, string> = {
  added: "var(--c-add-ink)",
  modified: "var(--c-acc)",
  deleted: "var(--c-del-ink)",
};

function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 ** 2) return `${Math.round(n / 1024)} KB`;
  if (n < 1024 ** 3) return `${(n / 1024 ** 2).toFixed(0)} MB`;
  return `${(n / 1024 ** 3).toFixed(1)} GB`;
}

export default function CodeExplorer({
  view, projectName, branch, files, dirs, loaded, error, changes, openPath, onOpen,
  onNewFile, onNewFolder, onRename, onDelete, onRefresh, stats, sandboxStatus,
  computer, onUseComputer,
}: Props) {
  const [menu, setMenu] = useState<{ node: TreeNode; x: number; y: number } | null>(null);
  /** The folder last clicked: where "new file" goes, as in other editors. */
  const [pickedDir, setPickedDir] = useState<string | null>(null);
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  const [query, setQuery] = useState("");

  const changeByPath = useMemo(
    () => new Map(changes.map((c) => [c.file, c])),
    [changes],
  );

  const visiblePaths = useMemo(() => {
    // Deleted files are changes too, though they are no longer in the listing.
    if (view === "git") return changes.map((c) => c.file);
    const q = view === "search" ? query.trim().toLowerCase() : "";
    return files.map((f) => f.path).filter((p) => p.toLowerCase().includes(q));
  }, [view, files, changes, query]);

  const tree = useMemo(
    () => buildTree(visiblePaths, view === "files" ? dirs : []),
    [visiblePaths, view, dirs],
  );

  // A filtered view is only useful fully expanded.
  const forceExpanded = view !== "files" || query.trim().length > 0;

  const toggle = (path: string) =>
    setCollapsed((prev) => {
      const next = new Set(prev);
      if (next.has(path)) next.delete(path);
      else next.add(path);
      return next;
    });

  const collapseAll = () => {
    const closed = new Set<string>();
    const walk = (node: TreeNode) => {
      for (const child of node.children.values()) {
        if (child.isDir) { closed.add(child.path); walk(child); }
      }
    };
    walk(tree);
    setCollapsed(closed);
  };

  const activeDir = pickedDir ?? (openPath ? parentDir(openPath) || undefined : undefined);

  // Show the file being opened even if its folders were collapsed. Adjusted
  // while rendering, so it applies once per change and can be collapsed again.
  const [shownPath, setShownPath] = useState(openPath);
  if (openPath !== shownPath) {
    setShownPath(openPath);
    setPickedDir(null);
    if (openPath) {
      setCollapsed((prev) => new Set([...prev].filter((dir) => !isInside(openPath, dir))));
    }
  }

  useEffect(() => {
    if (!menu) return;
    const close = () => setMenu(null);
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") close(); };
    window.addEventListener("mousedown", close);
    window.addEventListener("blur", close);
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("mousedown", close);
      window.removeEventListener("blur", close);
      window.removeEventListener("keydown", onKey);
    };
  }, [menu]);

  const openMenu = (e: React.MouseEvent, node: TreeNode) => {
    e.preventDefault();
    e.stopPropagation();
    setMenu({
      node,
      x: Math.min(e.clientX, window.innerWidth - 190),
      y: Math.min(e.clientY, window.innerHeight - 170),
    });
  };

  const renderNode = (node: TreeNode, depth: number): React.ReactNode => {
    const { isDir } = node;
    const guides = Array.from({ length: depth }, (_, i) => (
      <span key={i} className="c-guide" aria-hidden />
    ));

    if (isDir) {
      const isOpen = forceExpanded || !collapsed.has(node.path);
      return (
        <div key={node.path}>
          <button
            onClick={() => { toggle(node.path); setPickedDir(node.path); }}
            onContextMenu={(e) => openMenu(e, node)}
            aria-expanded={isOpen}
            title={node.path}
            className="c-tree-row group flex w-full items-center pr-1 text-left"
            style={{ color: "var(--c-ink)" }}
          >
            {guides}
            {isOpen
              ? <ChevronDown className="h-3.5 w-3.5 flex-none" style={{ color: "var(--c-dim)" }} />
              : <ChevronRight className="h-3.5 w-3.5 flex-none" style={{ color: "var(--c-dim)" }} />}
            {isOpen
              ? <FolderOpen className="mx-1 h-3.5 w-3.5 flex-none" style={{ color: "var(--c-folder)" }} />
              : <Folder className="mx-1 h-3.5 w-3.5 flex-none" style={{ color: "var(--c-folder)" }} />}
            <span className="truncate text-[13px]">{node.name}</span>
            <RowMenuButton onClick={(e) => openMenu(e, node)} />
          </button>
          {isOpen && sortedChildren(node).map((child) => renderNode(child, depth + 1))}
        </div>
      );
    }

    const change = changeByPath.get(node.path);
    const gone = change?.status === "deleted" && !files.some((f) => f.path === node.path);
    const active = openPath === node.path;
    const { icon: Icon, tint } = iconFor(node.name);
    return (
      <button
        key={node.path}
        onClick={() => { if (!gone) onOpen(node.path); }}
        onContextMenu={(e) => { if (gone) e.preventDefault(); else openMenu(e, node); }}
        title={gone ? `${node.path} (deleted)` : node.path}
        className="c-tree-row group flex w-full items-center pr-1 text-left"
        style={{
          background: active ? "var(--c-elev-2)" : undefined,
          color: active ? "var(--c-ink)" : "var(--c-dim)",
        }}
      >
        {guides}
        {/* files sit one chevron-width deeper than their folder's name */}
        <span className="w-3.5 flex-none" />
        <Icon className="mx-1 h-3.5 w-3.5 flex-none" style={{ color: tint }} />
        <span className={`truncate text-[13px] ${gone ? "line-through opacity-70" : ""}`}>{node.name}</span>
        {change && (
          <span
            className="c-mono ml-auto flex-none pl-1.5 text-[11px]"
            style={{ color: STATUS_BADGE_COLOR[change.status] }}
          >
            {change.additions > 0
              ? `+${change.additions}`
              : change.status === "deleted" ? "deleted" : "edited"}
          </span>
        )}
        {!gone && <RowMenuButton onClick={(e) => openMenu(e, node)} afterBadge={Boolean(change)} />}
      </button>
    );
  };

  const cpuPct = stats?.cpu_percent ?? null;
  const cpuLimit = stats?.cpu_limit_percent ?? 100;
  const memUsed = stats?.memory_bytes ?? null;
  const memLimit = stats?.memory_limit_bytes ?? 0;

  return (
    <aside
      className="flex h-full min-h-0 flex-col border-r"
      style={{ background: "var(--c-panel)", borderColor: "var(--c-line)" }}
    >
      <div className="flex items-center justify-between py-2 pl-3 pr-1.5">
        <span
          className="text-[12px] font-semibold uppercase tracking-[0.08em]"
          style={{ color: "var(--c-dim)" }}
        >
          {view === "git" ? "Changes" : view === "search" ? "Search" : "Explorer"}
        </span>
        <div className="flex items-center">
          <HeaderIcon title="New file" onClick={() => onNewFile(activeDir)}>
            <FilePlus2 className="h-3.5 w-3.5" />
          </HeaderIcon>
          <HeaderIcon title="New folder" onClick={() => onNewFolder(activeDir)}>
            <FolderPlus className="h-3.5 w-3.5" />
          </HeaderIcon>
          <HeaderIcon title="Refresh" onClick={onRefresh}>
            <RefreshCw className="h-3 w-3" />
          </HeaderIcon>
          <HeaderIcon title="Collapse all" onClick={collapseAll}>
            <CopyMinus className="h-3 w-3" />
          </HeaderIcon>
        </div>
      </div>

      {view === "search" ? (
        <div className="px-3 pb-2">
          <div
            className="flex items-center gap-2 rounded border px-2 py-1.5"
            style={{ borderColor: "var(--c-line-2)", background: "var(--c-bg)" }}
          >
            <Search className="h-3 w-3 flex-none" style={{ color: "var(--c-faint)" }} />
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Find a file by name…"
              autoFocus
              className="c-mono w-full bg-transparent text-[12.5px] outline-none"
              style={{ color: "var(--c-ink)" }}
            />
          </div>
        </div>
      ) : (
        <div className="px-3 pb-2">
          <div
            className="flex items-center gap-2 rounded border px-2.5 py-1.5"
            style={{ borderColor: "var(--c-line-2)", background: "var(--c-bg)" }}
          >
            <span className="c-mono flex-none text-[12px]" style={{ color: "var(--c-acc)" }}>
              {branch ?? "—"}
            </span>
            <span className="c-mono truncate text-[12px]" style={{ color: "var(--c-faint)" }}>
              {projectName}
            </span>
          </div>
        </div>
      )}

      <div className="min-h-0 flex-1 overflow-y-auto pb-2 pl-1.5">
        {error && (
          <div className="mx-1.5 mb-2 rounded-md px-2.5 py-2 text-[12.5px]" style={{ background: "var(--c-del)" }}>
            Couldn&apos;t load your files. {error}{" "}
            <button onClick={onRefresh} className="font-medium underline">Try again</button>
          </div>
        )}
        {!loaded && !error && (
          <p className="px-3 py-2 text-[12.5px]" style={{ color: "var(--c-faint)" }}>Loading files…</p>
        )}
        {loaded && tree.children.size === 0 && (
          view === "files" ? (
            <div className="px-3 py-2 text-[12.5px] leading-relaxed" style={{ color: "var(--c-faint)" }}>
              <p>No files yet.</p>
              <button
                onClick={() => onNewFile()}
                className="c-hover mt-2 flex items-center gap-1.5 rounded-md border px-2.5 py-1.5"
                style={{ borderColor: "var(--c-line-2)", color: "var(--c-ink)" }}
              >
                <FilePlus2 className="h-3.5 w-3.5" /> Create a file
              </button>
              <p className="mt-2">or ask the agent to build something.</p>
            </div>
          ) : (
            <p className="px-3 py-2 text-[12.5px]" style={{ color: "var(--c-faint)" }}>
              {view === "git" ? "No changes yet." : `No file names match “${query}”.`}
            </p>
          )
        )}
        {sortedChildren(tree).map((child) => renderNode(child, 0))}
      </div>

      {menu && (
        <div
          role="menu"
          onMouseDown={(e) => e.stopPropagation()}
          className="fixed z-[60] w-[180px] rounded-lg border p-1 shadow-2xl"
          style={{ left: menu.x, top: menu.y, background: "var(--c-elev)", borderColor: "var(--c-line-2)" }}
        >
          {[
            ...(menu.node.isDir ? [
              { label: "New file here…", run: () => onNewFile(menu.node.path) },
              { label: "New folder here…", run: () => onNewFolder(menu.node.path) },
            ] : [{ label: "Open", run: () => onOpen(menu.node.path) }]),
            { label: "Rename…", run: () => onRename(menu.node.path) },
            { label: "Copy path", run: () => void navigator.clipboard?.writeText(menu.node.path) },
            { label: "Delete…", run: () => onDelete(menu.node.path, menu.node.isDir), danger: true },
          ].map((item) => (
            <button
              key={item.label}
              role="menuitem"
              onClick={() => { setMenu(null); item.run(); }}
              className="c-hover block w-full rounded px-2.5 py-1.5 text-left text-[13px]"
              style={{ color: "danger" in item ? "var(--c-red)" : "var(--c-ink)" }}
            >
              {item.label}
            </button>
          ))}
        </div>
      )}

      {/* sandbox meters */}
      <div className="border-t px-3 py-2.5" style={{ borderColor: "var(--c-line)" }}>
        <div className="mb-2 flex items-center justify-between">
          <span
            className="text-[11.5px] font-semibold uppercase tracking-[0.08em]"
            style={{ color: "var(--c-faint)" }}
          >
            {computer ? "Your computer" : "Sandbox"}
          </span>
          <span
            className="text-[11.5px]"
            style={{ color: sandboxStatus === "ready" ? "var(--c-acc)" : "var(--c-faint)" }}
          >
            {sandboxStatus === "ready" ? (computer ? "connected" : "running") : sandboxStatus}
          </span>
        </div>
        {computer ? (
          <p
            className="mb-2 truncate text-[12px]"
            style={{ color: "var(--c-dim)" }}
            title={`${computer.name}${computer.system ? ` (${computer.system})` : ""}\n${computer.folder}`}
          >
            {computer.name}{computer.system ? ` · ${computer.system}` : ""}
          </p>
        ) : (
          <button
            onClick={onUseComputer}
            className="c-hover mb-2 flex w-full items-center justify-center gap-1.5 rounded-md border px-2 py-1.5 text-[12.5px]"
            style={{ borderColor: "var(--c-line-2)", color: "var(--c-ink)" }}
          >
            <Laptop className="h-3.5 w-3.5" /> Use my computer
          </button>
        )}
        <div className="grid grid-cols-2 gap-2">
          <Meter
            label="CPU"
            value={cpuPct == null ? null : `${cpuPct.toFixed(0)}%`}
            ratio={cpuPct == null ? 0 : Math.min(cpuPct / Math.max(cpuLimit, 1), 1)}
          />
          <Meter
            label="MEM"
            value={memUsed == null ? null : formatBytes(memUsed)}
            ratio={memUsed == null || !memLimit ? 0 : Math.min(memUsed / memLimit, 1)}
            tint="var(--c-amber)"
          />
        </div>
      </div>
    </aside>
  );
}

/** A span, because it sits inside the row's button. */
function RowMenuButton({
  onClick, afterBadge,
}: { onClick: (e: React.MouseEvent) => void; afterBadge?: boolean }) {
  return (
    <span
      onClick={onClick}
      title="More actions"
      className={`flex h-5 w-5 flex-none items-center justify-center rounded opacity-0 hover:bg-[var(--c-line-2)] group-hover:opacity-100 ${afterBadge ? "" : "ml-auto"}`}
    >
      <MoreHorizontal className="h-3.5 w-3.5" />
    </span>
  );
}

function HeaderIcon({
  title, onClick, children,
}: { title: string; onClick: () => void; children: React.ReactNode }) {
  return (
    <button
      title={title}
      onClick={onClick}
      className="flex h-[22px] w-[22px] items-center justify-center rounded hover:bg-[var(--c-elev-2)]"
      style={{ color: "var(--c-dim)" }}
    >
      {children}
    </button>
  );
}

function Meter({
  label, value, ratio, tint,
}: { label: string; value: string | null; ratio: number; tint?: string }) {
  return (
    <div
      className="rounded border px-2 py-1.5"
      style={{ borderColor: "var(--c-line-2)", background: "var(--c-bg)" }}
    >
      <div className="mb-1.5 flex items-baseline justify-between gap-1">
        <span className="c-mono text-[10.5px] tracking-wide" style={{ color: "var(--c-faint)" }}>
          {label}
        </span>
        <span className="c-mono truncate text-[10.5px]" style={{ color: "var(--c-dim)" }}>
          {value ?? "—"}
        </span>
      </div>
      <div className="c-meter">
        <span style={{ width: `${Math.round(ratio * 100)}%`, background: tint ?? "var(--c-acc)" }} />
      </div>
    </div>
  );
}
