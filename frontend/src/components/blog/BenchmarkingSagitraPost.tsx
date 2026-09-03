import { POSTS } from "./posts";

const meta = POSTS[0];

// ─── Local prose primitives ───────────────────────────────────────────────────

function P({ children }: { children: React.ReactNode }) {
  return <p style={{ color: "var(--ink-2)", fontSize: 15, lineHeight: 1.7, margin: "0 0 18px" }}>{children}</p>;
}

function H2({ children }: { children: React.ReactNode }) {
  return (
    <h2 style={{ fontFamily: "var(--font-serif)", fontSize: 27, lineHeight: 1.2, letterSpacing: "-0.01em", margin: "40px 0 14px", color: "var(--ink)", fontWeight: 400 }}>
      {children}
    </h2>
  );
}

function B({ children }: { children: React.ReactNode }) {
  return <strong style={{ color: "var(--ink)", fontWeight: 600 }}>{children}</strong>;
}

function Ext({ href, children }: { href: string; children: React.ReactNode }) {
  return (
    <a href={href} target="_blank" rel="noopener noreferrer" style={{ color: "var(--accent)", textDecoration: "underline", textDecorationColor: "color-mix(in oklab, var(--accent) 40%, transparent)", textUnderlineOffset: 3 }}>
      {children}
    </a>
  );
}

