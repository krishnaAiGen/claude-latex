"use client";

import { useRouter } from "next/navigation";
import DemoVideoModal from "@/components/landing/DemoVideoModal";

// Standalone /demo route: rendered when the URL is opened cold (shared link,
// refresh, bookmark). The modal carries its own dark backdrop so the video is
// presented identically to the intercepted modal — closing it sends the user
// to /login (the marketing page) since there's no in-app history to go back to.
export default function StandaloneDemoPage() {
  const router = useRouter();
  return <DemoVideoModal onClose={() => router.push("/login")} />;
}
