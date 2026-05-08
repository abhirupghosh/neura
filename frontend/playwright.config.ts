import { defineConfig, devices } from "@playwright/test";

const baseURL = process.env.E2E_BASE_URL || "https://localhost:7893";
const outputDir = process.env.E2E_OUTPUT_DIR || "/tmp/neura-e2e/playwright";

export default defineConfig({
  testDir: "./e2e",
  timeout: 150_000,
  expect: {
    timeout: 15_000,
  },
  outputDir,
  use: {
    baseURL,
    ignoreHTTPSErrors: true,
    trace: "retain-on-failure",
    video: {
      mode: "on",
      size: { width: 1440, height: 950 },
    },
    viewport: { width: 1440, height: 950 },
  },
  projects: [
    {
      name: "chromium",
      use: {
        ...devices["Desktop Chrome"],
        viewport: { width: 1440, height: 950 },
      },
    },
  ],
});
