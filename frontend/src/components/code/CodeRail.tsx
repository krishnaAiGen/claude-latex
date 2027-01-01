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
      className="flex w-[52px] flex-none flex-col items-center gap-1 pt-1"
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
            data-on={active}
            className="c-tab relative flex h-9 w-9 items-center justify-center"
          >
            <item.icon className="h-[18px] w-[18px]" strokeWidth={1.75} />
            {item.id === "git" && changeCount > 0 && (
              <span
                className="absolute -right-[3px] -top-[3px] flex h-[15px] min-w-[15px] items-center justify-center rounded-full px-[3px] text-[10px] font-semibold leading-none"
                style={{ background: "var(--c-acc)", color: "var(--c-on-acc)" }}
              >
                {changeCount > 99 ? "99+" : changeCount}
              </span>
            )}
          </button>
        );
      })}

      <div className="mt-auto flex flex-col gap-1 pb-1">
        {[
          { href: "/dashboard", label: "All projects", icon: Home },
          { href: "/settings", label: "Settings", icon: Settings },
        ].map(({ href, label, icon: Icon }) => (
          <Link
            key={href}
            href={href}
            title={label}
            aria-label={label}
            className="c-tab flex h-9 w-9 items-center justify-center"
          >
            <Icon className="h-[17px] w-[17px]" strokeWidth={1.75} />
          </Link>
        ))}
      </div>
    </nav>
  );
}
