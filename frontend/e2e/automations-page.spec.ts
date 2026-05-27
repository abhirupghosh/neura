/**
 * E2E proof — Phase 3 (NEURA-614) automations management page.
 *
 * Hits the dev-only ``/automations-fixture`` route (no auth required),
 * which mounts the production AutomationCard + InputsForm components
 * against deterministic in-memory data. Captures screenshots of:
 *
 *   - The list view (two cards: one org-wide running, one user-scope
 *     paused).
 *   - The auto-generated create form against the canonical
 *     ``github_ship_brief`` schema.
 *
 * Saved under /tmp/neura-e2e/automations-page/. Follows the
 * brief-fixture / source-pill-fixture cookie-bypass pattern.
 */

import { expect, test } from "@playwright/test";

const outputDir = "/tmp/neura-e2e/automations-page";

test("project 014 — automations list + create form render", async ({ page }) => {
  // Match the cookie-bypass used by source-pill.spec.ts so middleware
  // accepts the request.
  await page.context().addCookies([
    {
      name: "better-auth.session_token",
      value: "automations-fixture-session",
      url: process.env.E2E_BASE_URL || "https://localhost:7893",
    },
  ]);

  await page.goto("/automations-fixture");

  // 1. The list mounts with two cards.
  const cards = page.getByTestId("automation-card");
  await expect(cards).toHaveCount(2, { timeout: 10_000 });

  // 2. First card carries the Org badge.
  await expect(cards.first().getByTestId("automation-card-scope")).toHaveText("Org");
  await expect(cards.first()).toContainText("Daily GitHub ship brief");

  // 3. Second card is user-scope.
  await expect(cards.nth(1).getByTestId("automation-card-scope")).toHaveText("Me");
  await expect(cards.nth(1).getByTestId("automation-card-next-run")).toContainText("paused");

  // 4. Sparkline renders 7 dots per card.
  const sparklines = page.getByTestId("automation-sparkline");
  await expect(sparklines).toHaveCount(2);
  expect(await sparklines.first().locator("span").count()).toBe(7);

  // 5. Inputs form renders against the github_ship_brief schema.
  const inputsForm = page.getByTestId("inputs-form");
  await expect(inputsForm).toBeVisible();
  await expect(page.getByTestId("inputs-field-repos")).toBeVisible();
  await expect(page.getByTestId("inputs-field-lookback_hours")).toBeVisible();

  // 6. Default seed for lookback_hours flows through into the preview.
  const preview = page.getByTestId("inputs-preview");
  await expect(preview).toContainText('"lookback_hours": 24');

  // 7. Typing into the repos textarea round-trips through the form.
  await page.getByTestId("inputs-field-repos").fill("abhirupghosh/neura");
  await expect(preview).toContainText("abhirupghosh/neura");

  // 8. Capture screenshots.
  await page.screenshot({ path: `${outputDir}/full-page.png`, fullPage: true });
  await cards.first().screenshot({ path: `${outputDir}/card-org-running.png` });
  await cards.nth(1).screenshot({ path: `${outputDir}/card-user-paused.png` });
  await inputsForm.screenshot({ path: `${outputDir}/inputs-form.png` });
});
