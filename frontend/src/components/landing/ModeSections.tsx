"use client";

import { useEffect, useRef, useState, useSyncExternalStore } from "react";

/* ────────────────────────────────────────────────────────────────────── */
/* Animation primitives — bring the mocks to life on scroll               */
/* ────────────────────────────────────────────────────────────────────── */

const REDUCED_QUERY = "(prefers-reduced-motion: reduce)";
function usePrefersReducedMotion() {
  return useSyncExternalStore(
    (cb) => {
      const mq = window.matchMedia(REDUCED_QUERY);
      mq.addEventListener("change", cb);
      return () => mq.removeEventListener("change", cb);
    },
    () => window.matchMedia(REDUCED_QUERY).matches,
    () => false,
  );
}

// Fire once when the element scrolls into the viewport (the landing's scroll
// container fills the viewport, so the default observer root works).
function useInView<T extends HTMLElement>() {
  const ref = useRef<T | null>(null);
  const [inView, setInView] = useState(false);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    if (typeof IntersectionObserver === "undefined") {
      const t = setTimeout(() => setInView(true), 0);
      return () => clearTimeout(t);
    }
    const obs = new IntersectionObserver(
      (entries) => entries.forEach((e) => { if (e.isIntersecting) { setInView(true); obs.disconnect(); } }),
      { threshold: 0.25, rootMargin: "0px 0px -8% 0px" },
    );
    obs.observe(el);
    return () => obs.disconnect();
  }, []);
  return { ref, inView };
}

// Reveal `count` items one-by-one once `active`. Returns how many are shown.
// Honors reduced-motion by showing everything immediately (derived, no setState).
function useStagger(active: boolean, count: number, interval = 380, startDelay = 160) {
  const reduced = usePrefersReducedMotion();
  const [shown, setShown] = useState(0);
  useEffect(() => {
    if (!active || reduced) return;
    let i = 0;
    let intervalId: ReturnType<typeof setInterval> | undefined;
    const startId = setTimeout(() => {
      intervalId = setInterval(() => {
        i += 1;
        setShown(i);
        if (i >= count) clearInterval(intervalId);
      }, interval);
    }, startDelay);
    return () => { clearTimeout(startId); if (intervalId) clearInterval(intervalId); };
  }, [active, count, interval, startDelay, reduced]);
  return reduced ? count : shown;
}

// Inline fade-up used to reveal a mock element when its beat arrives.
const reveal = (visible: boolean, dy = 6): React.CSSProperties => ({
  opacity: visible ? 1 : 0,
  transform: visible ? "none" : `translateY(${dy}px)`,
  transition: "opacity .5s var(--ease), transform .5s var(--ease)",
});

// Types `text` out character-by-character once `start` is true, then calls onDone.
function Typewriter({ text, start, speed = 20, onDone }: { text: string; start: boolean; speed?: number; onDone?: () => void }) {
  const reduced = usePrefersReducedMotion();
  const [typedN, setTypedN] = useState(0);
  const onDoneRef = useRef(onDone);
  useEffect(() => { onDoneRef.current = onDone; });
  const firedRef = useRef(false);
  useEffect(() => {
    if (!start) return;
    if (reduced) {
      if (!firedRef.current) { firedRef.current = true; onDoneRef.current?.(); }
      return;
    }
    let i = 0;
    const id = setInterval(() => {
      i += 1;
      setTypedN(i);
      if (i >= text.length) {
        clearInterval(id);
        if (!firedRef.current) { firedRef.current = true; onDoneRef.current?.(); }
      }
    }, speed);
    return () => clearInterval(id);
  }, [start, text, speed, reduced]);
  const n = reduced ? text.length : typedN;
  return (
    <>
      {text.slice(0, n)}
      {start && n < text.length && <span className="caret" aria-hidden="true" />}
    </>
  );
}

const RESEARCH_PROMPT =
  "Find me 20 papers on data poisoning in federated learning — A* venues only. Build a table with methodology, results, and gaps.";

