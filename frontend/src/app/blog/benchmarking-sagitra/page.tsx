import BlogShell from "@/components/blog/BlogShell";
import BenchmarkingSagitraPost from "@/components/blog/BenchmarkingSagitraPost";
import { POSTS } from "@/components/blog/posts";

const post = POSTS[0];

export const metadata = {
  title: post.title,
  description: post.excerpt,
};

export default function Page() {
  return (
    <BlogShell>
      <BenchmarkingSagitraPost />
    </BlogShell>
  );
}
