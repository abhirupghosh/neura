import { expect, test } from "@playwright/test";

const baseURL = process.env.E2E_BASE_URL || "https://localhost:7893";

test("PR Companion renders required sections and personal addenda boundary", async ({
  page,
}) => {
  await page.context().addCookies([
    {
      name: "better-auth.session_token",
      value: "pr-companion-fixture-session",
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
          token: "pr-companion-fixture-session",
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
  await page.route("**/api/proxy/prs/287", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(prCompanionFixture),
    });
  });

  await page.goto("/pr/287");

  await expect(page.getByRole("heading", { name: "Not ready to merge" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Evidence Timeline" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Linked Work" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Artifacts" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Test Media" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Discussed In" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Compiled Summary" })).toBeVisible();

  const addenda = page.getByTestId("per-asker-addenda");
  await expect(addenda).toBeVisible();
  await expect(addenda).toContainText("Per-Asker Addenda");
  await expect(addenda).toContainText("Visible only to you");
  await expect(addenda).toHaveClass(/bg-surface-personal/);
  await expect(addenda).toHaveClass(/border-l-surface-success-border/);

  const summary = page.locator("section", {
    has: page.getByRole("heading", { name: "Compiled Summary" }),
  });
  await summary.getByRole("button", { name: "Open github evidence" }).click();
  const drawer = page.getByRole("dialog", { name: "Compiled summary evidence" });
  await expect(drawer).toBeVisible();
  await expect(drawer).toContainText("PR #287 diff");
  await expect(drawer).toContainText("Open in source system");
  await expect(drawer).toContainText("Mark this as wrong");
});

const githubSource = {
  id: "github-pr-287",
  source_system: "github",
  source_label: "github",
  metadata: "PR #287 diff",
  timestamp: "2026-05-10T20:00:00.000Z",
  excerpt: "PR #287 adds the identity resolver and updates the PR Companion route.",
  source_url: "https://github.example.com/abhirupghosh/neura/pull/287",
  confidence: 0.96,
  status: "default",
};

const prCompanionFixture = {
  number: 287,
  title: "Add identity resolver",
  repository: "abhirupghosh/neura",
  author: "Sapna G",
  state: "open",
  base_branch: "main",
  head_branch: "feat/identity-resolver",
  opened_at: "2026-05-10T19:00:00.000Z",
  updated_at: "2026-05-10T20:00:00.000Z",
  commit_count: 12,
  github_url: "https://github.example.com/abhirupghosh/neura/pull/287",
  readiness: {
    status: "not_ready",
    title: "Not ready to merge",
    blockers: [
      "Greptile critical issues",
      "Browser test failed step 4/7",
      "No Linear ticket linked",
    ],
    approvals: 0,
    changes_requested: 1,
    merge_conflicts: false,
    greptile_score: 2.7,
    browser_test_status: "failed",
  },
  evidence_timeline: [
    {
      id: "opened",
      occurred_at: "2026-05-10T19:00:00.000Z",
      title: "PR opened",
      description: "Sapna G opened this PR against main.",
      source: githubSource,
    },
  ],
  linked_work: [],
  artifacts: [
    {
      id: "design-doc",
      title: "Org brain design doc",
      description: "Phase 2a PR Companion IA.",
      status: "current",
      url: "https://docs.example.com/neura-org-brain",
      sources: [githubSource],
    },
  ],
  test_media: [
    {
      id: "browser-mp4",
      title: "Browser E2E MP4",
      status: "failed",
      caption: "Test failed at step 4/7",
      media_url: "https://media.example.com/pr-287.mp4",
      greptile_score: 2.7,
      sources: [githubSource],
    },
  ],
  discussed_in: [
    {
      id: "slack-thread",
      title: "#neura-dev PR review thread",
      location: "Slack",
      occurred_at: "2026-05-10T20:10:00.000Z",
      url: "https://slack.example.com/thread",
      sources: [
        {
          ...githubSource,
          id: "slack-thread-source",
          source_system: "slack",
          source_label: "slack",
          metadata: "#neura-dev",
        },
      ],
    },
  ],
  compiled_summary: [
    {
      id: "summary-claim-1",
      text: "This PR adds the PR Companion route and the first review decision surface.",
      sources: [githubSource],
    },
  ],
  per_asker_addenda: [
    {
      id: "asker-1",
      text: "You discussed the no-Linear-ticket blocker with Sapna yesterday.",
      reason: "You are a participant in the private review thread.",
      sources: [
        {
          ...githubSource,
          id: "slack-personal-source",
          source_system: "slack",
          source_label: "slack",
          metadata: "private review thread",
        },
      ],
    },
  ],
};
