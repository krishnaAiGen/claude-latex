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
    excerpt: "We ran Sagitra's multi-agent reviewer head-to-head against the field-standard single-agent baseline on 50 ICLR 2026 submissions — and learned as much about the measurement as about the systems.",
    readTime: "7 min read",
    tag: "Benchmarks",
  },
];
