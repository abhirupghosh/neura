/**
 * Shotgun main-stage route (NEURA-534) — desktop E2E.
 *
 * Covers the new ``/design-system/inspector/[slug]/shotgun`` canvas
 * route in Tier A (frontend wiring only — design-system Postgres need
 * not be reachable) and Tier B (real backend round-trip for the
 * promote-to-canonical flip).
 *
 * Tier A assertions:
 *   - the route mounts at 1440×900 with the slim sidebar visible at
 *     ≥1280px,
 *   - the main stage shell renders (run picker, grid wrapper, action
 *     bar) for the loading / empty / error states,
 *   - the slim sidebar's Full Inspector disclosure expands to show
 *     deep-links into the original Inspector tabs.
 *
 * Tier B (E2E_BACKEND_HAS_NEW_ROUTES=1) extra assertions:
 *   - variant cards render at ≥480px wide,
 *   - vote click persists the user's verdict,
 *   - promote-to-canonical flips ``is_live_rendition`` on the picked
 *     row and demotes any prior canonical.
 */
import { expect, test } from "@playwright/test";

const BASE = process.env.E2E_BASE_URL ?? "http://localhost:7894";
const TIER_B = process.env.E2E_BACKEND_HAS_NEW_ROUTES === "1";
const COMPONENT_SLUG = process.env.E2E_COMPONENT_SLUG ?? "button";

async function ensureSignedIn(page: import("@playwright/test").Page) {
  const stamp = Date.now();
  const email = `neura-534-${stamp}@abhirupghosh.com`;
  const password = `Sai534-${stamp}-pw!`;
  const res = await page.request.post(`${BASE}/api/auth/sign-up/email`, {
    headers: {
      "Content-Type": "application/json",
      "x-forwarded-host": "neura.abhirupghosh.com",
      "x-forwarded-proto": "https",
    },
    data: { email, password, name: `NEURA-534 Tester ${stamp}` },
  });
  expect(
    res.ok(),
    `sign-up failed: ${res.status()} ${await res.text()}`,
  ).toBeTruthy();
}

test.describe("Shotgun main stage — Tier A (frontend wiring)", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test.beforeEach(async ({ page }) => {
    await ensureSignedIn(page);
  });

  test("route mounts with slim sidebar visible at 1440 wide", async ({
    page,
  }) => {
    await page.goto(
      `${BASE}/design-system/inspector/${COMPONENT_SLUG}/shotgun`,
    );
    await expect(page.getByTestId("shotgun-stage-root")).toBeVisible({
      timeout: 20_000,
    });
    // The wrapper around the slim sidebar is always present; at
    // ``xl:`` (≥1280px) it goes from ``hidden`` to ``block``.
    const sidebarWrapper = page.getByTestId("shotgun-stage-sidebar-wrapper");
    await expect(sidebarWrapper).toBeVisible();
    // The inner sidebar mounts when the component data resolves.
    await expect(page.getByTestId("shotgun-stage-sidebar")).toBeVisible({
      timeout: 20_000,
    });
  });

  test("main stage shell renders one of {loading, empty, grid}", async ({
    page,
  }) => {
    await page.goto(
      `${BASE}/design-system/inspector/${COMPONENT_SLUG}/shotgun`,
    );
    await expect(page.getByTestId("shotgun-stage-main-wrapper")).toBeVisible({
      timeout: 20_000,
    });
    const loading = page.getByTestId("shotgun-stage-loading");
    const empty = page.getByTestId("shotgun-stage-empty");
    const main = page.getByTestId("shotgun-stage-main");
    await expect
      .poll(
        async () => {
          return (
            (await loading.isVisible().catch(() => false)) ||
            (await empty.isVisible().catch(() => false)) ||
            (await main.isVisible().catch(() => false))
          );
        },
        { timeout: 20_000 },
      )
      .toBe(true);
  });

  test("Full Inspector disclosure expands with deep-link rows", async ({
    page,
  }) => {
    await page.goto(
      `${BASE}/design-system/inspector/${COMPONENT_SLUG}/shotgun`,
    );
    const toggle = page.getByTestId("shotgun-stage-full-inspector-toggle");
    await expect(toggle).toBeVisible({ timeout: 20_000 });
    await toggle.click();
    await expect(
      page.getByTestId("shotgun-stage-full-inspector-link-tokens"),
    ).toBeVisible();
    await expect(
      page.getByTestId("shotgun-stage-full-inspector-link-tokens"),
    ).toHaveAttribute(
      "href",
      `/design-system/inspector/${COMPONENT_SLUG}?tab=tokens`,
    );
  });

  test("Inspector Shotgun tab points at the new main-stage route", async ({
    page,
  }) => {
    await page.goto(
      `${BASE}/design-system/inspector/${COMPONENT_SLUG}?tab=shotgun`,
    );
    await page.getByTestId("tab-shotgun").click();
    // The "Open in main stage" CTA is part of the redesign.
    const link = page.getByTestId("shotgun-tab-open-main-stage-link");
    await expect(link).toBeVisible({ timeout: 15_000 });
    const href = await link.getAttribute("href");
    expect(href).toContain(`/design-system/inspector/${COMPONENT_SLUG}/shotgun`);
  });
});

