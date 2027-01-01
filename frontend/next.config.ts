import type { NextConfig } from "next";
import { withSentryConfig } from "@sentry/nextjs";

// The local edition (see /local) has no accounts, sales or marketing pages.
const LOCAL_MODE = process.env.NEXT_PUBLIC_LOCAL_MODE === "true";
const HOSTED_ONLY = [
  "/", "/login", "/scripta", "/pricing", "/billing", "/founder", "/demo", "/product_demo", "/invite",
  "/blog/:path*", "/workshop/:path*", "/papers/:path*",
];

const nextConfig: NextConfig = {
  async redirects() {
    return LOCAL_MODE
      ? HOSTED_ONLY.map((source) => ({ source, destination: "/dashboard", permanent: false }))
      : [];
  },
  output: "standalone",
  turbopack: {},
  webpack: (config) => {
    config.resolve.alias.canvas = false;
    return config;
  },
};

export default LOCAL_MODE ? nextConfig : withSentryConfig(nextConfig, {
  org: process.env.SENTRY_ORG,
  project: process.env.SENTRY_PROJECT,
  authToken: process.env.SENTRY_AUTH_TOKEN,
  silent: !process.env.CI,
  widenClientFileUpload: true,
});
