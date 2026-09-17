"use client";

import { useEffect, useRef } from "react";
import { RUN_PROMPT } from "../loop-landing/loopData";
import { VISION_MODES } from "./visionData";

const MONO = "var(--font-loop-mono), 'IBM Plex Mono', monospace";
const SERIF = "var(--font-loop-serif), 'Playfair Display', serif";

const codeBlock: React.CSSProperties = {
  marginTop: 8, padding: "10px 12px", borderRadius: 8, background: "#14171a",
  fontFamily: MONO, fontSize: 11, lineHeight: 1.7, whiteSpace: "pre", overflowX: "auto", color: "#cfe3d7",
};

const bubbleBase: React.CSSProperties = {
  padding: "10px 13px", borderRadius: 11, background: "#faf9f6",
  border: "1px solid rgba(20,23,26,.1)", fontSize: 13.5, lineHeight: 1.55, color: "#2c3238",
};

function MsgHead({ chip, chipBg, chipColor, to }: { chip: string; chipBg: string; chipColor: string; to: string }) {
  return (
    <div style={{ display: "flex", alignItems: "center", gap: 7, fontFamily: MONO, fontSize: 9.5, letterSpacing: ".1em", textTransform: "uppercase" }}>
      <span style={{ padding: "3px 8px", borderRadius: 999, background: chipBg, color: chipColor }}>{chip}</span>
      <span style={{ color: "#b3b8be" }}>{to}</span>
    </div>
  );
}

function Msg({ anim, side, children }: { anim: string; side: "left" | "right"; children: React.ReactNode }) {
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 5, maxWidth: "92%", overflow: "hidden", flex: "none", alignSelf: side === "right" ? "flex-end" : "flex-start", animation: `${anim} 20s linear both` }}>
      {children}
    </div>
  );
}

const FIG_BARS = [
  { label: "Ours", val: "71.4", h: "95%", bg: "var(--a2)", valColor: "#fff" },
  { label: "MoE-FL", val: "69.1", h: "76%", bg: "#39434c", valColor: "#cfd6db" },
  { label: "FedProx", val: "67.3", h: "61%", bg: "#39434c", valColor: "#cfd6db" },
  { label: "FedAvg+EWC", val: "64.8", h: "40%", bg: "#39434c", valColor: "#cfd6db" },
];

// Dashed "text" placeholder used inside the miniature draft.pdf thumbnail.
const inkLines = (height: number): React.CSSProperties => ({
  height,
  backgroundImage: "repeating-linear-gradient(rgba(20,23,26,.22) 0 2px, transparent 2px 5px)",
});

