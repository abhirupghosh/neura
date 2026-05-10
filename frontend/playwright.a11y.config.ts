import { defineConfig, devices } from "@playwright/test";

const baseURL = process.env.A11Y_BASE_URL || "http://127.0.0.1:7891";
const outputDir = process.env.A11Y_OUTPUT_DIR || "/tmp/neura-e2e/a11y";

export default defineConfig({
  testDir: "./e2e",
  testMatch: /a11y\.spec\.ts/,
  timeout: 60_000,
  expect: {
    timeout: 10_000,
  },
  outputDir,
  webServer: {
    command:
      "BACKEND_URL=http://127.0.0.1:7892 NEXTAUTH_SECRET=dev-secret-for-testing bun run dev --hostname 127.0.0.1 --port 7891",
    url: baseURL,
    reuseExistingServer: !process.env.CI,
    timeout: 120_000,
  },
  use: {
    baseURL,
    trace: "retain-on-failure",
    video: "retain-on-failure",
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
