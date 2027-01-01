"use client";

/**
 * Bottom dock: terminals and run output.
 *
 * Every terminal stays mounted once opened — unmounting would drop the shell,
 * losing scrollback and any foreground process.
 */
import { useEffect, useRef, useState } from "react";
import { ChevronDown, Plus, SquareTerminal, X } from "lucide-react";

import CodeTerminal from "./CodeTerminal";
import { mimeOf } from "./views";

interface Props {
  projectId: string;
  ready: boolean;
  output: string;
  /** Pictures the last program made, with the version of each. */
  figures: { path: string; stamp: string }[];
  onOpenFile: (path: string) => void;
  readRaw: (path: string) => Promise<Blob>;
  /** A program started with Run is still going. */
  running: boolean;
  section: BottomSection;
  onSection: (section: BottomSection) => void;
  collapsed: boolean;
  onToggleCollapsed: () => void;
}

export type BottomSection = "terminal" | "output";

export default function CodeBottomPanel({
  projectId, ready, output, figures, onOpenFile, readRaw, running, section, onSection: setSection,
  collapsed, onToggleCollapsed,
}: Props) {
  const [terminals, setTerminals] = useState<number[]>([1]);
  const [activeShell, setActiveShell] = useState(1);
  const nextId = useRef(2);
  const expand = () => { if (collapsed) onToggleCollapsed(); };

  const addTerminal = () => {
    const id = nextId.current++;
    setTerminals((prev) => [...prev, id]);
    setSection("terminal");
    expand();
    setActiveShell(id);
  };

  const closeTerminal = (id: number) => {
    setTerminals((prev) => {
      const remaining = prev.filter((t) => t !== id);
      if (activeShell === id && remaining.length) setActiveShell(remaining[0]);
      if (!remaining.length) setSection("output");
      return remaining;
    });
  };

  return (
    <section className="flex h-full flex-col">
      <div
        className="flex h-11 flex-none items-center gap-1 px-2"
      >
        <SectionTab
          label="Terminal"
          active={section === "terminal"}
          onClick={() => { setSection("terminal"); expand(); }}
        />
        <SectionTab
          label={running ? "Output · running" : "Output"}
          active={section === "output"}
          onClick={() => { setSection("output"); expand(); }}
        />

        <div className="ml-auto flex min-w-0 items-center gap-1">
          {terminals.map((id, i) => {
            const active = section === "terminal" && activeShell === id;
            return (
              <button
                key={id}
                onClick={() => { setSection("terminal"); setActiveShell(id); }}
                data-on={active}
                className={`c-tab group h-7 items-center gap-1.5 px-2.5 ${terminals.length > 1 ? "flex" : "hidden"}`}
              >
                <SquareTerminal className="h-3 w-3 flex-none" />
                <span className="text-[12.5px] leading-none">
                  {i === 0 ? "bash" : `bash ${i + 1}`}
                </span>
                {terminals.length > 1 && (
                  <span
                    role="button"
                    tabIndex={-1}
                    onClick={(e) => { e.stopPropagation(); closeTerminal(id); }}
                    className="opacity-0 transition-opacity group-hover:opacity-100"
                    style={{ color: "var(--c-faint)" }}
                  >
                    <X className="h-2.5 w-2.5" />
                  </span>
                )}
              </button>
            );
          })}

          <button
            onClick={addTerminal}
            title="New terminal"
            aria-label="New terminal"
            className="c-icon"
          >
            <Plus className="h-4 w-4" />
          </button>

          <button
            onClick={onToggleCollapsed}
            title={collapsed ? "Expand panel" : "Collapse panel"}
            aria-label={collapsed ? "Expand panel" : "Collapse panel"}
            className="c-icon"
          >
            <ChevronDown
              className="h-4 w-4 transition-transform duration-200"
              style={{ transform: collapsed ? "rotate(180deg)" : "none" }}
            />
          </button>
        </div>
      </div>

      {/* Hidden, not removed: unmounting would kill every shell in it. */}
      <div className={collapsed ? "hidden" : "min-h-0 flex-1"}>
          {terminals.map((id) => (
            <div
              key={id}
              className={section === "terminal" && activeShell === id ? "h-full" : "hidden"}
            >
              <CodeTerminal projectId={projectId} active={ready} />
            </div>
          ))}
          {section === "output" && (
            <div className="c-scroll h-full overflow-auto px-5 pb-3 pt-1">
              <pre className="c-mono text-[13px] leading-[1.6]" style={{ color: "var(--c-dim)" }}>
                {output || "Press Run on an open file to see its output here."}
              </pre>
              {figures.length > 0 && (
                <div className="mt-3 flex flex-wrap gap-3">
                  {figures.map((f) => (
                    <Figure key={`${f.path} ${f.stamp}`} path={f.path} readRaw={readRaw} onOpen={onOpenFile} />
                  ))}
                </div>
              )}
            </div>
          )}
      </div>
    </section>
  );
}

function Figure({ path, readRaw, onOpen }: {
  path: string; readRaw: (path: string) => Promise<Blob>; onOpen: (path: string) => void;
}) {
  const [url, setUrl] = useState<string>();
  useEffect(() => {
    let made: string | undefined;
    let gone = false;
    readRaw(path).then((blob) => {
      if (gone) return;
      made = URL.createObjectURL(new Blob([blob], { type: mimeOf(path) }));
      setUrl(made);
    }).catch(() => { /* gone again already */ });
    return () => { gone = true; if (made) URL.revokeObjectURL(made); };
  }, [path, readRaw]);
  return (
    <button onClick={() => onOpen(path)} title={`Open ${path}`} className="c-rise block text-left">
      <span className="flex h-44 min-w-44 items-center justify-center overflow-hidden rounded-lg bg-white">
        {/* eslint-disable-next-line @next/next/no-img-element */}
        {url && <img src={url} alt={path} className="h-full w-auto object-contain"
          onLoad={(e) => e.currentTarget.closest("button")?.scrollIntoView({ block: "nearest", behavior: "smooth" })} />}
      </span>
      <span className="c-mono mt-1 block max-w-64 truncate text-[12px]" style={{ color: "var(--c-dim)" }}>{path}</span>
    </button>
  );
}

function SectionTab({
  label, active, onClick,
}: { label: string; active: boolean; onClick: () => void }) {
  return (
    <button
      onClick={onClick}
      data-on={active}
      className="c-tab h-7 px-3 text-[12.5px] font-medium leading-none"
    >
      {label}
    </button>
  );
}
