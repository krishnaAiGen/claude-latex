"use client";

/**
 * Explorer panel: branch chip, nested file tree with git change badges, and
 * live sandbox resource meters.
 *
 * The supervisor returns a flat path list, so the tree is assembled here.
 * Folder open/closed state is local and keyed by path, which means a refresh
 * (the agent writing a file, say) does not collapse what the user expanded.
 */
import { useEffect, useMemo, useState } from "react";
import { ChevronDown, ChevronRight, MoreHorizontal, Search } from "lucide-react";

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

/**
 * File-type dots, as in the mockup. The dot is the file's language; the badge
 * beside it is the git change count, so a glance gives both "what is this" and
 * "has it moved".
 */
const TYPE_DOT: Record<string, string> = {
  ts: "var(--c-acc)", tsx: "var(--c-acc)", js: "var(--c-amber)", jsx: "var(--c-amber)",
  mjs: "var(--c-amber)", cjs: "var(--c-amber)",
  py: "var(--c-green)", go: "var(--c-blue)", rs: "var(--c-orange)",
  json: "var(--c-amber)", yml: "var(--c-amber)", yaml: "var(--c-amber)",
  md: "var(--c-faint)", txt: "var(--c-faint)",
  css: "var(--c-violet)", html: "var(--c-orange)", tex: "var(--c-violet)",
  sh: "var(--c-green)",
};

function dotFor(name: string): string {
  const ext = name.includes(".") ? name.split(".").pop()!.toLowerCase() : "";
  return TYPE_DOT[ext] ?? "var(--c-line-2)";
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
  view, projectName, branch, files, changes, openPath, onOpen, stats, sandboxStatus,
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

  const renderNode = (node: TreeNode, depth: number): React.ReactNode => {
    const isDir = node.children.size > 0;
    const pad = 10 + depth * 12;

    if (isDir) {
      const isOpen = forceExpanded || !collapsed.has(node.path);
      return (
        <div key={node.path}>
          <button
            onClick={() => toggle(node.path)}
            className="flex w-full items-center gap-1 py-[3px] pr-2 text-left"
            style={{ paddingLeft: pad, color: "var(--c-dim)" }}
          >
            {isOpen
              ? <ChevronDown className="h-3 w-3 flex-none" style={{ color: "var(--c-faint)" }} />
              : <ChevronRight className="h-3 w-3 flex-none" style={{ color: "var(--c-faint)" }} />}
            <span className="truncate text-[12.5px]">{node.name}</span>
          </button>
          {isOpen && sortedChildren(node).map((child) => renderNode(child, depth + 1))}
        </div>
      );
    }

    const change = changeByPath.get(node.path);
    const active = openPath === node.path;
    return (
      <button
        key={node.path}
        onClick={() => onOpen(node.path)}
        className="group flex w-full items-center gap-1.5 py-[3px] pr-2 text-left"
        style={{
          paddingLeft: pad + 16,
          background: active ? "var(--c-elev-2)" : "transparent",
          color: active ? "var(--c-ink)" : "var(--c-dim)",
        }}
      >
        <span
          className="h-1.5 w-1.5 flex-none rounded-full"
          style={{ background: dotFor(node.name) }}
        />
        <span className="truncate text-[12.5px]">{node.name}</span>
        {change && (
          <span
            className="c-mono ml-auto flex-none text-[10px]"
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
      className="flex w-[237px] flex-none flex-col border-r"
      style={{ background: "var(--c-panel)", borderColor: "var(--c-line)" }}
    >
      <div className="flex items-center justify-between px-3 py-2.5">
        <span
          className="text-[11px] font-semibold uppercase tracking-[0.08em]"
          style={{ color: "var(--c-dim)" }}
        >
          {view === "git" ? "Changes" : view === "search" ? "Search" : "Workspace"}
        </span>
        <MoreHorizontal className="h-3.5 w-3.5" style={{ color: "var(--c-faint)" }} />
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

      <div className="min-h-0 flex-1 overflow-y-auto pb-2">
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
