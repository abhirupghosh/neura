import { expect, test } from "@playwright/test";
import type { MeetingPayload } from "../src/lib/types";

const baseURL = process.env.E2E_BASE_URL || "https://localhost:7893";

async function authenticateFixture(page: import("@playwright/test").Page) {
  await page.context().addCookies([
    {
      name: "better-auth.session_token",
      value: "meeting-intelligence-fixture-session",
      url: baseURL,
    },
  ]);
}

test("Meeting Intelligence shows action drafts and approves Linear write-back", async ({
  page,
}) => {
  await authenticateFixture(page);
  await page.route("**/api/auth/**", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        session: {
          id: "session-1",
          token: "meeting-intelligence-fixture-session",
          userId: "user-1",
          expiresAt: "2030-01-01T00:00:00.000Z",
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

  const meeting = structuredClone(meetingFixture);
  await page.route(
    "**/api/proxy/meetings/phase3-identity-resolver",
    async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(meeting),
      });
    },
  );
  await page.route(
    "**/api/proxy/meetings/phase3-identity-resolver/action-items/action-identity-resolver/approve",
    async (route) => {
      meeting.action_items![0] = {
        ...meeting.action_items![0],
        status: "approved",
        linear_issue: {
          id: "linear-draft-action-identity-resolver",
          identifier: "NEURA-DRAFT-1",
          title: meeting.action_items![0].title,
          url: "https://linear.app/platform/issue/NEURA-DRAFT-1/action-identity-resolver",
          labels: ["from-neura"],
          state: "draft",
        },
      };
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          meeting_id: meeting.id,
          action_item: meeting.action_items![0],
        }),
      });
    },
  );
  await page.route(
    "**/api/proxy/meetings/phase3-identity-resolver/preferences/briefs",
    async (route) => {
      const body = route.request().postDataJSON() as { enabled: boolean };
      meeting.preferences = { briefs_enabled: body.enabled };
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          meeting_id: meeting.id,
          preferences: meeting.preferences,
        }),
      });
    },
  );

  await page.goto("/meetings/phase3-identity-resolver");

  await expect(
    page.getByRole("heading", { name: "Identity resolver ship review" }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Action drafts" }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", {
      name: "Sapna to ship identity resolver by Friday",
    }),
  ).toBeVisible();
  await expect(
    page.getByText("Linear drafts require approval before write-back"),
  ).toBeVisible();
  await expect(
    page.getByRole("link", { name: "Notion meeting notes" }),
  ).toBeVisible();
  await expect(page.getByRole("link", { name: "Slack canvas" })).toBeVisible();

  await page.getByRole("button", { name: "Approve" }).click();

  await expect(
    page.getByText("Linear draft: NEURA-DRAFT-1 - from-neura"),
  ).toBeVisible();
  await expect(page.getByText("approved", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Discard" })).toBeDisabled();

  await page.getByRole("button", { name: "Turn off" }).click();
  await expect(page.getByText("Briefs off")).toBeVisible();
  await expect(page.getByRole("button", { name: "Turn on" })).toBeVisible();
});

test("Meeting Intelligence surfaces mutation failures", async ({ page }) => {
  await authenticateFixture(page);
  await page.route("**/api/auth/**", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        session: {
          id: "session-1",
          token: "meeting-intelligence-fixture-session",
          userId: "user-1",
          expiresAt: "2030-01-01T00:00:00.000Z",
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

  await page.route(
    "**/api/proxy/meetings/phase3-identity-resolver",
    async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(structuredClone(meetingFixture)),
      });
    },
  );
  await page.route(
    "**/api/proxy/meetings/phase3-identity-resolver/action-items/action-identity-resolver/approve",
    async (route) => {
      await route.fulfill({
        status: 409,
        contentType: "text/plain",
        body: "Approval conflict",
      });
    },
  );
  await page.route(
    "**/api/proxy/meetings/phase3-identity-resolver/preferences/briefs",
    async (route) => {
      await route.fulfill({
        status: 502,
        contentType: "text/plain",
        body: "Preference write unavailable",
      });
    },
  );

  await page.goto("/meetings/phase3-identity-resolver");
  await page.getByRole("button", { name: "Approve" }).click();
  await expect(page.getByRole("alert").getByText("Approval conflict")).toBeVisible();
  await expect(page.getByRole("button", { name: "Approve" })).toBeEnabled();

  await page.getByRole("button", { name: "Turn off" }).click();
  await expect(
    page.getByRole("alert").getByText("Preference write unavailable"),
  ).toBeVisible();
  await expect(page.getByRole("button", { name: "Turn off" })).toBeEnabled();
});

const meetingFixture: MeetingPayload = {
  id: "phase3-identity-resolver",
  title: "Identity resolver ship review",
  starts_at: "2030-01-01T18:00:00.000Z",
  duration_minutes: 30,
  location: "Zoom",
  attendees: [
    { id: "person-sapna-g", name: "Sapna G", role: "owner" },
    { id: "person-priya-acme", name: "Priya from Acme", role: "guest" },
  ],
  minutes: "TODO: Sapna to ship identity resolver by Friday.",
  decisions: [
    {
      id: "decision-meeting-action-loop",
      title: "Linear drafts require approval before write-back",
      status: "accepted",
    },
  ],
  action_items: [
    {
      id: "action-identity-resolver",
      title: "Sapna to ship identity resolver by Friday",
      assignee: "Sapna G",
      due: "Friday",
      status: "draft",
      source: "notion",
      linear_issue: null,
    },
  ],
  source_links: [
    {
      label: "Notion meeting notes",
      url: "https://notion.so/platform/phase3-identity-resolver",
      source_system: "notion",
    },
    {
      label: "Slack canvas",
      url: "https://neura.slack.com/docs/phase3-identity-resolver",
      source_system: "slack",
    },
  ],
  preferences: { briefs_enabled: true },
};
