import { defineConfig, devices } from "@playwright/test";

/**
 * Mobile E2E harness (NEURA-503, Phase 1 of the mobile-friendly initiative).
 *
 * Runs the specs under `frontend/e2e/mobile/` across five real-world device
 * presets — three phones and two tablets — using Playwright's built-in device
 * emulation. Each project sets its own viewport, DPR, user agent, and touch
 * behavior, so specs should NOT call `page.setViewportSize` (that's the
 * Phase 0 / desktop pattern).
 *
 * Companion configs:
 *   - `playwright.config.ts`      — desktop chromium (1440x950)
 *   - `playwright.a11y.config.ts` — axe gates against local dev server
 *
 * Local: `cd frontend && bun run e2e:mobile`
 * Single device: `bun run e2e:mobile --project="iPhone 14"`
 *
 * Evidence: MP4 video per test lands in `outputDir` (default `/tmp/neura-e2e/mobile/`),
 * one per attempt. Screenshots are captured only on failure to keep green runs lean.
 */

// Two run modes:
//
//   1. CI / unauthed: no E2E_BASE_URL set. Playwright spins up a local
//      `bun run dev` over plain HTTP at 127.0.0.1:7894 against an unreachable
//      backend; only the unauthed assertions in `foundation.spec.ts` run.
//      Set up to mirror `playwright.a11y.config.ts`.
//   2. Local against prod: agent followed the runbook to launch the HTTPS
//      frontend at https://localhost:7893 pointed at production neura-auth /
//      neura-api, exported `E2E_BASE_URL=https://localhost:7893` and
//      `E2E_AUTH_AVAILABLE=1`, then runs `bun run e2e:mobile`. The webServer
//      block is skipped because the URL is already live.
const CI_PORT = 7894;
const CI_BASE_URL = `http://127.0.0.1:${CI_PORT}`;
const baseURL = process.env.E2E_BASE_URL || CI_BASE_URL;
const outputDir = process.env.E2E_MOBILE_OUTPUT_DIR || "/tmp/neura-e2e/mobile";
const shouldSpinDevServer = !process.env.E2E_BASE_URL;

// All five presets below already ship `isMobile: true` and `hasTouch: true`
// in the current `@playwright/test` package — no need to spread overrides on.
// If we ever pin to an older version that drops touch from iPad presets,
// re-introduce a `withTouch` helper that sets `hasTouch: true, isMobile: true`.

export default defineConfig({
  testDir: "./e2e/mobile",
  testMatch: /.*\.spec\.ts/,
  timeout: 180_000,
  expect: {
    timeout: 20_000,
  },
  outputDir,
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["list"], ["github"]] : "list",
  webServer: shouldSpinDevServer
    ? {
        command: `BACKEND_URL=http://127.0.0.1:7892 NEXTAUTH_SECRET=dev-secret-for-testing bun run dev --hostname 127.0.0.1 --port ${CI_PORT}`,
        url: CI_BASE_URL,
        reuseExistingServer: !process.env.CI,
        timeout: 120_000,
      }
    : undefined,
  use: {
    baseURL,
    ignoreHTTPSErrors: true,
    trace: "retain-on-failure",
    video: "on",
    screenshot: "only-on-failure",
    actionTimeout: 20_000,
    navigationTimeout: 60_000,
  },
  // All five projects pin to Chromium so CI only has to provision one browser
  // engine (`bunx playwright install --with-deps chromium`). We keep the
  // device-preset viewport, DPR, touch flags, and user agent. The Pixel 7
  // preset is already Chromium-native; iPhone / iPad presets get overridden
  // from WebKit to Chromium. If we ever need true WebKit-engine assertions
  // (Safari-only CSS bugs etc.), introduce a separate `playwright.mobile.webkit.config.ts`.
  projects: [
    {
      name: "iPhone SE",
      use: { ...devices["iPhone SE"], defaultBrowserType: "chromium", browserName: "chromium" },
    },
    {
      name: "iPhone 14",
      use: { ...devices["iPhone 14"], defaultBrowserType: "chromium", browserName: "chromium" },
    },
    {
      name: "Pixel 7",
      use: { ...devices["Pixel 7"] },
    },
    {
      name: "iPad Mini",
      use: { ...devices["iPad Mini"], defaultBrowserType: "chromium", browserName: "chromium" },
    },
    {
      name: "iPad Pro 11",
      use: { ...devices["iPad Pro 11"], defaultBrowserType: "chromium", browserName: "chromium" },
    },
  ],
});
