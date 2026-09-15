"use client";

/**
 * Explorer panel: branch chip, a VS Code-style file tree (folder + per-type
 * file icons, indent guides, git badges), and live sandbox resource meters.
 *
 * The supervisor returns a flat path list, so the tree is assembled here.
 * Folder open/closed state is local and keyed by path, which means a refresh
 * (the agent writing a file, say) does not collapse what the user expanded.
 */
import { useMemo, useState } from "react";
import {
  ChevronDown, ChevronRight, CopyMinus, FilePlus2, FolderPlus,
  Folder, FolderOpen, RefreshCw, Search,
  FileCode2, FileJson2, FileText, FileTerminal, FileCog, FileType2, File as FileIcon,
  type LucideIcon,
} from "lucide-react";

import type { CodeFile, SandboxStats, VcsFileStatus } from "@/lib/codeApi";

import type { RailView } from "./CodeRail";

interface Props {
  view: RailView;
  projectName: string;
  branch: string | null;
  files: CodeFile[];
  changes: VcsFileStatus[];
  openPath: string | null;
  onOpen: (path: string) => void;
  onNewFile: (dir?: string) => void;
  onNewFolder: (dir?: string) => void;
  onRefresh: () => void;
  stats: SandboxStats | null;
  sandboxStatus: string;
}

interface TreeNode {
  name: string;
  path: string;
  children: Map<string, TreeNode>;
  file?: CodeFile;
}

function buildTree(files: CodeFile[]): TreeNode {
  const root: TreeNode = { name: "", path: "", children: new Map() };
  for (const file of files) {
    const parts = file.path.split("/");
    let node = root;
    parts.forEach((part, i) => {
      const path = parts.slice(0, i + 1).join("/");
      let next = node.children.get(part);
      if (!next) {
        next = { name: part, path, children: new Map() };
        node.children.set(part, next);
      }
      if (i === parts.length - 1) next.file = file;
      node = next;
    });
  }
  return root;
}

