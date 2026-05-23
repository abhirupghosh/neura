import { expect, test, type Page } from "@playwright/test";

/**
 * Lens 5 — Design System Graph
 *
 * Validates the graph renders against the deterministic fixture used as the
 * client-side fallback when the design-system API isn't reachable. That keeps
 * this spec self-contained: it can be run against `pnpm dev` on port 3005
 * without any backend or seeded Postgres data.
 */

const PATH = "/design-system/graph";

async function gotoGraph(page: Page) {
  const baseURL = process.env.E2E_BASE_URL;
  // Pre-seed a session cookie so the dashboard shell renders. The graph
  // itself is client-only and doesn't require a real session for fixture
  // data, but the project's better-auth fixture wiring expects a cookie.
  await page.context().addCookies([
    {
      name: "better-auth.session_token",
      value: "design-system-graph-fixture-session",
      url: baseURL || "http://localhost:3005",
    },
  ]);
  await page.goto(PATH);
  await expect(page.getByTestId("graph-lens")).toBeVisible({ timeout: 15_000 });
}

test.describe("Design System · Graph lens", () => {
  test("renders >56 component nodes and >0 edges", async ({ page }) => {
    await gotoGraph(page);

    const componentNodes = page.locator('[data-node-kind="component"]');
    await expect(componentNodes.first()).toBeVisible();
    const componentCount = await componentNodes.count();
    expect(componentCount).toBeGreaterThanOrEqual(56);

    const sectionNodes = page.locator('[data-node-kind="section"]');
    expect(await sectionNodes.count()).toBeGreaterThanOrEqual(20);

    const edges = page.locator('[data-layer="edges"] path');
    const edgeCount = await edges.count();
    expect(edgeCount).toBeGreaterThan(0);

    // The stats overlay must reflect the same counts.
    const componentStat = await page
      .locator('[data-stat-kind="component"]')
      .textContent();
    expect(Number(componentStat)).toBeGreaterThanOrEqual(56);
    const edgeStat = await page.locator('[data-stat-kind="edges"]').textContent();
    expect(Number(edgeStat)).toBeGreaterThan(0);
  });

  test("empty rows for screens/pages/flows are labeled", async ({ page }) => {
    await gotoGraph(page);

    for (const kind of ["screen", "page", "flow"] as const) {
      const placeholder = page.locator(`[data-empty-row="${kind}"]`);
      await expect(placeholder).toBeVisible();
      await expect(placeholder).toContainText(/Awaiting first/i);
    }
  });

  test("hovering a node surfaces a tooltip", async ({ page }) => {
    await gotoGraph(page);

    const firstComponent = page.locator('[data-node-kind="component"]').first();
    const slug = await firstComponent.getAttribute("data-node-slug");
    expect(slug).toBeTruthy();
    await firstComponent.hover();

    const tooltip = page.locator(`[data-testid="graph-tooltip-${slug}"]`);
    await expect(tooltip).toBeVisible();
    await expect(tooltip).toContainText(slug!);
  });

  test("clicking a node opens the side panel with blast-radius info", async ({
    page,
  }) => {
    await gotoGraph(page);

    const sectionNode = page.locator('[data-node-kind="section"]').first();
    const slug = await sectionNode.getAttribute("data-node-slug");
    await sectionNode.click();

    const panel = page.getByTestId("graph-node-panel");
    await expect(panel).toBeVisible();
    await expect(page.getByTestId("graph-node-panel-title")).toBeVisible();
    await expect(page.getByTestId("graph-open-inspector")).toHaveAttribute(
      "href",
      `/design-system/inspector/${slug}`
    );
    await expect(page.getByTestId("graph-downstream-count")).toBeVisible();
  });

  test("search filter narrows visible nodes", async ({ page }) => {
    await gotoGraph(page);

    const allComponents = page.locator('[data-node-kind="component"]');
    const totalBefore = await allComponents.count();
    expect(totalBefore).toBeGreaterThan(0);

    await page.getByTestId("graph-search").fill("button");

    // Matching nodes stay at full opacity; non-matching are dimmed (opacity 0.25).
    const dimmed = page.locator('[data-node-kind="component"][opacity="0.25"]');
    const dimmedCount = await dimmed.count();
    expect(dimmedCount).toBeGreaterThan(0);
    expect(dimmedCount).toBeLessThan(totalBefore);
  });

  test("toggling a row hides its nodes", async ({ page }) => {
    await gotoGraph(page);

    const beforeSections = await page
      .locator('[data-node-kind="section"]')
      .count();
    expect(beforeSections).toBeGreaterThan(0);

    await page.getByTestId("graph-row-toggle-section").click();

    const sectionsAfter = await page
      .locator('[data-node-kind="section"]')
      .count();
    expect(sectionsAfter).toBe(0);
  });
});
