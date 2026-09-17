"use client";

import { MODES } from "./loopData";

const MONO = "var(--font-loop-mono), 'IBM Plex Mono', monospace";
const SERIF = "var(--font-loop-serif), 'Playfair Display', serif";

export default function WhatRunsToday() {
  return (
    <section id="loop" style={{ padding: "80px 28px", maxWidth: 820, margin: "0 auto", scrollMarginTop: 70 }}>
      <div style={{ minWidth: 0 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 9, fontFamily: MONO, fontSize: 11, letterSpacing: ".14em", textTransform: "uppercase", color: "#5c6169" }}>
          <span style={{ padding: "3px 8px", borderRadius: 999, background: "var(--a3)", color: "var(--a1)", fontSize: 10 }}>● live</span>
          <span>What runs today</span>
        </div>
        <h2 style={{ margin: "16px 0 0", fontFamily: SERIF, fontWeight: 400, fontSize: "clamp(30px,3.6vw,44px)", lineHeight: 1.1, letterSpacing: "-.015em" }}>
          The autonomous loop is what we&rsquo;re building. <span style={{ fontStyle: "italic", color: "var(--a1)" }}>Three of its agents already run.</span>
        </h2>
        <p style={{ margin: "16px 0 0", maxWidth: "54ch", fontSize: 16, lineHeight: 1.62, color: "#3f454c" }}>
          Each stage is an agent, and they argue: literature is cited, code is run, LaTeX is written, objections
          are passed back, nothing survives on politeness. Three agents are live and paid for by researchers at
          IIT Bombay, IIT Guwahati and beyond; experiment execution and full autonomous passes ship next.
        </p>
        <div style={{ marginTop: 22, display: "flex", flexDirection: "column", gap: 10 }}>
          {MODES.map((m) => (
            <div key={m.n} style={{ display: "flex", gap: 13, alignItems: "flex-start", padding: "13px 14px", background: m.bg, border: `1px solid ${m.border}`, borderRadius: 11 }}>
              <span style={{ flex: "none", width: 22, height: 22, borderRadius: 6, background: m.chipBg, color: m.chipColor, display: "flex", alignItems: "center", justifyContent: "center", fontFamily: MONO, fontSize: 10 }}>{m.n}</span>
              <div style={{ minWidth: 0 }}>
                <div style={{ fontSize: 14.5, fontWeight: 600 }}>{m.name}</div>
                <div style={{ marginTop: 3, fontSize: 13.5, lineHeight: 1.5, color: "#5c6169" }}>{m.desc}</div>
              </div>
            </div>
          ))}
        </div>
        <div style={{ marginTop: 18, display: "flex", alignItems: "flex-start", gap: 11, padding: "13px 15px", background: "#fdf8ef", border: "1px solid rgba(166,112,26,.32)", borderRadius: 11 }}>
          <span style={{ flex: "none", fontFamily: MONO, fontSize: 10, letterSpacing: ".1em", textTransform: "uppercase", color: "#a6701a", padding: "4px 8px", border: "1px solid rgba(166,112,26,.4)", borderRadius: 999 }}>◆ you</span>
          <span style={{ fontSize: 14, lineHeight: 1.55, color: "#3f454c" }}>
            Autonomous does not mean unsupervised. The loop pauses at the decisions that change the science,
            which arm to keep, whether an objection is worth another pass, so your idea never drifts into
            whatever the agents find easier.
          </span>
        </div>
        <p style={{ margin: "18px 0 0", paddingTop: 14, borderTop: "1px solid rgba(20,23,26,.08)", fontSize: 13.5, lineHeight: 1.55, color: "#5c6169" }}>
          Every objection is passed between agents until it is resolved, or kills the idea cheaply.
        </p>
        <div style={{ marginTop: 20, display: "flex", gap: 12, flexWrap: "wrap" }}>
          <a className="ll-btn-dark" href="/scripta" style={{ display: "inline-flex", alignItems: "center", gap: 8, padding: "11px 17px", borderRadius: 10, background: "#14171a", color: "#fff", fontSize: 14, fontWeight: 500 }}>
            Open the workspace <span style={{ opacity: 0.6 }}>→</span>
          </a>
          <a className="ll-btn-outline" href="#pricing" style={{ display: "inline-flex", alignItems: "center", gap: 8, padding: "11px 17px", borderRadius: 10, border: "1px solid rgba(20,23,26,.2)", color: "#14171a", fontSize: 14, fontWeight: 500 }}>
            Free for your first paper
          </a>
        </div>
      </div>
    </section>
  );
}
