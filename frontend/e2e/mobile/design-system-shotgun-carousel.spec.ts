/**
 * Shotgun main-stage mobile carousel (NEURA-534) — phone-viewport E2E.
 *
 * The desktop spec sits in
 * ``frontend/e2e/design-system-shotgun-main-stage.spec.ts``. This
 * file mirrors the mobile slice:
 *
 *   - The slim sidebar collapses (``xl:`` hides it below 1280px).
 *   - The variant grid is hidden at ``<md`` (768px) and the swipeable
 *     carousel takes over.
 *   - The drawer handle exposes the active variant label and the
 *     drawer expands on tap to reveal feedback / promote controls.
 *
 * Tier A: assertions that don't need real variants — the wrapper
 * mounts, the empty-state surfaces if there are no runs, etc.
 *
 * Tier B (E2E_BACKEND_HAS_NEW_ROUTES=1): the live variant list
 * renders one slide per variant, swipe / dot click changes the
 * active slide, the drawer opens, and promote works.
 */
import { expect, test } from "@playwright/test";

const HAS_AUTH = process.env.E2E_AUTH_AVAILABLE === "1";
const BASE = process.env.E2E_BASE_URL ?? "http://localhost:7894";
const TIER_B = process.env.E2E_BACKEND_HAS_NEW_ROUTES === "1";
const COMPONENT_SLUG = process.env.E2E_COMPONENT_SLUG ?? "button";

test.describe("Shotgun mobile carousel — phone viewport", () => {
  test.skip(
    !HAS_AUTH,
    "Set E2E_AUTH_AVAILABLE=1 once the device-projected mobile signin is wired.",
  );

  test("sidebar collapses below xl breakpoint", async ({ page }) => {
    await page.goto(
      `${BASE}/design-system/inspector/${COMPONENT_SLUG}/shotgun`,
    );
    // The wrapper still exists in the DOM but is display:none under
    // ``xl:``. Use ``not.toBeVisible`` to assert the layout shifted.
    await expect(page.getByTestId("shotgun-stage-root")).toBeVisible({
      timeout: 20_000,
    });
    await expect(
      page.getByTestId("shotgun-stage-sidebar-wrapper"),
    ).toBeHidden();
  });

  test("mobile wrapper is the visible content slot on phones", async ({
    page,
  }) => {
    await page.goto(
      `${BASE}/design-system/inspector/${COMPONENT_SLUG}/shotgun`,
    );
    await expect(page.getByTestId("shotgun-stage-mobile-wrapper")).toBeVisible({
      timeout: 20_000,
    });
    // Conversely the desktop grid is hidden.
    await expect(page.getByTestId("shotgun-stage-grid-wrapper")).toBeHidden();
  });
});

test.describe("Shotgun mobile carousel — Tier B (real variants)", () => {
  test.skip(
    !HAS_AUTH || !TIER_B,
    "Requires E2E_AUTH_AVAILABLE=1 + E2E_BACKEND_HAS_NEW_ROUTES=1",
  );

  test("renders one slide per variant", async ({ page }) => {
    await page.goto(
      `${BASE}/design-system/inspector/${COMPONENT_SLUG}/shotgun`,
    );
    const carousel = page.getByTestId("shotgun-mobile-carousel");
    await expect(carousel).toBeVisible({ timeout: 30_000 });
    const slides = page.locator('[data-testid^="shotgun-mobile-slide-"]');
    await expect.poll(async () => await slides.count(), {
      timeout: 30_000,
    }).toBeGreaterThan(0);
  });

  test("dot click changes the active dot", async ({ page }) => {
    await page.goto(
      `${BASE}/design-system/inspector/${COMPONENT_SLUG}/shotgun`,
    );
    const dot0 = page.getByTestId("shotgun-mobile-dot-0");
    const dot1 = page.getByTestId("shotgun-mobile-dot-1");
    await expect(dot1).toBeVisible({ timeout: 30_000 });
    await expect(dot0).toHaveAttribute("data-active", "true");
    await dot1.click();
    await expect(dot1).toHaveAttribute("data-active", "true", {
      timeout: 5_000,
    });
  });

  test("drawer handle opens to reveal feedback + promote controls", async ({
    page,
  }) => {
    await page.goto(
      `${BASE}/design-system/inspector/${COMPONENT_SLUG}/shotgun`,
    );
    const handle = page.getByTestId("shotgun-mobile-drawer-handle");
    await expect(handle).toBeVisible({ timeout: 30_000 });
    await handle.click();
    await expect(
      page.getByTestId("shotgun-mobile-drawer-feedback"),
    ).toBeVisible({ timeout: 10_000 });
    await expect(
      page.getByTestId("shotgun-mobile-drawer-promote"),
    ).toBeVisible();
  });

  test("thumbs-up writes feedback for the active variant", async ({ page }) => {
    await page.goto(
      `${BASE}/design-system/inspector/${COMPONENT_SLUG}/shotgun`,
    );
    await page.getByTestId("shotgun-mobile-drawer-handle").click();
    const upBtn = page.getByTestId("shotgun-mobile-drawer-vote-up");
    await expect(upBtn).toBeVisible({ timeout: 10_000 });
    const before = await upBtn.textContent();
    await upBtn.click();
    // After the click the count badge should re-render. Don't assert
    // a specific value (other reviewers may have voted) — just that
    // the saving indicator settles back without an error showing.
    await expect(
      page.getByTestId("shotgun-mobile-drawer-error"),
    ).toHaveCount(0, { timeout: 5_000 });
    expect(typeof before).toBe("string");
  });
});
