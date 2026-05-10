import { expect, test } from "@playwright/test";

// Storybook is not configured in this repo. This focused fixture covers the
// reusable source-pill and evidence-drawer behavior through the existing
// Playwright frontend harness.

test("source pills open the evidence drawer and expose correction actions", async ({
  page,
}) => {
  await page.context().addCookies([
    {
      name: "better-auth.session_token",
      value: "source-pill-fixture-session",
      url: process.env.E2E_BASE_URL || "https://localhost:7893",
    },
  ]);
  await page.goto("/source-pill-fixture");

  await expect(page.getByRole("button", { name: "Open slack evidence" })).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Open linear evidence" })
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Open 1 more evidence sources" })
  ).toHaveText("+1");

  await page.getByRole("button", { name: "Open 1 more evidence sources" }).click();

  const drawer = page.getByRole("dialog", { name: "Fixture evidence" });
  await expect(drawer).toBeVisible();
  await expect(drawer).toContainText("GitHub");
  await expect(drawer).toContainText("docs/designs/neura-org-brain.md");
  await expect(drawer).toContainText("Open in source system");
  await expect(drawer).toContainText("Mark this as wrong");

  await drawer.getByRole("button", { name: "show full" }).first().click();
  await expect(drawer).toContainText("manual override routing");

  await drawer.getByRole("button", { name: "Mark this as wrong" }).first().click();
  await expect(page.getByTestId("marked-source")).toHaveText("github-design");

  await page.keyboard.press("Escape");
  await expect(drawer).toBeHidden();
});
