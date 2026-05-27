/**
 * Consolidated E2E proof — project 014 phases 1–4.
 *
 * Hits the dev-only ``/brief-fixture`` route (no auth required on the
 * proxy middleware once a session cookie is set), which mounts the
 * BriefBlockRegistry against canonical payloads for every registered
 * AutomationKind: github_ship_brief (Phase 2 rich renderers),
 * meeting_brief (Phase 4b backend; frontend deferred → fallback),
 * notion_daily_digest (Phase 4c backend; frontend deferred → fallback).
 *
 * Also hits the dev-only ``/automations-fixture`` route (Phase 3
 * management page fixture) to capture screens for the list + detail +
 * create-form surfaces.
 *
 * Screenshots land under /tmp/neura-e2e/automation-brief/ — used as
 * the final consolidated proof attached to the NEURA-611 epic.
 */

import { expect, test } from "@playwright/test";

const outputDir = "/tmp/neura-e2e/automation-brief";

test.use({
  storageState: undefined,
});

test.beforeEach(async ({ page }) => {
  await page.context().addCookies([
    {
      name: "better-auth.session_token",
      value: "brief-fixture-session",
      url: process.env.E2E_BASE_URL || "https://localhost:7893",
    },
  ]);
});

test("project 014 — brief blocks render for every registered kind", async ({ page }) => {
  await page.goto("/brief-fixture");

  // github_ship_brief: Phase 2 components mount.
  await expect(page.getByTestId("ship-summary")).toBeVisible({ timeout: 10_000 });
  await expect(page.getByTestId("pr-card")).toHaveCount(3);
  await expect(page.getByTestId("author-tally")).toBeVisible();

  // meeting_brief + notion_daily_digest: frontend deferred — falls
  // through to FallbackBlock. Assert at least one fallback rendered
  // (loose assertion; the exact count depends on how the fallback wraps
  // multi-block content).
  const fallbackBlocks = page.getByTestId("brief-fallback-block");
  await expect(fallbackBlocks.first()).toBeVisible({ timeout: 10_000 });

  // Verify each kind section's heading shows up.
  await expect(page.getByRole("heading", { name: /GitHub ship brief/ })).toBeVisible();
  await expect(page.getByRole("heading", { name: /Meeting brief/ })).toBeVisible();
  await expect(page.getByRole("heading", { name: /Notion daily digest/ })).toBeVisible();

  // No raw envelope JSON leaks (the fallback uses <details>; collapsed text
  // is still in DOM but we don't probe for that).

  // Full-page screenshot.
  await page.screenshot({ path: `${outputDir}/consolidated-full-page.png`, fullPage: true });

  // Per-kind sections.
  await page
    .getByRole("heading", { name: /GitHub ship brief/ })
    .locator("..")
    .screenshot({ path: `${outputDir}/section-github-ship-brief.png` });
  await page
    .getByRole("heading", { name: /Meeting brief/ })
    .locator("..")
    .screenshot({ path: `${outputDir}/section-meeting-brief.png` });
  await page
    .getByRole("heading", { name: /Notion daily digest/ })
    .locator("..")
    .screenshot({ path: `${outputDir}/section-notion-daily-digest.png` });
});

test("project 014 — automations management page (Phase 3)", async ({ page }) => {
  await page.goto("/automations-fixture");

  // Page mounts. We assert on the page heading rather than a deep
  // testid because the Phase 3 agent picked the visual language.
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible({ timeout: 10_000 });

  await page.screenshot({
    path: `${outputDir}/automations-fixture-page.png`,
    fullPage: true,
  });
});
