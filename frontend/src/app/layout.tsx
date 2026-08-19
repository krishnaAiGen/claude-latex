import type { Metadata } from "next";
import { Instrument_Serif, Inter, JetBrains_Mono } from "next/font/google";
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

export default function RootLayout({
  children,
  modal,
}: Readonly<{
  children: React.ReactNode;
  modal: React.ReactNode;
}>) {
  return (
    <html lang="en" className={`${instrumentSerif.variable} ${inter.variable} ${jetbrainsMono.variable} h-full`}>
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
