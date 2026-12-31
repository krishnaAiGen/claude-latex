"use client";

/** Left activity rail: what the side panel shows, and the ways out. */
import Link from "next/link";
import { Files, GitCompareArrows, Home, type LucideIcon, Search, Settings } from "lucide-react";

export type RailView = "files" | "search" | "git";

interface Props {
  view: RailView;
  onChange: (view: RailView) => void;
  /** Changed-file count, shown as a badge on the git slot. */
  changeCount: number;
}

const ITEMS: { id: RailView; icon: LucideIcon; title: string }[] = [
  { id: "files", icon: Files, title: "Explorer" },
  { id: "search", icon: Search, title: "Search" },
  { id: "git", icon: GitCompareArrows, title: "Changes" },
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
            aria-label={item.title}
            aria-pressed={active}
            className="c-hover relative flex h-11 w-full items-center justify-center"
            style={{ color: active ? "var(--c-ink)" : "var(--c-faint)" }}
          >
            {active && (
              <span
                className="absolute left-0 top-1/2 h-5 w-[2px] -translate-y-1/2"
                style={{ background: "var(--c-acc)" }}
              />
            )}
            <item.icon className="h-[18px] w-[18px]" strokeWidth={1.75} />
            {item.id === "git" && changeCount > 0 && (
              <span
                className="c-mono absolute right-[4px] top-[3px] flex h-[15px] min-w-[15px] items-center justify-center rounded-full px-[3px] text-[10px] font-semibold leading-none"
                style={{ background: "var(--c-acc)", color: "#fff" }}
              >
                {changeCount > 99 ? "99+" : changeCount}
              </span>
            )}
          </button>
        );
      })}

      <div className="mt-auto pb-2">
        {[
          { href: "/dashboard", label: "All projects", icon: Home },
          { href: "/settings", label: "Settings", icon: Settings },
        ].map(({ href, label, icon: Icon }) => (
          <Link
            key={href}
            href={href}
            title={label}
            aria-label={label}
            className="c-hover flex h-10 w-[45px] items-center justify-center"
            style={{ color: "var(--c-faint)" }}
          >
            <Icon className="h-[17px] w-[17px]" strokeWidth={1.75} />
          </Link>
        ))}
      </div>
    </nav>
  );
}