/* ────────────────────────────────────────────────────────────────────── */
/* Inline SVG icons matching the demo                                     */
/* ────────────────────────────────────────────────────────────────────── */
const IconSearch = () => (
  <svg width="16" height="16" viewBox="0 0 16 16" fill="none">
    <circle cx="7" cy="7" r="4.5" stroke="currentColor" strokeWidth="1.6" />
    <path d="M10.5 10.5L14 14" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
  </svg>
);
const IconTable = () => (
  <svg width="16" height="16" viewBox="0 0 16 16" fill="none">
    <rect x="2" y="3" width="12" height="2" fill="currentColor" />
    <rect x="2" y="7" width="12" height="2" fill="currentColor" />
    <rect x="2" y="11" width="12" height="2" fill="currentColor" />
  </svg>
);
const IconDoc = () => (
  <svg width="16" height="16" viewBox="0 0 16 16" fill="none">
    <path d="M3 1.5h6.5L13 5v9.5H3V1.5z" stroke="currentColor" strokeWidth="1.5" fill="none" />
  </svg>
);
const IconSparkle = () => (
  <svg width="16" height="16" viewBox="0 0 16 16" fill="none">
    <path d="M8 1l1.6 4.8L14 7.4l-4.4 1.6L8 14l-1.6-4.8L2 7.4l4.4-1.6L8 1z" fill="currentColor" />
  </svg>
);
const IconPencil = () => (
  <svg width="16" height="16" viewBox="0 0 16 16" fill="none">
    <path d="M2 14l1-3.5L11.5 2 14 4.5 5.5 13 2 14z" stroke="currentColor" strokeWidth="1.5" fill="none" />
  </svg>
);
const IconBranch = () => (
  <svg width="16" height="16" viewBox="0 0 16 16" fill="none">
    <circle cx="4" cy="4" r="1.5" stroke="currentColor" strokeWidth="1.5" />
    <circle cx="4" cy="12" r="1.5" stroke="currentColor" strokeWidth="1.5" />
    <circle cx="12" cy="8" r="1.5" stroke="currentColor" strokeWidth="1.5" />
    <path d="M4 5.5v5M5.5 4a4 4 0 014 4" stroke="currentColor" strokeWidth="1.5" />
  </svg>
);
const IconCamera = () => (
  <svg width="16" height="16" viewBox="0 0 16 16" fill="none">
    <rect x="2" y="3" width="12" height="10" rx="1.5" stroke="currentColor" strokeWidth="1.5" fill="none" />
    <circle cx="6" cy="7" r="1.5" stroke="currentColor" strokeWidth="1.5" />
  </svg>
);
const IconNote = () => (
  <svg width="16" height="16" viewBox="0 0 16 16" fill="none">
    <path d="M2 2.5h12v9l-3 3H2v-12z" stroke="currentColor" strokeWidth="1.5" fill="none" />
  </svg>
);
const IconStar = () => (
  <svg width="16" height="16" viewBox="0 0 16 16" fill="none">
    <path d="M8 1l2 4 4.5.6-3.3 3.2.8 4.6L8 11.4 4 13.4l.8-4.6L1.5 5.6 6 5 8 1z" fill="currentColor" />
  </svg>
);
const IconAgents = () => (
  <svg width="16" height="16" viewBox="0 0 16 16" fill="none">
    <circle cx="5" cy="5" r="2" stroke="currentColor" strokeWidth="1.5" />
    <circle cx="11" cy="5" r="2" stroke="currentColor" strokeWidth="1.5" />
    <circle cx="5" cy="11" r="2" stroke="currentColor" strokeWidth="1.5" />
    <circle cx="11" cy="11" r="2" stroke="currentColor" strokeWidth="1.5" />
  </svg>
);
const IconCheck = () => (
  <svg width="16" height="16" viewBox="0 0 16 16" fill="none">
    <path d="M3 8.5l3 3L13 4" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
  </svg>
);
const IconDiamond = () => (
  <svg width="14" height="14" viewBox="0 0 16 16" fill="none">
    <path d="M8 1l1.6 4.8L14 7.4l-4.4 1.6L8 14l-1.6-4.8L2 7.4l4.4-1.6L8 1z" fill="oklch(58% .16 175)" />
  </svg>
);

