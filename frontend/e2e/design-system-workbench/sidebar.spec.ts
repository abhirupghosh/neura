/**
 * Sidebar shell E2E (NEURA-549 / project 029 nav strip).
 *
 * Asserts:
 *   1. At 1280×720 the left rail profile footer is fully visible (no clip).
 *   2. Deployment-plane global nav is present; legacy product links are gone.
 */
import { expect, test } from "@playwright/test";
import path from "node:path";

import {
  BASE,
  ensureSignedInIfRequired,
  HAS_BACKEND,
  installMockBackend,
  runDir,
} from "./_shared";

const SPEC_DIR = runDir("sidebar");

test.describe("Sidebar — profile footer + deployment-plane nav", () => {
  test.beforeEach(async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 720 });
    if (!HAS_BACKEND) {
      await installMockBackend(page);
    }
    await ensureSignedInIfRequired(page);
  });

  test("profile footer is fully visible at 1280x720; global nav is deployment-plane only", async ({
    page,
  }) => {
    // Default post-login route is /projects (project 029).
    const resp = await page
      .goto(`${BASE}/projects`, {
        waitUntil: "domcontentloaded",
        timeout: 15_000,
      })
      .catch(() => null);
    test.skip(resp === null, `Frontend not reachable at ${BASE}`);

    await page.waitForSelector('[data-testid="sidebar-rail"]', {
      timeout: 20_000,
    });

    const rail = page.getByTestId("sidebar-rail");
    await expect(rail).toBeVisible();
    const userFooter = rail.locator("xpath=.//*[.//button[@title='Sign out']]").last();
    const box = await userFooter.boundingBox();
    expect(box, "could not measure sidebar profile footer").not.toBeNull();
    if (box) {
      const viewport = page.viewportSize();
      expect(viewport).not.toBeNull();
      if (viewport) {
        expect(box.y + box.height).toBeLessThanOrEqual(viewport.height);
      }
    }

    await page.screenshot({
      path: path.join(SPEC_DIR, "01-sidebar-footer-visible.png"),
      fullPage: false,
    });

    for (const href of [
      "/chat",
      "/todos",
      "/repos",
      "/sales",
      "/transcripts",
      "/library",
      "/settings",
    ]) {
      await expect(rail.locator(`a[href="${href}"]`)).toHaveCount(1);
    }

    for (const href of [
      "/intelligence",
      "/board",
      "/automations",
      "/design-system",
      "/meetings/phase3-identity-resolver",
    ]) {
      await expect(rail.locator(`a[href="${href}"]`)).toHaveCount(0);
    }

    await page.screenshot({
      path: path.join(SPEC_DIR, "02-deployment-plane-nav.png"),
      fullPage: false,
    });
  });
});
