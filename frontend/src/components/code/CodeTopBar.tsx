"use client";

/**
 * Top bar: product mark, the user's code projects as tabs, model picker,
 * theme toggle, avatar.
 *
 * The mockup shows per-tab agent state ("3m", "needs you"). We only stream the
 * project that is open, so only the active tab carries live state; the others
 * get a neutral dot rather than an invented one.
 */
import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { Check, ChevronDown, Moon, Plus, Sun } from "lucide-react";

import { useEditorStore } from "@/store/editorStore";

export interface ProjectTab {
  id: string;
  name: string;
}

interface Props {
  projects: ProjectTab[];
  activeId: string;
  /** Live state for the active tab only. */
  agentRunning: boolean;
  needsApproval: boolean;
  elapsedLabel?: string;
  models: { id: string; label: string }[];
  model: string;
  onModelChange: (id: string) => void;
  onNewProject: () => void;
  userInitials: string;
}

// The app's themes, split by luminance. Code mode defaults to dark, so the
// toggle flips to whichever side the user is not on. Exported so the View
// menu's theme toggle stays in lockstep with this button.
export const DARK_THEME = "obsidian" as const;
export const LIGHT_THEME = "light" as const;
export const DARK_SET = new Set(["obsidian", "dusk", "dark"]);

export default function CodeTopBar({
  projects, activeId, agentRunning, needsApproval, elapsedLabel,
  models, model, onModelChange, onNewProject, userInitials,
}: Props) {
  const router = useRouter();
  const theme = useEditorStore((s) => s.theme);
  const setTheme = useEditorStore((s) => s.setTheme);
  const isDark = DARK_SET.has(theme);
  const [modelOpen, setModelOpen] = useState(false);
  const modelRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!modelOpen) return;
    const onDown = (e: MouseEvent) => {
      if (!modelRef.current?.contains(e.target as Node)) setModelOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, [modelOpen]);

  const activeModel = models.find((m) => m.id === model);

  return (
    <header
      className="flex h-[45px] flex-none items-stretch border-b"
      style={{ background: "var(--c-panel)", borderColor: "var(--c-line)" }}
    >
      {/* mark */}
      <div className="flex flex-none items-center gap-2.5 pl-4 pr-3.5">
        <div
          className="h-4 w-4 rounded"
          style={{ background: "var(--c-acc)", boxShadow: "0 0 0 3px var(--c-acc-dim)" }}
        />
        <span className="text-[13px] font-semibold leading-none tracking-[0.01em]">Sagitra</span>
        <span
          className="c-mono rounded border px-[5px] py-[3px] text-[10px] font-medium leading-none"
          style={{ color: "var(--c-faint)", borderColor: "var(--c-line-2)" }}
        >
          CODE
        </span>
      </div>

      {/* project tabs */}
      <div className="flex min-w-0 flex-1 items-stretch gap-px overflow-hidden">
        {projects.map((p) => {
          const active = p.id === activeId;
          return (
            <button
              key={p.id}
              onClick={() => { if (!active) router.push(`/code/${p.id}`); }}
              className="flex max-w-[280px] min-w-0 items-center gap-2 px-3.5 text-left"
              style={{
                background: active ? "var(--c-bg)" : "transparent",
                borderTop: `2px solid ${active ? "var(--c-acc)" : "transparent"}`,
              }}
            >
              <span
                className={`h-1.5 w-1.5 flex-none rounded-full ${active && agentRunning ? "c-pulse" : ""}`}
                style={{
                  background: active
                    ? (needsApproval ? "var(--c-amber)" : "var(--c-acc)")
                    : "var(--c-faint)",
                }}
              />
              <span
                className="truncate text-[12.5px] leading-none"
                style={{
                  color: active ? "var(--c-ink)" : "var(--c-dim)",
                  fontWeight: active ? 500 : 400,
                }}
              >
                {p.name}
              </span>
              {active && needsApproval && (
                <span className="c-mono flex-none text-[10px] leading-none" style={{ color: "var(--c-amber)" }}>
                  needs you
                </span>
              )}
              {active && !needsApproval && elapsedLabel && (
                <span className="c-mono flex-none text-[10px] leading-none" style={{ color: "var(--c-acc)" }}>
                  {elapsedLabel}
                </span>
              )}
            </button>
          );
        })}
        <button
          onClick={onNewProject}
          title="New code project"
          className="flex flex-none items-center px-3"
          style={{ color: "var(--c-faint)" }}
        >
          <Plus className="h-3.5 w-3.5" />
        </button>
      </div>

      {/* right cluster */}
      <div className="flex flex-none items-center gap-2 pr-3.5 pl-3">
        <div ref={modelRef} className="relative">
          <button
            onClick={() => setModelOpen((v) => !v)}
            className="flex items-center gap-2 rounded border px-2.5 py-1.5"
            style={{ borderColor: "var(--c-line-2)", background: "var(--c-bg)" }}
          >
            <span className="h-1.5 w-1.5 rounded-full" style={{ background: "var(--c-acc)" }} />
            <span className="c-mono text-[11px] leading-none" style={{ color: "var(--c-dim)" }}>
              {activeModel?.label ?? "model"}
            </span>
            <ChevronDown className="h-3 w-3" style={{ color: "var(--c-faint)" }} />
          </button>
          {modelOpen && (
            <div
              className="absolute right-0 top-[calc(100%+4px)] z-50 min-w-[220px] overflow-hidden rounded border py-1 shadow-lg"
              style={{ background: "var(--c-elev)", borderColor: "var(--c-line-2)" }}
            >
              {models.map((m) => (
                <button
                  key={m.id}
                  onClick={() => { onModelChange(m.id); setModelOpen(false); }}
                  className="flex w-full items-center gap-2 px-3 py-1.5 text-left"
                  style={{ color: m.id === model ? "var(--c-ink)" : "var(--c-dim)" }}
                >
                  <Check
                    className="h-3 w-3 flex-none"
                    style={{ opacity: m.id === model ? 1 : 0, color: "var(--c-acc)" }}
                  />
                  <span className="c-mono truncate text-[11px]">{m.id}</span>
                </button>
              ))}
            </div>
          )}
        </div>

        <button
          onClick={() => setTheme(isDark ? LIGHT_THEME : DARK_THEME)}
          className="flex items-center gap-1.5 rounded border px-2.5 py-1.5"
          style={{ borderColor: "var(--c-line-2)", background: "var(--c-bg)" }}
          title={isDark ? "Switch to light" : "Switch to dark"}
        >
          {isDark
            ? <Moon className="h-3 w-3" style={{ color: "var(--c-dim)" }} />
            : <Sun className="h-3 w-3" style={{ color: "var(--c-dim)" }} />}
          <span className="c-mono text-[11px] leading-none" style={{ color: "var(--c-dim)" }}>
            {isDark ? "dark" : "light"}
          </span>
        </button>

        <div
          className="flex h-6 w-6 items-center justify-center rounded-full text-[10px] font-semibold"
          style={{ background: "var(--c-elev-2)", color: "var(--c-dim)" }}
          title="Account"
        >
          {userInitials}
        </div>
      </div>
    </header>
  );
}
