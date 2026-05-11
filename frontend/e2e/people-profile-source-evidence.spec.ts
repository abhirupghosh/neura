import { expect, test } from "@playwright/test";

const baseURL = process.env.E2E_BASE_URL || "https://localhost:7893";

test("people profile renders mailbox and Railway source evidence", async ({ page }) => {
  await page.context().addCookies([
    {
      name: "better-auth.session_token",
      value: "people-profile-source-fixture-session",
      url: baseURL,
    },
  ]);
  await page.route("**/api/auth/**", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        session: {
          id: "session-1",
          token: "people-profile-source-fixture-session",
          userId: "user-1",
          expiresAt: "2026-05-12T00:00:00.000Z",
        },
        user: {
          id: "user-1",
          name: "Codex E2E",
          email: "codex-e2e@abhirupghosh.com",
          role: "admin",
          isActive: true,
        },
      }),
    });
  });
  await page.route("**/api/proxy/entities/sapna-g", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        id: "entity-1",
        tenant_id: "platform",
        entity_type: "person",
        slug: "sapna-g",
        display_name: "Sapna G",
        aliases: ["sapna"],
        properties: {
          email: "sapna.g@abhirupghosh.com",
          source_mix: [
            "teams",
            "outlook_calendar",
            "outlook_mailbox",
            "figma",
            "railway",
          ],
        },
        compiled_truth_dirty: false,
        last_refresh_at: "2026-05-10T12:00:00.000Z",
        created_at: "2026-05-10T12:00:00.000Z",
        updated_at: "2026-05-10T12:05:00.000Z",
      }),
    });
  });

  await page.goto("/people/sapna-g");

  await expect(page.getByRole("heading", { name: "Sapna G" })).toBeVisible();
  await expect(page.getByText("Outlook Mailbox", { exact: true })).toBeVisible();
  await expect(page.getByText("Outlook Mailbox signal is present")).toBeVisible();
  await expect(page.getByText("Railway", { exact: true })).toBeVisible();
  await expect(page.getByText("Railway signal is present")).toBeVisible();
});
