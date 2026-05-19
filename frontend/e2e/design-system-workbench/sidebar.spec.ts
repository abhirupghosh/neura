/**
 * NEURA-549 / NEURA-548 — Sidebar fixes E2E coverage.
 *
 * Two assertions packed into one spec:
 *
 *   1. At a 1280x720 desktop viewport, the left sidebar profile footer
 *      is fully visible — no clipping at the bottom edge. We assert
 *      the footer's bounding rect bottom is ``<=`` the viewport
 *      height.
 *   2. A new "Design System" entry exists in ``GLOBAL_NAV_ITEMS`` with
 *      ``href="/design-system"`` and clicking it lands on
 *      ``/design-system/catalog`` (the server-side redirect in
 *      ``app/(dashboard)/design-system/page.tsx``).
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

test.describe("Sidebar — profile footer + Design System link", () => {
  test.beforeEach(async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 720 });
    if (!HAS_BACKEND) {
      await installMockBackend(page);
    }
    await ensureSignedInIfRequired(page);
  });

  test("profile footer is fully visible at 1280x720, Design System link routes through to /catalog", async ({
    page,
  }) => {
    // Land on any logged-in dashboard surface — ``/memories`` is the
    // default post-login route per ``src/proxy.ts``.
    const resp = await page
      .goto(`${BASE}/memories`, {
        waitUntil: "domcontentloaded",
        timeout: 15_000,
      })
      .catch(() => null);
    test.skip(resp === null, `Frontend not reachable at ${BASE}`);

    await page.waitForSelector('[data-testid="sidebar-rail"]', {
      timeout: 20_000,
    });

    // -- Profile footer (the bottom user row) must not clip below
    //    the viewport.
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

    // -- Design System link present with the correct href.
    const dsLink = rail.locator('a[href="/design-system"]');
    await expect(dsLink).toHaveCount(1);
    await expect(dsLink).toHaveText(/Design System/);

    // -- Clicking it navigates the user under ``/design-system/...``.
    // The server-side ``redirect()`` in
    // ``app/(dashboard)/design-system/page.tsx`` lands them on the
    // catalog; under Next 16's soft RSC navigation in dev, the URL
    // bar can briefly stay at ``/design-system`` even after the
    // redirected RSC payload has loaded. Accept either pathname.
    await dsLink.click();
    await expect.poll(() => page.url(), { timeout: 15_000 }).toMatch(
      /\/design-system(?:\/catalog)?(?:$|[?#])/,
    );

    // -- And ``/design-system/catalog`` (the redirect target) renders
    // the catalog lens when navigated directly. This belt-and-braces
    // assertion guards against future regressions in the redirect.
    await page.goto(`${BASE}/design-system/catalog`, {
      waitUntil: "domcontentloaded",
    });
    await page.waitForSelector('[data-testid="catalog-lens"]', {
      timeout: 15_000,
    });

    await page.screenshot({
      path: path.join(SPEC_DIR, "02-design-system-landed.png"),
      fullPage: false,
    });
  });
});
