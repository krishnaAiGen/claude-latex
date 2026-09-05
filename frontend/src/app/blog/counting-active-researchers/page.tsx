import BlogShell from "@/components/blog/BlogShell";
import CountingResearchersPost from "@/components/blog/CountingResearchersPost";
import { POSTS } from "@/components/blog/posts";

const post = POSTS.find((p) => p.slug === "counting-active-researchers")!;

export const metadata = {
  title: post.title,
  description: post.excerpt,
};

export default function Page() {
  return (
    <BlogShell>
      <CountingResearchersPost />
    </BlogShell>
  );
}
