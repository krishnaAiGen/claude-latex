"use client";

import { useEffect, useState, type RefObject } from "react";
import { useRouter } from "next/navigation";
import { useEditorStore } from "@/store/editorStore";
import Mark from "./Mark";

const NAV_LINKS = [
  { label: "Features", id: "features" },
  { label: "Pricing", id: "pricing" },
] as const;

export default function LandingNav({ scrollRef }: { scrollRef: RefObject<HTMLDivElement | null> }) {
  const router = useRouter();
  const user = useEditorStore((s) => s.user);
  const [activeId, setActiveId] = useState<string>("");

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
      scrollRef.current.scrollTo({ top: el.offsetTop - 60, behavior: "smooth" });
    }
  };

  return (
    <header
      style={{
        position: "sticky",
        top: 0,
        zIndex: 20,
        background: "color-mix(in oklab, var(--bg) 80%, transparent)",
        backdropFilter: "blur(10px)",
        WebkitBackdropFilter: "blur(10px)",
        borderBottom: "1px solid var(--rule)",
      }}
    >
      <div style={{ maxWidth: 1240, margin: "0 auto", padding: "14px 32px", display: "flex", alignItems: "center", justifyContent: "space-between" }}>
        <Mark />

        <nav className="landing-nav-links" style={{ display: "flex", gap: 24, fontSize: 13 }}>
          {NAV_LINKS.map(({ label, id }) => {
            const active = activeId === id;
            return (
              <a
                key={id}
                href={`#${id}`}
                onClick={(e) => { e.preventDefault(); scrollTo(id); }}
                style={{
                  color: active ? "var(--ink)" : "var(--ink-3)",
                  textDecoration: "none",
                  fontWeight: active ? 600 : 400,
                  borderBottom: active ? "2px solid var(--accent)" : "2px solid transparent",
                  paddingBottom: 2,
                  transition: "color .15s, border-color .15s",
                }}
              >
                {label}
              </a>
            );
          })}
        </nav>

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
    </header>
  );
}
