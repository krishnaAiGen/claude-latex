import type { NextConfig } from "next";
import { withSentryConfig } from "@sentry/nextjs";

const nextConfig: NextConfig = {
  output: "standalone",
  turbopack: {},
  // Real HTTP redirect for the homepage, emitted before rendering. A page-level
  // redirect() returns a 200 with a client-side RSC redirect that JS-less crawlers
  // (X's Twitterbot) can't follow, so they saw an empty/not-found shell and built
  // no link card. A config redirect issues a 307 with a Location header that
  // crawlers follow to /login (server-rendered landing with the OG/Twitter tags).
  // Temporary (permanent: false) so it isn't hard-cached if / later becomes the landing.
  async redirects() {
    return [
      { source: "/", destination: "/login", permanent: false },
    ];
  },
  webpack: (config) => {
    config.resolve.alias.canvas = false;
    return config;
  },
};

export default withSentryConfig(nextConfig, {
  org: process.env.SENTRY_ORG,
  project: process.env.SENTRY_PROJECT,
  authToken: process.env.SENTRY_AUTH_TOKEN,
  silent: !process.env.CI,
  widenClientFileUpload: true,
});
