import BlogShell from "@/components/blog/BlogShell";
import { POSTS } from "@/components/blog/posts";

export const metadata = {
  title: "Blog",
  description: "Benchmarks, research notes, and engineering write-ups from the Sagitra team.",
};

export default function Page() {
  return (
    <BlogShell>
      <div style={{ maxWidth: 880, margin: "0 auto", padding: "48px 32px 32px" }}>
        <div className="rule-label" style={{ marginBottom: 14, justifyContent: "flex-start" }}>
          <span>blog</span>
        </div>
        <h1 style={{ fontFamily: "var(--font-serif)", fontSize: "clamp(36px, 4vw, 56px)", lineHeight: 1.08, letterSpacing: "-0.02em", margin: "0 0 14px", color: "var(--ink)", fontWeight: 400 }}>
          Notes from <em style={{ fontStyle: "italic", color: "var(--ink-3)" }}>the bench.</em>
        </h1>
        <p style={{ color: "var(--ink-3)", fontSize: 16, lineHeight: 1.55, maxWidth: 600, margin: 0 }}>
          Benchmarks, research notes, and engineering write-ups from the Sagitra team.
        </p>
      </div>

      <div style={{ maxWidth: 880, margin: "0 auto", padding: "16px 32px 96px", display: "flex", flexDirection: "column", gap: 20 }}>
        {POSTS.map((post) => (
          <a
            key={post.slug}
            href={`/blog/${post.slug}`}
            style={{
              display: "block", textDecoration: "none", padding: "28px 30px",
              borderRadius: 12, border: "1px solid var(--rule)",
              background: "color-mix(in oklab, var(--bg-2) 60%, transparent)",
              boxShadow: "var(--shadow-1)",
            }}
          >
            <div style={{ display: "flex", alignItems: "center", gap: 12, marginBottom: 12 }}>
              <span style={{
                fontSize: 10, fontFamily: "var(--font-mono)", fontWeight: 700,
                letterSpacing: ".08em", textTransform: "uppercase", color: "var(--accent-3)",
                padding: "3px 8px", borderRadius: 5,
                background: "color-mix(in oklab, var(--accent-3) 12%, transparent)",
                border: "1px solid color-mix(in oklab, var(--accent-3) 25%, var(--rule))",
              }}>
                {post.tag}
              </span>
              <span style={{ fontSize: 12, color: "var(--ink-4)", fontFamily: "var(--font-mono)" }}>
                {post.dateLabel} · {post.readTime}
              </span>
            </div>
            <h2 style={{ fontFamily: "var(--font-serif)", fontSize: 26, lineHeight: 1.2, letterSpacing: "-0.01em", margin: "0 0 10px", color: "var(--ink)", fontWeight: 400 }}>
              {post.title}
            </h2>
            <p style={{ color: "var(--ink-3)", fontSize: 14, lineHeight: 1.6, margin: 0, maxWidth: 640 }}>
              {post.excerpt}
            </p>
            <span style={{ display: "inline-block", marginTop: 14, fontSize: 13, color: "var(--accent)", fontWeight: 600 }}>
              Read the post →
            </span>
          </a>
        ))}
      </div>
    </BlogShell>
  );
}
