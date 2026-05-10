import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

const wcagAATags = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"];
const baseURL = process.env.A11Y_BASE_URL || "http://127.0.0.1:7891";

async function expectNoA11yViolations(page: Page, label: string) {
  const results = await new AxeBuilder({ page }).withTags(wcagAATags).analyze();

  expect(
    results.violations,
    [
      `${label} has WCAG A/AA accessibility violations:`,
      ...results.violations.map((violation) => {
        const targets = violation.nodes
          .flatMap((node) => node.target)
          .slice(0, 5)
          .join(", ");
        return `- ${violation.id}: ${violation.help} (${targets})`;
      }),
    ].join("\n")
  ).toEqual([]);
}

test.describe("org-brain accessibility gate", () => {
  test.beforeEach(async ({ page }) => {
    await page.context().addCookies([
      {
        name: "better-auth.session_token",
        value: "a11y-fixture-session",
        url: baseURL,
      },
    ]);
  });

  test("compiled-truth stale banner passes WCAG A/AA scan", async ({ page }) => {
    await page.goto("/compiled-truth-stale-fixture");
    await expect(page.getByRole("status")).toContainText("Updating from new signals");

    await expectNoA11yViolations(page, "compiled-truth stale banner fixture");
  });

  test("source pills and evidence drawer pass WCAG A/AA scans", async ({ page }) => {
    await page.goto("/source-pill-fixture");
    await expect(page.getByRole("button", { name: "Open slack evidence" })).toBeVisible();

    await expectNoA11yViolations(page, "source-pill fixture");

    await page.getByRole("button", { name: "Open 1 more evidence sources" }).click();
    await expect(page.getByRole("dialog", { name: "Fixture evidence" })).toBeVisible();

    await expectNoA11yViolations(page, "source-pill evidence drawer fixture");
  });
});
