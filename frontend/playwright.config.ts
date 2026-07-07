import { defineConfig, devices } from "@playwright/test";

const baseURL = process.env.E2E_BASE_URL || "https://localhost:7893";
const outputDir = process.env.E2E_OUTPUT_DIR || "/tmp/neura-e2e/playwright";
const chromiumExecutablePath = process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH;
const video =
  process.env.E2E_RECORD_VIDEO === "off"
    ? "off"
    : {
        mode: "on" as const,
        size: { width: 1440, height: 950 },
      };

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
    launchOptions: chromiumExecutablePath
      ? { executablePath: chromiumExecutablePath }
      : undefined,
    trace: "retain-on-failure",
    video,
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
