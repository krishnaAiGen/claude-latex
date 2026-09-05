export interface BlogPostMeta {
  slug: string;
  title: string;
  dateLabel: string;
  excerpt: string;
  readTime: string;
  tag: string;
}

export const POSTS: BlogPostMeta[] = [
  {
    slug: "benchmarking-sagitra",
    title: "Benchmarking Sagitra: What Happens When You Measure a Multi-Agent Reviewer Properly",
    dateLabel: "September 1, 2026",
    excerpt: "We ran Sagitra's multi-agent reviewer head-to-head against the field-standard single-agent baseline on 50 ICLR 2026 submissions: more review points, more consistent reviews, and a predicted paper score that closely tracks what conference reviewers actually give.",
    readTime: "7 min read",
    tag: "Benchmarks",
  },
  {
    slug: "counting-active-researchers",
    title: "How Many Researchers Are Actively Publishing? Counting Them with the OpenAlex API",
    dateLabel: "September 5, 2026",
    excerpt: "OpenAlex has 127 million author profiles, but no way to ask “who published in the last decade?” directly. With per-year counts, random sampling, and a little inclusion–exclusion, we counted the world's active researchers — and computer scientists — anyway.",
    readTime: "6 min read",
    tag: "Data",
  },
];
