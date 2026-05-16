import { defineConfig } from "vitest/config";
import path from "node:path";

/**
 * Minimal Vitest harness for pure-helper unit tests.
 *
 * Brought up in Phase 6 of NEURA-500 to validate the Conversation feed
 * builder. Scope is intentionally narrow — pure TS modules under
 * `src/lib/` — so we don't take on a full React-component test runner
 * (jsdom + testing-library) until a phase needs it.
 *
 * - `happy-dom` is the environment (lighter than jsdom; fine for any
 *   future DOM-touching utility test even though Phase 6 doesn't need it).
 * - `@` path alias matches `tsconfig.json` so imports inside test files
 *   resolve identically to runtime imports.
 */
export default defineConfig({
  test: {
    environment: "happy-dom",
    include: ["src/**/*.test.ts", "src/**/*.test.tsx"],
    globals: false,
  },
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src"),
    },
  },
});