/* ────────────────────────────────────────────────────────────────────── */
/* Mocks                                                                  */
/* ────────────────────────────────────────────────────────────────────── */
function ResearchMock() {
  const reduced = usePrefersReducedMotion();
  const { ref, inView } = useInView<HTMLDivElement>();
  const active = inView || reduced;
  const [typed, setTyped] = useState(false);
  const steps = useStagger(typed, 5, 340, 160);
  const after = useStagger(steps >= 5, 3, 420, 260);

  return (
    <div className="mockup" ref={ref}>
      <div className="mock-head">
        <div className="mock-dots"><span /><span /><span /></div>
        sagitra.app/research
        <span className="mock-right">Research mode · 154 indexed</span>
      </div>
      <div className="research-mock">
        <div className="rm-chat">
          <div className="rm-msg user">
            <Typewriter text={RESEARCH_PROMPT} start={active} onDone={() => setTyped(true)} />
          </div>
          <div className="rm-tool" style={reveal(typed)}>
            <div className="rmh">◆ indexing · 9 steps</div>
            <div className="rmstep" style={reveal(steps >= 1)}><b>FOUND</b> ICML · 40 papers</div>
            <div className="rmstep" style={reveal(steps >= 2)}><b>FOUND</b> NeurIPS · 50 papers</div>
            <div className="rmstep" style={reveal(steps >= 3)}><b>FOUND</b> ICLR · 39 papers</div>
            <div className="rmstep" style={reveal(steps >= 4)}><b>FOUND</b> CCS · 25 papers</div>
            <div className="rmstep" style={{ ...reveal(steps >= 5), color: "oklch(45% .14 150)" }}>
              <b style={{ background: "oklch(94% .05 145)", color: "oklch(36% .12 150)" }}>DONE</b> 154 papers indexed
            </div>
          </div>
          <div className="rm-msg" style={reveal(after >= 1)}>
            Indexed <b>154 papers</b> across ICML, NeurIPS, ICLR &amp; CCS. Drafted a summary, 5-row table, and 6 future directions.
          </div>
        </div>
        <div>
          <div className="rm-table" style={reveal(after >= 2)}>
            <div className="rt-head">
              <span>● Generated analysis · 154 papers</span>
              <span>↗</span>
            </div>
            <h4>Data Poisoning in Federated Learning</h4>
            <table>
              <thead>
                <tr><th>Paper</th><th>Methodology</th><th>Gaps</th></tr>
              </thead>
              <tbody>
                <tr>
                  <td>DBA: Distributed Backdoor Attacks<span className="cite">Xie, 2020</span></td>
                  <td>Coordinated attackers inject backdoors across clients</td>
                  <td>Limited to centralized FL</td>
                </tr>
                <tr>
                  <td>FilterFL<span className="cite">Yang, 2023</span></td>
                  <td>Knowledge-filtering defense w/ benign statistics</td>
                  <td>Requires clean auxiliary data</td>
                </tr>
                <tr>
                  <td>MESAS<span className="cite">Krauß, 2023</span></td>
                  <td>Adaptive poisoning defense w/ dynamic threshold</td>
                  <td>Limited eval on non-IID</td>
                </tr>
                <tr>
                  <td>Byzantine-Robust D-FL<span className="cite">Fang, 2024</span></td>
                  <td>Novel aggregation for P2P federated learning</td>
                  <td>Assumes bounded attackers</td>
                </tr>
              </tbody>
            </table>
          </div>
          <div className="rm-papers" style={reveal(after >= 3)}>
            <div className="rmp-head">
              <span>Pinned papers · 3</span>
              <span>filter: A* · ↓ citations</span>
            </div>
            <div className="rmp-row"><span className="star">★</span> Narcissus: Clean-Label Backdoor <span className="meta">Zeng · 252</span></div>
            <div className="rmp-row"><span className="star">★</span> Gradient Inversion Risks in LMs <span className="meta">Feng · 12</span></div>
            <div className="rmp-row"><span className="star">★</span> Eluding Secure Aggregation <span className="meta">Pasquini · 110</span></div>
          </div>
        </div>
      </div>
    </div>
  );
}