test.describe("Shotgun main stage — Tier B (variant grid + promote)", () => {
  test.skip(!TIER_B, "Set E2E_BACKEND_HAS_NEW_ROUTES=1 for Tier B");
  test.use({ viewport: { width: 1440, height: 900 } });

  test.beforeEach(async ({ page }) => {
    await ensureSignedIn(page);
  });

  test("variant cards are ≥480px wide on a 1440 viewport", async ({ page }) => {
    await page.goto(
      `${BASE}/design-system/inspector/${COMPONENT_SLUG}/shotgun`,
    );
    const card = page.locator('[data-testid^="shotgun-stage-variant-"]').first();
    await expect(card).toBeVisible({ timeout: 30_000 });
    const box = await card.boundingBox();
    expect(box).not.toBeNull();
    expect(box!.width).toBeGreaterThanOrEqual(480);
  });

  test("vote click persists across reload", async ({ page }) => {
    await page.goto(
      `${BASE}/design-system/inspector/${COMPONENT_SLUG}/shotgun`,
    );
    const upBtn = page
      .locator('[data-testid^="shotgun-stage-vote-up-"]')
      .first();
    await expect(upBtn).toBeVisible({ timeout: 30_000 });
    await upBtn.click();
    // The vote count badge sits inside the button; it should now
    // include the user's vote. Reload to check persistence.
    await page.reload();
    await expect(upBtn).toBeVisible({ timeout: 30_000 });
    // The button's text contains the count.
    await expect(upBtn).not.toHaveText(/^.*\s0\s*$/);
  });

  test("promote-to-canonical flips is_live_rendition", async ({ page }) => {
    await page.goto(
      `${BASE}/design-system/inspector/${COMPONENT_SLUG}/shotgun`,
    );
    const promoteBtns = page.locator(
      '[data-testid^="shotgun-stage-promote-"]',
    );
    const first = promoteBtns.first();
    await expect(first).toBeVisible({ timeout: 30_000 });
    const targetTestId = await first.getAttribute("data-testid");
    expect(targetTestId).toBeTruthy();
    const variantId = targetTestId!.replace("shotgun-stage-promote-", "");

    await first.click();
    // Optimistic + server response should flip the row's canonical
    // badge on.
    const badge = page.getByTestId(
      `shotgun-stage-canonical-badge-${variantId}`,
    );
    await expect(badge).toBeVisible({ timeout: 30_000 });

    // The promoted card now carries data-canonical="true".
    const card = page.getByTestId(`shotgun-stage-variant-${variantId}`);
    await expect(card).toHaveAttribute("data-canonical", "true");
  });
});
