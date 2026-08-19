"use client";

import StatusPill from "./StatusPill";

export default function KnowledgeLayer() {
  return (
    <section className="lhs-section knowledge">
      <div className="lhs-section-inner">
        <div className="know-grid">
          <div className="know-content" data-reveal>
            <div className="lhs-kicker">
              <span className="pulse" /> The shared knowledge layer
              <StatusPill state="live" />
            </div>
            <h2>
              One brain. <em>Three modes.</em> Zero context loss.
            </h2>
            <p className="know-bridge">
              This shared layer is also what the autonomous agents will read from and write to. Building the loop starts
              with getting this layer right.
            </p>
            <p>
              Every paper you index, every note you take, every citation you add, every reviewer finding, it all lives in
              a single knowledge graph. Research finds it, Writing cites it, Review benchmarks against it.{" "}
              <b>Insights carry seamlessly across modes.</b> The workspace compounds as your library, annotations, and
              findings grow.
            </p>
            <div className="kstat">
              <div className="kstat-card"><div className="knum">154</div><div className="klbl">Papers in your library</div></div>
              <div className="kstat-card"><div className="knum">2,847</div><div className="klbl">Annotations &amp; pins</div></div>
              <div className="kstat-card"><div className="knum">38</div><div className="klbl">Citations in your draft</div></div>
              <div className="kstat-card"><div className="knum">12</div><div className="klbl">Review findings resolved</div></div>
            </div>
          </div>

          <div className="know-diagram" data-reveal>
            <svg className="kd-line" viewBox="0 0 600 560" preserveAspectRatio="none">
              <defs>
                <linearGradient id="lhs-lg1" x1="0%" y1="0%" x2="100%" y2="100%">
                  <stop offset="0%" stopColor="oklch(58% .16 150)" stopOpacity=".4" />
                  <stop offset="100%" stopColor="oklch(58% .16 175)" stopOpacity=".4" />
                </linearGradient>
                <linearGradient id="lhs-lg2" x1="100%" y1="0%" x2="0%" y2="100%">
                  <stop offset="0%" stopColor="oklch(64% .16 80)" stopOpacity=".4" />
                  <stop offset="100%" stopColor="oklch(58% .16 175)" stopOpacity=".4" />
                </linearGradient>
                <linearGradient id="lhs-lg3" x1="0%" y1="100%" x2="50%" y2="50%">
                  <stop offset="0%" stopColor="oklch(54% .14 250)" stopOpacity=".4" />
                  <stop offset="100%" stopColor="oklch(58% .16 175)" stopOpacity=".4" />
                </linearGradient>
              </defs>
              <path d="M 120 100 Q 250 200, 300 280" stroke="url(#lhs-lg1)" strokeWidth="2" fill="none" strokeDasharray="4 4" />
              <path d="M 480 100 Q 350 200, 300 280" stroke="url(#lhs-lg2)" strokeWidth="2" fill="none" strokeDasharray="4 4" />
              <path d="M 300 480 Q 300 380, 300 280" stroke="url(#lhs-lg3)" strokeWidth="2" fill="none" strokeDasharray="4 4" />
            </svg>

            <div className="kd-node research">
              <div className="ktag"><span className="ktd" />Research</div>
              <div className="kt">Indexed library</div>
              <div className="kc">154 papers · 2,847 annotations · 12 pins</div>
            </div>
            <div className="kd-node writing">
              <div className="ktag"><span className="ktd" />Writing</div>
              <div className="kt">Draft &amp; bibliography</div>
              <div className="kc">38 citations · 6 sections · 4 commits</div>
            </div>
            <div className="kd-node review">
              <div className="ktag"><span className="ktd" />Review</div>
              <div className="kt">Venue benchmark</div>
              <div className="kc">48 accepts indexed · 12 findings · score 2.2 → 3.4</div>
            </div>

            <div className="kd-center">
              <div>
                <div className="ki">Knowledge<br />Layer</div>
                <div className="ks">Shared brain</div>
                <div className="kn">3,089 entities · live</div>
              </div>
            </div>

            <div className="kd-flow f1"><span className="dt" />pinned paper → cited</div>
            <div className="kd-flow f2"><span className="dt" />highlight → BibTeX</div>
            <div className="kd-flow f3"><span className="dt" />review evidence ← library</div>
            <div className="kd-flow f4"><span className="dt" />finding → auto-fix in draft</div>
          </div>
        </div>
      </div>
    </section>
  );
}