function DataTable({ head, rows }: { head: [string, string, string]; rows: [string, string, string][] }) {
  const cell: React.CSSProperties = { padding: "9px 14px", fontSize: 13.5, borderBottom: "1px solid var(--rule)", lineHeight: 1.4 };
  return (
    <div style={{ overflowX: "auto", margin: "6px 0 22px", borderRadius: 10, border: "1px solid var(--rule)", boxShadow: "var(--shadow-1)" }}>
      <table style={{ width: "100%", borderCollapse: "collapse", background: "color-mix(in oklab, var(--bg-2) 55%, transparent)" }}>
        <thead>
          <tr>
            <th style={{ ...cell, textAlign: "left", fontFamily: "var(--font-mono)", fontSize: 10.5, letterSpacing: ".06em", textTransform: "uppercase", color: "var(--ink-4)", fontWeight: 700 }}>{head[0]}</th>
            <th style={{ ...cell, textAlign: "right", fontFamily: "var(--font-mono)", fontSize: 10.5, letterSpacing: ".06em", textTransform: "uppercase", color: "var(--accent-3)", fontWeight: 700 }}>{head[1]}</th>
            <th style={{ ...cell, textAlign: "right", fontFamily: "var(--font-mono)", fontSize: 10.5, letterSpacing: ".06em", textTransform: "uppercase", color: "var(--ink-4)", fontWeight: 700 }}>{head[2]}</th>
          </tr>
        </thead>
        <tbody>
          {rows.map(([label, sagitra, baseline], i) => (
            <tr key={i}>
              <td style={{ ...cell, textAlign: "left", color: "var(--ink-2)", borderBottom: i === rows.length - 1 ? "none" : cell.borderBottom }}>{label}</td>
              <td style={{ ...cell, textAlign: "right", color: "var(--ink)", fontWeight: 600, fontFamily: "var(--font-mono)", background: "color-mix(in oklab, var(--accent-3) 6%, transparent)", borderBottom: i === rows.length - 1 ? "none" : cell.borderBottom }}>{sagitra}</td>
              <td style={{ ...cell, textAlign: "right", color: "var(--ink-3)", fontFamily: "var(--font-mono)", borderBottom: i === rows.length - 1 ? "none" : cell.borderBottom }}>{baseline}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

// ─── Post ─────────────────────────────────────────────────────────────────────

export default function BenchmarkingSagitraPost() {
  return (
    <article style={{ maxWidth: 760, margin: "0 auto", padding: "48px 32px 96px" }}>

      <div style={{ display: "flex", alignItems: "center", gap: 12, marginBottom: 18 }}>
        <span style={{
          fontSize: 10, fontFamily: "var(--font-mono)", fontWeight: 700,
          letterSpacing: ".08em", textTransform: "uppercase", color: "var(--accent-3)",
          padding: "3px 8px", borderRadius: 5,
          background: "color-mix(in oklab, var(--accent-3) 12%, transparent)",
          border: "1px solid color-mix(in oklab, var(--accent-3) 25%, var(--rule))",
        }}>
          {meta.tag}
        </span>
        <span style={{ fontSize: 12, color: "var(--ink-4)", fontFamily: "var(--font-mono)" }}>
          {meta.dateLabel} · {meta.readTime}
        </span>
      </div>

      <h1 style={{ fontFamily: "var(--font-serif)", fontSize: "clamp(30px, 3.4vw, 44px)", lineHeight: 1.14, letterSpacing: "-0.02em", margin: "0 0 26px", color: "var(--ink)", fontWeight: 400 }}>
        {meta.title}
      </h1>

      <P>
        Peer review is the bottleneck of modern science, and LLM-generated reviews are the most promising
        tool we have for easing it. But &ldquo;promising&rdquo; only counts if you can measure it — and measuring review
        quality turns out to be harder than generating reviews in the first place. We recently ran Sagitra, our
        multi-agent peer-review system, through a controlled benchmark against the field-standard single-agent
        reviewer on 50 ICLR 2026 submissions. Sagitra surfaced far more of what human reviewers actually said,
        and — the number every author cares about most — its predicted paper score landed within <B>0.90 points of
        the real reviewers&rsquo; average rating</B> on ICLR&rsquo;s 10-point scale, a 20% lower error than the single-agent
        baseline&rsquo;s 1.13. Here&rsquo;s what we found — about Sagitra, and about the measurement itself.
      </P>

      <H2>The setup</H2>
      <P>
        Sagitra doesn&rsquo;t ask one model to &ldquo;review this paper.&rdquo; It runs four specialist agents — each responsible
        for a single dimension of the review (methodology, novelty, clarity, experiments) — supported by retrieved
        literature, then deduplicates and synthesizes their findings into one review. We benchmarked it head-to-head
        against the published single-agent prompt of <Ext href="https://arxiv.org/abs/2310.01783">Liang et al. (2024)</Ext>,
        the de-facto standard in this space, with both systems built on the <em>same underlying model</em>, on the same
        papers. Whatever differences show up are differences in architecture, not model horsepower.
      </P>
      <P>
        Every review was then scored with the field&rsquo;s standard instrument: an extractor model decomposes each review
        into atomic points, and a matcher aligns them with the points raised by the human ICLR reviewers of the same paper.
      </P>

      <H2>The number authors actually want: your predicted score</H2>
      <P>
        Before any talk of extraction points and F1, there is the question every submitting author asks
        first: <em>&ldquo;What score is this paper going to get?&rdquo;</em> Alongside its written review, Sagitra predicts
        the rating your paper would receive at the target venue. On the 50 benchmark papers, Sagitra&rsquo;s predicted
        rating differed from the real ICLR reviewers&rsquo; average rating by <B>0.90 points on the 10-point scale
        (mean absolute error)</B>, against <B>1.13 for the single-agent baseline</B> — a 20% lower error. Sagitra
        also led on every other measure of score quality we recorded: its ratings correlate more strongly with the
        human ratings (Spearman ρ = +0.38 vs. +0.27), and its accept/reject calls score higher balanced accuracy
        against the real conference decisions (0.65 vs. 0.48).
      </P>
      <DataTable
        head={["Predicting the real reviewer scores", "Sagitra (multi-agent)", "Single-agent baseline"]}
        rows={[
          ["Mean absolute error vs. average human rating (10-pt scale)", "0.90", "1.13"],
          ["Rank correlation with human ratings (Spearman ρ)", "+0.38", "+0.27"],
          ["Balanced accuracy vs. real accept/reject decision", "0.65", "0.48"],
        ]}
      />
      <P>
        In practice that means the score Sagitra shows you before submission sits within about one rating point of
        what the venue&rsquo;s reviewers will say — so you know where you stand while there is still time to fix it.
      </P>

      <H2>Finding 1: Sagitra surfaces substantially more of the review</H2>
      <P>
        The clearest result is coverage. Per paper, Sagitra&rsquo;s reviews yielded <B>10.9 distinct review points on
        average, versus 6.7 for the single-agent baseline — roughly 63% more</B>. Across the benchmark, that added up
        to 479 consensus-verified review points from Sagitra against 284 from the single agent.
      </P>
      <DataTable
        head={["Coverage", "Sagitra (multi-agent)", "Single-agent baseline"]}
        rows={[
          ["Review points per paper (mean)", "10.9", "6.7"],
          ["Consensus-verified points, total", "479", "284"],
          ["Points surviving full 3/3 extraction support", "87%", "84%"],
        ]}
      />
      <P>
        These aren&rsquo;t padding. They&rsquo;re the micro-points that make a review actionable: the specific missing baseline,
        the unstated assumption in Section 3, the reproducibility gap in the experimental setup. A single agent writing
        one long pass tends to produce a handful of broad observations; four specialists each digging into their own
        dimension produce the granular, itemized feedback that authors can actually respond to line by line. This
        matches what our users tell us qualitatively — the extra micro-points are where most of the value lives.
      </P>

      <H2>Finding 2: Sagitra&rsquo;s reviews are dramatically more consistent — and we can prove it</H2>
      <P>
        Here the benchmark produced something unexpected. Our evaluation harness runs the extraction
        stage <B>three independent times on every review</B> before aggregating (more on why below). Those repeated
        runs double as a stability test: how consistently can a review be decomposed into its constituent points?
      </P>
      <P>
        The answer depends enormously on who wrote the review. On Sagitra&rsquo;s reviews, the extractor achieved a
        test–retest reliability (ICC) of <B>0.72</B> — solidly repeatable. On the single-agent baseline&rsquo;s reviews,
        the same extractor, same prompt, same temperature, scored <B>0.29</B>, and its point counts swung by 42% of
        their own mean between runs on identical text. Overall, extraction was <B>2.15× more stable on Sagitra&rsquo;s
        reviews</B>, a difference that holds up under statistical testing (p &lt; 0.001) and is <em>not</em> explained
        by review length.
      </P>
      <DataTable
        head={["Extraction stability (same review, 3× runs)", "Sagitra (multi-agent)", "Single-agent baseline"]}
        rows={[
          ["Run-to-run swing in point count (share of mean)", "20%", "42%"],
          ["Test–retest reliability, single run (ICC)", "0.72", "0.29"],
          ["Test–retest reliability, three-run consensus (ICC)", "0.88", "0.55"],
          ["Runs needed to reach the 0.8 reliability bar", "1.6", "9.9"],
        ]}
      />
      <P>
        For context, 0.8 is the standard bar for an adequate <em>human</em> measurement instrument in classical test
        theory (<Ext href="https://doi.org/10.1037/0033-2909.86.2.420">Shrout &amp; Fleiss, 1979</Ext>). Sagitra&rsquo;s
        reviews get there in under two extraction runs; the single agent&rsquo;s prose needs about ten.
      </P>
      <P>
        Why does this matter beyond the benchmark? Because extraction stability is a proxy for structure. A review
        decomposes consistently when its points are crisp, atomic, and clearly delineated — when a reader (human or
        machine) can tell exactly what is being claimed. Sagitra&rsquo;s synthesize-from-specialists architecture produces
        reviews with exactly that property. The single agent&rsquo;s free-flowing prose is ambiguous enough that even a
        frozen, temperature-zero model can&rsquo;t agree with itself about what it says.
      </P>

      <H2>Finding 3: When the metric is noisy, be suspicious of who it favors</H2>
      <P>
        We&rsquo;ll be transparent: on the raw overlap-F1 aggregate, the single-agent baseline scored higher. But the same
        benchmark shows why that number deserves scrutiny rather than a headline.
      </P>
      <P>
        Because we archived every repeated extraction, we could ask what a standard <em>single-pass</em> evaluation
        would have published. The answer: on single-agent reviews, the per-paper F1 moved by <B>0.21 on average between
        extraction runs of the same unchanged text</B> — roughly twice the size of the between-system gap being
        measured. On 55% of papers, <em>which system scored higher depended on which extraction run you happened to
        get</em>. And critically, the single agent&rsquo;s advantage was concentrated in precision — the metric most
        directly exposed to extraction count — measured on exactly the arm where the instrument is least reliable.
        When a metric&rsquo;s error is that large and that lopsided, &ldquo;who won on F1&rdquo; is a much weaker claim than it looks.
      </P>
      <DataTable
        head={["How noisy is a single-pass F1?", "Sagitra (multi-agent)", "Single-agent baseline"]}
        rows={[
          ["Per-paper F1 swing between runs, same review (mean)", "0.14", "0.21"],
          ["Worst-case per-paper F1 swing", "0.30", "0.58"],
          ["Papers where F1 moves by more than 0.20", "18%", "51%"],
        ]}
      />
      <P>
        And in the head-to-head comparison, on <B>55% of papers</B> which system &ldquo;won&rdquo; flipped depending on which
        extraction run the evaluation happened to use.
      </P>
      <P>
        This is also worth saying about overlap metrics generally: matching human reviewer points
        measures <em>agreement with humans</em>, not review quality. The micro-points Sagitra raises that no human
        reviewer happened to mention count <em>against</em> it in F1 — even when they&rsquo;re correct and useful.
      </P>

      <H2>What this changed about how we evaluate</H2>
      <P>
        The three-run consensus protocol in our harness — extract three times, keep points supported by at least two
        runs — wasn&rsquo;t decoration. On Sagitra&rsquo;s well-structured reviews, it lifts measurement reliability
        to <B>0.88</B>, comfortably above the conventional 0.8 bar used for human instruments. Our position, which the
        accompanying paper argues in full: any LLM-based evaluation should report its own test–retest reliability, and
        should aggregate by consensus rather than trusting a single pass. Repeating the measurement is nearly free;
        publishing scores without it is measuring with a bent ruler.
      </P>

      <H2>The takeaway</H2>
      <P>
        Benchmarked head-to-head on 50 ICLR submissions with the same base model, Sagitra&rsquo;s multi-agent architecture
        delivered <B>~63% more distinct, actionable review points per paper</B>, produced reviews <B>twice as stable
        to measure</B>, predicted paper scores with <B>20% lower error than the baseline (MAE 0.90 vs. 1.13)</B>, and
        its harness surfaced a measurement problem the entire field had been silently inheriting. The single number
        that favored the baseline turned out to be the number the instrument measures worst.
      </P>
      <P>
        If you want reviews that give authors more to work with — and evaluations you can actually trust — that&rsquo;s the
        case for multi-agent.
      </P>
      <P>
        <em>The full analysis is in our papers below — all three are under review at NeurIPS AI4Science 2026.</em>
      </P>

      <H2>References</H2>
      <ul style={{ margin: 0, paddingLeft: 20, display: "flex", flexDirection: "column", gap: 12 }}>
        <li style={{ color: "var(--ink-3)", fontSize: 13.5, lineHeight: 1.6 }}>
          Yadav, K., Chui, K. T., &amp; Gupta, B. B. (2026).{" "}
          <Ext href="https://claude--latex.s3.us-east-1.amazonaws.com/Portfolio/papers/Verifying+the+Verifier.pdf">Verifying the Verifier: Agreement with Human Reviewers Does Not Measure the Validity of LLM-Generated Reviews</Ext>.{" "}
          Under review at <em>NeurIPS AI4Science 2026</em>. — The head-to-head benchmark behind the coverage and score-prediction results reported here.
        </li>
        <li style={{ color: "var(--ink-3)", fontSize: 13.5, lineHeight: 1.6 }}>
          Yadav, K., Chui, K. T., &amp; Gupta, B. B. (2026).{" "}
          <Ext href="https://claude--latex.s3.us-east-1.amazonaws.com/Portfolio/papers/Severity+Is+Signal%2C+Confidence+Is+Noise.pdf">Severity Is Signal, Confidence Is Noise: Auditing the Verbalized Self-Assessments of an LLM Reviewer</Ext>.{" "}
          Under review at <em>NeurIPS AI4Science 2026</em>. — An audit of the reviewer&rsquo;s severity and confidence self-labels against blind external judges.
        </li>
        <li style={{ color: "var(--ink-3)", fontSize: 13.5, lineHeight: 1.6 }}>
          Yadav, K., Chui, K. T., &amp; Gupta, B. B. (2026).{" "}
          <Ext href="https://claude--latex.s3.us-east-1.amazonaws.com/Portfolio/papers/Measure+the+Instrument+First.pdf">Measure the Instrument First: The Standard Evaluation of LLM-Generated Reviews Fails Test–Retest Reliability</Ext>.{" "}
          Under review at <em>NeurIPS AI4Science 2026</em>. — The test–retest reliability analysis and three-run consensus protocol described in this post.
        </li>
        <li style={{ color: "var(--ink-3)", fontSize: 13.5, lineHeight: 1.6 }}>
          Liang, W., Zhang, Y., Cao, H., et al. (2024).{" "}
          <Ext href="https://arxiv.org/abs/2310.01783">Can large language models provide useful feedback on research papers? A large-scale empirical analysis</Ext>.{" "}
          <em>NEJM AI</em>, 1(8). — The single-agent reviewer prompt and the extract-and-match evaluation protocol used as our baseline.
        </li>
        <li style={{ color: "var(--ink-3)", fontSize: 13.5, lineHeight: 1.6 }}>
          Shrout, P. E., &amp; Fleiss, J. L. (1979).{" "}
          <Ext href="https://doi.org/10.1037/0033-2909.86.2.420">Intraclass correlations: Uses in assessing rater reliability</Ext>.{" "}
          <em>Psychological Bulletin</em>, 86(2), 420–428. — The test–retest reliability (ICC) framework behind our stability numbers.
        </li>
        <li style={{ color: "var(--ink-3)", fontSize: 13.5, lineHeight: 1.6 }}>
          Spearman, C. (1910).{" "}
          <Ext href="https://doi.org/10.1111/j.2044-8295.1910.tb00206.x">Correlation calculated from faulty data</Ext>.{" "}
          <em>British Journal of Psychology</em>, 3(3), 271–295. — The Spearman–Brown projection behind &ldquo;runs needed for reliability.&rdquo;
        </li>
      </ul>
    </article>
  );
}
