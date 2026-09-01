"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";
import { Moon, Sun } from "lucide-react";
import Mark from "@/components/landing/Mark";
import LandingFooter from "@/components/landing/LandingFooter";
import WorkshopBanner from "@/components/landing/WorkshopBanner";
import { useEditorStore } from "@/store/editorStore";

export default function BlogShell({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const { user, theme, toggleTheme } = useEditorStore();
  const isDark = theme === "obsidian" || theme === "dusk";

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme === "light" ? "" : theme);
  }, [theme]);

  return (
    <div style={{ height: "100vh", overflowY: "auto", fontFamily: "var(--font-ui)", background: "var(--bg)", color: "var(--ink)" }}>
      <WorkshopBanner />
      <div className="paper-bg" style={{ position: "relative" }}>
        <div
          className="grid-lines"
          style={{ position: "absolute", inset: 0, opacity: 0.35, maskImage: "radial-gradient(ellipse at 50% 0%, black, transparent 70%)", WebkitMaskImage: "radial-gradient(ellipse at 50% 0%, black, transparent 70%)", pointerEvents: "none" }}
        />
        <div style={{ position: "relative", zIndex: 1 }}>

          <header style={{
            position: "sticky", top: 0, zIndex: 20,
            background: "color-mix(in oklab, var(--bg) 80%, transparent)",
            backdropFilter: "blur(10px)", WebkitBackdropFilter: "blur(10px)",
            borderBottom: "1px solid var(--rule)",
          }}>
            <div style={{ maxWidth: 1280, margin: "0 auto", padding: "12px 32px", display: "flex", alignItems: "center", gap: 24 }}>
              <Mark />
              <nav style={{ display: "flex", gap: 20, fontSize: 13 }}>
                <a href="/" style={{ color: "var(--ink-3)", textDecoration: "none" }}>Home</a>
                <a href="/docs" style={{ color: "var(--ink-3)", textDecoration: "none" }}>Docs</a>
                <span style={{ color: "var(--ink)", fontWeight: 600, borderBottom: "2px solid var(--accent)", paddingBottom: 2 }}>Blog</span>
              </nav>
              <span style={{ flex: 1 }} />
              <button onClick={toggleTheme} className="btn ghost icon" title="Toggle theme">
                {isDark
                  ? <Sun size={14} style={{ color: "var(--warn)" }} />
                  : <Moon size={14} style={{ color: "var(--ink-3)" }} />}
              </button>
              {user ? (
                <button className="btn primary sm" onClick={() => router.push("/dashboard")}>Open dashboard →</button>
              ) : (
                <button className="btn primary sm" onClick={() => router.push("/login")}>Get started →</button>
              )}
            </div>
          </header>

          {children}
        </div>
      </div>
      <LandingFooter />
    </div>
  );
}
