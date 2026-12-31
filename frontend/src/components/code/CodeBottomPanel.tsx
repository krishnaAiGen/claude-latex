"use client";

/**
 * Bottom dock: terminals and run output.
 *
 * The mockup also shows PROBLEMS and PORTS tabs. There is no language server
 * and no port detection behind code mode yet, so those are left out rather
 * than rendered with nothing in them.
 *
 * Every terminal stays mounted once opened — unmounting would drop the shell,
 * losing scrollback and any foreground process.
 */
import { useRef, useState } from "react";
import { ChevronDown, Plus, SquareTerminal, X } from "lucide-react";

import CodeTerminal from "./CodeTerminal";

interface Props {
  projectId: string;
  ready: boolean;
  output: string;
  /** A program started with Run is still going. */
  running: boolean;
  section: BottomSection;
  onSection: (section: BottomSection) => void;
  collapsed: boolean;
  onToggleCollapsed: () => void;
  /** Expanded height, driven by the pane resizer above the dock. */
  height: number;
}

export type BottomSection = "terminal" | "output";

export default function CodeBottomPanel({
  projectId, ready, output, running, section, onSection: setSection,
  collapsed, onToggleCollapsed, height,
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
    <section
      className="flex flex-none flex-col border-t"
      style={{
        height: collapsed ? 33 : height,
        background: "var(--c-bg)",
        borderColor: "var(--c-line)",
      }}
    >
      <div
        className="flex h-[33px] flex-none items-center gap-0.5 border-b px-3"
        style={{ borderColor: "var(--c-line)", background: "var(--c-panel)" }}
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

        <div className="ml-auto flex min-w-0 items-center gap-1.5">
          {terminals.map((id, i) => {
            const active = section === "terminal" && activeShell === id;
            return (
              <button
                key={id}
                onClick={() => { setSection("terminal"); setActiveShell(id); }}
                className="group flex items-center gap-1.5 rounded-[4px] border px-1.5 py-[5px]"
                style={{
                  borderColor: active ? "var(--c-acc-dim)" : "var(--c-line-2)",
                  background: active ? "var(--c-elev-2)" : "transparent",
                  color: active ? "var(--c-acc)" : "var(--c-dim)",
                }}
              >
                <SquareTerminal className="h-3 w-3 flex-none" />
                <span className="c-mono text-[11px] leading-none">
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
            className="flex items-center rounded-[4px] border px-1.5 py-[5px] hover:text-[var(--c-ink)]"
            style={{ borderColor: "var(--c-line-2)", color: "var(--c-faint)" }}
          >
            <Plus className="h-3 w-3" />
          </button>

          <button
            onClick={onToggleCollapsed}
            title={collapsed ? "Expand panel" : "Collapse panel"}
            className="ml-0.5 rounded p-1 hover:bg-[var(--c-elev-2)]"
            style={{ color: "var(--c-faint)" }}
          >
            <ChevronDown
              className="h-3.5 w-3.5 transition-transform"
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
            <pre
              className="c-mono h-full overflow-auto px-4 py-3 text-[13px] leading-[1.6]"
              style={{ color: "var(--c-dim)" }}
            >
              {output || "Press Run on an open file to see its output here."}
            </pre>
          )}
      </div>
    </section>
  );
}

function SectionTab({
  label, active, onClick,
}: { label: string; active: boolean; onClick: () => void }) {
  return (
    <button
      onClick={onClick}
      className="relative px-2 py-[9px]"
      style={{ color: active ? "var(--c-ink)" : "var(--c-faint)" }}
    >
      <span className="text-[12.5px] font-medium leading-none">
        {label}
      </span>
      {active && (
        <span
          className="absolute inset-x-2 bottom-0 h-[2px] rounded-full"
          style={{ background: "var(--c-acc)" }}
        />
      )}
    </button>
  );
}
