"use client";

export default function OldWay() {
  return (
    <section className="lhs-section">
      <div className="lhs-section-inner">
        <div className="problem-grid">
          <div data-reveal>
            <div className="lhs-kicker">
              <span className="pulse warn" />
              The status quo
            </div>
            <h2>
              Weeks of grinding.
              <br />
              <em>One rejection email</em> away from starting over.
            </h2>
            <p>
              Every researcher knows this loop. Hunt for papers across thirty tabs. Write sections paragraph by paragraph.
              Guess what reviewers will say. Submit. Wait. Get rejected on something a reviewer would have flagged in five minutes.
            </p>
          </div>
          <div className="problem-stack" data-reveal>
            <div className="timeline">
              <div className="tl-head">Paper lifecycle · the old way</div>
              <div className="tl-row">
                <span className="tl-step">01 Research</span>
                <span className="tl-name">Manual lit search across 6+ databases</span>
                <span className="tl-time">3–5 wks</span>
              </div>
              <div className="tl-row">
                <span className="tl-step">02 Writing</span>
                <span className="tl-name">Drafting, citation hunting, BibTeX wrangling</span>
                <span className="tl-time">4–6 wks</span>
              </div>
              <div className="tl-row">
                <span className="tl-step">03 Review</span>
                <span className="tl-name">Self-review (or hope reviewers are kind)</span>
                <span className="tl-time">2–3 wks</span>
              </div>
              <div className="tl-row now">
                <span className="tl-step">04 Submit</span>
                <span className="tl-name">…and wait 3–6 months for the verdict</span>
                <span className="tl-time">+ rejection</span>
              </div>
              <div className="before-after">
                <div className="ba-card bad">
                  <div className="ba-label">Time spent</div>
                  <div className="ba-num">12+ wks</div>
                </div>
                <div className="ba-card good">
                  <div className="ba-label">With Sagitra</div>
                  <div className="ba-num">~6 hrs</div>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}
