import { POSTS } from "./posts";

const meta = POSTS.find((p) => p.slug === "counting-active-researchers")!;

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

function Code({ children }: { children: React.ReactNode }) {
  return (
    <code style={{ fontFamily: "var(--font-mono)", fontSize: "0.86em", color: "var(--ink)", background: "color-mix(in oklab, var(--bg-2) 70%, transparent)", border: "1px solid var(--rule)", borderRadius: 5, padding: "1px 5px" }}>
      {children}
    </code>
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
            <th style={{ ...cell, textAlign: "right", fontFamily: "var(--font-mono)", fontSize: 10.5, letterSpacing: ".06em", textTransform: "uppercase", color: "var(--ink-4)", fontWeight: 700 }}>{head[1]}</th>
            <th style={{ ...cell, textAlign: "right", fontFamily: "var(--font-mono)", fontSize: 10.5, letterSpacing: ".06em", textTransform: "uppercase", color: "var(--accent-3)", fontWeight: 700 }}>{head[2]}</th>
          </tr>
        </thead>
        <tbody>
          {rows.map(([label, all, cs], i) => (
            <tr key={i}>
              <td style={{ ...cell, textAlign: "left", color: "var(--ink-2)", borderBottom: i === rows.length - 1 ? "none" : cell.borderBottom }}>{label}</td>
              <td style={{ ...cell, textAlign: "right", color: "var(--ink-3)", fontFamily: "var(--font-mono)", borderBottom: i === rows.length - 1 ? "none" : cell.borderBottom }}>{all}</td>
              <td style={{ ...cell, textAlign: "right", color: "var(--ink)", fontWeight: 600, fontFamily: "var(--font-mono)", background: "color-mix(in oklab, var(--accent-3) 6%, transparent)", borderBottom: i === rows.length - 1 ? "none" : cell.borderBottom }}>{cs}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

// ─── Chart ────────────────────────────────────────────────────────────────────

interface FunnelRow {
  label: string;
  value: number; // millions
  display: string;
  detail: string;
}

function FunnelPanel({ title, color, rows }: { title: string; color: string; rows: FunnelRow[] }) {
  const max = Math.max(...rows.map((r) => r.value));
  return (
    <div style={{ flex: "1 1 300px", minWidth: 280 }}>
      <div style={{ display: "flex", alignItems: "center", gap: 7, marginBottom: 14 }}>
        <span aria-hidden style={{ width: 9, height: 9, borderRadius: 3, background: color, display: "inline-block" }} />
        <span style={{ fontFamily: "var(--font-mono)", fontSize: 10.5, letterSpacing: ".06em", textTransform: "uppercase", color: "var(--ink-4)", fontWeight: 700 }}>{title}</span>
      </div>
      <div style={{ display: "flex", flexDirection: "column", gap: 13 }}>
        {rows.map((r) => (
          <div key={r.label} title={r.detail}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: 12, marginBottom: 4 }}>
              <span style={{ fontSize: 12.5, color: "var(--ink-2)", lineHeight: 1.3 }}>{r.label}</span>
              <span style={{ fontFamily: "var(--font-mono)", fontSize: 12.5, color: "var(--ink)", fontWeight: 600, whiteSpace: "nowrap" }}>{r.display}</span>
            </div>
            <div style={{ height: 16, borderRadius: "0 4px 4px 0", background: "color-mix(in oklab, var(--rule) 45%, transparent)", overflow: "hidden" }}>
              <div style={{ width: `${(r.value / max) * 100}%`, height: "100%", borderRadius: "0 4px 4px 0", background: color, minWidth: 3 }} />
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

function ResearcherFunnelFigure() {
  return (
    <figure style={{ margin: "6px 0 22px", padding: "20px 22px 14px", borderRadius: 10, border: "1px solid var(--rule)", boxShadow: "var(--shadow-1)", background: "color-mix(in oklab, var(--bg-2) 55%, transparent)" }}>
      <div style={{ display: "flex", flexWrap: "wrap", gap: "26px 40px" }}>
        <FunnelPanel
          title="All research fields"
          color="var(--accent)"
          rows={[
            { label: "Author profiles, all time", value: 127.1, display: "127.1M", detail: "127,094,352 author profiles in OpenAlex (exact count)" },
            { label: "Published in the last 10 years", value: 72.3, display: "≈72.3M", detail: "Estimate 72.3M ± 0.7M (95% CI), from a 30,000-profile random sample" },
            { label: "More than 5 papers in those 10 years", value: 10.4, display: "≈10.4M", detail: "Estimate 10.4M ± 0.4M (95% CI), from a 30,000-profile random sample" },
          ]}
        />
        <FunnelPanel
          title="Computer science"
          color="var(--accent-2)"
          rows={[
            { label: "Author profiles, all time", value: 13.6, display: "13.6M", detail: "13,626,599 profiles with at least one CS research topic (exact count)" },
            { label: "Published in the last 10 years", value: 9.6, display: "≈9.6M", detail: "Estimate 9.55M ± 0.22M (95% CI), from the CS members of the sample" },
            { label: "More than 5 papers in those 10 years", value: 1.5, display: "≈1.5M", detail: "Estimate 1.49M ± 0.15M (95% CI), from the CS members of the sample" },
          ]}
        />
      </div>
      <figcaption style={{ marginTop: 16, paddingTop: 12, borderTop: "1px solid var(--rule)", fontSize: 12, color: "var(--ink-4)", lineHeight: 1.5 }}>
        From profiles to career researchers, in OpenAlex (September 2026). Bars are scaled within each panel; the two panels use different scales.
        &ldquo;≈&rdquo; values are estimates from a 30,000-profile random sample, with 95% confidence intervals of about ±1%.
      </figcaption>
    </figure>
  );
}

// ─── Post ─────────────────────────────────────────────────────────────────────

export default function CountingResearchersPost() {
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
        How many researchers are there in the world, actively publishing? It sounds like a question with a lookup-able
        answer. It isn&rsquo;t — but it is a question you can <em>measure</em>, and{" "}
        <Ext href="https://openalex.org">OpenAlex</Ext>, the open catalog of the world&rsquo;s scholarly literature, is the
        right instrument. Our answer: of the <B>127.1 million author profiles</B> in OpenAlex, roughly <B>72 million
        published at least once in the last ten years</B>, and about <B>10.4 million published more than five papers</B> in
        that window. In computer science specifically: <B>13.6 million profiles</B>, about <B>9.6 million</B> of them active
        in the last decade, and about <B>1.5 million</B> with more than five papers. This post is about how we got those
        numbers — because the API refuses to answer the question directly, and the workarounds are half the fun.
      </P>

      <ResearcherFunnelFigure />

      <H2>The instrument</H2>
      <P>
        OpenAlex indexes about 250 million scholarly works and disambiguates their authors into profiles, each with a works
        count, a topic classification, and per-year publication counts. Its REST API needs no key, and every filtered query
        returns an exact <Code>meta.count</Code> — so questions like &ldquo;how many authors have more than five papers,
        ever?&rdquo; cost a single request. That gave us the easy numbers immediately: 127,094,352 profiles in total,
        17.8 million with more than five lifetime papers.
      </P>

      <H2>Problem one: there is no time filter</H2>
      <P>
        Here&rsquo;s the catch. The <Code>/authors</Code> endpoint has <B>no filter for when someone published</B>. You can
        ask for authors by works count, institution, or topic — but not &ldquo;authors with a paper since 2016.&rdquo; (We
        confirmed this the honest way: send an invalid filter, and the API&rsquo;s error message helpfully lists every filter
        that exists.) So &ldquo;actively publishing in the last 10 years&rdquo; cannot be a single filtered count.
      </P>
      <P>
        What every author profile <em>does</em> carry is <Code>counts_by_year</Code> — publications per year, covering
        exactly the last decade. And the API supports seeded random sampling. So we drew <B>three independent random samples
        of 10,000 profiles each</B> (30,000 total), read each profile&rsquo;s per-year counts, and computed the fraction that
        published at all since 2016, and the fraction with more than five papers in that window. Scale those fractions by
        the exact population total and you have your estimate, with a proper 95% confidence interval — about ±1% here. The
        three seeds agreed within their intervals, which is the boring result you want.
      </P>

      <H2>Problem two: counting computer scientists</H2>
      <P>
        The second wall was stranger. OpenAlex&rsquo;s classic way to tag fields — concepts — turned out to be dead on the
        authors index: filtering authors by the Computer Science concept returns <B>zero</B>, even though the concept data
        still sits right there in each author&rsquo;s record. The modern replacement is topics: a taxonomy where the field
        &ldquo;Computer Science&rdquo; contains <B>302 specific research topics</B>, and authors <em>are</em> filterable by
        topic.
      </P>
      <P>
        New problem: a computer scientist is anyone with <em>any</em> of those 302 topics, but the API caps an OR filter at
        100 values. You can&rsquo;t ask for the union in one query — and summing four chunked queries would double-count
        every author active in more than one corner of CS. The way out is the oldest trick in combinatorics:{" "}
        <B>inclusion–exclusion</B>. Split the 302 topics into four chunks; the API lets you AND two OR-filters together, so
        every intersection of chunks is a legal query. Fifteen queries — four singles, six pairs, four triples, one
        quadruple — and the union comes out exactly: <B>13,626,599 computer science author profiles</B>. No sampling error
        at all.
      </P>
      <P>
        Better still, the two methods audit each other. In our 30,000-profile random sample, 10.67% ± 0.35% of authors had
        at least one CS topic — which scales to 13.56 million, landing within half a percent of the exact
        inclusion–exclusion count. When two independent routes to the same number agree that closely, you can start to
        trust both.
      </P>

      <H2>What the numbers say</H2>
      <DataTable
        head={["Researchers…", "All fields", "Computer science"]}
        rows={[
          ["Author profiles, all time (exact)", "127,094,352", "13,626,599"],
          ["More than 5 papers, all time (exact)", "17,820,235", "2,429,126"],
          ["Published in the last 10 years", "≈72.3M ± 0.7M", "≈9.6M ± 0.2M"],
          ["More than 5 papers in the last 10 years", "≈10.4M ± 0.4M", "≈1.5M ± 0.15M"],
          ["Share of profiles active in the last 10 years", "57%", "70%"],
        ]}
      />
      <P>
        Three things stand out. First, the long tail is enormous: <B>60% of all author profiles have exactly one lifetime
        paper</B> — clinicians on a single trial, students who published once, and disambiguation artifacts. &ldquo;72
        million active researchers&rdquo; is therefore a generous reading; the <B>~10.4 million with more than five papers
        in a decade</B> is a much better proxy for the world&rsquo;s career research workforce. Second, computer science
        skews active: 70% of CS profiles published in the last decade versus 57% across all fields — consistent with CS
        being a young, still-growing discipline. Third, by this yardstick roughly <B>one in seven career researchers is a
        computer scientist</B>.
      </P>

      <H2>Caveats, honestly stated</H2>
      <P>
        These are <B>author profiles, not people</B>. Name disambiguation splits some researchers across several profiles
        and occasionally merges namesakes, and the one-paper stubs inflate the totals — which is exactly why we report the
        more-than-five-papers cut alongside the headline. And &ldquo;computer scientist&rdquo; above means <em>any</em> of
        the author&rsquo;s research topics falls in CS, which includes the biologist with a few machine-learning papers.
        Requiring CS to be the author&rsquo;s <em>primary</em> topic cuts the estimates roughly in half: about 6.1 million
        profiles, 4.3 million active, and 560,000 with more than five papers in the decade. The truth about who
        &ldquo;counts&rdquo; as a computer scientist lives somewhere between those two definitions.
      </P>

      <H2>Reproduce it</H2>
      <P>
        Everything above took roughly 200 HTTP requests and a few minutes: four exact counts, thirty inclusion–exclusion
        queries, and 150 pages of sampling. No API key — just add your email to requests for the polite pool. The pattern
        generalizes to any field in the OpenAlex topic taxonomy: swap the 302 CS topics for another field&rsquo;s list and
        every step carries over unchanged.
      </P>

      <H2>References</H2>
      <ul style={{ margin: 0, paddingLeft: 20, display: "flex", flexDirection: "column", gap: 12 }}>
        <li style={{ color: "var(--ink-3)", fontSize: 13.5, lineHeight: 1.6 }}>
          Priem, J., Piwowar, H., &amp; Orr, R. (2022).{" "}
          <Ext href="https://arxiv.org/abs/2205.01833">OpenAlex: A fully-open index of scholarly works, authors, venues, institutions, and concepts</Ext>.{" "}
          <em>arXiv:2205.01833</em>. — The dataset behind every number in this post.
        </li>
        <li style={{ color: "var(--ink-3)", fontSize: 13.5, lineHeight: 1.6 }}>
          OpenAlex.{" "}
          <Ext href="https://docs.openalex.org">API documentation</Ext>. — Filters, sampling, and the topics taxonomy used here; all queries ran against the public API in September 2026.
        </li>
      </ul>
    </article>
  );
}
