"use client";

/**
 * Left activity rail.
 *
 * The mockup shows five slots (FS, search, GIT, MCP, SK). Only the three that
 * are actually wired are rendered — a rail of buttons that do nothing is worse
 * than a shorter rail.
 */
import { Settings } from "lucide-react";

export type RailView = "files" | "search" | "git";

interface Props {
  view: RailView;
  onChange: (view: RailView) => void;
  /** Changed-file count, shown as a badge on the git slot. */
  changeCount: number;
}

const ITEMS: { id: RailView; label: string; title: string }[] = [
  { id: "files", label: "FS", title: "Explorer" },
  { id: "search", label: "/?", title: "Search" },
  { id: "git", label: "GIT", title: "Source control" },
];

export default function CodeRail({ view, onChange, changeCount }: Props) {
  return (
    <nav
      className="flex w-[45px] flex-none flex-col items-center border-r pt-1.5"
      style={{ background: "var(--c-panel)", borderColor: "var(--c-line)" }}
    >
      {ITEMS.map((item) => {
        const active = view === item.id;
        return (
          <button
            key={item.id}
            onClick={() => onChange(item.id)}
            title={item.title}
            className="relative flex h-10 w-full items-center justify-center"
            style={{ color: active ? "var(--c-ink)" : "var(--c-faint)" }}
          >
            {active && (
              <span
                className="absolute left-0 top-1/2 h-5 w-[2px] -translate-y-1/2"
                style={{ background: "var(--c-acc)" }}
              />
            )}
            <span
              className="c-mono text-[11px] font-medium leading-none tracking-wide"
              style={{
                background: active ? "var(--c-elev-2)" : "transparent",
                borderRadius: 4,
                padding: "4px 5px",
              }}
            >
              {item.label}
            </span>
            {item.id === "git" && changeCount > 0 && (
              <span
                className="c-mono absolute right-[3px] top-[2px] flex h-[13px] min-w-[13px] items-center justify-center rounded-full px-[3px] text-[8.5px] font-semibold leading-none"
                style={{ background: "var(--c-acc)", color: "#fff" }}
              >
                {changeCount > 99 ? "99+" : changeCount}
              </span>
            )}
          </button>
        );
      })}

      <div className="mt-auto pb-2">
        <button
          title="Settings"
          onClick={() => { window.location.href = "/settings"; }}
          className="flex h-9 w-9 items-center justify-center"
          style={{ color: "var(--c-faint)" }}
        >
          <Settings className="h-3.5 w-3.5" />
        </button>
      </div>
    </nav>
  );
}
