import { expect, test } from "@playwright/test";

const baseURL = process.env.E2E_BASE_URL || "https://localhost:7893";

// Storybook is not configured in this repo. The state-matrix fixture route is
// the durable Storybook-equivalent coverage for the rev 7 PR Companion states.

async function authenticateFixture(page: import("@playwright/test").Page) {
  await page.context().addCookies([
    {
      name: "better-auth.session_token",
      value: "pr-companion-fixture-session",
      url: baseURL,
    },
  ]);
}

test("PR Companion renders required sections and personal addenda boundary", async ({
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
  await expect(
    page.getByRole("heading", { name: "Artifacts", exact: true })
  ).toBeVisible();
  await expect(page.getByRole("heading", { name: "Test Media" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Discussed In" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Compiled Summary" })).toBeVisible();

  const sourceRail = page.getByTestId("pr-companion-source-rail");
  await expect(sourceRail).toBeVisible();
  await expect(sourceRail.getByRole("heading", { name: "Source Drawer" })).toBeVisible();
  await expect(sourceRail.getByTestId("source-rail-artifacts")).toContainText(
    "Org brain design doc"
  );
  await expect(sourceRail.getByTestId("source-rail-related-prs")).toContainText(
    "PR #287"
  );
  await expect(sourceRail.getByTestId("source-rail-linear")).toContainText(
    "NEURA-287 Identity resolver"
  );
  await expect(sourceRail.getByTestId("source-rail-contributors")).toContainText(
    "Sapna G"
  );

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

test("PR Companion fixture covers rev 7 state matrix and readiness variants", async ({
  page,
}) => {
  await authenticateFixture(page);
  await page.goto("/pr-companion-state-fixture");

  await expect(page.getByTestId("pr-companion-state-fixture")).toBeVisible();

  const loading = page.getByTestId("pr-companion-state-loading");
  await expect(loading).toContainText("Building your companion");
  await expect(loading).toContainText("timeline scaffold");

  await expect(page.getByTestId("pr-companion-state-ready")).toContainText(
    "Ready to merge"
  );
  await expect(
    page.getByTestId("pr-companion-state-approved-with-comments")
  ).toContainText("Approved with comments");
  await expect(page.getByTestId("pr-companion-state-awaiting-approval")).toContainText(
    "Awaiting approvals"
  );
  await expect(page.getByTestId("pr-companion-state-not-ready")).toContainText(
    "Not ready to merge"
  );
  await expect(page.getByTestId("pr-companion-state-blocked")).toContainText("Blocked");
  await expect(page.getByTestId("pr-companion-state-merged")).toContainText(
    "PR merged"
  );
  await expect(page.getByTestId("pr-companion-state-closed")).toContainText(
    "PR closed without merge"
  );
  await expect(page.getByTestId("pr-companion-state-draft")).toContainText("Draft PR");
  await expect(page.getByTestId("pr-companion-state-conflicts")).toContainText(
    "Merge conflicts"
  );

  const notReady = page.getByTestId("pr-companion-state-not-ready");
  await expect(notReady).toContainText("No Linear tickets linked. Search to link");
  await expect(notReady.getByTestId("test-media-status-failed")).toHaveClass(
    /text-surface-error-foreground/
  );
  await expect(notReady.getByRole("link", { name: "Watch video" })).toHaveAttribute(
    "href",
    "https://media.example.com/pr-287-failed.mp4"
  );
  await expect(notReady).toContainText("Test failed at step 4 of 7");
  await expect(notReady.getByTestId("source-rail-linear")).toContainText(
    "No Linear tickets linked. Search to link"
  );

  const emptyGreptile = page.getByTestId("pr-companion-state-empty-greptile");
  await expect(emptyGreptile.getByTestId("greptile-review-empty")).toContainText(
    "No automated review yet"
  );

  await expect(page.getByTestId("pr-companion-state-no-discussions")).toContainText(
    "No meetings reference this PR yet"
  );

  const addenda = page
    .getByTestId("pr-companion-state-ready")
    .getByTestId("per-asker-addenda");
  await expect(addenda).toHaveClass(/bg-surface-personal/);
  await expect(addenda).toHaveClass(/border-l-surface-success-border/);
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
  linked_work: [
    {
      id: "linear-neura-287",
      title: "NEURA-287 Identity resolver",
      description: "Linear ticket linked to this PR for Phase 2a.",
      status: "in review",
      url: "https://linear.example.com/platform/issue/NEURA-287",
      sources: [
        {
          ...githubSource,
          id: "linear-ticket-source",
          source_system: "linear",
          source_label: "linear",
          metadata: "NEURA-287",
          source_url: "https://linear.example.com/platform/issue/NEURA-287",
        },
      ],
    },
  ],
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
      caption: "Test failed at step 4 of 7. Watch video ->",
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