/** Directories first, then files, each alphabetical — the usual IDE ordering. */
function sortedChildren(node: TreeNode): TreeNode[] {
  return [...node.children.values()].sort((a, b) => {
    const aDir = a.children.size > 0;
    const bDir = b.children.size > 0;
    if (aDir !== bDir) return aDir ? -1 : 1;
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
  view, projectName, branch, files, changes, openPath, onOpen,
  onNewFile, onNewFolder, onRefresh, stats, sandboxStatus,
}: Props) {
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  const [query, setQuery] = useState("");

  const changeByPath = useMemo(
    () => new Map(changes.map((c) => [c.file, c])),
    [changes],
  );

  const visibleFiles = useMemo(() => {
    if (view === "git") {
      const changed = new Set(changes.map((c) => c.file));
      return files.filter((f) => changed.has(f.path));
    }
    if (view === "search" && query.trim()) {
      const q = query.toLowerCase();
      return files.filter((f) => f.path.toLowerCase().includes(q));
    }
    return files;
  }, [view, files, changes, query]);

  const tree = useMemo(() => buildTree(visibleFiles), [visibleFiles]);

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
    const dirs = new Set<string>();
    const walk = (node: TreeNode) => {
      for (const child of node.children.values()) {
        if (child.children.size > 0) { dirs.add(child.path); walk(child); }
      }
    };
    walk(tree);
    setCollapsed(dirs);
  };

  /** The folder that "new file/folder" should default into: the open file's. */
  const activeDir = openPath?.includes("/")
    ? openPath.slice(0, openPath.lastIndexOf("/"))
    : undefined;

  const renderNode = (node: TreeNode, depth: number): React.ReactNode => {
    const isDir = node.children.size > 0;
    const guides = Array.from({ length: depth }, (_, i) => (
      <span key={i} className="c-guide" aria-hidden />
    ));

    if (isDir) {
      const isOpen = forceExpanded || !collapsed.has(node.path);
      return (
        <div key={node.path}>
          <button
            onClick={() => toggle(node.path)}
            className="c-tree-row flex w-full items-center pr-2 text-left"
            style={{ color: "var(--c-ink)" }}
          >
            {guides}
            {isOpen
              ? <ChevronDown className="h-3.5 w-3.5 flex-none" style={{ color: "var(--c-dim)" }} />
              : <ChevronRight className="h-3.5 w-3.5 flex-none" style={{ color: "var(--c-dim)" }} />}
            {isOpen
              ? <FolderOpen className="mx-1 h-3.5 w-3.5 flex-none" style={{ color: "var(--c-folder)" }} />
              : <Folder className="mx-1 h-3.5 w-3.5 flex-none" style={{ color: "var(--c-folder)" }} />}
            <span className="truncate text-[12.5px]">{node.name}</span>
          </button>
          {isOpen && sortedChildren(node).map((child) => renderNode(child, depth + 1))}
        </div>
      );
    }

    const change = changeByPath.get(node.path);
    const active = openPath === node.path;
    const { icon: Icon, tint } = iconFor(node.name);
    return (
      <button
        key={node.path}
        onClick={() => onOpen(node.path)}
        className="c-tree-row flex w-full items-center pr-2 text-left"
        style={{
          background: active ? "var(--c-elev-2)" : undefined,
          color: active ? "var(--c-ink)" : "var(--c-dim)",
        }}
      >
        {guides}
        {/* files sit one chevron-width deeper than their folder's name */}
        <span className="w-3.5 flex-none" />
        <Icon className="mx-1 h-3.5 w-3.5 flex-none" style={{ color: tint }} />
        <span className="truncate text-[12.5px]">{node.name}</span>
        {change && (
          <span
            className="c-mono ml-auto flex-none pl-1.5 text-[10px]"
            style={{ color: STATUS_BADGE_COLOR[change.status] }}
          >
            {change.additions > 0
              ? `+${change.additions}`
              : change.status === "deleted" ? "D" : "M"}
          </span>
        )}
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
          className="text-[11px] font-semibold uppercase tracking-[0.08em]"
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
              placeholder="Filter by path…"
              autoFocus
              className="c-mono w-full bg-transparent text-[11.5px] outline-none"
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
            <span className="c-mono flex-none text-[11px]" style={{ color: "var(--c-acc)" }}>
              {branch ?? "—"}
            </span>
            <span className="c-mono truncate text-[11px]" style={{ color: "var(--c-faint)" }}>
              {projectName}
            </span>
          </div>
        </div>
      )}

      <div className="min-h-0 flex-1 overflow-y-auto pb-2 pl-1.5">
        {visibleFiles.length === 0 && (
          <p className="px-3 py-2 text-[11.5px]" style={{ color: "var(--c-faint)" }}>
            {view === "git"
              ? "No changes against HEAD."
              : view === "search"
                ? (query ? "Nothing matches." : "Type to filter files.")
                : "Empty project. Ask the agent to scaffold something."}
          </p>
        )}
        {sortedChildren(tree).map((child) => renderNode(child, 0))}
      </div>

      {/* sandbox meters */}
      <div className="border-t px-3 py-2.5" style={{ borderColor: "var(--c-line)" }}>
        <div className="mb-2 flex items-center justify-between">
          <span
            className="text-[10.5px] font-semibold uppercase tracking-[0.08em]"
            style={{ color: "var(--c-faint)" }}
          >
            Sandbox
          </span>
          <span
            className={`c-mono text-[10.5px] ${sandboxStatus === "ready" ? "c-pulse" : ""}`}
            style={{ color: sandboxStatus === "ready" ? "var(--c-acc)" : "var(--c-faint)" }}
          >
            {sandboxStatus === "ready" ? "live" : sandboxStatus}
          </span>
        </div>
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
        <span className="c-mono text-[9.5px] tracking-wide" style={{ color: "var(--c-faint)" }}>
          {label}
        </span>
        <span className="c-mono truncate text-[9.5px]" style={{ color: "var(--c-dim)" }}>
          {value ?? "—"}
        </span>
      </div>
      <div className="c-meter">
        <span style={{ width: `${Math.round(ratio * 100)}%`, background: tint ?? "var(--c-acc)" }} />
      </div>
    </div>
  );
}
