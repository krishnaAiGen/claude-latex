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
];
