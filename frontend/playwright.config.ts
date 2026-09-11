import { defineConfig, devices } from "@playwright/test";

// Layer-4 E2E for editor mode. Runs against a live local stack — see e2e/README.md.
// Kept separate from Vitest (unit) via the `testDir`.
export default defineConfig({
  testDir: "./e2e",
  timeout: 60_000,
  expect: { timeout: 10_000 },
  fullyParallel: false, // collaboration specs open multiple contexts; keep ordering sane
  // All editor specs share ONE seeded project (E2E_PROJECT_URL) and reset it
  // at test start — parallel workers would delete each other's files mid-test.
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? "github" : "list",
  use: {
    baseURL: process.env.E2E_BASE_URL ?? "http://localhost:3000",
    trace: "on-first-retry",
    screenshot: "only-on-failure",
  },
  projects: [
    { name: "chromium", use: { ...devices["Desktop Chrome"] } },
  ],
});
