"use client";

import StatusPill from "./StatusPill";
import { LOOP_STAGES } from "./loopStages";

export default function AutonomousLoop() {
  return (
    <section className="lhs-section loop-sec" id="loop">
      <div className="lhs-section-inner">
        <div className="lhs-sec-head" data-reveal style={{ textAlign: "center", margin: "0 auto 56px" }}>
          <div className="lhs-kicker" style={{ justifyContent: "center" }}>
            <span className="pulse amber" />
            The thesis
            <StatusPill state="build" />
          </div>
          <h2>
            One loop, from question to <span className="accent">result</span>.
          </h2>
          <p className="sub" style={{ margin: "0 auto" }}>
            Sagitra is building an autonomous research loop. Agents research the field, run the experiments, write the
            paper, and review it against the target venue. At every step a critic argues back, and what it finds feeds
            the next question. This is what we&rsquo;re building now.
          </p>
        </div>

        <ol className="loop-stages" data-reveal-group>
          {LOOP_STAGES.map((s, i) => (
            <li
              key={s.n}
              className="loop-stage"
              data-reveal-item
              style={{ "--reveal-i": i } as React.CSSProperties}
            >
              <div className="ls-head">
                <span className="ls-n">{s.n}</span>
                <span className="ls-name">{s.name}</span>
              </div>
              <p className="ls-lead">{s.lead}</p>
              <p className="ls-critic">
                <span className="ls-tag">critic</span>
                {s.critic}
              </p>
            </li>
          ))}
        </ol>

        <p className="loop-bridge" data-reveal>
          <StatusPill state="build" />
          <span>The workspace below is the first layer of this loop, and it&rsquo;s live today.</span>
        </p>
      </div>
    </section>
  );
}
