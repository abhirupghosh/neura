import { expect, test, type Page } from "@playwright/test";

/**
 * neura-review panel on the PR Companion page (live contract 3.7, S13).
 *
 * The auth session, the companion payload and the review panel API are
 * fixtures, so this runs against any local frontend. The live e2e proof
 * (contract section 7) runs the same assertions against the Daytona stack.
 */

const baseURL = process.env.E2E_BASE_URL || "https://localhost:7893";
const FIX = "b".repeat(40);

async function signIn(page: Page) {
  await page.context().addCookies([
    { name: "better-auth.session_token", value: "review-panel-fixture", url: baseURL },
  ]);
  await page.route("**/api/auth/**", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        session: {
          id: "session-1",
          token: "review-panel-fixture",
          userId: "user-1",
          expiresAt: "2099-01-01T00:00:00.000Z",
        },
        user: {
          id: "user-1",
          name: "Review E2E",
          email: "codex-e2e@abhirupghosh.com",
          role: "viewer",
          isActive: true,
        },
      }),
    })
  );
}

const companion = {
  number: 287,
  title: "Seeded defects",
  repository: "abhirupghosh/neura",
  author: "e2e",
  state: "open",
  base_branch: "main",
  head_branch: "feat/seeded",
  opened_at: "2026-10-31T09:00:00.000Z",
  updated_at: "2026-10-31T10:00:00.000Z",
  commit_count: 2,
  github_url: "https://github.com/abhirupghosh/neura/pull/287",
};

const panel = {
  repo: "abhirupghosh/neura",
  pr_number: 287,
  run: {
    id: "run-1",
    status: "completed",
    status_reason: null,
    head_sha: "a".repeat(40),
    base_sha: "c".repeat(40),
    score: 3,
    runner: "claude",
    model: "opus",
    mode: "full",
    trigger: "ready_for_review",
    summary_md: "Two findings on the seeded package.",
    findings_count: 2,
    files_total: 4,
    files_reviewed: 4,
    usage: { tokens_in: 52000, tokens_out: 4100, turns: 14 },
    created_at: "2026-10-31T10:00:00Z",
    posted_at: "2026-10-31T10:01:00Z",
  },
  findings: [
    {
      id: "f1",
      fingerprint: "0123456789abcdef",
      severity: "P1",
      category: "logic",
      title: "parse() dereferences a None header",
      status: "disputed",
      status_source: "reply",
      status_reason: "author says it is guarded upstream",
      blocking: true,
      path: "pkg/parse.py",
      start_line: 41,
      end_line: 44,
      github_comment_url: "https://github.com/abhirupghosh/neura/pull/287#discussion_r1",
      resolved_by_bot_sha: null,
      disputed_by_human: true,
      explanation_md: "The header is optional in the RFC, so None reaches line 42.",
      explanation_is_fallback: false,
      events: [
        { seq: 0, event: "created", actor: null, payload: {}, created_at: "2026-10-31T10:00:00Z" },
        { seq: 1, event: "explanation", actor: "neura[bot]", payload: {}, created_at: "2026-10-31T10:05:00Z" },
        { seq: 2, event: "disputed", actor: "e2e", payload: { reason: "guarded upstream" }, created_at: "2026-10-31T10:07:00Z" },
      ],
    },
    {
      id: "f2",
      fingerprint: "fedcba9876543210",
      severity: "P2",
      category: "bounds",
      title: "Off by one in window()",
      status: "fixed",
      status_source: "verifier_recheck",
      status_reason: null,
      blocking: false,
      path: "pkg/window.py",
      start_line: 9,
      end_line: 9,
      github_comment_url: null,
      resolved_by_bot_sha: FIX,
      disputed_by_human: false,
      explanation_md: "range(n) skips the last element.",
      explanation_is_fallback: true,
      events: [
        { seq: 0, event: "created", actor: null, payload: {}, created_at: "2026-10-31T10:00:00Z" },
        { seq: 1, event: "fixed", actor: "neura[bot]", payload: { fixed_sha: FIX }, created_at: "2026-10-31T10:20:00Z" },
      ],
    },
  ],
  jobs: [
    { id: "j2", kind: "recheck", status: "succeeded", reason: null, head_sha: FIX, created_at: "2026-10-31T10:19:00Z", updated_at: null },
    { id: "j1", kind: "review", status: "succeeded", reason: null, head_sha: "a".repeat(40), created_at: "2026-10-31T10:00:00Z", updated_at: null },
  ],
};

test("PR Companion shows the neura-review panel", async ({ page }) => {
  await signIn(page);
  await page.route("**/api/proxy/prs/287", (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(companion) })
  );
  await page.route("**/api/proxy/reviews/panel/abhirupghosh/neura/287", (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(panel) })
  );

  await page.goto("/pr/287");

  const section = page.getByTestId("neura-review-panel");
  await expect(section).toBeVisible();
  await expect(section.getByRole("heading", { name: "neura-review" })).toBeVisible();
  await expect(section.getByTestId("review-run-score")).toHaveText("Score 3/5");
  await expect(section.getByTestId("review-open-count")).toHaveText("1 open of 2");
  await expect(section.getByTestId("review-run-usage")).toContainText("52,000 in");

  const disputed = section.getByTestId("review-finding-0123456789abcdef");
  await expect(disputed.getByTestId("review-finding-status")).toHaveText("Disputed");
  await expect(disputed).toContainText("Disputed by a human");
  await expect(disputed.getByTestId("review-finding-explanation")).toContainText(
    "optional in the RFC"
  );
  await expect(disputed.getByRole("link", { name: /Thread on GitHub/ })).toHaveAttribute(
    "href",
    /discussion_r1$/
  );

  const fixed = section.getByTestId("review-finding-fedcba9876543210");
  await expect(fixed.getByTestId("review-finding-status")).toHaveText("Fixed");
  await expect(fixed.getByTestId("review-finding-fixed-in")).toHaveText("Fixed in bbbbbbb");
  await expect(fixed.locator('[data-event="fixed"]')).toContainText("bbbbbbb");

  await section.getByTestId("review-jobs").locator("summary").click();
  await expect(section.getByTestId("review-jobs")).toContainText("recheck");

  if (process.env.E2E_SCREENSHOT_DIR) {
    await section.screenshot({ path: `${process.env.E2E_SCREENSHOT_DIR}/review-panel.png` });
  }
});

test("panel stays hidden for a PR neura-review never saw", async ({ page }) => {
  await signIn(page);
  await page.route("**/api/proxy/prs/287", (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(companion) })
  );
  await page.route("**/api/proxy/reviews/panel/**", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ repo: "x/y", pr_number: 287, run: null, findings: [], jobs: [] }),
    })
  );
  const panelRequest = page.waitForResponse("**/api/proxy/reviews/panel/**");
  await page.goto("/pr/287");
  await panelRequest;
  await expect(page.getByRole("heading", { name: "Evidence Timeline" })).toBeVisible();
  await expect(page.getByTestId("neura-review-panel")).toHaveCount(0);
});
