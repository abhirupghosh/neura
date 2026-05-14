/**
 * E2E spec for Lens 3 — Tokens.
 *
 * The lens is a schema-and-empty-state view (the `design_tokens` table
 * is empty in production). The spec verifies the scaffolding, family
 * navigation, and tooltip interaction — the load-bearing UX even before
 * any row lands.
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
  // Health probe (read by the dashboard layout topbar) — return offline so
  // we don't have to mock the rest of the API surface.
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

  test("family rail lists all 10 families", async ({ page }) => {
    await page.goto("/design-system/tokens");
    await expect(page.getByTestId("tokens-lens")).toBeVisible();
    for (const family of FAMILIES) {
      await expect(page.getByTestId(`family-rail-${family}`)).toBeVisible();
    }
  });

  test("clicking a family updates the URL and pane content", async ({
    page,
  }) => {
    await page.goto("/design-system/tokens");
    // Default lands on color.
    await expect(
      page.getByTestId("family-pane-color-empty"),
    ).toBeVisible();

    await page.getByTestId("family-rail-typography").click();
    await expect(page).toHaveURL(/family=typography/);
    await expect(
      page.getByTestId("family-pane-typography-empty"),
    ).toBeVisible();
    await expect(page.getByTestId("json-shape-typography")).toContainText(
      "size_px",
    );

    await page.getByTestId("family-rail-spacing").click();
    await expect(page).toHaveURL(/family=spacing/);
    await expect(
      page.getByTestId("family-pane-spacing-empty"),
    ).toBeVisible();
    await expect(page.getByTestId("json-shape-spacing")).toContainText("px");
  });

  test("empty-state placeholder is visible for every family", async ({
    page,
  }) => {
    await page.goto("/design-system/tokens");
    for (const family of FAMILIES) {
      await page.getByTestId(`family-rail-${family}`).click();
      const emptyPane = page.getByTestId(`family-pane-${family}-empty`);
      await expect(emptyPane).toBeVisible();
      // At least one empty-state card per pane.
      await expect(
        emptyPane.getByTestId(`empty-state-${family}`).first(),
      ).toBeVisible();
    }
  });

  test("info-icon tooltip is reachable", async ({ page }) => {
    await page.goto("/design-system/tokens");
    // The header card carries one tooltip per JSON-shape field plus the
    // top-level "what is JSON value shape" tooltip. Hovering the first
    // should reveal a tooltip.
    const firstTooltip = page
      .getByLabel("What the JSON value shape means")
      .first();
    await expect(firstTooltip).toBeVisible();
    await firstTooltip.hover();
    // Tooltip content is rendered via Radix portal; wait for at least one
    // tooltip-content element to materialise.
    const tooltipContent = page.locator('[data-slot="tooltip-content"]');
    await expect(tooltipContent.first()).toBeVisible();
  });

  /**
   * Screenshot-only sweep: captures the lens in each family so the
   * subagent's hand-off doc can show the empty-state visual contract.
   * Saved to LENS_SCREENSHOTS_DIR / SCREENSHOTS env var (default
   * `/tmp/neura-design-system/lens-3-tokens`).
   */
  test("screenshot sweep", async ({ page }) => {
    await page.goto("/design-system/tokens");
    await expect(page.getByTestId("tokens-lens")).toBeVisible();
    await page.waitForTimeout(300);
    await page.screenshot({
      path: `${screenshotDir}/01-overview.png`,
      fullPage: false,
    });

    await page.getByTestId("family-rail-color").click();
    await page.waitForTimeout(150);
    await page.screenshot({
      path: `${screenshotDir}/02-family-color.png`,
      fullPage: false,
    });

    await page.getByTestId("family-rail-typography").click();
    await page.waitForTimeout(150);
    await page.screenshot({
      path: `${screenshotDir}/03-family-typography.png`,
      fullPage: false,
    });

    await page.getByTestId("family-rail-spacing").click();
    await page.waitForTimeout(150);
    await page.screenshot({
      path: `${screenshotDir}/04-family-spacing.png`,
      fullPage: false,
    });

    await page.getByTestId("family-rail-shadow").click();
    await page.waitForTimeout(150);
    await page.screenshot({
      path: `${screenshotDir}/05-family-rail-active.png`,
      fullPage: false,
    });

    await page.getByTestId("family-rail-motion").click();
    await page.waitForTimeout(150);
    await page.screenshot({
      path: `${screenshotDir}/06-family-motion.png`,
      fullPage: false,
    });

    await page.getByTestId("family-rail-radius").click();
    await page.waitForTimeout(150);
    await page.screenshot({
      path: `${screenshotDir}/07-family-radius.png`,
      fullPage: false,
    });

    await page.getByTestId("family-rail-breakpoint").click();
    await page.waitForTimeout(150);
    await page.screenshot({
      path: `${screenshotDir}/08-family-breakpoint.png`,
      fullPage: false,
    });

    await page.getByTestId("family-rail-icon").click();
    await page.waitForTimeout(150);
    await page.screenshot({
      path: `${screenshotDir}/09-family-icon.png`,
      fullPage: false,
    });

    // Tooltip-visible variant of the header.
    await page.getByTestId("family-rail-color").click();
    await page.waitForTimeout(150);
    const firstTooltip = page
      .getByLabel("What the JSON value shape means")
      .first();
    await firstTooltip.hover();
    await page.waitForTimeout(300);
    await page.screenshot({
      path: `${screenshotDir}/10-tooltip-hover.png`,
      fullPage: false,
    });
  });
});
