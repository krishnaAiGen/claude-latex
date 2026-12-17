"use client";

import { useRouter } from "next/navigation";
import DemoVideoModal from "@/components/landing/DemoVideoModal";

const PRODUCT_DEMO_SRC =
  "https://claude--latex.s3.us-east-1.amazonaws.com/marketing/sagitra_producthunt_main_vo_noPH.mp4";

// /product_demo: the narrated product walkthrough (Product Hunt cut), presented
// the same way as the standalone /demo page. Closing it goes to /login (the
// marketing page) since a cold-opened link has no in-app history to go back to.
export default function ProductDemoPage() {
  const router = useRouter();
  return <DemoVideoModal src={PRODUCT_DEMO_SRC} onClose={() => router.push("/login")} />;
}