export default function VisionWhatRunsToday() {
  const chatRef = useRef<HTMLDivElement>(null);

  // Pin the chat to its bottom while the 20s message choreography plays, like
  // a live conversation. The pin releases on the first user wheel/touch, and
  // stops entirely once the animation has finished (22s).
  useEffect(() => {
    const el = chatRef.current;
    if (!el) return;
    let free = false;
    const release = () => { free = true; };
    el.addEventListener("wheel", release, { passive: true });
    el.addEventListener("touchstart", release, { passive: true });
    const pin = setInterval(() => {
      if (!free && chatRef.current) chatRef.current.scrollTop = chatRef.current.scrollHeight;
    }, 250);
    const stop = setTimeout(() => clearInterval(pin), 22000);
    return () => {
      clearInterval(pin);
      clearTimeout(stop);
      el.removeEventListener("wheel", release);
      el.removeEventListener("touchstart", release);
    };
  }, []);

  return (
    <section id="loop" style={{ padding: "80px 28px", maxWidth: 1280, margin: "0 auto", scrollMarginTop: 70 }}>
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit,minmax(min(100%,380px),1fr))", gap: 48, alignItems: "start" }}>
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
            {VISION_MODES.map((m) => (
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
          <div style={{ marginTop: 20, display: "flex", gap: 12, flexWrap: "wrap" }}>
            <a className="ll-btn-dark" href="/scripta" style={{ display: "inline-flex", alignItems: "center", gap: 8, padding: "11px 17px", borderRadius: 10, background: "#14171a", color: "#fff", fontSize: 14, fontWeight: 500 }}>
              Open the workspace <span style={{ opacity: 0.6 }}>→</span>
            </a>
            <a className="ll-btn-outline" href="#pricing" style={{ display: "inline-flex", alignItems: "center", gap: 8, padding: "11px 17px", borderRadius: 10, border: "1px solid rgba(20,23,26,.2)", color: "#14171a", fontSize: 14, fontWeight: 500 }}>
              Free for your first paper
            </a>
          </div>
        </div>

        {/* Agent-to-agent chat walkthrough of run h03 */}
        <div style={{ minWidth: 0, background: "#fff", border: "1px solid rgba(20,23,26,.12)", borderRadius: 16, overflow: "hidden", boxShadow: "0 24px 60px -34px rgba(20,23,26,.34)" }}>
          <div style={{ display: "flex", alignItems: "center", gap: 8, padding: "11px 14px", borderBottom: "1px solid rgba(20,23,26,.08)", background: "#faf9f6" }}>
            <span style={{ width: 9, height: 9, borderRadius: "50%", background: "#e0dcd3" }} />
            <span style={{ width: 9, height: 9, borderRadius: "50%", background: "#e0dcd3" }} />
            <span style={{ width: 9, height: 9, borderRadius: "50%", background: "#e0dcd3" }} />
            <span style={{ marginLeft: 8, fontFamily: MONO, fontSize: 11, color: "#8b9096" }}>sagitra.app/run · h03</span>
            <span style={{ marginLeft: "auto", display: "inline-flex", alignItems: "center", gap: 6, fontFamily: MONO, fontSize: 10.5, color: "var(--a1)" }}>
              <span style={{ width: 5, height: 5, borderRadius: "50%", background: "var(--a2)", animation: "sgPulse 1.8s ease-in-out infinite" }} />agents live
            </span>
          </div>
          <div ref={chatRef} style={{ padding: 16, height: 830, overflowY: "auto", display: "flex", flexDirection: "column", gap: 9 }}>
            <div style={{ display: "flex", flexDirection: "column", gap: 5, maxWidth: "92%", marginTop: "auto", overflow: "hidden", flex: "none", alignSelf: "flex-end", animation: "sgMsg0 20s linear both" }}>
              <MsgHead chip="◆ you" chipBg="rgba(227,181,102,.25)" chipColor="#7a5514" to="→ all agents" />
              <div style={{ ...bubbleBase, background: "rgba(227,181,102,.14)", border: "1px solid rgba(166,112,26,.4)", fontStyle: "italic" }}>
                &ldquo;{RUN_PROMPT}&rdquo;
              </div>
            </div>

            <Msg anim="sgMsg1" side="left">
              <MsgHead chip="Literature" chipBg="var(--a3)" chipColor="var(--a1)" to="→ Gap agent" />
              <div style={bubbleBase}>
                Literature review done, 148 papers indexed. The closest prior work, none of it under drift:
                <div style={codeBlock}>{"Yoon et al. 2021, FedWeIT, task-incremental, no drift\nShenaj et al. 2023, drift, but dense models only\nMoE-FL 2026, sparse MoE, single distribution"}</div>
              </div>
            </Msg>

            <Msg anim="sgMsg2" side="right">
              <MsgHead chip="Gap" chipBg="var(--a3)" chipColor="var(--a1)" to="→ Experiment agent" />
              <div style={bubbleBase}>
                Gap confirmed. Research plan drafted:
                <div style={{ marginTop: 8, padding: "9px 11px", borderRadius: 8, background: "#fff", border: "1px solid rgba(20,23,26,.12)", fontFamily: MONO, fontSize: 10.5, lineHeight: 1.8, color: "#3f454c", whiteSpace: "pre", overflowX: "auto" }}>
                  <span style={{ color: "var(--a1)", fontWeight: 600 }}>PRD · h03</span>
                  {"\nObjective   routing vs forgetting under client drift\nArms        3 + strongest published baseline\nData        CIFAR-100 split · 40 clients · 10 tasks\nMetric      accuracy after task 10 · 5 seeds\nKill rule   no lead ≥ 2 pts → drop hypothesis"}
                </div>
              </div>
            </Msg>

            <Msg anim="sgMsg3" side="left">
              <MsgHead chip="Experiment" chipBg="#14171a" chipColor="#ffffff" to="→ Draft agent" />
              <div style={bubbleBase}>
                Moving to experiments, run script written and queued on background workers:
                <div style={{ ...codeBlock, color: "#d6e2db" }}>
                  {"router = "}<span style={{ color: "#82aaff" }}>SparseMoE</span>{"(experts="}<span style={{ color: "#f78c6c" }}>8</span>{", top_k="}<span style={{ color: "#f78c6c" }}>2</span>{")\n"}
                  <span style={{ color: "#c792ea" }}>for</span>{" rnd "}<span style={{ color: "#c792ea" }}>in</span>{" "}<span style={{ color: "#82aaff" }}>range</span>{"("}<span style={{ color: "#f78c6c" }}>200</span>{"):\n    picked = "}<span style={{ color: "#82aaff" }}>drift_sample</span>{"(clients, n="}<span style={{ color: "#f78c6c" }}>40</span>{")\n    w = "}<span style={{ color: "#82aaff" }}>fedavg</span>{"("}<span style={{ color: "#82aaff" }}>client_update</span>{"(c, router) "}<span style={{ color: "#c792ea" }}>for</span>{" c "}<span style={{ color: "#c792ea" }}>in</span>{" picked)\n"}
                  <span style={{ color: "#82aaff" }}>eval_forgetting</span>{"(w, tasks="}<span style={{ color: "#f78c6c" }}>10</span>{")  "}<span style={{ color: "#7d8a94" }}># arm 3 · seed 0..4</span>
                </div>
              </div>
            </Msg>

            <Msg anim="sgMsg4" side="left">
              <MsgHead chip="Experiment" chipBg="#14171a" chipColor="#ffffff" to="→ all agents" />
              <div style={bubbleBase}>
                Runs finished (2.1 h). Arm 3 wins across all 5 seeds:
                <div style={{ marginTop: 8, borderRadius: 8, overflow: "hidden", border: "1px solid rgba(20,23,26,.12)" }}>
                  <div style={{ display: "grid", gridTemplateColumns: "1fr auto auto", gap: 0, fontFamily: MONO, fontSize: 11 }}>
                    <span style={{ padding: "6px 10px", background: "#eeece6", color: "#5c6169" }}>method</span>
                    <span style={{ padding: "6px 10px", background: "#eeece6", color: "#5c6169", textAlign: "right" }}>acc %</span>
                    <span style={{ padding: "6px 10px", background: "#eeece6", color: "#5c6169", textAlign: "right" }}>±</span>
                    <span style={{ padding: "6px 10px", background: "var(--a3)", color: "var(--a1)", fontWeight: 600 }}>ours (sparse MoE)</span>
                    <span style={{ padding: "6px 10px", background: "var(--a3)", color: "var(--a1)", fontWeight: 600, textAlign: "right" }}>71.4</span>
                    <span style={{ padding: "6px 10px", background: "var(--a3)", color: "var(--a1)", textAlign: "right" }}>0.3</span>
                    <span style={{ padding: "6px 10px", color: "#3f454c" }}>MoE-FL (2026)</span>
                    <span style={{ padding: "6px 10px", color: "#3f454c", textAlign: "right" }}>69.1</span>
                    <span style={{ padding: "6px 10px", color: "#3f454c", textAlign: "right" }}>0.4</span>
                    <span style={{ padding: "6px 10px", color: "#3f454c" }}>FedProx</span>
                    <span style={{ padding: "6px 10px", color: "#3f454c", textAlign: "right" }}>67.3</span>
                    <span style={{ padding: "6px 10px", color: "#3f454c", textAlign: "right" }}>0.5</span>
                  </div>
                </div>
              </div>
            </Msg>

            <Msg anim="sgMsg5" side="right">
              <MsgHead chip="Draft" chipBg="#eeece6" chipColor="#3f454c" to="→ Review agents" />
              <div style={bubbleBase}>
                Results plotted for the paper, Figure 3:
                <div style={{ marginTop: 8, padding: "12px 12px 8px", borderRadius: 8, background: "#14171a" }}>
                  <div style={{ fontFamily: MONO, fontSize: 9.5, letterSpacing: ".1em", textTransform: "uppercase", color: "#7d8a94" }}>Fig. 3 · accuracy after 10 tasks (%)</div>
                  <div style={{ display: "flex", alignItems: "flex-end", gap: 14, height: 96, marginTop: 10 }}>
                    {FIG_BARS.map((b) => (
                      <div key={b.label} style={{ flex: 1, display: "flex", flexDirection: "column", alignItems: "center", gap: 4, height: "100%", justifyContent: "flex-end" }}>
                        <span style={{ fontFamily: MONO, fontSize: 10, color: b.valColor }}>{b.val}</span>
                        <div style={{ width: "100%", maxWidth: 44, height: b.h, borderRadius: "4px 4px 0 0", background: b.bg, transformOrigin: "bottom", animation: "sgBars 20s cubic-bezier(.2,.7,.2,1) both" }} />
                      </div>
                    ))}
                  </div>
                  <div style={{ display: "flex", gap: 14, marginTop: 6, paddingTop: 6, borderTop: "1px solid rgba(255,255,255,.12)" }}>
                    {FIG_BARS.map((b) => (
                      <div key={b.label} style={{ flex: 1, textAlign: "center", fontFamily: MONO, fontSize: 8.5, letterSpacing: ".04em", textTransform: "uppercase", color: "#8f9aa3" }}>{b.label}</div>
                    ))}
                  </div>
                </div>
              </div>
            </Msg>

            <Msg anim="sgMsg6" side="left">
              <MsgHead chip="Draft" chipBg="#eeece6" chipColor="#3f454c" to="→ Review agents" />
              <div style={bubbleBase}>
                LaTeX written, tables, figures and citations in place:
                <div style={{ ...codeBlock, color: "#d6e2db" }}>
                  <span style={{ color: "#c792ea" }}>\begin</span>{"{"}<span style={{ color: "#c3e88d" }}>table</span>{"}["}<span style={{ color: "#f78c6c" }}>t</span>{"]\n  "}
                  <span style={{ color: "#c792ea" }}>\caption</span>{"{Accuracy under non-IID client drift}\n  "}
                  <span style={{ color: "#c792ea" }}>\begin</span>{"{"}<span style={{ color: "#c3e88d" }}>tabular</span>{"}{lcc}\n    Ours (sparse MoE) & "}<span style={{ color: "#c792ea" }}>\textbf</span>{"{71.4} & $\\pm$0.3 \\\\\n    MoE-FL (2026)     & 69.1          & $\\pm$0.4 \\\\\n  "}
                  <span style={{ color: "#c792ea" }}>\end</span>{"{"}<span style={{ color: "#c3e88d" }}>tabular</span>{"}\n"}
                  <span style={{ color: "#c792ea" }}>\end</span>{"{"}<span style={{ color: "#c3e88d" }}>table</span>{"}"}
                </div>
                <div style={{ marginTop: 8, display: "flex", gap: 12, alignItems: "center" }}>
                  {/* Miniature draft.pdf first page */}
                  <div style={{ flex: "none", width: 132, padding: "10px 9px", borderRadius: 4, background: "#fff", border: "1px solid rgba(20,23,26,.16)", boxShadow: "0 6px 16px -8px rgba(20,23,26,.35)" }}>
                    <div style={{ fontFamily: SERIF, fontSize: 7.5, lineHeight: 1.3, textAlign: "center", color: "#14171a" }}>
                      Sparse Expert Routing Mitigates Catastrophic Forgetting in Federated Continual Learning
                    </div>
                    <div style={{ marginTop: 3, textAlign: "center", fontSize: 5.5, color: "#8b9096" }}>Anonymous · NeurIPS 2027 submission</div>
                    <div style={{ display: "flex", gap: 6, marginTop: 6 }}>
                      <div style={{ flex: 1 }}>
                        <div style={inkLines(22)} />
                        <div style={{ marginTop: 4, height: 16, border: "1px solid rgba(20,23,26,.2)", borderRadius: 2, display: "flex", alignItems: "flex-end", gap: 2, padding: 2 }}>
                          <span style={{ flex: 1, height: "90%", background: "var(--a2)" }} />
                          <span style={{ flex: 1, height: "70%", background: "#c6cbd1" }} />
                          <span style={{ flex: 1, height: "55%", background: "#c6cbd1" }} />
                          <span style={{ flex: 1, height: "40%", background: "#c6cbd1" }} />
                        </div>
                        <div style={{ marginTop: 4, ...inkLines(14) }} />
                      </div>
                      <div style={{ flex: 1 }}>
                        <div style={inkLines(14)} />
                        <div style={{ marginTop: 4, height: 12, border: "1px solid rgba(20,23,26,.2)", borderRadius: 2, padding: 2, display: "flex", flexDirection: "column", gap: 2 }}>
                          <span style={{ height: 1.5, background: "rgba(20,23,26,.3)" }} />
                          <span style={{ height: 1.5, background: "rgba(20,23,26,.18)" }} />
                          <span style={{ height: 1.5, background: "rgba(20,23,26,.18)" }} />
                        </div>
                        <div style={{ marginTop: 4, ...inkLines(22) }} />
                      </div>
                    </div>
                  </div>
                  <div style={{ minWidth: 0, fontSize: 12.5, lineHeight: 1.55, color: "#5c6169" }}>
                    draft.pdf · 8 pages, NeurIPS format<br />34 citations, all resolving to real DOIs<br />
                    <span style={{ color: "var(--a1)", fontWeight: 600 }}>→ open in the LaTeX editor</span>
                  </div>
                </div>
              </div>
            </Msg>

            <Msg anim="sgMsg7" side="right">
              <MsgHead chip="Review" chipBg="#f6ead4" chipColor="#a6701a" to="→ you" />
              <div style={{ ...bubbleBase, background: "#fdf8ef", border: "1px solid rgba(166,112,26,.45)" }}>
                Scored against NeurIPS accepted papers: <strong>8.4 / 10</strong>, above the bar on all four
                dimensions. One earlier objection (weak Table 2 baseline) was raised, re-run and resolved.
                Ready when you are.
              </div>
            </Msg>

            <div style={{ marginTop: "auto", paddingTop: 12, borderTop: "1px solid rgba(20,23,26,.08)", fontSize: 13, color: "#5c6169" }}>
              Every objection is passed between agents until it is resolved, or kills the idea cheaply.
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}
