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
import { useState } from "react";
import { ChevronDown, Plus, X } from "lucide-react";

import CodeTerminal from "./CodeTerminal";

interface Props {
  projectId: string;
  ready: boolean;
  output: string;
  collapsed: boolean;
  onToggleCollapsed: () => void;
}

type Tab = { kind: "terminal"; id: number } | { kind: "output" };

export default function CodeBottomPanel({
  projectId, ready, output, collapsed, onToggleCollapsed,
}: Props) {
  const [terminals, setTerminals] = useState<number[]>([1]);
  const [active, setActive] = useState<Tab>({ kind: "terminal", id: 1 });
  const nextId = useState(() => ({ n: 2 }))[0];

  const addTerminal = () => {
    const id = nextId.n++;
    setTerminals((prev) => [...prev, id]);
    setActive({ kind: "terminal", id });
  };

  const closeTerminal = (id: number) => {
    setTerminals((prev) => {
      const remaining = prev.filter((t) => t !== id);
      if (active.kind === "terminal" && active.id === id) {
        setActive(remaining.length ? { kind: "terminal", id: remaining[0] } : { kind: "output" });
      }
      return remaining;
    });
  };

  const isActiveTerminal = (id: number) => active.kind === "terminal" && active.id === id;

  return (
    <section
      className="flex flex-none flex-col border-t"
      style={{
        height: collapsed ? 32 : 240,
        background: "var(--c-bg)",
        borderColor: "var(--c-line)",
      }}
    >
      <div
        className="flex h-8 flex-none items-center gap-1 border-b px-2"
        style={{ borderColor: "var(--c-line)", background: "var(--c-panel)" }}
      >
        {terminals.map((id, i) => (
          <button
            key={id}
            onClick={() => { setActive({ kind: "terminal", id }); }}
            className="group flex items-center gap-1.5 rounded px-2 py-1"
            style={{
              background: isActiveTerminal(id) ? "var(--c-elev-2)" : "transparent",
              color: isActiveTerminal(id) ? "var(--c-ink)" : "var(--c-dim)",
            }}
          >
            <span className="c-mono text-[10.5px] tracking-wide">
              {i === 0 ? "TERMINAL" : `bash ${i + 1}`}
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
        ))}

        <button
          onClick={() => setActive({ kind: "output" })}
          className="rounded px-2 py-1"
          style={{
            background: active.kind === "output" ? "var(--c-elev-2)" : "transparent",
            color: active.kind === "output" ? "var(--c-ink)" : "var(--c-dim)",
          }}
        >
          <span className="c-mono text-[10.5px] tracking-wide">OUTPUT</span>
        </button>

        <button
          onClick={addTerminal}
          title="New terminal"
          className="ml-1 rounded p-1"
          style={{ color: "var(--c-faint)" }}
        >
          <Plus className="h-3 w-3" />
        </button>

        <button
          onClick={onToggleCollapsed}
          title={collapsed ? "Expand panel" : "Collapse panel"}
          className="ml-auto rounded p-1"
          style={{ color: "var(--c-faint)" }}
        >
          <ChevronDown
            className="h-3.5 w-3.5 transition-transform"
            style={{ transform: collapsed ? "rotate(180deg)" : "none" }}
          />
        </button>
      </div>

      {!collapsed && (
        <div className="min-h-0 flex-1">
          {terminals.map((id) => (
            <div key={id} className={isActiveTerminal(id) ? "h-full" : "hidden"}>
              <CodeTerminal projectId={projectId} active={ready} />
            </div>
          ))}
          {active.kind === "output" && (
            <pre
              className="c-mono h-full overflow-auto p-3 text-[11px] leading-relaxed"
              style={{ color: "var(--c-dim)" }}
            >
              {output || "Run a file to see its output here."}
            </pre>
          )}
        </div>
      )}
    </section>
  );
}
