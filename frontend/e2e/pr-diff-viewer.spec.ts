import { expect, test } from "@playwright/test";

const baseURL = process.env.E2E_BASE_URL || "https://localhost:7893";

// Fixture for the @pierre/diffs PR diff viewer added in Phase 4 of NEURA-500.
// We mock the upstream /api/prs/* endpoints so the test runs without GitHub.

async function authenticateFixture(page: import("@playwright/test").Page) {
  await page.context().addCookies([
    {
      name: "better-auth.session_token",
      value: "pr-diff-fixture-session",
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
          token: "pr-diff-fixture-session",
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
}

const PR_COMPANION_FIXTURE = {
  number: 84,
  title: "PR diff viewer wiring",
  repository: "abhirupghosh/neura",
  author: "abhirup",
  state: "open",
  base_branch: "main",
  head_branch: "feat/pr-enhancements",
  opened_at: "2026-05-14T00:00:00.000Z",
  updated_at: "2026-05-14T00:00:00.000Z",
  commit_count: 4,
  github_url: "https://github.com/abhirupghosh/neura/pull/84",
  readiness: {
    status: "awaiting_approval",
    title: "Awaiting approvals",
    blockers: [],
    approvals: 0,
    changes_requested: 0,
    merge_conflicts: false,
    greptile_score: null,
    browser_test_status: null,
  },
  evidence_timeline: [],
  linked_work: [],
  artifacts: [],
  test_media: [],
  discussed_in: [],
  compiled_summary: [],
  per_asker_addenda: [],
};

const PR_FILES_FIXTURE = {
  files: [
    {
      filename: "frontend/src/components/pr-companion/diff/pr-diff-view.tsx",
      status: "added",
      additions: 12,
      deletions: 0,
      changes: 12,
      patch:
        "@@ -0,0 +1,12 @@\n+export function PrDiffView() {\n+  return <div>Hello diff</div>;\n+}\n",
      blob_url:
        "https://github.com/abhirupghosh/neura/blob/main/frontend/src/components/pr-companion/diff/pr-diff-view.tsx",
    },
    {
      filename: "frontend/src/lib/api/pr-diff.ts",
      status: "added",
      additions: 25,
      deletions: 0,
      changes: 25,
      patch:
        "@@ -0,0 +1,5 @@\n+export interface PRFile {\n+  filename: string;\n+  status: string;\n+}\n",
    },
    {
      filename: "frontend/package.json",
      status: "modified",
      additions: 2,
      deletions: 0,
      changes: 2,
      patch:
        '@@ -10,6 +10,8 @@\n   "dependencies": {\n+    "@pierre/diffs": "^1.1.22",\n+    "shiki": "^3.23.0",\n     "react": "19.2.3"\n   }\n',
    },
  ],
  has_more: false,
};

test.describe("PR diff viewer", () => {
  test("renders file tree and per-file diff sections", async ({ page }) => {
    await authenticateFixture(page);
    await page.route(
      "**/api/proxy/prs/abhirupghosh/neura/84",
      async (route) => {
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify(PR_COMPANION_FIXTURE),
        });
      }
    );
    await page.route(
      "**/api/proxy/prs/abhirupghosh/neura/84/files",
      async (route) => {
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify(PR_FILES_FIXTURE),
        });
      }
    );

    await page.goto("/pr/r/abhirupghosh/neura/84");

    const diffView = page.getByTestId("pr-diff-view");
    await expect(diffView).toBeVisible();
    await expect(diffView.getByRole("heading", { name: "Diff" })).toBeVisible();

    const tree = page.getByTestId("pr-file-tree");
    await expect(tree).toBeVisible();
    await expect(tree).toContainText("pr-diff-view.tsx");
    await expect(tree).toContainText("pr-diff.ts");
    await expect(tree).toContainText("package.json");

    // Each file fixture renders a section card.
    await expect(page.getByTestId("pr-diff-file-file-0")).toBeVisible();
    await expect(page.getByTestId("pr-diff-file-file-1")).toBeVisible();
    await expect(page.getByTestId("pr-diff-file-file-2")).toBeVisible();

    // Diff style + theme toggles are present.
    await expect(page.getByTestId("diff-style-split")).toBeVisible();
    await expect(page.getByTestId("diff-style-unified")).toBeVisible();
  });

  test("contains wide diff content without scrolling the viewport", async ({ page }) => {
    await authenticateFixture(page);
    await page.setViewportSize({ width: 1440, height: 950 });
    await page.route(
      "**/api/proxy/prs/abhirupghosh/neura/84",
      async (route) => {
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify(PR_COMPANION_FIXTURE),
        });
      }
    );
    await page.route(
      "**/api/proxy/prs/abhirupghosh/neura/84/files",
      async (route) => {
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({
            ...PR_FILES_FIXTURE,
            files: [
              {
                ...PR_FILES_FIXTURE.files[0],
                patch:
                  "@@ -0,0 +1,4 @@\n+export const veryLongLine = \"https://example.com/" +
                  "a".repeat(360) +
                  "\";\n+export function PrDiffView() {\n+  return <div>Hello diff</div>;\n+}\n",
              },
              ...PR_FILES_FIXTURE.files.slice(1),
            ],
          }),
        });
      }
    );

    await page.goto("/pr/r/abhirupghosh/neura/84");

    await expect(page.getByTestId("pr-diff-view")).toBeVisible();
    await expect(page.getByTestId("pr-diff-file-file-0")).toBeVisible();
    const widths = await page.evaluate(() => ({
      scrollWidth: document.documentElement.scrollWidth,
      clientWidth: document.documentElement.clientWidth,
    }));
    expect(widths.scrollWidth).toBeLessThanOrEqual(widths.clientWidth + 1);
  });

  test("switches to unified style below 900px viewport", async ({ page }) => {
    await authenticateFixture(page);
    await page.setViewportSize({ width: 800, height: 900 });
    await page.route(
      "**/api/proxy/prs/abhirupghosh/neura/84",
      async (route) => {
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify(PR_COMPANION_FIXTURE),
        });
      }
    );
    await page.route(
      "**/api/proxy/prs/abhirupghosh/neura/84/files",
      async (route) => {
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify(PR_FILES_FIXTURE),
        });
      }
    );

    await page.goto("/pr/r/abhirupghosh/neura/84");

    await expect(page.getByTestId("pr-diff-view")).toBeVisible();
    // When narrow, the unified pill should be pressed by default.
    await expect(page.getByTestId("diff-style-unified")).toHaveAttribute(
      "aria-pressed",
      "true"
    );
    await expect(page.getByTestId("diff-style-split")).toHaveAttribute(
      "aria-pressed",
      "false"
    );
  });

  test("scrolls to the file when the file-tree row is clicked", async ({ page }) => {
    await authenticateFixture(page);
    await page.route(
      "**/api/proxy/prs/abhirupghosh/neura/84",
      async (route) => {
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify(PR_COMPANION_FIXTURE),
        });
      }
    );
    await page.route(
      "**/api/proxy/prs/abhirupghosh/neura/84/files",
      async (route) => {
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify(PR_FILES_FIXTURE),
        });
      }
    );

    await page.goto("/pr/r/abhirupghosh/neura/84");

    await page.getByTestId("pr-file-tree-row-file-2").click();
    await expect(page.getByTestId("pr-file-tree-row-file-2")).toHaveAttribute(
      "aria-current",
      "true"
    );
  });
});