function WritingMock() {
  const reduced = usePrefersReducedMotion();
  const { ref, inView } = useInView<HTMLDivElement>();
  const active = inView || reduced;
  const insLines = [
    <>Federated learning (FL) has emerged as a</>,
    <>transformative paradigm for distributed deep</>,
    <>learning, enabling participants to train a shared</>,
    <>model while keeping raw data on local devices.</>,
    <>Introduced by McMahan et al.<span className="cmd">~\cite</span><span className="wcite">{"{mcmahan2016communication}"}</span>,</>,
    <>FL reduces communication rounds by 10–100×.</>,
  ];
  const lines = useStagger(active, insLines.length, 300, 350);

  return (
    <div className="mockup" ref={ref}>
      <div className="mock-head">
        <div className="mock-dots"><span /><span /><span /></div>
        sagitra.app/writing
        <span className="mock-right">main.tex · +22 lines</span>
      </div>
      <div className="writing-mock">
        <div className="wm-bar" style={reveal(active)}>
          <IconDiamond />
          <b style={{ fontSize: 13 }}>AI suggested changes</b>
          <span className="wm-pill">~22 lines</span>
          <span className="wm-meta">Review below · edit before accepting</span>
          <div className="wm-acts">
            <span className="wb">✕ Reject All</span>
            <span className="wb dark">✓ Accept All</span>
          </div>
        </div>
        <div className="wm-diff">
          <div className="wm-col">
            <div className="gut"><span>12</span><span>13</span><span>14</span><span>15</span></div>
            <div className="dl"><span className="cmd">\maketitle</span></div>
            <div className="dl">&nbsp;</div>
            <div className="dl"><span className="cmd">\section</span>{"{Introduction}"}</div>
            <div className="dl del">Write your introduction here.</div>
          </div>
          <div className="wm-col">
            <div className="gut"><span>12</span><span>13</span><span>14</span><span>15</span><span>16</span><span>17</span><span>18</span><span>19</span><span>20</span></div>
            <div className="dl"><span className="cmd">\maketitle</span></div>
            <div className="dl">&nbsp;</div>
            <div className="dl"><span className="cmd">\section</span>{"{Introduction}"}</div>
            {insLines.map((content, i) => (
              <div key={i} className="dl ins" style={reveal(lines >= i + 1, 4)}>
                {content}
                {active && lines === i + 1 && lines < insLines.length && <span className="caret" aria-hidden="true" />}
              </div>
            ))}
          </div>
        </div>
        <div className="wm-bib" style={reveal(lines >= insLines.length)}>
          <div className="bh"><span className="bp">BibTeX</span> Auto-generated · linked to references.bib</div>
          @inproceedings{"{"}<span className="key">mcmahan2016communication</span>, title={"{Communication-Efficient Learning of Deep Networks…}"}, year={"{2016}"} {"}"}<br />
          @inproceedings{"{"}<span className="key">tolpegin2020data</span>, title={"{Data Poisoning Attacks Against Federated Learning Systems}"}, year={"{2020}"} {"}"}
        </div>
      </div>
    </div>
  );
}

