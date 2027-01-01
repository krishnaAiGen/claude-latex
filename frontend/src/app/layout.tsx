import type { Metadata } from "next";
import { IBM_Plex_Mono, IBM_Plex_Sans, Instrument_Serif, Inter, JetBrains_Mono } from "next/font/google";
import "./globals.css";
import AuthGuard from "@/components/AuthGuard";
import GoogleAuthProvider from "@/components/GoogleAuthProvider";

const instrumentSerif = Instrument_Serif({
  variable: "--font-instrument-serif",
  subsets: ["latin"],
  style: ["normal", "italic"],
  weight: "400",
});

const inter = Inter({
  variable: "--font-inter",
  subsets: ["latin"],
  display: "swap",
});

const jetbrainsMono = JetBrains_Mono({
  variable: "--font-jetbrains-mono",
  subsets: ["latin"],
  display: "swap",
});

// Code mode's typeface pair. Loaded here rather than in the code route because
// next/font must be called at module scope in a server component; the variables
// cost nothing on pages that never reference them.
const ibmPlexSans = IBM_Plex_Sans({
  variable: "--font-plex-sans",
  subsets: ["latin"],
  weight: ["400", "500", "600"],
  display: "swap",
});

const ibmPlexMono = IBM_Plex_Mono({
  variable: "--font-plex-mono",
  subsets: ["latin"],
  weight: ["400", "500", "600"],
  display: "swap",
});

// Canonical site origin used to make Open Graph / Twitter image URLs absolute
// (crawlers require absolute URLs). Override per-environment with
// NEXT_PUBLIC_SITE_URL; defaults to the production domain.
const SITE_URL = process.env.NEXT_PUBLIC_SITE_URL || "https://sagitra.com";

const TITLE = "Sagitra, building the autonomous research loop for scientists";
const DESCRIPTION =
  "We're building the autonomous research loop for scientists. The first layer is live today, namely a research workspace with literature search, a LaTeX editor with real citations, and venue-benchmarked review.";

export const metadata: Metadata = {
  metadataBase: new URL(SITE_URL),
  title: {
    default: TITLE,
    template: "%s · Sagitra",
  },
  description: DESCRIPTION,
  applicationName: "Sagitra",
  // og:image and twitter:image are added automatically from
  // app/opengraph-image.tsx and app/twitter-image.tsx.
  openGraph: {
    type: "website",
    url: "/",
    siteName: "Sagitra",
    title: TITLE,
    description: DESCRIPTION,
  },
  twitter: {
    card: "summary_large_image",
    title: TITLE,
    description: DESCRIPTION,
  },
};

// Applied BEFORE first paint, in <head>, so the page never flashes light and
// then correct. It cannot be a React effect: effects run after hydration, which
// is exactly the window the flash lives in.
//
// Reads the same localStorage key the store reads, and falls back to the same
// default (light). Coding mode has its own setting, dark by default: see
// lib/codeTheme.ts. Previously every page carried its own copy of this line —
// and the dashboard and code mode carried none, so they rendered in whatever
// theme the last page happened to leave on the element.
const THEME_BOOTSTRAP = `(function(){try{
  var t = localStorage.getItem('theme');
  if (t === 'dark') t = 'obsidian';
  if (t !== 'obsidian' && t !== 'parchment' && t !== 'slate' && t !== 'dusk') t = 'light';
  document.documentElement.setAttribute('data-theme', t === 'light' ? '' : t);
  if (localStorage.getItem('code.theme') === 'light') document.documentElement.setAttribute('data-code-theme', 'light');
}catch(e){document.documentElement.setAttribute('data-theme','');}})();`;

export default function RootLayout({
  children,
  modal,
}: Readonly<{
  children: React.ReactNode;
  modal: React.ReactNode;
}>) {
  return (
    <html lang="en" className={`${instrumentSerif.variable} ${inter.variable} ${jetbrainsMono.variable} ${ibmPlexSans.variable} ${ibmPlexMono.variable} h-full`}>
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_BOOTSTRAP }} />
      </head>
      <body className="h-full overflow-hidden">
        <GoogleAuthProvider>
          <AuthGuard>
            {children}
            {modal}
          </AuthGuard>
        </GoogleAuthProvider>
      </body>
    </html>
  );
}
