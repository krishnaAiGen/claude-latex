"use client";

import { LOOP_STAGES } from "./loopStages";

/**
 * The hero's animated loop. Four stages on a ring, cycled in quarters by pure
 * CSS keyframes so server and client render the same markup and nothing depends
 * on a timer. Reduced motion freezes it on stage 01, handled in globals.css.
 */
const SIZE = 340;
const R = 164;
const CIRCUMFERENCE = +(2 * Math.PI * R).toFixed(1);

export default function LoopRing() {
  return (
    <div className="lr-wrap">
      <div className="lr-ring" style={{ width: SIZE, height: SIZE }}>
        <svg className="lr-svg" width={SIZE} height={SIZE} viewBox={`0 0 ${SIZE} ${SIZE}`} aria-hidden="true">
          <circle cx={SIZE / 2} cy={SIZE / 2} r={R} fill="none" stroke="var(--rule)" strokeWidth="1.5" />
          <circle
            className="lr-draw"
            cx={SIZE / 2}
            cy={SIZE / 2}
            r={R}
            fill="none"
            stroke="var(--accent)"
            strokeWidth="2.5"
            strokeLinecap="round"
            strokeDasharray={CIRCUMFERENCE}
            strokeDashoffset={CIRCUMFERENCE}
          />
        </svg>

        <div className="lr-orbit" aria-hidden="true">
          <span className="lr-comet" />
        </div>

        {LOOP_STAGES.map((s, i) => (
          <span key={`node-${s.n}`} className={`lr-node s${i + 1}`} aria-hidden="true" />
        ))}

        {LOOP_STAGES.map((s, i) => (
          <span key={`label-${s.n}`} className={`lr-label s${i + 1}`} aria-hidden="true">
            {s.short}
          </span>
        ))}

        {/* The ring is a visual retelling of the thesis section further down the
            page, so the whole thing stays out of the accessibility tree. */}
        <div className="lr-core" aria-hidden="true">
          {LOOP_STAGES.map((s, i) => (
            <div key={s.n} className={`lr-card s${i + 1}`}>
              <span className="lr-step">
                {s.n} / {s.name}
              </span>
              <p className="lr-lead">{s.lead}</p>
              <p className="lr-critic">
                <span className="lr-tag">critic</span>
                {s.critic}
              </p>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