function ReviewMock() {
  const reduced = usePrefersReducedMotion();
  const { ref, inView } = useInView<HTMLDivElement>();
  const active = inView || reduced;
  const agents = useStagger(active, 4, 360, 280);
  const findings = useStagger(agents >= 4, 3, 360, 320);

  return (
    <div className="mockup" ref={ref}>
      <div className="mock-head">
        <div className="mock-dots"><span /><span /><span /></div>
        sagitra.app/review
        <span className="mock-right">IEEE INFOCOM · 4 agents</span>
      </div>
      <div className="review-mock">
        <div>
          <div className="rv-meta">
            <div className="rh">Target venue</div>
            <h4>IEEE INFOCOM 2026</h4>
            <div className="rv-stat"><span>Rank</span><b>A* · Core</b></div>
            <div className="rv-stat"><span>Acceptance rate</span><b>19.6%</b></div>
            <div className="rv-stat"><span>Benchmark papers</span><b>48</b></div>
            <div className="rv-stat"><span>Domain match</span><b>Federated Learning · IoT</b></div>
            <div className="rv-score" style={reveal(agents >= 4)}>
              <div className="num">2.2<span style={{ fontSize: 20, color: "var(--muted)" }}>/5</span></div>
              <div className="lbl">Meta-review · weak reject</div>
              <div className="verdict">Reach 3.4+ with auto-fixes</div>
            </div>
          </div>
        </div>
        <div className="rv-right">
          <div className="rv-agents">
            <div className="rv-agent nov" style={reveal(agents >= 1)}>
              <div className="rah"><span className="rad" /><span className="ran">Novelty</span><span className="ras">1.8/5</span></div>
              <div className="raj"><b>partial.</b> Autoencoder unification is interesting but lacks comparison to <b>SplitNN</b> or <b>VAFL</b>.</div>
            </div>
            <div className="rv-agent snd" style={reveal(agents >= 2)}>
              <div className="rah"><span className="rad" /><span className="ran">Soundness</span><span className="ras">2.4/5</span></div>
              <div className="raj"><b>weak.</b> No statistical significance tests; missing 2 baselines required for venue.</div>
            </div>
            <div className="rv-agent rig" style={reveal(agents >= 3)}>
              <div className="rah"><span className="rad" /><span className="ran">Rigor</span><span className="ras">2.6/5</span></div>
              <div className="raj"><b>adequate.</b> Experiments reproducible; ablations incomplete for ε &lt; 0.1.</div>
            </div>
            <div className="rv-agent clr" style={reveal(agents >= 4)}>
              <div className="rah"><span className="rad" /><span className="ran">Clarity</span><span className="ras">3.1/5</span></div>
              <div className="raj"><b>good.</b> Notation tight; Figure 4 caption underexplained.</div>
            </div>
          </div>
          <div className="rv-findings">
            <div className="fh" style={reveal(agents >= 4)}><span>Action plan · 12 findings</span><span>↓ priority</span></div>
            <div className="rv-find crit" style={reveal(findings >= 1)}>
              <span className="fid">F1</span>
              <span><b>Add FedAvg + SplitNN baselines</b> — required by INFOCOM accepts.</span>
              <span className="fix">⚡ Auto-fix</span>
            </div>
            <div className="rv-find maj" style={reveal(findings >= 2)}>
              <span className="fid">F2</span>
              <span><b>Statistical tests</b> — paired t-test on 5+ seeds.</span>
              <span className="fix">⚡ Auto-fix</span>
            </div>
            <div className="rv-find min" style={reveal(findings >= 3)}>
              <span className="fid">F3</span>
              <span><b>Clarify Figure 4</b> — label axes; explain dashed line.</span>
              <span className="fix">⚡ Auto-fix</span>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}

/* ────────────────────────────────────────────────────────────────────── */
/* Three detail sections                                                  */
/* ────────────────────────────────────────────────────────────────────── */
export default function ModeSections() {
  return (
    <>
      {/* RESEARCH DETAIL */}
      <section className="lhs-section" id="research">
        <div className="lhs-section-inner">
          <div className="detail" data-reveal>
            <div className="copy">
              <div className="lhs-kicker"><span className="pulse" /> Mode 01 · Research</div>
              <h3>
                Ask any research question.
                <br />
                <em>Get hundreds of papers indexed instantly.</em>
              </h3>
              <p>
                Type a question in plain English. Sagitra searches ICML, NeurIPS, ICLR, CCS — or any other venue — and
                indexes every paper into your shared knowledge layer. Then it analyzes key themes, builds a detailed table with
                methodology, results, and gaps, and suggests future research directions.
              </p>
              <div className="feat-list">
                <div className="feat">
                  <span className="fi"><IconSearch /></span>
                  <div>
                    <div className="ft">Multi-venue indexing</div>
                    <div className="fb">Searches ICML, NeurIPS, ICLR, CCS — A* venues only if you want.</div>
                  </div>
                </div>
                <div className="feat">
                  <span className="fi"><IconTable /></span>
                  <div>
                    <div className="ft">Synthesis tables &amp; gaps</div>
                    <div className="fb">Methodology · Results · Gaps · Future Directions — auto-generated.</div>
                  </div>
                </div>
                <div className="feat">
                  <span className="fi"><IconDoc /></span>
                  <div>
                    <div className="ft">Filter, sort, pin</div>
                    <div className="fb">By publisher, quartile, CS rank, citations, SJR. Pin what matters.</div>
                  </div>
                </div>
                <div className="feat">
                  <span className="fi"><IconSparkle /></span>
                  <div>
                    <div className="ft">PDF + Ask-AI</div>
                    <div className="fb">Highlight passages, make notes, ask AI about anything on the page.</div>
                  </div>
                </div>
              </div>
              <a
                className="lhs-btn-dark"
                href="#auth-card"
                style={{ marginTop: 32 }}
                onClick={(e) => { e.preventDefault(); document.getElementById("auth-card")?.scrollIntoView({ behavior: "smooth" }); }}
              >
                See Research mode in action <span className="arr">→</span>
              </a>
            </div>
            <ResearchMock />
          </div>
        </div>
      </section>

      {/* WRITING DETAIL */}
      <section className="lhs-section" id="writing" style={{ background: "linear-gradient(180deg, var(--bg), oklch(97% .025 80))" }}>
        <div className="lhs-section-inner">
          <div className="detail rev" data-reveal>
            <WritingMock />
            <div className="copy">
              <div className="lhs-kicker"><span className="pulse amber" /> Mode 02 · Writing</div>
              <h3>
                Tell the AI to write.
                <br />
                <em>Get publication-ready LaTeX,</em> auto-cited.
              </h3>
              <p>
                Ask Sagitra to draft a section. It searches your indexed papers, writes publication-ready LaTeX, and
                generates BibTeX entries linked to your references file. Review every change in a clean diff view, then accept
                or reject. Push to main with built-in versioning — no work is ever lost.
              </p>
              <div className="feat-list">
                <div className="feat">
                  <span className="fi"><IconPencil /></span>
                  <div>
                    <div className="ft">Streaming LaTeX diff</div>
                    <div className="fb">Side-by-side before/after. Accept or reject every line — your draft, your call.</div>
                  </div>
                </div>
                <div className="feat">
                  <span className="fi"><IconBranch /></span>
                  <div>
                    <div className="ft">Push to main · versioned</div>
                    <div className="fb">Git-style branching. Roll back any commit. Co-authors see every change.</div>
                  </div>
                </div>
                <div className="feat">
                  <span className="fi"><IconCamera /></span>
                  <div>
                    <div className="ft">Snap → LaTeX</div>
                    <div className="fb">Photograph handwritten equations or notes. We convert them instantly.</div>
                  </div>
                </div>
                <div className="feat">
                  <span className="fi"><IconNote /></span>
                  <div>
                    <div className="ft">Collaborate · Fix with AI</div>
                    <div className="fb">Peer comments resolved in one click. AI rewrites to address feedback.</div>
                  </div>
                </div>
              </div>
              <a
                className="lhs-btn-dark"
                href="#auth-card"
                style={{ marginTop: 32 }}
                onClick={(e) => { e.preventDefault(); document.getElementById("auth-card")?.scrollIntoView({ behavior: "smooth" }); }}
              >
                See Writing mode in action <span className="arr">→</span>
              </a>
            </div>
          </div>
        </div>
      </section>

      {/* REVIEW DETAIL */}
      <section className="lhs-section" id="review">
        <div className="lhs-section-inner">
          <div className="detail" data-reveal>
            <div className="copy">
              <div className="lhs-kicker"><span className="pulse slate" /> Mode 03 · Review</div>
              <h3>
                Stress-test your paper
                <br />
                <em>before the reviewers do.</em>
              </h3>
              <p>
                Pick a target venue from 32,000+ conferences and journals. Sagitra pulls recently accepted papers from that
                venue, finds ones in your domain, and builds a benchmark. Four specialist agents — Novelty, Soundness, Rigor,
                Clarity — compare your draft and stream their reasoning live. A meta-reviewer synthesizes everything into an
                overall score with cited evidence.
              </p>
              <div className="feat-list">
                <div className="feat">
                  <span className="fi"><IconStar /></span>
                  <div>
                    <div className="ft">32,000+ venues</div>
                    <div className="fb">Every major conference and journal across every discipline.</div>
                  </div>
                </div>
                <div className="feat">
                  <span className="fi"><IconAgents /></span>
                  <div>
                    <div className="ft">4 specialist agents in parallel</div>
                    <div className="fb">Novelty · Soundness · Rigor · Clarity — each streams its reasoning.</div>
                  </div>
                </div>
                <div className="feat">
                  <span className="fi"><IconCheck /></span>
                  <div>
                    <div className="ft">Auto-fix any finding</div>
                    <div className="fb">Click a finding, get a concrete fix written into your draft.</div>
                  </div>
                </div>
                <div className="feat">
                  <span className="fi"><IconDoc /></span>
                  <div>
                    <div className="ft">Export full review PDF</div>
                    <div className="fb">Share with co-authors before the editor ever sees it.</div>
                  </div>
                </div>
              </div>
              <a
                className="lhs-btn-dark"
                href="#auth-card"
                style={{ marginTop: 32 }}
                onClick={(e) => { e.preventDefault(); document.getElementById("auth-card")?.scrollIntoView({ behavior: "smooth" }); }}
              >
                See Review mode in action <span className="arr">→</span>
              </a>
            </div>
            <ReviewMock />
          </div>
        </div>
      </section>
    </>
  );
}
