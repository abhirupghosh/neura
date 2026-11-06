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

test.describe("source evidence accessibility gate", () => {
  test.beforeEach(async ({ page }) => {
    await page.context().addCookies([
      {
        name: "better-auth.session_token",
        value: "a11y-fixture-session",
        url: baseURL,
      },
    ]);
  });

  // compiled-truth stale banner (org-brain people UI) removed in PR4a.

  test("source pills and evidence drawer pass WCAG A/AA scans", async ({ page }) => {
    await page.goto("/source-pill-fixture");
    await expect(page.getByRole("button", { name: "Open slack evidence" })).toBeVisible();

    await expectNoA11yViolations(page, "source-pill fixture");

    // Hover also opens the sheet, whose overlay can intercept the following click.
    // Keyboard activation exercises the accessible trigger without that pointer race.
    await page.getByRole("button", { name: "Open 1 more evidence sources" }).focus();
    await page.keyboard.press("Enter");
    const drawer = page.getByRole("dialog", { name: "Fixture evidence" });
    await expect(drawer).toBeVisible();
    // Sheet enter uses opacity + transform transitions. Scanning mid-animation
    // blends semi-transparent text over the overlay and fails color-contrast
    // (axe reports washed greys like #9c9c9c on #f5f5f5). Wait until settled.
    await drawer.evaluate(async (el) => {
      const animations = el.getAnimations({ subtree: true });
      await Promise.all(animations.map((animation) => animation.finished.catch(() => undefined)));
    });

    await expectNoA11yViolations(page, "source-pill evidence drawer fixture");
  });
});
