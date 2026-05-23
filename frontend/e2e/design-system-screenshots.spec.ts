/**
 * Phase 6 screenshot capture — visual evidence that the new Code and
 * Shotgun tabs render in a real browser against a backend on this
 * branch. Runs alongside ``design-system-inspector-code-shotgun.spec.ts``
 * but writes named PNGs into the run dir so the PR comment can link to
 * them.
 */
import * as fs from "node:fs";
import { test } from "@playwright/test";

const BASE = process.env.E2E_BASE_URL ?? "http://localhost:7894";
const SHOT_DIR =
  process.env.E2E_SCREENSHOT_DIR ?? "/tmp/neura-e2e/screenshots";
const COMPONENT_SLUG = process.env.E2E_COMPONENT_SLUG ?? "button";

fs.mkdirSync(SHOT_DIR, { recursive: true });

async function ensureSignedIn(page: import("@playwright/test").Page) {
  const stamp = Date.now();
  const email = `phase6-shot-${stamp}@abhirupghosh.com`;
  const password = `Phase6Shot-${stamp}!`;
  await page.request.post(`${BASE}/api/auth/sign-up/email`, {
    headers: {
      "Content-Type": "application/json",
      "x-forwarded-host": "neura.abhirupghosh.com",
      "x-forwarded-proto": "https",
    },
    data: { email, password, name: `Phase 6 Shot ${stamp}` },
  });
}

test.describe("Phase 6 screenshots", () => {
  test.beforeEach(async ({ page }) => {
    await ensureSignedIn(page);
  });

  test("capture Code tab and Shotgun tab states", async ({ page }) => {
    // Inspector landing — the new tabs MUST be wired into the rail.
    await page.goto(`${BASE}/design-system/inspector/${COMPONENT_SLUG}`);
    await page.getByTestId("tab-prose").waitFor({
      state: "visible",
      timeout: 20_000,
    });
    await page.screenshot({
      path: `${SHOT_DIR}/01-inspector-loaded.png`,
      fullPage: false,
    });

    // Code tab — open, take a shot of the editor (filled or empty).
    await page.getByTestId("tab-code").click();
    // Wait for one of: viewer, empty, or error to surface.
    await Promise.race([
      page.getByTestId("inspector-tab-code").waitFor({
        state: "visible",
        timeout: 15_000,
      }).catch(() => null),
      page.getByTestId("code-empty").waitFor({
        state: "visible",
        timeout: 15_000,
      }).catch(() => null),
    ]);
    await page.screenshot({
      path: `${SHOT_DIR}/02-code-tab.png`,
      fullPage: false,
    });

    // Try to enter edit mode if available.
    const editToggle = page.getByTestId("code-edit-toggle");
    const emptyAdd = page.getByTestId("code-empty-add");
    if (await emptyAdd.isVisible().catch(() => false)) {
      await emptyAdd.click();
    } else if (await editToggle.isVisible().catch(() => false)) {
      await editToggle.click();
    }
    if (await page.getByTestId("code-editor").isVisible().catch(() => false)) {
      await page.screenshot({
        path: `${SHOT_DIR}/03-code-editor-open.png`,
        fullPage: false,
      });
    }

    // Shotgun tab.
    await page.goto(`${BASE}/design-system/inspector/${COMPONENT_SLUG}?tab=shotgun`);
    await page.getByTestId("tab-shotgun").click();
    await Promise.race([
      page.getByTestId("shotgun-tab").waitFor({
        state: "visible",
        timeout: 15_000,
      }).catch(() => null),
      page.getByTestId("shotgun-empty").waitFor({
        state: "visible",
        timeout: 15_000,
      }).catch(() => null),
    ]);
    await page.screenshot({
      path: `${SHOT_DIR}/04-shotgun-tab.png`,
      fullPage: false,
    });

    // Open launch dialog for the screenshot — clicking either empty or
    // toolbar trigger surfaces the same modal.
    const emptyLaunch = page.getByTestId("shotgun-empty-launch");
    const launchTrigger = page.getByTestId("shotgun-launch-trigger");
    if (await emptyLaunch.isVisible().catch(() => false)) {
      await emptyLaunch.click();
    } else if (await launchTrigger.isVisible().catch(() => false)) {
      await launchTrigger.click();
    }
    if (await page.getByTestId("shotgun-launch-dialog").isVisible().catch(() => false)) {
      await page.screenshot({
        path: `${SHOT_DIR}/05-shotgun-launch-dialog.png`,
        fullPage: false,
      });
    }
  });
});
