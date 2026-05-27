/**
 * E2E proof — Phase 2 (NEURA-613) brief renderer.
 *
 * Hits the dev-only ``/brief-fixture`` route (no auth required), which
 * mounts the BriefBlockRegistry against a canonical github_ship_brief
 * payload. Captures screenshots of every block type + the full thread
 * under /tmp/neura-e2e/automation-brief/.
 *
 * The fixture-route pattern matches the existing
 * source-pill-fixture/pr-companion-state-fixture conventions in the
 * codebase.
 */

import { expect, test } from "@playwright/test";

const outputDir = "/tmp/neura-e2e/automation-brief";

test("project 014 — brief blocks render with rich cards", async ({ page }) => {
  // Bypass the proxy middleware's optimistic session check by setting
  // a cookie of any value — the fixture route is dev-only and the
  // middleware does not validate the token, only its presence. Matches
  // the pattern used by source-pill.spec.ts.
  await page.context().addCookies([
    {
      name: "better-auth.session_token",
      value: "brief-fixture-session",
      url: process.env.E2E_BASE_URL || "https://localhost:7893",
    },
  ]);

  await page.goto("/brief-fixture");

  // 1. The Brief root mounts.
  await expect(page.getByTestId("brief")).toBeVisible({ timeout: 10_000 });

  // 2. ShipSummary hero.
  const summary = page.getByTestId("ship-summary");
  await expect(summary).toBeVisible();
  await expect(summary).toContainText("12 PRs merged across 3 repos");
  await expect(summary).toContainText("24");

  // 3. PR cards (3 total — 2 notable, 1 routine).
  const prCards = page.getByTestId("pr-card");
  await expect(prCards).toHaveCount(3);
  await expect(prCards.first()).toContainText(
    "feat(notion): replace upstream MCP with native Neura Notion toolset"
  );
  // First PR card is notable (notable=true in the fixture).
  await expect(page.getByTestId("pr-card-notable-badge")).toHaveCount(2);

  // 4. Author tally.
  const tally = page.getByTestId("author-tally");
  await expect(tally).toBeVisible();
  await expect(tally).toContainText("abhirupghosh");
  await expect(tally).toContainText("8");

  // 5. No raw envelope JSON leaks into the rendered DOM.
  await expect(page.getByText('"_kind":"structured_brief"')).toHaveCount(0);

  // 6. Capture screenshots.
  await page.screenshot({ path: `${outputDir}/full-thread.png`, fullPage: true });
  await summary.screenshot({ path: `${outputDir}/ship-summary.png` });
  await prCards.first().screenshot({ path: `${outputDir}/pr-card-notable.png` });
  await prCards.nth(1).screenshot({ path: `${outputDir}/pr-card-routine.png` });
  await tally.screenshot({ path: `${outputDir}/author-tally.png` });
});
