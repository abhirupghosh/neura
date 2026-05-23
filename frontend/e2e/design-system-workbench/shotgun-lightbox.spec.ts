/**
 * NEURA-549 / NEURA-546 — Shotgun masonry + lightbox E2E coverage.
 *
 * Drives the canvas-sized main-stage route at
 * ``/design-system/inspector/<slug>/shotgun`` and verifies:
 *
 *   - the masonry variant grid mounts with the expected card count,
 *   - clicking a variant's image opens the shared
 *     ``<ShotgunLightbox>`` dialog,
 *   - the side metadata panel renders inside the lightbox,
 *   - Right-arrow advances to the next variant, Escape closes the
 *     lightbox.
 *
 * The masonry column count is intentionally *not* asserted directly
 * (CSS multi-column is opaque to the DOM) — we instead assert the
 * cards-per-grid count matches the fixture, which is the load-bearing
 * behaviour from a user perspective.
 */
import { expect, test } from "@playwright/test";
import path from "node:path";

import {
  BASE,
  COMPONENTS,
  ensureSignedInIfRequired,
  HAS_BACKEND,
  installMockBackend,
  runDir,
} from "./_shared";

const SPEC_DIR = runDir("shotgun-lightbox");
const SLUG = COMPONENTS.button.slug;

test.describe("Shotgun stage — masonry grid + lightbox", () => {
  test.beforeEach(async ({ page }) => {
    if (!HAS_BACKEND) {
      await installMockBackend(page);
    }
    await ensureSignedInIfRequired(page);
  });

  test("variant grid renders, clicking a card opens the lightbox + arrow keys cycle", async ({
    page,
  }) => {
    const resp = await page
      .goto(`${BASE}/design-system/inspector/${SLUG}/shotgun`, {
        waitUntil: "domcontentloaded",
        timeout: 15_000,
      })
      .catch(() => null);
    test.skip(resp === null, `Frontend not reachable at ${BASE}`);

    // -- Grid renders with the three fixture variants.
    await page.waitForSelector('[data-testid="shotgun-stage-grid"]', {
      timeout: 20_000,
    });
    const cards = page.locator('[data-testid^="shotgun-stage-variant-"]').filter({
      hasNot: page.locator('[data-testid^="shotgun-stage-variant-image-"]'),
    });
    await expect(cards).toHaveCount(3, { timeout: 10_000 });

    await page.screenshot({
      path: path.join(SPEC_DIR, "01-masonry-grid.png"),
      fullPage: false,
    });

    // -- Click the second variant's image to open the lightbox.
    const secondId = "proto-v2";
    await page
      .getByTestId(`shotgun-stage-variant-image-${secondId}`)
      .click();

    const lightbox = page.getByTestId(`shotgun-lightbox-${secondId}`);
    await expect(lightbox).toBeVisible({ timeout: 10_000 });
    await expect(page.getByTestId(`shotgun-lightbox-meta-${secondId}`)).toBeVisible();
    await expect(page.getByTestId(`shotgun-lightbox-image-${secondId}`)).toBeVisible();

    await page.screenshot({
      path: path.join(SPEC_DIR, "02-lightbox-open.png"),
      fullPage: false,
    });

    // -- Right arrow cycles to the next variant.
    await page.keyboard.press("ArrowRight");
    await expect(page.getByTestId("shotgun-lightbox-proto-v3")).toBeVisible({
      timeout: 5_000,
    });

    // -- Esc closes the lightbox entirely.
    await page.keyboard.press("Escape");
    await expect(page.getByTestId("shotgun-lightbox-proto-v3")).toBeHidden({
      timeout: 5_000,
    });

    await page.screenshot({
      path: path.join(SPEC_DIR, "03-lightbox-closed.png"),
      fullPage: false,
    });
  });
});
