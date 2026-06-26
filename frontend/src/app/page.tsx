import { redirect } from "next/navigation";

// Server-side redirect so crawlers (e.g. X's Twitterbot, which doesn't run JS)
// follow the 3xx to /login and read its real, server-rendered content + OG tags.
// The prior client-side redirect returned an empty page, which suppressed link
// previews on X. The landing UI lives at /login (renders <LandingPage />).
export default function Home() {
  redirect("/login");
}
