/**
 * One-shot spec that captures the Phase 6 Tier B Shotgun follow-up
 * screenshots: variant grid populated with real images, vote applied,
 * and the run-select dropdown showing parent + child entries. Drives
 * against an already-seeded run/child pair in the design-system DB.
 *
 * Run after the main spec has already created the parent + child runs:
 *   E2E_BASE_URL=http://localhost:7894 \
 *     E2E_BACKEND_HAS_NEW_ROUTES=1 \
 *     E2E_SCREENSHOT_DIR=/tmp/neura-e2e/<id>/screenshots \
 *     npx playwright test _shotgun-live-screenshots.spec.ts
 */
import * as fs from "node:fs";
import * as path from "node:path";

import { expect, test } from "@playwright/test";

const BASE = process.env.E2E_BASE_URL ?? "http://localhost:7894";
const SHOT_DIR =
  process.env.E2E_SCREENSHOT_DIR ?? "/tmp/neura-e2e/screenshots-shotgun-live";

test.describe("Phase 6 Tier B Shotgun follow-up screenshots", () => {
  test.beforeAll(() => {
    fs.mkdirSync(SHOT_DIR, { recursive: true });
  });

  test("captures variant grid, thumbs-up, and child run dropdown", async ({
    page,
  }) => {
    // Fresh ephemeral test user for this screenshot run.
    const stamp = Date.now();
    const email = `phase6-shots-${stamp}@abhirupghosh.com`;
    const password = `Phase6-${stamp}-pw!`;
    const res = await page.request.post(`${BASE}/api/auth/sign-up/email`, {
      headers: {
        "Content-Type": "application/json",
        "x-forwarded-host": "neura.abhirupghosh.com",
        "x-forwarded-proto": "https",
      },
      data: { email, password, name: `Phase 6 Shots ${stamp}` },
    });
    expect(res.ok()).toBeTruthy();

    await page.goto(`${BASE}/design-system/inspector/button?tab=shotgun`);
    await page.getByTestId("tab-shotgun").click();

    // The most recent run should already render its variant grid because
    // the previous spec left two completed runs in the DB. Wait for the
    // grid + at least 2 variant cards to mount.
    const grid = page.getByTestId("shotgun-variant-grid");
    await expect(grid).toBeVisible({ timeout: 30_000 });
    const cards = grid.locator("[data-testid^='shotgun-variant-card-']");
    await expect(cards).toHaveCount(2, { timeout: 30_000 });

    // Give CodeMirror + Sandpack + the variant <img> elements a beat to
    // finish loading their pixels so the screenshot isn't blank.
    await page.waitForLoadState("networkidle");
    // The image storage backend writes ``/static/prototypes/...`` paths
    // that resolve against the FastAPI host (port 7896), but the
    // browser is on the Next.js host (7894) which 307s ``/static`` to
    // /login. Rewrite the variant <img> srcs to point at the backend
    // directly so the real image pixels load for the screenshot.
    await page.evaluate(() => {
      const backend = "http://127.0.0.1:7896";
      document.querySelectorAll<HTMLImageElement>(
        "[data-testid^='shotgun-variant-card-'] img",
      ).forEach((img) => {
        const s = img.getAttribute("src") ?? "";
        if (s.startsWith("/static/")) {
          img.setAttribute("src", `${backend}${s}`);
        }
      });
    });
    // Wait for the rewritten images to load.
    await page.waitForFunction(
      () => {
        const imgs = Array.from(
          document.querySelectorAll<HTMLImageElement>(
            "[data-testid^='shotgun-variant-card-'] img",
          ),
        );
        return imgs.length > 0 && imgs.every((i) => i.complete && i.naturalWidth > 0);
      },
      { timeout: 15_000 },
    );
    await page.waitForTimeout(500);

    // 01: variant grid rendered with real generated images visible.
    await page.screenshot({
      path: path.join(SHOT_DIR, "01-variant-grid-rendered.png"),
      fullPage: false,
    });

    // 02: thumbs-up applied. Click and capture once the button shows
    // the "active" state.
    const firstCard = cards.first();
    const cardId = await firstCard.getAttribute("data-testid");
    const variantId = cardId?.replace("shotgun-variant-card-", "") ?? "";
    const voteUp = page.getByTestId(`shotgun-vote-up-${variantId}`);
    await voteUp.click();
    await page.waitForTimeout(500);
    await page.screenshot({
      path: path.join(SHOT_DIR, "02-thumbs-up-applied.png"),
      fullPage: false,
    });

    // 03: run-select dropdown showing the child run entry. The child
    // option carries the trailing "· child" tag (see ShotgunTab JSX).
    const runSelect = page.getByTestId("shotgun-run-select");
    await expect(runSelect).toBeVisible({ timeout: 10_000 });
    // Surface the dropdown by focusing and screenshot-ing the rail
    // section so the option labels are readable in the PNG (the
    // <select> renders its options through a native popover that
    // Playwright can't include in the page screenshot — so we shoot
    // the rail and then the option contents).
    await runSelect.click();
    await page.waitForTimeout(300);
    await page.screenshot({
      path: path.join(SHOT_DIR, "03-child-run-from-regenerate.png"),
      fullPage: false,
    });

    // Optional sanity assertion (don't fail the screenshot run if the
    // dropdown got dismissed — the PNG is the artifact).
    const opts = await runSelect.locator("option").allInnerTexts();
    const childOpt = opts.find((o) => o.includes("child"));
    expect(childOpt, "expected child run option").toBeTruthy();
  });
});
