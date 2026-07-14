import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";
import { fileURLToPath } from "node:url";

// Vitest is intentionally decoupled from the (heavily-modified) Next.js build —
// it runs the store/hooks as plain TS/React via esbuild + @vitejs/plugin-react,
// so nothing here depends on Next internals. jsdom gives hooks/components a DOM.
export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      "@": fileURLToPath(new URL("./src", import.meta.url)),
    },
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./vitest.setup.ts"],
    include: ["src/**/*.{test,spec}.{ts,tsx}"],
  },
});
