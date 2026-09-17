"use client";

import { RUN_PROMPT } from "../loop-landing/loopData";
import { VISION_LOG_LINES } from "./visionData";

const MONO = "var(--font-loop-mono), 'IBM Plex Mono', monospace";
const SERIF = "var(--font-loop-serif), 'Playfair Display', serif";

// Shared shell for the artifact cards that pop over the log feed. Each card is
// permanently mounted and revealed by its own sgArt* keyframe track so the five
// of them stay in sync with the 18s log animation.
const artCard = (anim: string): React.CSSProperties => ({
  position: "absolute", left: 0, right: 0, top: 210, zIndex: 4, padding: "13px 14px",
  borderRadius: 12, background: "rgba(8,16,12,.97)",
  border: "1.5px solid color-mix(in srgb, var(--a4) 45%, transparent)",
  boxShadow: "0 18px 44px -12px rgba(0,0,0,.7)",
  animation: `${anim} 18s linear infinite both`, visibility: "hidden",
});

const artTitle: React.CSSProperties = {
  fontFamily: MONO, fontSize: 10, letterSpacing: ".13em", textTransform: "uppercase", color: "var(--a4)",
};

const artBody: React.CSSProperties = {
  marginTop: 8, fontFamily: MONO, fontSize: 11, lineHeight: 1.75, whiteSpace: "pre", overflowX: "auto", color: "#cfe3d7",
};

const artFoot: React.CSSProperties = {
  marginTop: 8, paddingTop: 8, borderTop: "1px solid rgba(255,255,255,.12)",
  fontFamily: MONO, fontSize: 10, color: "rgba(255,255,255,.6)",
};

const checkpointCard = (anim: string): React.CSSProperties => ({
  position: "absolute", left: 0, right: 0, top: 210, zIndex: 5, padding: "15px 16px",
  borderRadius: 12, background: "rgba(26,20,9,.97)", border: "1.5px solid rgba(227,181,102,.6)",
  boxShadow: "0 18px 44px -12px rgba(0,0,0,.7)", animation: `${anim} 18s linear infinite both`, visibility: "hidden",
});

function Checkpoint({ anim, question, note, yes, no }: { anim: string; question: string; note: string; yes: string; no: string }) {
  return (
    <div style={checkpointCard(anim)}>
      <div style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: MONO, fontSize: 10, letterSpacing: ".13em", textTransform: "uppercase", color: "#e3b566" }}>
        <span style={{ animation: "sgBlink 1.1s step-end infinite" }}>⏸</span> Human checkpoint · run paused
      </div>
      <div style={{ marginTop: 8, fontFamily: SERIF, fontSize: 18, lineHeight: 1.3, color: "#fff" }}>{question}</div>
      <div style={{ marginTop: 7, fontSize: 12.5, lineHeight: 1.5, color: "rgba(255,255,255,.75)" }}>{note}</div>
      <div style={{ marginTop: 10, display: "flex", gap: 8, flexWrap: "wrap", fontFamily: MONO, fontSize: 11 }}>
        <span style={{ padding: "6px 11px", borderRadius: 7, background: "#e3b566", color: "#241a08", fontWeight: 600 }}>✓ {yes}</span>
        <span style={{ padding: "6px 11px", borderRadius: 7, border: "1px solid rgba(255,255,255,.25)", color: "rgba(255,255,255,.65)" }}>{no}</span>
      </div>
    </div>
  );
}

const RESULT_BARS = [
  { label: "Ours", val: "71.4", h: "95%", bg: "var(--a2)", valColor: "#fff" },
  { label: "MoE-FL", val: "69.1", h: "76%", bg: "#39434c", valColor: "#aeb9c0" },
  { label: "FedProx", val: "67.3", h: "61%", bg: "#39434c", valColor: "#aeb9c0" },
  { label: "FedAvg+EWC", val: "64.8", h: "40%", bg: "#39434c", valColor: "#aeb9c0" },
];

