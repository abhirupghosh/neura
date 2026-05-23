/**
 * Screens lens E2E coverage.
 *
 * Validates the skeleton-renderer surface:
 *   1. Index page lists every screen in the design-system DB.
 *   2. Clicking a row routes to the detail preview.
 *   3. The detail page renders the Preview tab by default with at least
 *      one `shell_area` region and one rendered component (button is
 *      always present on signup-main).
 *   4. The Schema JSON tab surfaces the raw `screen_full` payload.
 *
 * The seed library always contains `signup-main`, which has at least
 * two sections (`signup-form`, `sso-options`) and a submit button.
 */
import { expect, test } from "@playwright/test";

const BASE = process.env.E2E_BASE_URL ?? "http://localhost:3002";

async function ensureSignedIn(page: import("@playwright/test").Page) {
  const stamp = Date.now();
  const email = `ds-screens-${stamp}@abhirupghosh.com`;
  const password = `ds-screens-${stamp}-pw!`;
  const res = await page.request.post(`${BASE}/api/auth/sign-up/email`, {
    headers: {
      "Content-Type": "application/json",
      "x-forwarded-host": "neura.abhirupghosh.com",
      "x-forwarded-proto": "https",
    },
    data: { email, password, name: `Screens Tester ${stamp}` },
  });
  expect(
    res.ok(),
    `sign-up failed: ${res.status()} ${await res.text()}`,
  ).toBeTruthy();
}

test.describe("Screens lens", () => {
  test.beforeEach(async ({ page }) => {
    await ensureSignedIn(page);
  });

  test("index page lists screens and links to detail preview", async ({
    page,
  }) => {
    await page.goto(`${BASE}/design-system/screens`);
    await expect(page.getByTestId("screens-grid")).toBeVisible({
      timeout: 15_000,
    });
    const signupRow = page.getByTestId("screens-row-signup-main");
    await expect(signupRow).toBeVisible();
    await signupRow.click();
    await page.waitForURL(/\/design-system\/screens\/signup-main/);
    await expect(
      page.getByRole("heading", { level: 1, name: "Sign-up main" }),
    ).toBeVisible({ timeout: 15_000 });
  });

  test("preview pane renders sections grouped by shell_area", async ({
    page,
  }) => {
    await page.goto(`${BASE}/design-system/screens/signup-main`);
    // Wait for the renderer root to mount.
    await expect(
      page.locator('[data-renderer-screen="signup-main"]'),
    ).toBeVisible({ timeout: 20_000 });
    // signup-main always seeds a `main` shell area.
    await expect(
      page.locator('[data-renderer-shell-area="main"]').first(),
    ).toBeVisible();
    // The signup-form section is the canonical first section.
    await expect(
      page.locator('[data-renderer-section="signup-form"]'),
    ).toBeVisible();
    // The submit button is the canonical CTA — registry renders it as
    // a real <Button>.
    await expect(
      page
        .locator('[data-renderer-component="button"]')
        .first(),
    ).toBeVisible();
  });

  test("schema tab surfaces the raw screen_full payload", async ({ page }) => {
    await page.goto(`${BASE}/design-system/screens/signup-main`);
    await page.getByRole("tab", { name: "Schema JSON" }).click();
    const schema = page.getByTestId("screen-schema-json");
    await expect(schema).toBeVisible();
    await expect(schema).toContainText('"slug": "signup-main"');
    await expect(schema).toContainText('"sections":');
  });
});
