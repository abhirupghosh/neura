/**
 * Phase 14 / NEURA-525 — Create-component wizard E2E.
 *
 * Drives the wizard end-to-end against a live ``neura-api`` backend
 * with the design-system Postgres attached. Each run uses a unique
 * slug (``e2e-create-test-<timestamp>``) so concurrent invocations
 * don't collide. The spec also cleans up after itself by deleting the
 * test component via the Phase 9 ``DELETE /components/{slug}`` route.
 *
 * Screenshots for each step land under
 * ``/tmp/neura-e2e/phase14-<run-id>/`` so the PR comment can attach
 * them directly.
 */

import { mkdirSync } from "node:fs";
import path from "node:path";
import { expect, test, type Page } from "@playwright/test";

const BASE = process.env.E2E_BASE_URL ?? "http://localhost:3002";
const RUN_ID = `phase14-${Date.now()}`;
const SHOT_DIR = path.join("/tmp", "neura-e2e", RUN_ID);
mkdirSync(SHOT_DIR, { recursive: true });

const TEST_SLUG = `e2e-create-test-${Date.now()}`;
const TEST_NAME = "E2E Create Test";

async function ensureSignedIn(page: Page): Promise<string> {
  const stamp = Date.now();
  const email = `codex-e2e-${stamp}@abhirupghosh.com`;
  const password = `lens14-${stamp}-pw!`;
  const res = await page.request.post(`${BASE}/api/auth/sign-up/email`, {
    headers: {
      "Content-Type": "application/json",
      "x-forwarded-host": "neura.abhirupghosh.com",
      "x-forwarded-proto": "https",
    },
    data: { email, password, name: `Phase 14 Tester ${stamp}` },
  });
  expect(
    res.ok(),
    `sign-up failed: ${res.status()} ${await res.text()}`,
  ).toBeTruthy();
  return email;
}

async function deleteTestComponent(page: Page, slug: string): Promise<void> {
  // Best-effort cleanup; ignore errors so a half-run still tears
  // down what made it through.
  try {
    await page.request.delete(
      `${BASE}/api/proxy/design-system/components/${slug}`,
    );
  } catch {
    /* noop */
  }
}

test.describe("Phase 14 — Create-component wizard", () => {
  test.afterEach(async ({ page }) => {
    await deleteTestComponent(page, TEST_SLUG);
  });

  test("walks all five steps and creates a draft component", async ({
    page,
  }) => {
    await ensureSignedIn(page);

    // 1. Navigate to the catalog.
    await page.goto(`${BASE}/design-system/catalog`);
    await expect(page.getByTestId("catalog-lens")).toBeVisible({
      timeout: 15_000,
    });
    await page.screenshot({
      path: path.join(SHOT_DIR, "00-catalog.png"),
      fullPage: true,
    });

    // 2. Click the CTA.
    await page.getByTestId("create-component-button").click();
    await expect(page.getByTestId("create-component-wizard")).toBeVisible();
    await expect(page.getByTestId("step-identity")).toBeVisible();
    await page.screenshot({
      path: path.join(SHOT_DIR, "01-step-identity-empty.png"),
      fullPage: true,
    });

    // 3. Step 1 — Identity. Fill name, override slug, pick category.
    await page.getByTestId("step-identity-name").fill(TEST_NAME);
    await page.getByTestId("step-identity-slug").fill(TEST_SLUG);
    // Wait for the slug availability probe to resolve.
    await expect(page.getByTestId("step-identity-slug-free")).toBeVisible({
      timeout: 5_000,
    });
    await page.getByTestId("step-identity-category").selectOption("action");
    await page.screenshot({
      path: path.join(SHOT_DIR, "01-step-identity-filled.png"),
      fullPage: true,
    });
    await page.getByTestId("create-component-next").click();

    // 4. Step 2 — Prose. All four fields required.
    await expect(page.getByTestId("step-prose")).toBeVisible();
    await page
      .getByTestId("step-prose-when_used-input")
      .fill("Reach for this when you need an E2E sentinel component.");
    await page
      .getByTestId("step-prose-how_behaves-input")
      .fill("Renders an empty <div>. Has no interactive states.");
    await page
      .getByTestId("step-prose-interactions-input")
      .fill("Not interactive. No keyboard, ARIA, or touch behavior.");
    await page
      .getByTestId("step-prose-information-input")
      .fill("Accepts no props. Used to verify the create-component wizard.");
    await page.screenshot({
      path: path.join(SHOT_DIR, "02-step-prose-filled.png"),
      fullPage: true,
    });
    await page.getByTestId("create-component-next").click();

    // 5. Step 3 — Props. Declare a single ``label`` string prop.
    await expect(page.getByTestId("step-props-schema")).toBeVisible();
    const nameInput = page.getByTestId("props-schema-row-name").first();
    await nameInput.fill("label");
    await page.getByTestId("props-schema-row-default").first().fill("Click me");
    await page.screenshot({
      path: path.join(SHOT_DIR, "03-step-props.png"),
      fullPage: true,
    });
    await page.getByTestId("create-component-next").click();

    // 6. Step 4 — Code. Skip (the editor is hard to drive reliably in
    //    Playwright and is exercised by Phase 7 specs).
    await expect(page.getByTestId("step-code")).toBeVisible();
    await page.getByTestId("step-code-skip").click();
    await expect(page.getByTestId("step-code-skipped-banner")).toBeVisible();
    await page.screenshot({
      path: path.join(SHOT_DIR, "04-step-code-skipped.png"),
      fullPage: true,
    });
    await page.getByTestId("create-component-next").click();

    // 7. Step 5 — Review. Spot-check the summary then submit.
    await expect(page.getByTestId("step-review")).toBeVisible();
    const summary = page.getByTestId("step-review-summary");
    await expect(summary).toContainText(TEST_NAME);
    await expect(summary).toContainText(TEST_SLUG);
    await page.screenshot({
      path: path.join(SHOT_DIR, "05-step-review.png"),
      fullPage: true,
    });

    await page.getByTestId("step-review-submit").click();

    // 8. On success: dialog closes, router redirects to the inspector
    //    deep link for the new slug, page renders the component name.
    await page.waitForURL(
      new RegExp(`/design-system/inspector/${TEST_SLUG}$`),
      { timeout: 15_000 },
    );
    await expect(
      page.getByRole("heading", { level: 1, name: TEST_NAME }),
    ).toBeVisible({ timeout: 15_000 });
    await page.screenshot({
      path: path.join(SHOT_DIR, "06-inspector-after-create.png"),
      fullPage: true,
    });

    // 9. Quick prose assertion — the four NOT NULL fields should
    //    surface on the prose tab.
    await page.getByTestId("tab-prose").click();
    await expect(
      page.getByTestId("prose-section-when_used"),
    ).toContainText("E2E sentinel component");
  });
});
