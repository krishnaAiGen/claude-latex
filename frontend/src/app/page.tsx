import { IBM_Plex_Mono, Instrument_Sans, Playfair_Display } from "next/font/google";
import LoopLandingPage from "@/components/loop-landing/LoopLandingPage";

// The loop landing has its own editorial typography, separate from the app's
// Inter/Instrument-Serif stack. next/font scopes these to this route via the
// variable classNames below — no other page pays for them.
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

// sagitra.com — the autonomous research loop. The workspace product (Scripta)
// lives at /scripta; this page's CTAs point there. Metadata comes from the
// root layout, whose defaults already describe the loop.
export default function Home() {
  return (
    <div className={`${playfair.variable} ${instrumentSans.variable} ${plexMono.variable}`}>
      <LoopLandingPage />
    </div>
  );
}
