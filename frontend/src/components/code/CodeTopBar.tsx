"use client";

/**
 * Top bar: where you are (product / project), the menus, and the settings that
 * apply to the whole workspace. One row, so the work starts right below it.
 */
import { type ReactNode, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Check, ChevronsUpDown, ChevronDown, Moon, Plus, Sun } from "lucide-react";

import { modelName } from "@/lib/codePaths";
import { setCodeTheme, useCodeTheme } from "@/lib/codeTheme";

export interface ProjectTab {
  id: string;
  name: string;
}

interface Props {
  projects: ProjectTab[];
  activeId: string;
  /** State of the open project's agents; the others aren't streamed. */
  agentRunning: boolean;
  needsApproval: boolean;
  elapsedLabel?: string;
  menus: ReactNode;
  models: { id: string; label: string }[];
  model: string;
  onModelChange: (id: string) => void;
  onNewProject: () => void;
  userInitials: string;
}

export default function CodeTopBar({
  projects, activeId, agentRunning, needsApproval, elapsedLabel, menus,
  models, model, onModelChange, onNewProject, userInitials,
}: Props) {
  const router = useRouter();
  const isDark = useCodeTheme() === "dark";
  const activeModel = models.find((m) => m.id === model);
  const name = projects.find((p) => p.id === activeId)?.name ?? "Project";

  return (
    <header className="relative z-30 flex h-12 flex-none items-center gap-1 px-3">
      <Link href="/dashboard" title="All projects" className="c-hover flex flex-none items-center gap-2.5 rounded-lg px-2 py-1.5">
        <span
          aria-hidden
          className="flex h-6 w-6 items-center justify-center rounded-[7px] text-[16px] leading-none"
          style={{ background: "var(--c-acc)", color: "var(--c-on-acc)", fontFamily: "var(--font-serif)" }}
        >
          S
        </span>
        <span className="text-[17px] leading-none" style={{ fontFamily: "var(--font-serif)" }}>Sagitra</span>
      </Link>

      <span aria-hidden className="text-[15px]" style={{ color: "var(--c-line-2)" }}>/</span>

      <Dropdown
        label="Switch project"
        className="min-w-0"
        menuClass="left-0 w-[280px]"
        button={(
          <>
            <span className="truncate text-[13.5px] font-medium">{name}</span>
            {(needsApproval || agentRunning) && (
              <span
                className="flex flex-none items-center gap-1.5 text-[12px]"
                style={{ color: needsApproval ? "var(--c-amber)" : "var(--c-acc)" }}
              >
                <span className={`h-1.5 w-1.5 rounded-full bg-current ${needsApproval ? "" : "c-pulse"}`} />
                {needsApproval ? "needs you" : elapsedLabel}
              </span>
            )}
            <ChevronsUpDown className="h-3.5 w-3.5 flex-none" style={{ color: "var(--c-faint)" }} />
          </>
        )}
      >
        {(close) => (
          <>
            <div className="max-h-[50vh] overflow-y-auto">
              {projects.map((p) => (
                <Option
                  key={p.id}
                  on={p.id === activeId}
                  onClick={() => { close(); if (p.id !== activeId) router.push(`/code/${p.id}`); }}
                >
                  {p.name}
                </Option>
              ))}
            </div>
            <div className="mx-2 my-1 h-px" style={{ background: "var(--c-line-2)" }} />
            <button
              role="menuitem"
              onClick={() => { close(); onNewProject(); }}
              className="c-item gap-2 px-2.5 py-2 text-[13px]"
            >
              <Plus className="h-3.5 w-3.5 flex-none" style={{ color: "var(--c-dim)" }} /> New code project
            </button>
          </>
        )}
      </Dropdown>

      <div className="ml-2 flex-none">{menus}</div>

      <div className="ml-auto flex flex-none items-center gap-1">
        <Dropdown
          label="Model the agent uses"
          menuClass="right-0 w-[240px]"
          button={(
            <>
              <span className="whitespace-nowrap text-[13px]" style={{ color: "var(--c-dim)" }}>
                {activeModel ? modelName(activeModel.id) : "Model"}
              </span>
              <ChevronDown className="h-3.5 w-3.5" style={{ color: "var(--c-faint)" }} />
            </>
          )}
        >
          {(close) => models.map((m) => (
            <Option key={m.id} on={m.id === model} onClick={() => { close(); onModelChange(m.id); }}>
              {modelName(m.id)}
            </Option>
          ))}
        </Dropdown>

        <button
          onClick={() => setCodeTheme(isDark ? "light" : "dark")}
          className="c-icon"
          title={isDark ? "Switch to light" : "Switch to dark"}
          aria-label={isDark ? "Switch to light" : "Switch to dark"}
        >
          {isDark ? <Moon className="h-4 w-4" /> : <Sun className="h-4 w-4" />}
        </button>

        <div
          className="ml-1.5 flex h-7 w-7 items-center justify-center rounded-full text-[11px] font-semibold"
          style={{ background: "var(--c-elev-2)", color: "var(--c-dim)" }}
          title="Account"
        >
          {userInitials}
        </div>
      </div>
    </header>
  );
}

function Dropdown({
  label, button, menuClass, className = "", children,
}: {
  label: string;
  button: ReactNode;
  menuClass: string;
  className?: string;
  children: (close: () => void) => ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (!rootRef.current?.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  return (
    <div ref={rootRef} className={`relative ${className}`}>
      <button
        onClick={() => setOpen((v) => !v)}
        title={label}
        aria-haspopup="menu"
        aria-expanded={open}
        className="c-hover flex max-w-full items-center gap-2 rounded-lg px-2.5 py-1.5"
        style={{ background: open ? "var(--c-hover)" : undefined }}
      >
        {button}
      </button>
      {open && (
        <div role="menu" aria-label={label} className={`c-pop absolute top-[calc(100%+6px)] z-50 p-1.5 ${menuClass}`}>
          {children(() => setOpen(false))}
        </div>
      )}
    </div>
  );
}

function Option({ on, onClick, children }: { on: boolean; onClick: () => void; children: ReactNode }) {
  return (
    <button
      role="menuitemradio"
      aria-checked={on}
      onClick={onClick}
      className="c-item gap-2 px-2.5 py-2 text-[13px]"
      style={{ color: on ? "var(--c-ink)" : "var(--c-dim)", fontWeight: on ? 500 : 400 }}
    >
      <span className="min-w-0 flex-1 truncate">{children}</span>
      {on && <Check className="h-3.5 w-3.5 flex-none" style={{ color: "var(--c-acc)" }} />}
    </button>
  );
}
