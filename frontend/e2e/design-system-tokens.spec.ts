/**
 * E2E spec for Lens 3 — Tokens.
 *
 * Phase 11 (NEURA-522) converted the lens from a read-only schema view
 * into an editable Token Library — the tests below verify the new
 * scaffolding: the 10-family sidebar, the URL-synced family selection,
 * the per-family empty-state CTA, and the "Create token" entry point.
 *
 * Run with:
 *   E2E_BASE_URL=http://127.0.0.1:3003 \
 *   pnpm exec playwright test design-system-tokens.spec.ts
 */

import { expect, test, type Page } from "@playwright/test";

const baseURL = process.env.E2E_BASE_URL || "http://127.0.0.1:3003";
const screenshotDir =
  process.env.LENS_SCREENSHOTS_DIR ||
  "/tmp/neura-design-system/lens-3-tokens";

/**
 * Inject a better-auth session cookie + stub /api/auth/session so the
 * middleware in `src/proxy.ts` lets us into the dashboard without going
 * through the real login flow.
 */
async function bypassAuth(page: Page) {
  await page.context().addCookies([
    {
      name: "better-auth.session_token",
      value: "tokens-lens-fixture-session",
      url: baseURL,
    },
  ]);
  await page.route("**/api/auth/**", async (route) => {
    if (route.request().url().includes("/get-session")) {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          session: {
            id: "session-1",
            token: "tokens-lens-fixture-session",
            userId: "user-1",
            expiresAt: "2026-12-31T00:00:00.000Z",
          },
          user: {
            id: "user-1",
            name: "Tokens Lens",
            email: "tokens-lens@abhirupghosh.com",
            role: "admin",
            isActive: true,
          },
        }),
      });
      return;
    }
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: "{}",
    });
  });
}

const FAMILIES = [
  "color",
  "typography",
  "spacing",
  "radius",
  "shadow",
  "motion",
  "opacity",
  "z_index",
  "breakpoint",
  "icon",
] as const;

/**
 * Mock both design-system endpoints with empty arrays so the spec can run
 * without a live Postgres. The lens must look intentional in this state.
 */
async function stubDesignSystem(page: Page) {
  await page.route("**/api/proxy/design-system/tokens/families", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify([]),
    }),
  );
  await page.route(
    "**/api/proxy/design-system/tokens/families/*",
    (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify([]),
      }),
  );
  await page.route("**/api/proxy/design-system/health", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        ok: false,
        row_counts: {},
        pool_status: "unset",
        error: "stub",
      }),
    }),
  );
  await page.route("**/api/proxy/design-system/config", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ storybook_url: null }),
    }),
  );
}

test.describe("design-system tokens lens", () => {
  test.beforeEach(async ({ page }) => {
    await bypassAuth(page);
    await stubDesignSystem(page);
  });

  test("sidebar lists all 10 families", async ({ page }) => {
    await page.goto("/design-system/tokens");
    await expect(page.getByTestId("tokens-page")).toBeVisible();
    for (const family of FAMILIES) {
      await expect(page.getByTestId(`family-tab-${family}`)).toBeVisible();
    }
  });

  test("clicking a family updates the URL and re-renders the right pane", async ({
    page,
  }) => {
    await page.goto("/design-system/tokens");

    // Default lands on color: empty state CTA visible.
    await expect(
      page.getByTestId("family-pane-color-empty"),
    ).toBeVisible();

    await page.getByTestId("family-tab-typography").click();
    await expect(page).toHaveURL(/family=typography/);
    await expect(
      page.getByTestId("family-pane-typography-empty"),
    ).toBeVisible();

    await page.getByTestId("family-tab-spacing").click();
    await expect(page).toHaveURL(/family=spacing/);
    await expect(
      page.getByTestId("family-pane-spacing-empty"),
    ).toBeVisible();
  });

  test("empty-state CTA is visible for every family", async ({ page }) => {
    await page.goto("/design-system/tokens");
    for (const family of FAMILIES) {
      await page.getByTestId(`family-tab-${family}`).click();
      await expect(
        page.getByTestId(`family-pane-${family}-empty`),
      ).toBeVisible();
      await expect(
        page.getByTestId(`create-token-empty-cta-${family}`),
      ).toBeVisible();
    }
  });

  test("opening the create-token dialog targets the active family", async ({
    page,
  }) => {
    await page.goto("/design-system/tokens?family=spacing");
    await page.getByTestId("create-token-cta-spacing").click();
    await expect(page.getByTestId("create-token-name")).toBeVisible();
    await expect(page.getByTestId("create-token-value")).toBeVisible();
    await expect(page.getByTestId("create-token-submit")).toBeVisible();
  });

  /**
   * Screenshot-only sweep: captures the lens in each family so the
   * subagent's hand-off doc can show the empty-state visual contract.
   * Saved to LENS_SCREENSHOTS_DIR / SCREENSHOTS env var (default
   * `/tmp/neura-design-system/lens-3-tokens`).
   */
  test("screenshot sweep", async ({ page }) => {
    await page.goto("/design-system/tokens");
    await expect(page.getByTestId("tokens-page")).toBeVisible();
    await page.waitForTimeout(300);
    await page.screenshot({
      path: `${screenshotDir}/01-overview.png`,
      fullPage: false,
    });

    for (const [idx, family] of FAMILIES.entries()) {
      await page.getByTestId(`family-tab-${family}`).click();
      await page.waitForTimeout(150);
      const num = String(idx + 2).padStart(2, "0");
      await page.screenshot({
        path: `${screenshotDir}/${num}-family-${family}.png`,
        fullPage: false,
      });
    }
  });
});
