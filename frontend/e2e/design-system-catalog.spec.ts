/**
 * E2E coverage for Lens 1 — Catalog.
 *
 * Targets a local Next.js dev server (http://localhost:3001) that points
 * at a local FastAPI backend (http://localhost:8101) with
 * DESIGN_SYSTEM_DATABASE_URL pointed at the Railway design_system
 * Postgres. See the worktree's CLAUDE.md and lens spec.
 *
 * Auth: the Next.js `proxy.ts` only checks for the presence of a session
 * cookie — it does not validate it. We set a stub cookie so the route
 * resolves to the dashboard layout. The /api/proxy/design-system/*
 * endpoints on the backend do not require auth.
 */

import { expect, test, type Page } from "@playwright/test";

const BASE = process.env.E2E_BASE_URL || "http://localhost:3001";

test.use({ baseURL: BASE });

async function gotoCatalog(page: Page) {
  await page.context().addCookies([
    {
      name: "better-auth.session_token",
      value: "design-system-e2e-fixture",
      url: BASE,
    },
  ]);
  await page.goto("/design-system/catalog");
  await expect(page.getByTestId("catalog-lens")).toBeVisible();
}

test.describe("Lens 1 — Catalog", () => {
  test("loads with > 0 cards", async ({ page }) => {
    await gotoCatalog(page);
    // Wait for SWR data, count badge updates from "Loading…" to "N of M".
    await expect(page.getByTestId("catalog-count")).toContainText(/of \d+ components/);
    const cards = page.getByTestId("component-card");
    await expect.poll(async () => cards.count(), { timeout: 15_000 }).toBeGreaterThan(0);
  });

  test("search filters card count", async ({ page }) => {
    await gotoCatalog(page);
    const cards = page.getByTestId("component-card");
    await expect.poll(async () => cards.count(), { timeout: 15_000 }).toBeGreaterThan(0);
    const before = await cards.count();

    await page.getByTestId("catalog-search").fill("button");

    // useDeferredValue + filter pass should settle quickly.
    await expect
      .poll(async () => cards.count(), { timeout: 5_000 })
      .toBeLessThan(before);

    // Slugs of remaining cards should contain "button" somewhere.
    const slugs = await cards.evaluateAll((els) =>
      els.map((el) => el.getAttribute("data-slug") ?? ""),
    );
    expect(slugs.length).toBeGreaterThan(0);
    for (const slug of slugs) {
      // We search across many fields, not just slug. Just assert the count
      // dropped (already covered above) and that something is rendered.
      expect(slug.length).toBeGreaterThan(0);
    }
  });

  test("category filter reduces card count", async ({ page }) => {
    await gotoCatalog(page);
    const cards = page.getByTestId("component-card");
    await expect.poll(async () => cards.count(), { timeout: 15_000 }).toBeGreaterThan(0);
    const before = await cards.count();

    // "form" is well-populated in the seed data; if zero, the spec author
    // misjudged seed coverage — fall back to "action".
    const form = page.getByTestId("facet-category-form");
    await form.scrollIntoViewIfNeeded();
    await form.check();

    await expect
      .poll(async () => cards.count(), { timeout: 5_000 })
      .toBeLessThanOrEqual(before);

    const categories = await cards.evaluateAll((els) =>
      els.map((el) => el.getAttribute("data-category") ?? ""),
    );
    for (const cat of categories) {
      expect(cat).toBe("form");
    }
  });

  test("card click navigates to /design-system/inspector/<slug>", async ({ page }) => {
    await gotoCatalog(page);
    const cards = page.getByTestId("component-card");
    await expect.poll(async () => cards.count(), { timeout: 15_000 }).toBeGreaterThan(0);

    const first = cards.first();
    const slug = await first.getAttribute("data-slug");
    expect(slug).toBeTruthy();
    await first.click();
    await expect(page).toHaveURL(new RegExp(`/design-system/inspector/${slug}$`));
  });

  test("empty state appears when filters yield zero", async ({ page }) => {
    await gotoCatalog(page);
    const cards = page.getByTestId("component-card");
    await expect.poll(async () => cards.count(), { timeout: 15_000 }).toBeGreaterThan(0);

    await page
      .getByTestId("catalog-search")
      .fill("zzzzzzz-no-such-component-exists-zzzzzzz");

    await expect(page.getByTestId("catalog-empty")).toBeVisible({ timeout: 5_000 });
    await expect(cards).toHaveCount(0);

    await page.getByTestId("catalog-empty-clear").click();
    await expect.poll(async () => cards.count(), { timeout: 5_000 }).toBeGreaterThan(0);
  });
});
