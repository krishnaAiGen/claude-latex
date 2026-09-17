import type { Metadata } from "next";
import { IBM_Plex_Mono, Instrument_Sans, Playfair_Display } from "next/font/google";
import VisionLandingPage from "@/components/vision-landing/VisionLandingPage";

// Same editorial typography as the root loop landing, scoped to this route.
const playfair = Playfair_Display({
  variable: "--font-loop-serif",
  subsets: ["latin"],
  style: ["normal", "italic"],
  weight: ["400", "500", "600", "700"],
  display: "swap",
});

const instrumentSans = Instrument_Sans({
  variable: "--font-loop-sans",
  subsets: ["latin"],
  weight: ["400", "500", "600"],
  display: "swap",
});

const plexMono = IBM_Plex_Mono({
  variable: "--font-loop-mono",
  subsets: ["latin"],
  weight: ["400", "500"],
  display: "swap",
});

// Shared by link with investors and candidates, not advertised: noindex keeps
// it out of search results and off the sitemap's discoverable surface. This is
// not access control — anyone with the URL can read it.
export const metadata: Metadata = {
  title: "Sagitra · The autonomous research loop",
  description: "The full autonomous research loop: one prompt, agents that argue, and a verdict in days.",
  robots: { index: false, follow: false, nocache: true },
};

export default function Vision() {
  return (
    <div className={`${playfair.variable} ${instrumentSans.variable} ${plexMono.variable}`}>
      <VisionLandingPage />
    </div>
  );
}