export default function VisionHero() {
  return (
    <section style={{ position: "relative", padding: "60px 28px 84px", maxWidth: 1320, margin: "0 auto" }}>
      <div style={{ position: "relative", display: "grid", gridTemplateColumns: "repeat(auto-fit,minmax(min(100%,430px),1fr))", gap: 52, alignItems: "start" }}>
        {/* LEFT — editorial */}
        <div className="ll-hero-sticky" style={{ minWidth: 0, position: "sticky", top: 96, alignSelf: "start", paddingTop: 8 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 9, fontFamily: MONO, fontSize: 11, letterSpacing: ".14em", color: "#5c6169", textTransform: "uppercase" }}>
            <span style={{ width: 6, height: 6, borderRadius: "50%", background: "var(--a2)", animation: "sgPulse 2.4s ease-in-out infinite" }} />
            <span>The autonomous research loop</span>
          </div>

          <h1 style={{ margin: "18px 0 0", fontFamily: SERIF, fontWeight: 400, fontSize: "clamp(38px,5.2vw,66px)", lineHeight: 1.02, letterSpacing: "-.02em", textWrap: "pretty" }}>
            The autonomous<br />research loop.<br />
            <span style={{ fontStyle: "italic", color: "var(--a1)" }}>You steer. Agents turn.</span>
          </h1>

          <p style={{ margin: "22px 0 0", maxWidth: "52ch", fontSize: 16.5, lineHeight: 1.62, color: "#3f454c", textWrap: "pretty" }}>
            Give Sagitra one prompt and its agents run the whole loop, literature, gap, experiment, draft,
            venue-calibrated review, arguing with each other and pausing for you at every decision that changes
            the science. A hypothesis that used to cost months to call dead gets its verdict in days.
          </p>

          <div style={{ marginTop: 24, display: "flex", gap: 12, flexWrap: "wrap" }}>
            <a className="ll-btn-green" href="/scripta" style={{ display: "inline-flex", alignItems: "center", gap: 8, padding: "12px 19px", borderRadius: 10, background: "var(--a1)", color: "#fff", fontSize: 14.5, fontWeight: 600 }}>
              Try Scripta, our AI research workspace <span style={{ opacity: 0.7 }}>→</span>
            </a>
            <a className="ll-btn-outline" href="#loop" style={{ display: "inline-flex", alignItems: "center", gap: 8, padding: "12px 19px", borderRadius: 10, border: "1px solid rgba(20,23,26,.2)", color: "#14171a", fontSize: 14.5, fontWeight: 500 }}>
              See how the loop works
            </a>
          </div>

          <div style={{ display: "flex", gap: 22, flexWrap: "wrap", marginTop: 28 }}>
            {[
              { num: "1 prompt", cap: "to a verdict", color: "var(--a1)" },
              { num: "2.8M", cap: "papers in reach", color: "var(--a1)" },
              { num: "months → days", cap: "per hypothesis · you decide throughout", color: "#a6701a" },
            ].map((s) => (
              <div key={s.cap}>
                <div style={{ fontFamily: SERIF, fontSize: 27, color: s.color }}>{s.num}</div>
                <div style={{ fontFamily: MONO, fontSize: 10.5, letterSpacing: ".1em", color: "#8b9096", textTransform: "uppercase" }}>{s.cap}</div>
              </div>
            ))}
          </div>
        </div>

        {/* RIGHT — the simulated autonomous run */}
        <div style={{ minWidth: 0, background: "var(--dk)", border: "1px solid rgba(255,255,255,.10)", borderRadius: 16, padding: "18px 20px", boxShadow: "0 28px 60px -30px color-mix(in srgb, var(--dk2) 78%, transparent)" }}>
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, flexWrap: "wrap", fontFamily: MONO, fontSize: 10.5, letterSpacing: ".12em", textTransform: "uppercase" }}>
            <span style={{ color: "rgba(255,255,255,.5)" }}>Autonomous run · h03</span>
            <span style={{ display: "inline-flex", alignItems: "center", gap: 12 }}>
              <span style={{ display: "inline-flex", alignItems: "center", gap: 6, padding: "3px 9px", borderRadius: 999, background: "rgba(227,181,102,.14)", border: "1px solid rgba(227,181,102,.45)", color: "#e3b566", animation: "sgHuman 18s linear infinite" }}>⏸ paused for you</span>
              <span style={{ position: "relative", display: "inline-block", minWidth: 60, textAlign: "right", color: "var(--a4)" }}>
                <span style={{ animation: "sgP1 18s linear infinite" }}>pass 01</span>
                <span style={{ position: "absolute", right: 0, top: 0, color: "#e3b566", animation: "sgP2 18s linear infinite" }}>pass 02</span>
              </span>
            </span>
          </div>

          <div style={{ marginTop: 14, padding: "12px 14px", borderRadius: 10, background: "rgba(255,255,255,.05)", border: "1px solid rgba(255,255,255,.12)" }}>
            <div style={{ fontFamily: MONO, fontSize: 9.5, letterSpacing: ".14em", textTransform: "uppercase", color: "var(--a4)" }}>Your prompt</div>
            <div style={{ marginTop: 6, fontSize: 14.5, lineHeight: 1.5, color: "#fff", textWrap: "pretty" }}>
              {RUN_PROMPT}
              <span style={{ display: "inline-block", width: 7, height: 15, marginLeft: 3, verticalAlign: -2, background: "var(--a2)", animation: "sgBlink .9s step-end infinite" }} />
            </div>
          </div>

          <div style={{ position: "relative", marginTop: 14, height: 352 }}>
            <div style={{ height: 196, overflow: "hidden" }}>
              <div style={{ animation: "sgScroll 18s cubic-bezier(.4,0,.2,1) infinite" }}>
                {VISION_LOG_LINES.map((l) => (
                  <div key={l.anim} style={{ display: "flex", gap: 10, alignItems: "center", height: 26, padding: "0 9px", borderRadius: 6, background: l.rowBg, fontFamily: MONO, fontSize: 12.5, animation: `${l.anim} 18s linear infinite` }}>
                    <span style={{ flex: "none", minWidth: 92, color: l.tone }}>{l.tag}</span>
                    <span style={{ minWidth: 0, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", color: l.textTone }}>{l.text}</span>
                  </div>
                ))}
              </div>
            </div>

            {/* Stage artifacts — one card per agent, choreographed over the feed */}
            <div style={artCard("sgArt0")}>
              <div style={artTitle}>⌕ literature agent · live search</div>
              <div style={artBody}>{"Yoon et al. 2021 · FedWeIT, task-incremental, no drift\nShenaj et al. 2023, drift, dense models only\nMoE-FL 2026, sparse MoE, single distribution"}</div>
              <div style={artFoot}>1,284 screened → 148 indexed · closest prior, none under drift</div>
            </div>

            <div style={artCard("sgArt1")}>
              <div style={artTitle}>▤ research plan · drafted</div>
              <div style={artBody}>
                <span style={{ color: "var(--a4)" }}>Objective</span>{"  routing vs forgetting under client drift\n"}
                <span style={{ color: "var(--a4)" }}>Arms</span>{"       3 + strongest published baseline\n"}
                <span style={{ color: "var(--a4)" }}>Metric</span>{"     accuracy after task 10 · 5 seeds\n"}
                <span style={{ color: "var(--a4)" }}>Kill rule</span>{"  no lead ≥ 2 pts → drop hypothesis"}
              </div>
            </div>

            <div style={artCard("sgArt2")}>
              <div style={artTitle}>⚙ experiment agent · run.py</div>
              <div style={{ ...artBody, color: "#d6e2db" }}>
                {"router = "}<span style={{ color: "#82aaff" }}>SparseMoE</span>{"(experts="}<span style={{ color: "#f78c6c" }}>8</span>{", top_k="}<span style={{ color: "#f78c6c" }}>2</span>{")\n"}
                <span style={{ color: "#c792ea" }}>for</span>{" rnd "}<span style={{ color: "#c792ea" }}>in</span>{" "}<span style={{ color: "#82aaff" }}>range</span>{"("}<span style={{ color: "#f78c6c" }}>200</span>{"):\n    picked = "}<span style={{ color: "#82aaff" }}>drift_sample</span>{"(clients, n="}<span style={{ color: "#f78c6c" }}>40</span>{")\n    w = "}<span style={{ color: "#82aaff" }}>fedavg</span>{"("}<span style={{ color: "#82aaff" }}>client_update</span>{"(c, router) "}<span style={{ color: "#c792ea" }}>for</span>{" c "}<span style={{ color: "#c792ea" }}>in</span>{" picked)  "}<span style={{ color: "#7d8a94" }}># arm 3</span>
              </div>
              <div style={artFoot}>queued on background workers · 5 seeds</div>
            </div>

            <div style={artCard("sgArt3")}>
              <div style={artTitle}>✎ writing agent · draft.tex</div>
              <div style={{ ...artBody, color: "#d6e2db" }}>
                <span style={{ color: "#c792ea" }}>\begin</span>{"{"}<span style={{ color: "#c3e88d" }}>table</span>{"}["}<span style={{ color: "#f78c6c" }}>t</span>{"]\n  "}
                <span style={{ color: "#c792ea" }}>\caption</span>{"{Accuracy under non-IID client drift}\n  Ours (sparse MoE) & "}<span style={{ color: "#c792ea" }}>\textbf</span>{"{71.4} & $\\pm$0.3 \\\\\n"}
                <span style={{ color: "#c792ea" }}>\end</span>{"{"}<span style={{ color: "#c3e88d" }}>table</span>{"}"}
              </div>
              <div style={artFoot}>draft.pdf · 8 pages · NeurIPS format · 34 real DOIs</div>
            </div>

            <div style={artCard("sgArt4")}>
              <div style={artTitle}>▦ results · fig. 3, accuracy after 10 tasks (%)</div>
              <div style={{ display: "flex", alignItems: "flex-end", gap: 12, height: 84, marginTop: 10 }}>
                {RESULT_BARS.map((b) => (
                  <div key={b.label} style={{ flex: 1, display: "flex", flexDirection: "column", alignItems: "center", gap: 4, height: "100%", justifyContent: "flex-end" }}>
                    <span style={{ fontFamily: MONO, fontSize: 10, color: b.valColor }}>{b.val}</span>
                    <div style={{ width: "100%", maxWidth: 40, height: b.h, borderRadius: "3px 3px 0 0", background: b.bg }} />
                    <span style={{ fontFamily: MONO, fontSize: 8, letterSpacing: ".03em", textTransform: "uppercase", color: "#8f9aa3", whiteSpace: "nowrap" }}>{b.label}</span>
                  </div>
                ))}
              </div>
              <div style={artFoot}>arm 4 added after review objection · lead holds +2.3 pts</div>
            </div>

            <Checkpoint
              anim="sgPopA"
              question="Experiment agent proposes dropping arm 3. Keep the drift regime?"
              note="Agents never decide this alone, so the run can't drift from your original idea."
              yes="Keep arm 3, your call"
              no="Drop it"
            />
            <Checkpoint
              anim="sgPopB"
              question="Review raised two objections. Run pass 02?"
              note="Agents propose; you decide. Off-thesis suggestions stop here."
              yes="Approve pass 02"
              no="Stop the run"
            />
          </div>

          {/* Verdict cards — pass 01 revise / pass 02 holds, alternating */}
          <div style={{ position: "relative", marginTop: 14, height: 92 }}>
            <div style={{ position: "absolute", inset: 0, padding: "12px 14px", borderRadius: 10, background: "rgba(227,181,102,.10)", border: "1px solid rgba(227,181,102,.34)", animation: "sgVA 18s linear infinite" }}>
              <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12 }}>
                <span style={{ fontFamily: MONO, fontSize: 10, letterSpacing: ".12em", textTransform: "uppercase", color: "#e3b566" }}>revise · pass 01</span>
                <span style={{ fontFamily: SERIF, fontSize: 20, color: "#fff" }}>5.8 / 10</span>
              </div>
              <div style={{ marginTop: 5, fontSize: 13, lineHeight: 1.45, color: "rgba(255,255,255,.85)" }}>Two objections. Neither fatal, your call whether another pass is worth it.</div>
            </div>
            <div style={{ position: "absolute", inset: 0, padding: "12px 14px", borderRadius: 10, background: "color-mix(in srgb, var(--a2) 14%, transparent)", border: "1px solid color-mix(in srgb, var(--a2) 40%, transparent)", animation: "sgVB 18s linear infinite" }}>
              <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12 }}>
                <span style={{ fontFamily: MONO, fontSize: 10, letterSpacing: ".12em", textTransform: "uppercase", color: "var(--a4)" }}>holds · pass 02</span>
                <span style={{ fontFamily: SERIF, fontSize: 20, color: "#fff" }}>8.4 / 10</span>
              </div>
              <div style={{ marginTop: 5, fontSize: 13, lineHeight: 1.45, color: "rgba(255,255,255,.85)" }}>Two days, not five months. This is the hypothesis worth your year.</div>
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}
