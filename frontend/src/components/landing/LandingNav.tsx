"use client";

import { useEffect, useState, type RefObject } from "react";
import { useRouter } from "next/navigation";
import { Moon, Sun } from "lucide-react";
import { useEditorStore } from "@/store/editorStore";
import Mark from "./Mark";

const NAV_LINKS = [
  { label: "The loop", id: "loop" },
  { label: "Research", id: "research" },
  { label: "Writing", id: "writing" },
  { label: "Review", id: "review" },
  // Temporarily disabled — re-enable in a few days.
  // { label: "Team", id: "team" },
  { label: "Pricing", id: "pricing" },
] as const;

const EXTERNAL_LINKS = [
  { label: "Docs", href: "/docs" },
  { label: "Blog", href: "/blog" },
] as const;

export default function LandingNav({ scrollRef }: { scrollRef: RefObject<HTMLDivElement | null> }) {
  const router = useRouter();
  const { user, theme, toggleTheme } = useEditorStore();
  const [activeId, setActiveId] = useState<string>("");

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme === "light" ? "" : theme);
  }, [theme]);

  useEffect(() => {
    const container = scrollRef.current;
    if (!container) return;
    const onScroll = () => {
      const offset = container.scrollTop + container.clientHeight * 0.3;
      let current = "";
      for (const { id } of NAV_LINKS) {
        const el = document.getElementById(id);
        if (el && el.offsetTop <= offset) current = id;
      }
      setActiveId(current);
    };
    container.addEventListener("scroll", onScroll, { passive: true });
    onScroll();
    return () => container.removeEventListener("scroll", onScroll);
  }, [scrollRef]);

  const scrollTo = (id: string) => {
    const el = document.getElementById(id);
    if (el && scrollRef.current) {
      // Measure the sticky stack rather than assuming the nav's own height: the
      // announcement banner sits above the nav inside it and comes and goes, so
      // a hardcoded offset would leave section headings hidden behind the bar.
      const stack = document.getElementById("landing-sticky");
      const offset = (stack?.getBoundingClientRect().height ?? 60) + 12;
      scrollRef.current.scrollTo({ top: el.offsetTop - offset, behavior: "smooth" });
    }
  };

  const isDark = theme === "obsidian" || theme === "dusk";

  return (
    <header style={{
      position: "sticky", top: 0, zIndex: 20,
      background: "color-mix(in oklab, var(--bg) 80%, transparent)",
      backdropFilter: "blur(10px)", WebkitBackdropFilter: "blur(10px)",
      borderBottom: "1px solid var(--rule)",
    }}>
      <div className="landing-nav-bar" style={{ padding: "14px 48px", display: "grid", gridTemplateColumns: "1fr auto 1fr", alignItems: "center" }}>
        <div style={{ display: "flex", alignItems: "center" }}>
          <Mark />
        </div>

        <nav className="landing-nav-links" style={{ display: "flex", gap: 24, fontSize: 13, justifySelf: "center" }}>
          {NAV_LINKS.map(({ label, id }) => {
            const active = activeId === id;
            return (
              <a key={id} className="landing-nav-anchor" href={`#${id}`} onClick={(e) => { e.preventDefault(); scrollTo(id); /* Team nav temporarily disabled — restore the "sagitra:open-team" dispatch when re-enabling the Team link. */ }}
                style={{ color: active ? "var(--ink)" : "var(--ink-3)", textDecoration: "none", fontWeight: active ? 600 : 400, borderBottom: active ? "2px solid var(--accent)" : "2px solid transparent", paddingBottom: 2, transition: "color .15s, border-color .15s" }}>
                {label}
              </a>
            );
          })}
          {EXTERNAL_LINKS.map(({ label, href }) => (
            <a key={href} href={href} style={{ color: "var(--ink-3)", textDecoration: "none", paddingBottom: 2, borderBottom: "2px solid transparent", transition: "color .15s" }}>
              {label}
            </a>
          ))}
          {/* Opens the contact form. The modal is mounted once in LandingPage;
              the footer's Contact link fires the same event. */}
          <a
            href="#contact"
            onClick={(e) => { e.preventDefault(); window.dispatchEvent(new CustomEvent("sagitra:open-contact")); }}
            style={{ color: "var(--ink-3)", textDecoration: "none", paddingBottom: 2, borderBottom: "2px solid transparent", transition: "color .15s" }}
          >
            Contact
          </a>
        </nav>

        <div style={{ display: "flex", alignItems: "center", gap: 10, justifySelf: "end" }}>
          <button onClick={toggleTheme} className="btn ghost icon" title="Toggle theme">
            {isDark
              ? <Sun size={14} style={{ color: "var(--warn)" }} />
              : <Moon size={14} style={{ color: "var(--ink-3)" }} />}
          </button>

          {user ? (
            <button className="btn primary sm" onClick={() => router.push("/dashboard")} style={{ gap: 6 }}>
              Open dashboard →
            </button>
          ) : (
            <button className="btn primary sm" onClick={() => scrollTo("auth-card")} style={{ gap: 6 }}>
              Get started →
            </button>
          )}
        </div>
      </div>
    </header>
  );
}
