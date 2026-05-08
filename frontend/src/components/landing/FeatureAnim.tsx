"use client";

import React, { useEffect, useState } from "react";

export type AnimKind =
  | "codemirror" | "aichat" | "scholar" | "diff" | "collab" | "files"
  | "library" | "queue" | "makenote"
  | "agents" | "findings" | "fixes"
  | "comments" | "imgmath" | "history" | "models"
  | "researchchat" | "askwithai" | "ragsteps" | "reviewchat";

function useLoop(period = 4000) {
  const [t, setT] = useState(0);
  useEffect(() => {
    let raf: number;
    let start: number | undefined;
    const tick = (now: number) => {
      if (!start) start = now;
      setT(((now - start) % period) / period);
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [period]);
  return t;
}

export default function FeatureAnim({ kind, color }: { kind: AnimKind; color: string }) {
  const t = useLoop(4200);

  const wrap: React.CSSProperties = {
    height: 120,
    position: "relative",
    overflow: "hidden",
    borderTop: "1px solid var(--rule)",
    background: `linear-gradient(180deg, color-mix(in oklab, ${color} 4%, var(--bg-2)), var(--bg-2))`,
    fontFamily: "var(--font-mono)",
    fontSize: 9.5,
  };
  const inner: React.CSSProperties = { position: "absolute", inset: 0, padding: 10, display: "flex", flexDirection: "column" };

  const dim = (x: number) => `color-mix(in oklab, ${color} ${x}%, transparent)`;
  const phase = (offset = 0, segs = 4) => Math.floor(((t + offset) % 1) * segs);

  if (kind === "codemirror") {
    const lines = [
      ["\\section", "{", "Introduction", "}"],
      ["We", "study", "the", "effect", "of"],
      ["\\textbf", "{", "attention", "}", "on"],
      ["\\begin", "{", "equation", "}"],
      ["  E", "=", "mc^2"],
    ];
    const active = Math.floor(t * 5) % lines.length;
    const tokenColor = ["var(--accent)", "var(--ink-2)", "var(--ink)", "var(--ink-2)", "var(--accent-3)"];
    return (
      <div style={wrap}>
        <div style={{ ...inner, padding: 0 }}>
          {lines.map((toks, i) => (
            <div key={i} style={{ display: "flex", alignItems: "center", gap: 6, padding: "2px 10px", background: i === active ? dim(8) : "transparent", transition: "background .25s" }}>
              <span style={{ color: "var(--ink-4)", minWidth: 14, textAlign: "right", fontSize: 8.5 }}>{i + 1}</span>
              <div style={{ display: "flex", gap: 3 }}>
                {toks.map((tk, ti) => (
                  <span key={ti} style={{ color: tk.startsWith("\\") ? "var(--accent)" : tk === "{" || tk === "}" ? "var(--accent-3)" : tokenColor[ti % 5], fontWeight: tk.startsWith("\\") ? 600 : 400 }}>{tk}</span>
                ))}
                {i === active && <span className="caret" style={{ background: color, marginLeft: 2 }} />}
              </div>
            </div>
          ))}
        </div>
      </div>
    );
  }

  if (kind === "aichat") {
    const p = phase(0, 3);
    return (
      <div style={wrap}>
        <div style={{ ...inner, gap: 5 }}>
          <div style={{ alignSelf: "flex-end", maxWidth: "85%", padding: "5px 8px", borderRadius: 6, background: "var(--ink)", color: "var(--bg)", fontSize: 9.5 }}>tighten §2 abstract</div>
          <div style={{ alignSelf: "flex-start", maxWidth: "90%", padding: "5px 8px", borderRadius: 6, background: dim(10), border: `1px solid ${dim(25)}`, color: "var(--ink-2)", fontSize: 9.5 }}>
            {p === 0 ? <span style={{ opacity: .5 }}>…</span> : p === 1 ? <><span className="td" /><span className="td" /><span className="td" /></> : <>✓ rewrote 3 sentences · main.tex L42</>}
          </div>
          <div style={{ marginTop: "auto", padding: "4px 8px", borderRadius: 5, background: "var(--paper)", border: "1px solid var(--rule)", color: "var(--ink-3)", fontSize: 9, display: "flex", alignItems: "center", gap: 6 }}>
            <span style={{ color }}>◆</span> ask the document…
          </div>
        </div>
      </div>
    );
  }

  if (kind === "scholar") {
    const items = ["Vaswani 2017 · Attention Is All You Need", "Hochreiter 1997 · LSTM", "Devlin 2019 · BERT"];
    const sel = Math.floor(t * 3) % items.length;
    return (
      <div style={wrap}>
        <div style={{ ...inner, gap: 4 }}>
          <div style={{ padding: "4px 8px", background: "var(--paper)", border: "1px solid var(--rule)", borderRadius: 5, color: "var(--ink-2)" }}>
            <span style={{ color, fontWeight: 700 }}>@google_scholar</span> attention transformer<span className="caret" style={{ background: color }} />
          </div>
          {items.map((it, i) => (
            <div key={i} style={{ padding: "3px 8px", borderRadius: 4, background: i === sel ? dim(15) : "transparent", color: i === sel ? "var(--ink)" : "var(--ink-3)", fontSize: 9.5, transition: "all .2s" }}>
              <span style={{ color, fontWeight: 700, marginRight: 5 }}>{i === sel ? "▸" : " "}</span>{it}
            </div>
          ))}
        </div>
      </div>
    );
  }

  if (kind === "diff") {
    const chunk = Math.floor(t * 3) % 3;
    return (
      <div style={wrap}>
        <div style={{ ...inner, padding: 8, gap: 3 }}>
          {[["We attempt to investigate", "We study"], ["the various properties", "the properties"], ["under weak fields", "under weak fields"]].map(([a, b], i) => (
            <div key={i} style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 4, opacity: i === chunk ? 1 : 0.55, transform: i === chunk ? "scale(1.0)" : "scale(.985)", transition: "all .3s" }}>
              <div style={{ padding: "2px 5px", borderRadius: 3, background: "color-mix(in oklab, var(--err) 12%, transparent)", color: "var(--ink-2)", textDecoration: a === b ? "none" : "line-through", textDecorationColor: "var(--err)", fontSize: 9 }}>{a}</div>
              <div style={{ padding: "2px 5px", borderRadius: 3, background: "color-mix(in oklab, var(--ok) 14%, transparent)", color: "var(--ink)", fontSize: 9, fontWeight: a === b ? 400 : 600 }}>{b}</div>
            </div>
          ))}
          <div style={{ marginTop: "auto", display: "flex", gap: 5, justifyContent: "flex-end" }}>
            <span style={{ padding: "2px 6px", borderRadius: 3, background: "var(--ok)", color: "#fff", fontWeight: 700, fontSize: 8.5 }}>✓ accept</span>
            <span style={{ padding: "2px 6px", borderRadius: 3, background: "var(--bg-2)", border: "1px solid var(--rule)", color: "var(--ink-3)", fontSize: 8.5 }}>↺ reject</span>
          </div>
        </div>
      </div>
    );
  }

  if (kind === "collab") {
    const p = phase(0, 3);
    const avatars: [string, string][] = [["#e07a5f", "AL"], ["#8d5524", "MR"], ["#7C6CF6", "EH"]];
    return (
      <div style={wrap}>
        <div style={{ ...inner, gap: 6 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 4 }}>
            <span style={{ color: "var(--ink-3)", fontSize: 9 }}>online</span>
            <div style={{ display: "flex" }}>
              {avatars.map((a, i) => (
                <div key={i} style={{ width: 18, height: 18, borderRadius: "50%", background: a[0], color: "#fff", display: "grid", placeItems: "center", fontSize: 8, fontWeight: 700, marginLeft: i === 0 ? 0 : -5, border: "2px solid var(--bg-2)" }}>{a[1]}</div>
              ))}
            </div>
            <span style={{ marginLeft: "auto", color, fontSize: 9 }}>● live</span>
          </div>
          <div style={{ padding: "3px 6px", background: "var(--paper)", border: "1px solid var(--rule)", borderRadius: 4, fontSize: 9, color: "var(--ink-2)" }}>
            §3.2 · L128 <span style={{ color: "var(--ink-4)" }}>// theorem</span>
          </div>
          {p >= 1 && <div className="fadein" style={{ marginLeft: 14, padding: "4px 6px", background: dim(8), border: `1px solid ${dim(25)}`, borderRadius: 4, fontSize: 9 }}>
            <span style={{ color, fontWeight: 700 }}>MR</span> <span style={{ color: "var(--ink-3)" }}>tighten this proof?</span>
          </div>}
          {p >= 2 && <div className="fadein" style={{ marginTop: "auto", fontSize: 8.5, color: "var(--ink-4)" }}>v0.2.4 · pushed 12s ago</div>}
        </div>
      </div>
    );
  }

  if (kind === "files") {
    const items = ["main.tex", "sections/", "  intro.tex", "  results.tex", "figures/", "references.bib"];
    const drag = Math.floor(t * 6) % items.length;
    return (
      <div style={wrap}>
        <div style={{ ...inner, padding: 8, gap: 1 }}>
          {items.map((it, i) => (
            <div key={i} style={{ padding: "2px 5px", borderRadius: 3, fontSize: 9.5, color: i === drag ? color : "var(--ink-2)", background: i === drag ? dim(12) : "transparent", border: i === drag ? `1px dashed ${color}` : "1px solid transparent", transform: i === drag ? "translateX(4px)" : "none", transition: "all .25s", fontWeight: it.endsWith("/") ? 600 : 400 }}>
              {it.startsWith("  ") ? "└ " + it.trim() : it.endsWith("/") ? "▾ " + it : "· " + it}
            </div>
          ))}
        </div>
      </div>
    );
  }

  if (kind === "library") {
    const q = "mech interp";
    const n = Math.floor(t * (q.length + 8));
    return (
      <div style={wrap}>
        <div style={{ ...inner, gap: 4 }}>
          <div style={{ padding: "3px 8px", background: "var(--paper)", border: "1px solid var(--rule)", borderRadius: 5, color: "var(--ink-2)", display: "flex", alignItems: "center", gap: 6 }}>
            <span style={{ color }}>⌕</span>{q.slice(0, Math.min(n, q.length))}{n < q.length && <span className="caret" style={{ background: color }} />}
          </div>
          <div style={{ display: "flex", gap: 4 }}>
            {["Pinned", "PDF", "Q1", "SJR≥2"].map((f, i) => (
              <span key={i} style={{ padding: "1px 5px", borderRadius: 3, fontSize: 8.5, background: i === 0 ? dim(20) : "var(--bg-2)", color: i === 0 ? "var(--ink)" : "var(--ink-3)", border: "1px solid var(--rule)" }}>{f}</span>
            ))}
          </div>
          {(["Toy Models of Superposition", "Scaling Monosemanticity", "Induction Heads"] as const).slice(0, Math.max(0, n - q.length)).map((p, i) => (
            <div key={i} className="search-row" style={{ padding: "2px 6px", borderRadius: 3, background: "var(--paper)", border: "1px solid var(--rule)", display: "flex", justifyContent: "space-between", fontSize: 9 }}>
              <span style={{ color: "var(--ink)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{p}</span>
              <span style={{ color }}>{i < 2 ? "★" : " "}</span>
            </div>
          ))}
        </div>
      </div>
    );
  }

  if (kind === "queue") {
    const items: [string, string, string, string, boolean][] = [["Toy Models", "NeurIPS", "Q1", "412", true], ["Monosemanticity", "arxiv", "Q1", "218", true], ["Induction Heads", "TMLR", "Q1", "186", false]];
    const reading = Math.floor(t * 3) % 3;
    return (
      <div style={wrap}>
        <div style={{ ...inner, padding: 8, gap: 3 }}>
          {items.map(([ttl, ven, q, cit, pdf], i) => (
            <div key={i} style={{ display: "grid", gridTemplateColumns: "auto 1fr auto auto auto auto", gap: 5, alignItems: "center", padding: "3px 5px", borderRadius: 4, background: i === reading ? dim(10) : "var(--paper)", border: "1px solid var(--rule)", fontSize: 9 }}>
              <span style={{ color: i === reading ? color : "var(--ink-4)" }}>{i === reading ? "▸" : "○"}</span>
              <span style={{ color: "var(--ink)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{ttl}</span>
              <span style={{ color: "var(--ink-3)", fontSize: 8.5 }}>{ven}</span>
              <span style={{ padding: "0 4px", borderRadius: 2, background: "var(--bg-2)", color: "var(--ink-2)", fontSize: 8 }}>{q}</span>
              <span style={{ color: "var(--ink-3)", fontSize: 8 }}>{cit}</span>
              <span style={{ color: pdf ? color : "var(--ink-4)", fontSize: 9 }}>{pdf ? "📄" : "·"}</span>
            </div>
          ))}
        </div>
      </div>
    );
  }

  if (kind === "makenote") {
    const p = phase(0, 3);
    return (
      <div style={wrap}>
        <div style={{ ...inner, padding: 0, flexDirection: "row" }}>
          <div style={{ flex: 1.2, padding: 8, background: "#fafaf6", position: "relative", borderRight: "1px solid var(--rule)" }}>
            <div style={{ fontFamily: "Georgia,serif", fontSize: 8.5, lineHeight: 1.4, color: "#2a2a26" }}>
              <div style={{ fontWeight: 700, marginBottom: 2 }}>FedProx · p.4</div>
              <div>The proximal term tolerates partial work and</div>
              <div style={{ background: p >= 0 ? `color-mix(in oklab, ${color} 50%, transparent)` : "transparent", padding: "0 1px", transition: "background .3s" }}>handles statistical heterogeneity.</div>
              <div>Theorem 4 establishes convergence.</div>
            </div>
            {p >= 1 && <div className="fadein" style={{ position: "absolute", left: "30%", top: "52%", background: "var(--ink)", color: "var(--bg)", padding: "2px 5px", borderRadius: 3, fontSize: 8, display: "flex", gap: 4 }}>
              <span style={{ color }}>+</span> Make note
            </div>}
          </div>
          <div style={{ flex: 1, padding: 8 }}>
            <div style={{ fontSize: 8.5, color: "var(--ink-4)", marginBottom: 3 }}>notes.md</div>
            {p >= 2 ? <div className="fadein" style={{ padding: "4px 6px", borderRadius: 4, background: dim(8), border: `1px solid ${dim(25)}`, fontSize: 9, color: "var(--ink-2)" }}>
              <div style={{ color, fontSize: 8, fontWeight: 700, marginBottom: 2 }}>◆ p.4 · §3</div>
              &ldquo;handles statistical heterogeneity&rdquo;
            </div> : <div style={{ padding: 8, border: "1px dashed var(--rule)", borderRadius: 4, color: "var(--ink-4)", fontSize: 8.5, textAlign: "center" }}>highlight to capture</div>}
          </div>
        </div>
      </div>
    );
  }

  if (kind === "comments") {
    const tabs = ["Open", "All", "Resolved"];
    const tab = Math.floor(t * 3) % 3;
    const p = phase(0, 3);
    return (
      <div style={wrap}>
        <div style={{ ...inner, gap: 5, padding: 8 }}>
          <div style={{ display: "flex", justifyContent: "center", padding: "2px 4px", borderRadius: 5, background: "var(--ok)", color: "#fff", fontSize: 8.5, fontWeight: 700, gap: 4 }}>
            <span>✓</span> Fix all 1 comment with AI
          </div>
          <div style={{ display: "flex", gap: 3, padding: 2, background: "var(--bg)", borderRadius: 5, border: "1px solid var(--rule)" }}>
            {tabs.map((tb, i) => (
              <span key={tb} style={{ flex: 1, textAlign: "center", padding: "1px 0", borderRadius: 3, fontSize: 8.5, background: i === tab ? "var(--ink)" : "transparent", color: i === tab ? "var(--bg)" : "var(--ink-3)", fontWeight: i === tab ? 700 : 400, transition: "all .25s" }}>{tb}</span>
            ))}
          </div>
          <div style={{ padding: "4px 6px", borderRadius: 4, background: "var(--paper)", border: "1px solid var(--rule)", fontSize: 8.5, color: "var(--ink-2)" }}>
            <div style={{ display: "flex", alignItems: "center", gap: 4, marginBottom: 2 }}>
              <div style={{ width: 12, height: 12, borderRadius: "50%", background: "#d97757", color: "#fff", display: "grid", placeItems: "center", fontSize: 7, fontWeight: 700 }}>MR</div>
              <span style={{ fontWeight: 700, color: "var(--ink)", fontSize: 8.5 }}>Maya R.</span>
              <span style={{ color: "var(--ink-4)", fontSize: 8 }}>L42 · 2d</span>
              <span style={{ marginLeft: "auto", color: p >= 2 ? "var(--ok)" : "var(--ink-4)", fontSize: 9 }}>{p >= 2 ? "✓" : "○"}</span>
            </div>
            <div style={{ color: "var(--ink-2)" }}>change this to Machine Learning</div>
          </div>
        </div>
      </div>
    );
  }

  if (kind === "imgmath") {
    const p = phase(0, 2);
    return (
      <div style={wrap}>
        <div style={{ ...inner, padding: 0, flexDirection: "row", alignItems: "stretch", gap: 0 }}>
          <div style={{ flex: 1, padding: 8, borderRight: "1px solid var(--rule)", display: "flex", flexDirection: "column", justifyContent: "center", alignItems: "center", background: "#fdfaf3" }}>
            <div style={{ fontFamily: '"Caveat","Comic Sans MS",cursive', fontSize: 16, color: "#2a2a26", transform: "rotate(-3deg)", letterSpacing: ".02em" }}>E = mc²</div>
            <div style={{ fontFamily: '"Caveat","Comic Sans MS",cursive', fontSize: 11, color: "#6a6a64", marginTop: 2, transform: "rotate(-2deg)" }}>handwritten</div>
          </div>
          <div style={{ width: 18, display: "grid", placeItems: "center", color, fontSize: 13, transform: p === 1 ? "translateX(2px)" : "none", transition: "transform .25s" }}>→</div>
          <div style={{ flex: 1, padding: 8, display: "flex", flexDirection: "column", justifyContent: "center", gap: 3 }}>
            <div style={{ fontSize: 8, color: "var(--ink-4)", textTransform: "uppercase", letterSpacing: ".06em" }}>main.tex</div>
            <div style={{ fontFamily: "var(--font-mono)", fontSize: 9.5, color: "var(--ink)" }}>
              <span style={{ color, fontWeight: 600 }}>\begin</span>{"{equation}"}<br />
              {p >= 1 ? <span className="fadein">  E = mc^2</span> : <span style={{ color: "var(--ink-4)" }}>  …</span>}<br />
              <span style={{ color, fontWeight: 600 }}>\end</span>{"{equation}"}
            </div>
            {p >= 1 && <div className="fadein" style={{ fontSize: 8, color: "var(--ok)", display: "flex", alignItems: "center", gap: 3 }}>✓ inserted at L42</div>}
          </div>
        </div>
      </div>
    );
  }

  if (kind === "history") {
    const commits: [string, string, string, string, string, string][] = [["v7", "Introduction section…", "3d", "+1", "-1", "green"], ["v6", "Initialized paper str…", "4d", "+0", "-0", "green"], ["v5", "Updated Summary…", "4d", "+2", "-2", "green"], ["v4", "Restored to v2", "4d", "", "", "red"]];
    const active = Math.floor(t * 4) % 4;
    return (
      <div style={wrap}>
        <div style={{ ...inner, padding: "8px 8px 8px 14px", gap: 3, position: "relative" }}>
          <div style={{ position: "absolute", left: 14, top: 10, bottom: 10, width: 1.5, background: dim(35) }} />
          {commits.map(([v, msg, ago, plus, minus, dot], i) => (
            <div key={i} style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 8.5, color: "var(--ink-2)", position: "relative", paddingLeft: 8, opacity: i === active ? 1 : 0.7, transition: "opacity .25s" }}>
              <span style={{ position: "absolute", left: -4, width: 7, height: 7, borderRadius: "50%", background: dot === "red" ? "var(--err)" : "var(--ok)", border: i === active ? `2px solid ${color}` : "2px solid var(--bg-2)", boxShadow: i === active ? `0 0 0 2px ${dim(30)}` : "none", transition: "all .25s" }} />
              <span style={{ color, fontWeight: 700, minWidth: 18, fontFamily: "var(--font-mono)", fontSize: 8.5 }}>{v}</span>
              <span style={{ color: "var(--ink)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", flex: 1, fontSize: 8.5 }}>{msg}</span>
              <span style={{ color: "var(--ink-4)", fontSize: 8 }}>{ago}</span>
              {plus && <span style={{ color: "var(--ok)", fontFamily: "var(--font-mono)", fontSize: 8 }}>{plus}</span>}
              {minus && <span style={{ color: "var(--err)", fontFamily: "var(--font-mono)", fontSize: 8 }}>{minus}</span>}
            </div>
          ))}
        </div>
      </div>
    );
  }

  if (kind === "agents") {
    const agents: [string, string][] = [["Novelty", "var(--accent)"], ["Soundness", "var(--accent-2)"], ["Rigor", "var(--accent-3)"], ["Clarity", "#7C6CF6"]];
    return (
      <div style={wrap}>
        <div style={{ ...inner, gap: 5, padding: 8 }}>
          {agents.map(([n, c], i) => {
            const p = ((t + i * 0.18) % 1);
            return (
              <div key={n} style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 9 }}>
                <span style={{ display: "inline-block", width: 5, height: 5, borderRadius: "50%", background: c, animation: "pulseDot 1.4s ease-in-out infinite" }} />
                <span style={{ color: c, fontWeight: 700, minWidth: 55, textTransform: "uppercase", letterSpacing: ".06em", fontSize: 8.5 }}>{n}</span>
                <div style={{ flex: 1, height: 4, background: "var(--bg)", borderRadius: 2, overflow: "hidden", border: "1px solid var(--rule)" }}>
                  <div style={{ width: `${p * 100}%`, height: "100%", background: c }} />
                </div>
                <span style={{ color: "var(--ink-3)", fontSize: 8.5, minWidth: 24, textAlign: "right" }}>{Math.round(p * 100)}%</span>
              </div>
            );
          })}
        </div>
      </div>
    );
  }

  if (kind === "findings") {
    const sevs: [string, string, string][] = [["critical", "var(--err)", "Asm. A3 contradicts non-IID"], ["major", "var(--warn)", "no variance in Table 2"], ["minor", "var(--ink-3)", "typo eq.(6)"]];
    const bars = [0.85, 0.62, 0.91];
    return (
      <div style={wrap}>
        <div style={{ ...inner, padding: 0, flexDirection: "row" }}>
          <div style={{ flex: 1.3, padding: 8, borderRight: "1px solid var(--rule)", display: "flex", flexDirection: "column", gap: 3 }}>
            {sevs.map(([s, c, txt], i) => (
              <div key={i} style={{ display: "flex", alignItems: "center", gap: 4, fontSize: 8.5, color: "var(--ink-2)" }}>
                <span style={{ padding: "1px 4px", borderRadius: 2, background: `color-mix(in oklab, ${c} 18%, transparent)`, color: c, fontWeight: 700, fontSize: 7.5, textTransform: "uppercase", letterSpacing: ".06em" }}>{s}</span>
                <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{txt}</span>
              </div>
            ))}
          </div>
          <div style={{ flex: 1, padding: 8, display: "flex", flexDirection: "column", justifyContent: "center", gap: 4 }}>
            <div style={{ fontSize: 8, color: "var(--ink-4)", textTransform: "uppercase", letterSpacing: ".06em" }}>vs NeurIPS bar</div>
            {(["novelty", "rigor", "clarity"] as const).map((k, i) => {
              const v = bars[i] * (0.6 + 0.4 * Math.sin(t * Math.PI * 2 + i));
              return (
                <div key={k} style={{ display: "flex", alignItems: "center", gap: 4, fontSize: 8 }}>
                  <span style={{ minWidth: 36, color: "var(--ink-3)" }}>{k}</span>
                  <div style={{ flex: 1, height: 5, background: "var(--bg)", borderRadius: 2, border: "1px solid var(--rule)", overflow: "hidden", position: "relative" }}>
                    <div style={{ position: "absolute", left: "70%", top: -1, bottom: -1, width: 1, background: "var(--ink-3)", zIndex: 1 }} />
                    <div style={{ width: `${Math.max(0, v) * 100}%`, height: "100%", background: v > 0.7 ? color : "var(--warn)" }} />
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      </div>
    );
  }

  if (kind === "fixes") {
    const p = phase(0, 3);
    return (
      <div style={wrap}>
        <div style={{ ...inner, gap: 5, padding: 8 }}>
          <div style={{ padding: "4px 6px", borderRadius: 4, background: dim(8), border: `1px solid ${dim(25)}`, fontSize: 9, color: "var(--ink-2)", display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <span><span style={{ color, fontWeight: 700, marginRight: 4 }}>F2</span>Asm. A3 contradicts §4.1</span>
            <button style={{ fontSize: 8, padding: "2px 5px", borderRadius: 3, background: p >= 1 ? color : "var(--bg-2)", color: p >= 1 ? "var(--bg)" : color, border: `1px solid ${color}`, fontWeight: 700, transition: "all .25s", transform: p === 1 ? "scale(1.06)" : "scale(1)", cursor: "default" }}>
              {p >= 2 ? "✓ applied" : "✎ apply fix"}
            </button>
          </div>
          {p >= 2 && <div className="fadein" style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 4, fontSize: 8.5 }}>
            <div style={{ padding: "2px 5px", borderRadius: 3, background: "color-mix(in oklab, var(--err) 12%, transparent)", textDecoration: "line-through", color: "var(--ink-3)" }}>Assume A3 holds</div>
            <div style={{ padding: "2px 5px", borderRadius: 3, background: "color-mix(in oklab, var(--ok) 14%, transparent)", color: "var(--ink)", fontWeight: 600 }}>Drop A3 (non-IID)</div>
          </div>}
          <div style={{ marginTop: "auto", fontSize: 8.5, color: "var(--ink-4)", display: "flex", gap: 6 }}>
            <span>main.tex L128</span>
            <span style={{ marginLeft: "auto", color: p >= 2 ? "var(--ok)" : "var(--ink-4)" }}>{p >= 2 ? "✓ patched" : "○ pending"}</span>
          </div>
        </div>
      </div>
    );
  }

  if (kind === "models") {
    const models: { tier: string; tColor: string; name: string; cost: string; soon?: boolean }[] = [
      { tier: "BEST",   tColor: "#0a7d3e", name: "Claude Sonnet 4.6", cost: "$3 / $15" },
      { tier: "BEST",   tColor: "#0a7d3e", name: "DeepSeek V4 Pro",   cost: "$2 / $8",      soon: true },
      { tier: "MEDIUM", tColor: "#1e6fc4", name: "DeepSeek V3.2",     cost: "$0.25 / $0.38" },
      { tier: "LOWEST", tColor: "#c47a1e", name: "Qwen 3 235B",       cost: "$0.07 / $0.15", soon: true },
    ];
    const sel = Math.floor(t * 3) % 3;
    const activeIdx = [0, 2, 0][sel];
    return (
      <div style={wrap}>
        <div style={{ ...inner, padding: 6, gap: 2 }}>
          {models.map((m, i) => {
            const isActive = i === activeIdx;
            const lastTier = i > 0 && models[i - 1].tier === m.tier;
            return (
              <React.Fragment key={i}>
                {!lastTier && (
                  <div style={{ fontSize: 7, fontWeight: 700, letterSpacing: ".1em", color: m.tColor, padding: "2px 4px 1px" }}>
                    {m.tier}
                  </div>
                )}
                <div style={{ display: "flex", alignItems: "center", gap: 5, padding: "3px 5px", borderRadius: 3, background: isActive ? `color-mix(in oklab, ${m.tColor} 10%, var(--paper))` : "transparent", transition: "background .25s" }}>
                  <span style={{ width: 5, height: 5, borderRadius: "50%", background: isActive ? m.tColor : "var(--ink-4)", flexShrink: 0 }} />
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div style={{ fontSize: 8.5, fontWeight: isActive ? 700 : 500, color: m.soon ? "var(--ink-4)" : "var(--ink)", whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
                      {m.name}{m.soon && <span style={{ fontWeight: 400, color: "var(--ink-4)", marginLeft: 3, fontSize: 7.5 }}>Coming soon</span>}
                    </div>
                    <div style={{ fontSize: 7.5, color: "var(--ink-4)", fontFamily: "var(--font-mono)" }}>{m.cost}</div>
                  </div>
                  {isActive && <span style={{ color: m.tColor, fontSize: 9, fontWeight: 700 }}>✓</span>}
                </div>
              </React.Fragment>
            );
          })}
        </div>
      </div>
    );
  }

  if (kind === "researchchat") {
    const p = phase(0, 4);
    const tableRows = [["FedAvg", "CIFAR-10", "89.2%"], ["FedProx", "FEMNIST", "85.7%"], ["FLAMeST", "HMDB51", "94.1%"]];
    return (
      <div style={wrap}>
        <div style={{ ...inner, gap: 4 }}>
          {p >= 0 && <div className="fadein" style={{ alignSelf: "flex-end", maxWidth: "90%", padding: "4px 8px", borderRadius: "7px 7px 2px 7px", background: "var(--ink)", color: "var(--bg)", fontSize: 9 }}>
            Find top papers on federated learning in healthcare
          </div>}
          {p === 1 && <div className="fadein" style={{ display: "flex", gap: 3, padding: "4px 8px", alignItems: "center" }}>
            <span className="td" /><span className="td" /><span className="td" />
          </div>}
          {p >= 2 && <div className="fadein" style={{ fontSize: 8.5, color: "var(--ink-2)" }}>
            <div style={{ display: "grid", gridTemplateColumns: "auto auto auto", gap: "1px 8px", background: `color-mix(in oklab, ${color} 8%, var(--bg-2))`, borderRadius: 4, padding: "4px 6px", border: `1px solid color-mix(in oklab, ${color} 20%, var(--rule))` }}>
              {["Method", "Dataset", "Acc"].map(h => <span key={h} style={{ fontSize: 7.5, fontWeight: 700, color, fontFamily: "var(--font-mono)", borderBottom: `1px solid color-mix(in oklab, ${color} 25%, var(--rule))`, paddingBottom: 2, marginBottom: 2 }}>{h}</span>)}
              {tableRows.map(([m, d, a], i) => <React.Fragment key={i}><span style={{ color: "var(--ink)", fontSize: 8 }}>{m}</span><span style={{ color: "var(--ink-3)", fontSize: 8 }}>{d}</span><span style={{ color: i === 2 ? color : "var(--ink-2)", fontSize: 8, fontWeight: i === 2 ? 700 : 400 }}>{a}</span></React.Fragment>)}
            </div>
          </div>}
          {p >= 3 && <div className="fadein" style={{ display: "flex", gap: 4, marginTop: "auto" }}>
            <span style={{ padding: "2px 6px", borderRadius: 3, background: dim(15), color, border: `1px solid ${dim(30)}`, fontSize: 8, fontWeight: 600, cursor: "default" }}>Copy to editor ↗</span>
            <span style={{ padding: "2px 6px", borderRadius: 3, background: "var(--paper)", border: "1px solid var(--rule)", fontSize: 8, color: "var(--ink-4)", cursor: "default" }}>Copy</span>
          </div>}
        </div>
      </div>
    );
  }

  if (kind === "askwithai") {
    const p = phase(0, 4);
    return (
      <div style={wrap}>
        <div style={{ ...inner, padding: 0, flexDirection: "row" }}>
          <div style={{ flex: 1.2, padding: 8, background: "#fafaf6", position: "relative", borderRight: "1px solid var(--rule)", overflow: "hidden" }}>
            <div style={{ fontFamily: "Georgia,serif", fontSize: 8.5, lineHeight: 1.4, color: "#2a2a26" }}>
              <div style={{ fontWeight: 700, marginBottom: 2, fontSize: 8 }}>Experimental Setup · p.4</div>
              <div>The proximal term uses</div>
              <div style={{ background: p >= 0 ? `color-mix(in oklab, ${color} 45%, transparent)` : "transparent", padding: "0 1px", transition: "background .4s", borderRadius: 1 }}>β = 0.6 for Non-IID splits.</div>
              <div>Theorem 4 proves convergence.</div>
            </div>
            {p >= 1 && <div className="fadein" style={{ position: "absolute", left: "15%", top: "46%", background: "var(--ink)", borderRadius: 6, display: "flex", alignItems: "stretch", fontSize: 8, boxShadow: "0 4px 12px rgba(0,0,0,.35)", overflow: "hidden" }}>
              <span style={{ padding: "3px 7px", color: "var(--bg)", display: "flex", alignItems: "center", gap: 3 }}>📝 Make note</span>
              <span style={{ width: 1, background: "rgba(255,255,255,.15)" }} />
              <span style={{ padding: "3px 7px", color: "oklch(80% 0.15 280)", display: "flex", alignItems: "center", gap: 3, fontWeight: 600 }}>✦ Ask AI</span>
            </div>}
          </div>
          <div style={{ flex: 1, padding: 8, display: "flex", flexDirection: "column", gap: 4 }}>
            {p >= 2 && <div className="fadein" style={{ padding: "4px 6px", background: `color-mix(in oklab, ${color} 7%, var(--paper))`, border: `1px solid ${dim(20)}`, borderRadius: 5, fontSize: 8, color: "var(--ink-3)", fontStyle: "italic", lineHeight: 1.4 }}>
              <span style={{ color, fontWeight: 700, fontStyle: "normal", fontSize: 7.5 }}>p.4 · </span>"β = 0.6 for Non-IID…"
            </div>}
            {p >= 2 && <div className="fadein" style={{ padding: "3px 5px", background: "var(--paper)", border: "1px solid var(--rule)", borderRadius: 4, fontSize: 8.5, color: "var(--ink-3)", display: "flex", alignItems: "center", gap: 4 }}>
              What does β control?<span className="caret" style={{ background: color }} />
            </div>}
            {p >= 3 && <div className="fadein" style={{ fontSize: 8, color: "var(--ink-2)", lineHeight: 1.4 }}>
              β is the Dirichlet param<span className="td" style={{ display: "inline-block", width: 3, height: 3 }} />
            </div>}
          </div>
        </div>
      </div>
    );
  }

  if (kind === "ragsteps") {
    const steps = [
      { label: "Embedding", msg: "Computing semantic vector…", c: "var(--accent-2)" },
      { label: "Retrieving", msg: "Hybrid cosine + BM25 search…", c: "var(--accent-2)" },
      { label: "Context ready", msg: "abstract, experimental setup, ablation", c: "var(--ok)" },
    ];
    const visibleSteps = Math.min(3, Math.floor(t * 5));
    const streaming = t > 0.72;
    return (
      <div style={wrap}>
        <div style={{ ...inner, gap: 4, padding: 8 }}>
          <div style={{ fontSize: 8, color: "var(--ink-4)", fontFamily: "var(--font-mono)", display: "flex", alignItems: "center", gap: 4 }}>
            🔍 <span>indexing · {visibleSteps} step{visibleSteps !== 1 ? "s" : ""}</span>
          </div>
          {steps.slice(0, visibleSteps).map((s, i) => (
            <div key={i} className="fadein" style={{ display: "flex", gap: 5, alignItems: "flex-start" }}>
              <span style={{ width: 5, height: 5, borderRadius: "50%", background: s.c, flexShrink: 0, marginTop: 3 }} />
              <div>
                <div style={{ fontSize: 8, fontWeight: 700, color: s.c, fontFamily: "var(--font-mono)" }}>{s.label}</div>
                <div style={{ fontSize: 7.5, color: "var(--ink-3)" }}>{s.msg}</div>
              </div>
            </div>
          ))}
          {streaming && <div className="fadein" style={{ marginTop: 2, fontSize: 8.5, color: "var(--ink-2)", lineHeight: 1.4, borderTop: "1px solid var(--rule)", paddingTop: 4 }}>
            β is the Dirichlet distribution parameter<span className="caret" style={{ background: color }} />
          </div>}
        </div>
      </div>
    );
  }

  if (kind === "reviewchat") {
    const p = phase(0, 4);
    return (
      <div style={wrap}>
        <div style={{ ...inner, gap: 4 }}>
          {p >= 0 && <div className="fadein" style={{ alignSelf: "flex-end", maxWidth: "90%", padding: "4px 8px", borderRadius: "7px 7px 2px 7px", background: "var(--ink)", color: "var(--bg)", fontSize: 9 }}>
            <span style={{ color: "oklch(80% 0.15 280)", fontWeight: 700 }}>@F1</span> how critical is this finding?
          </div>}
          {p >= 1 && <div className="fadein" style={{ padding: "4px 6px", borderRadius: 4, background: "color-mix(in oklab, var(--err) 9%, var(--paper))", border: "1px solid color-mix(in oklab, var(--err) 25%, var(--rule))", fontSize: 8 }}>
            <span style={{ padding: "1px 4px", borderRadius: 2, background: "color-mix(in oklab, var(--err) 18%, transparent)", color: "var(--err)", fontWeight: 700, fontSize: 7.5, textTransform: "uppercase", marginRight: 4 }}>critical</span>
            <span style={{ color: "var(--ink-2)" }}>Asm. A3 contradicts §4.1 non-IID setup</span>
          </div>}
          {p >= 2 && <div className="fadein" style={{ fontSize: 8.5, color: "var(--ink-2)", lineHeight: 1.45 }}>
            {p === 2 ? <><span className="td" /><span className="td" /><span className="td" /></> : "This is the most critical finding — FedProx assumes A3 holds but §4.1 explicitly drops it for Non-IID."}
          </div>}
        </div>
      </div>
    );
  }

  return <div style={wrap} />;
}
