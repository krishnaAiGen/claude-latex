import type { Metadata } from "next";
import LandingPage from "@/components/landing/LandingPage";

// Scripta — the workspace layer (research · writing · review), reached from
// the "Try Scripta" CTAs on the loop landing at /. Renders the same workspace
// landing as /login; this is the canonical marketing URL for the product,
// /login stays as the auth entry point AuthGuard redirects to.
export const metadata: Metadata = {
  title: "Scripta, the AI research workspace",
  description:
    "Scripta is Sagitra's AI research workspace: literature search across millions of papers, a collaborative LaTeX editor with real citations, and venue-calibrated review. Free for your first paper.",
  alternates: { canonical: "/scripta" },
};

export default function ScriptaPage() {
  return <LandingPage />;
}
