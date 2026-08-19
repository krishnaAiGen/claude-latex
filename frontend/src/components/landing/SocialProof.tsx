"use client";

import StatusPill from "./StatusPill";

const STATS = [
  { num: "32,000+", label: "Venues indexed", desc: "Conferences and journals across every academic discipline. CORE A*, SJR Q1, MAGNA, all in." },
  { num: "2.8M", label: "Papers indexed", desc: "Annotated and cross-linked into shared knowledge graphs each month." },
  { num: "−47%", label: "Median time-to-submit", desc: "Compared to the user's own pre-Sagitra workflow on their last 3 papers." },
];

const DISCIPLINES = [
  { icon: "◆", name: "Computer Science", count: "8,400 venues" },
  { icon: "⚕", name: "Medicine", count: "6,200 venues" },
  { icon: "⚙", name: "Engineering", count: "5,100 venues" },
  { icon: "⚛", name: "Physics", count: "3,800 venues" },
  { icon: "∎", name: "Math & Stats", count: "2,900 venues" },
  { icon: "+", name: "All others", count: "5,600 venues" },
];

export default function SocialProof() {
  return (
    <section className="proof">
      <div className="proof-inner">
        <div className="lhs-sec-head" data-reveal style={{ textAlign: "center", margin: "0 auto 16px" }}>
          <div className="lhs-kicker" style={{ justifyContent: "center" }}>
            <span className="pulse" /> Trusted by researchers worldwide
            <StatusPill state="live" />
          </div>
          <h2>
            Built for <em>every discipline</em>.
          </h2>
          <p className="sub" style={{ margin: "0 auto" }}>
            Researchers across computer science, medicine, engineering, and more, covering over thirty-two thousand
            venues worldwide.
          </p>
        </div>

        <div className="proof-stats" data-reveal-group>
          {STATS.map((s, i) => (
            <div key={s.label} className="pstat" data-reveal-item style={{ "--reveal-i": i } as React.CSSProperties}>
              <div className="pn"><span className="accent">{s.num}</span></div>
              <div className="pl">{s.label}</div>
              <div className="pd">{s.desc}</div>
            </div>
          ))}
        </div>

        <div className="disciplines" data-reveal-group>
          {DISCIPLINES.map((d, i) => (
            <div key={d.name} className="disc" data-reveal-item style={{ "--reveal-i": i } as React.CSSProperties}>
              <div className="di">{d.icon}</div>
              <div className="dn">{d.name}</div>
              <div className="dc">{d.count}</div>
            </div>
          ))}
        </div>
      </div>
    </section>
  );
}
