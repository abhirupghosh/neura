import { expect, test } from "@playwright/test";

const URL_PATH = "/design-system/table";

// Lens 7 (Table) is a read-only grid backed by the foundation hooks
// (`@/lib/design-system/hooks`). These tests verify the contract a designer
// relies on: entity tabs, sort, search, schema-doc tooltips on column
// headers, and the empty-state behaviour for not-yet-seeded entities. The
// per-row assertions target slugs that the design-system Postgres seed is
// known to contain at the time of writing (56 components, 20 sections).

test.describe("design-system Table lens", () => {
  test.beforeEach(async ({ page, baseURL }) => {
    if (baseURL) {
      await page.context().addCookies([
        {
          name: "better-auth.session_token",
          value: "design-system-table-fixture",
          url: baseURL,
        },
      ]);
    }
    await page.goto(URL_PATH);
    await expect(
      page.getByRole("heading", { level: 1, name: "Table" })
    ).toBeVisible();
  });

  test("renders the seven entity tabs with live counts", async ({ page }) => {
    const tabs = page.getByTestId("entity-tabs");
    await expect(tabs).toBeVisible();
    await expect(page.getByTestId("entity-tab-components")).toBeVisible();
    await expect(page.getByTestId("entity-tab-sections")).toBeVisible();
    await expect(page.getByTestId("entity-tab-screens")).toBeVisible();
    await expect(page.getByTestId("entity-tab-pages")).toBeVisible();
    await expect(page.getByTestId("entity-tab-flows")).toBeVisible();
    await expect(page.getByTestId("entity-tab-tokens")).toBeVisible();
    await expect(page.getByTestId("entity-tab-sequences")).toBeVisible();

    await expect(
      page.getByTestId("entity-tab-count-components")
    ).toHaveText("56");
    await expect(
      page.getByTestId("entity-tab-count-sections")
    ).toHaveText("20");
    await expect(
      page.getByTestId("entity-tab-count-screens")
    ).toHaveText("0");
  });

  test("components tab loads rows", async ({ page }) => {
    await expect(page.getByTestId("components-table")).toBeVisible();
    // Page size is 50; we expect at least one well-known seed component.
    await expect(page.getByTestId("row-accordion")).toBeVisible();
    await expect(
      page.getByTestId("table-pagination-count")
    ).toContainText("of 56");
  });

  test("sorting by name reorders rows", async ({ page }) => {
    // Wait for SWR to populate the grid before sampling row order.
    await expect(page.getByTestId("row-accordion")).toBeVisible();

    // The backend returns components in alphabetical-by-name order by
    // default, so a single click on the name header (ascending) is a
    // no-op. Click twice to flip into descending order, then confirm
    // the first row materially changes.
    const firstSlugBefore = await page
      .getByTestId("components-table")
      .locator("tbody tr")
      .first()
      .getAttribute("data-testid");

    await page.getByTestId("column-header-name").click();
    await page.getByTestId("column-header-name").click();
    // Wait for sort to apply (TanStack mutates row order synchronously,
    // but Playwright still needs a tick).
    await page.waitForTimeout(50);

    const firstSlugAfter = await page
      .getByTestId("components-table")
      .locator("tbody tr")
      .first()
      .getAttribute("data-testid");

    expect(firstSlugBefore).not.toBeNull();
    expect(firstSlugAfter).not.toEqual(firstSlugBefore);
  });

  test("global search filters rows", async ({ page }) => {
    await page.getByTestId("table-global-search").fill("alert");
    await expect(page.getByTestId("row-alert")).toBeVisible();
    await expect(
      page.getByTestId("table-pagination-count")
    ).not.toContainText("of 56");
  });

  test("column header info tooltip surfaces the schema doc", async ({
    page,
  }) => {
    const trigger = page.getByTestId("column-info-slug");
    await trigger.scrollIntoViewIfNeeded();
    // Focus is the most reliable way to open a Radix Tooltip in headless
    // mode — `hover()` can race against the pointermove debounce.
    await trigger.focus();
    await trigger.hover();
    // Foundation schema-doc copy for `components.slug`: "short identifier".
    const tip = page
      .getByRole("tooltip")
      .filter({ hasText: "short identifier" });
    await expect(tip).toBeVisible();
  });

  test("switching to sections changes row content", async ({ page }) => {
    await page.getByTestId("entity-tab-sections").click();
    await expect(page.getByTestId("sections-table")).toBeVisible();
    await expect(page.getByTestId("row-dashboard-01")).toBeVisible();
    await expect(
      page.getByTestId("table-pagination-count")
    ).toContainText("of 20");
  });

  test("empty entity tab renders the empty-row state", async ({ page }) => {
    await page.getByTestId("entity-tab-screens").click();
    await expect(page.getByTestId("empty-table-screens")).toBeVisible();
    await expect(page.getByTestId("empty-row-screens")).toContainText(
      "No rows yet"
    );
  });
});
