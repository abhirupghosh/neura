/**
 * Lens 2 — Inspector E2E coverage.
 *
 * Validates the user flows the brief calls out:
 *   1. Index page lists components grouped by category.
 *   2. Clicking a row navigates to the detail page.
 *   3. The right rail tab panel cycles through all five tabs.
 *   4. The "View live" hero tab mounts a Storybook iframe in the DOM.
 *   5. The "Save revision" stub fires the v2 toast.
 *
 * The Inspector lens reads from the design-system Postgres seeded
 * with 56 components + 76 prototypes. The test relies on the
 * `button` slug which is always present and has a canonical
 * prototype + storybook_ref.
 */
import { expect, test } from "@playwright/test";

const BASE = process.env.E2E_BASE_URL ?? "http://localhost:3002";

/**
 * Sign up a deterministic ephemeral user so cookies, proxy headers,
 * and the design-system endpoints all line up. Using a unique email
 * per test run avoids collisions when the spec is replayed.
 */
async function ensureSignedIn(page: import("@playwright/test").Page) {
  const stamp = Date.now();
  const email = `lens-2-${stamp}@abhirupghosh.com`;
  const password = `lens2-${stamp}-pw!`;
  const res = await page.request.post(`${BASE}/api/auth/sign-up/email`, {
    headers: {
      "Content-Type": "application/json",
      "x-forwarded-host": "neura.abhirupghosh.com",
      "x-forwarded-proto": "https",
    },
    data: { email, password, name: `Lens 2 Tester ${stamp}` },
  });
  expect(res.ok(), `sign-up failed: ${res.status()} ${await res.text()}`).toBeTruthy();
}

test.describe("Inspector lens", () => {
  test.beforeEach(async ({ page }) => {
    await ensureSignedIn(page);
  });

  test("index page lists components and links to detail view", async ({
    page,
  }) => {
    await page.goto(`${BASE}/design-system/inspector`);
    // Two list instances render (desktop rail + mobile inline). Either
    // is enough — pick the first visible one.
    await expect(
      page.getByTestId("inspector-component-list").first(),
    ).toBeVisible({ timeout: 15_000 });
    // Spot-check a well-known seeded slug. Two button rows may render
    // (one per list instance); the first is in the visible viewport.
    const buttonRow = page.getByTestId("inspector-list-row-button").first();
    await expect(buttonRow).toBeVisible();
    await buttonRow.click();
    await page.waitForURL(/\/design-system\/inspector\/button/);
    await expect(
      page.getByRole("heading", { level: 1, name: "Button" }),
    ).toBeVisible({ timeout: 15_000 });
  });

  test("detail page cycles through the five right-rail tabs", async ({
    page,
  }) => {
    await page.goto(`${BASE}/design-system/inspector/button`);
    await expect(page.getByTestId("tab-prose")).toBeVisible({
      timeout: 15_000,
    });
    await expect(
      page.getByTestId("prose-section-when_used"),
    ).toBeVisible();

    await page.getByTestId("tab-tokens").click();
    await expect(page.getByTestId("inspector-tab-tokens")).toBeVisible();

    await page.getByTestId("tab-relationships").click();
    await expect(
      page.getByTestId("inspector-tab-relationships"),
    ).toBeVisible();

    await page.getByTestId("tab-revisions").click();
    await expect(page.getByTestId("inspector-tab-revisions")).toBeVisible();

    await page.getByTestId("tab-prototypes").click();
    await expect(page.getByTestId("inspector-tab-prototypes")).toBeVisible();
  });

  test("View live tab mounts a Storybook iframe", async ({ page }) => {
    await page.goto(`${BASE}/design-system/inspector/button`);
    await expect(page.getByTestId("hero-tab-live")).toBeVisible({
      timeout: 15_000,
    });
    await page.getByTestId("hero-tab-live").click();
    // The iframe is mounted only when the tab is active.
    await expect(page.getByTestId("hero-storybook-iframe")).toBeVisible({
      timeout: 10_000,
    });
  });

  test("Save revision shows the v2 toast", async ({ page }) => {
    await page.goto(`${BASE}/design-system/inspector/button`);
    await expect(page.getByTestId("promote-save-revision")).toBeVisible({
      timeout: 15_000,
    });
    await page.getByTestId("promote-save-revision").click();
    const toast = page.getByTestId("inspector-toast").first();
    await expect(toast).toBeVisible();
    await expect(toast).toContainText("Write-back coming in v2");
  });
});
