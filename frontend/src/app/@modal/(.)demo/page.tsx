"use client";

import { useRouter } from "next/navigation";
import DemoVideoModal from "@/components/landing/DemoVideoModal";

// Intercepted route: fires when the user soft-navigates to /demo (e.g. clicks
// the CTA on the landing page). Overlays the existing /login page with the
// demo video modal. router.back() closes the modal and returns to whatever
// route was rendered underneath.
export default function InterceptedDemoModal() {
  const router = useRouter();
  return <DemoVideoModal onClose={() => router.back()} />;
}
