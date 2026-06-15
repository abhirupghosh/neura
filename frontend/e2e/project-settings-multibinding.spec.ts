/**
 * PR #2 verification — project settings multi-binding redesign.
 *
 * NOT a committed CI spec; this is the mocked-proxy harness used to produce
 * vision-verifiable screenshots when the multi-binding backend endpoints are
 * not yet deployed (ADR 0026). It intercepts every /api/proxy/** call with an
 * in-memory project fixture so the real FastAPI backend + auth server are never
 * touched. Run with:
 *
 *   E2E_BASE_URL=http://127.0.0.1:7895 \
 *   E2E_OUTPUT_DIR=/tmp/neura-e2e/project-settings \
 *   bunx playwright test e2e/project-settings-multibinding.spec.ts --project=chromium
 */
import { expect, test } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";

const PROJECT_ID = "proj_demo";
const SHOT_DIR = process.env.E2E_SHOT_DIR || "/tmp/neura-e2e/project-settings";
fs.mkdirSync(SHOT_DIR, { recursive: true });

function shot(name: string) {
  return path.join(SHOT_DIR, name);
}

interface Binding {
  id: string;
  project_id: string;
  integration_type: string;
  label: string | null;
  config: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

function makeProject(bindings: Binding[]) {
  const by: Record<string, Binding[]> = {};
  for (const b of bindings) {
    (by[b.integration_type] ??= []).push(b);
  }
  return {
    project_id: PROJECT_ID,
    project_slug: "roadmap-automation",
    name: "Roadmap Automation",
    description: "Keeps the public roadmap in sync with shipped work.",
    linear_project_id: "",
    linear_team_id: "",
    workspace_root: "/work",
    branch_name: "main",
    integrations: bindings,
    integrations_by_type: by,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-06-01T00:00:00Z",
  };
}

test("settings: list, add GitHub repo, add Linear project, remove", async ({
  page,
}) => {
  // In-memory binding store, mutated by POST/DELETE handlers.
  let bindings: Binding[] = [
    {
      id: "int_gh_1",
      project_id: PROJECT_ID,
      integration_type: "github",
      label: null,
      config: {
        type: "github",
        repo_full_name: "platform/neura",
        repo_id: 1,
        default_branch: "main",
      },
      created_at: "2026-01-02T00:00:00Z",
      updated_at: "2026-01-02T00:00:00Z",
    },
    {
      id: "int_slack_1",
      project_id: PROJECT_ID,
      integration_type: "slack",
      label: null,
      config: { type: "slack", channel_id: "C123", channel_name: "eng-roadmap" },
      created_at: "2026-01-03T00:00:00Z",
      updated_at: "2026-01-03T00:00:00Z",
    },
  ];
  let nextId = 100;

  await page.route("**/api/proxy/**", async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    // proxyPath maps /api/foo → /api/proxy/foo, so the path here is
    // /api/proxy/<rest>. Strip the prefix to get the backend-relative path.
    const p = url.pathname.replace(/^\/api\/proxy/, "");
    const method = req.method();

    const json = (body: unknown, status = 200) =>
      route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(body),
      });

    // GET project
    if (method === "GET" && p === `/projects/${PROJECT_ID}`) {
      return json(makeProject(bindings));
    }
    // GET integrations list
    if (method === "GET" && p === `/projects/${PROJECT_ID}/integrations`) {
      return json(bindings);
    }
    // POST add integration
    if (method === "POST" && p === `/projects/${PROJECT_ID}/integrations`) {
      const data = JSON.parse(req.postData() || "{}");
      const b: Binding = {
        id: `int_${nextId++}`,
        project_id: PROJECT_ID,
        integration_type: data.type,
        label: data.label ?? null,
        config: { ...data },
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
      };
      bindings = [...bindings, b];
      return json(b, 201);
    }
    // DELETE integration
    const del = p.match(
      new RegExp(`^/projects/${PROJECT_ID}/integrations/(.+)$`),
    );
    if (method === "DELETE" && del) {
      bindings = bindings.filter((b) => b.id !== del[1]);
      return route.fulfill({ status: 204, body: "" });
    }
    // GitHub repos
    if (method === "GET" && p === "/github-app/repos") {
      return json([
        {
          id: 2,
          full_name: "platform/design-system",
          name: "design-system",
          description: "Canonical UI graph.",
          default_branch: "main",
          private: true,
          html_url: "https://github.com/abhirupghosh/design-system",
        },
        {
          id: 3,
          full_name: "platform/docs",
          name: "docs",
          description: null,
          default_branch: "trunk",
          private: false,
          html_url: "https://github.com/abhirupghosh/docs",
        },
      ]);
    }
    // Linear teams
    if (method === "GET" && p === "/linear/teams") {
      return json([{ id: "team_1", name: "Engineering", key: "ENG" }]);
    }
    // Linear projects
    if (method === "GET" && p === "/linear/projects") {
      return json([
        {
          id: "lp_42",
          name: "Q3 Roadmap",
          description: null,
          state: "started",
          url: "https://linear.app/x",
          team_ids: ["team_1"],
          team_names: ["Engineering"],
        },
      ]);
    }
    // Slack channels
    if (method === "GET" && p === "/slack/channels") {
      return json([
        { id: "C123", name: "eng-roadmap", is_private: false, num_members: 12 },
        { id: "C999", name: "releases", is_private: false, num_members: 30 },
      ]);
    }
    // Everything else the dashboard shell pings → empty.
    return json([]);
  });

  // The Next.js middleware (src/proxy.ts) does an optimistic cookie-PRESENCE
  // check only — full validation happens server-side in the proxy route, which
  // we fully mock above. Setting any session_token cookie satisfies the gate
  // so the protected route renders with our fixture data.
  const base = new URL(process.env.E2E_BASE_URL || "http://127.0.0.1:7895");
  await page.context().addCookies([
    {
      name: "better-auth.session_token",
      value: "e2e-fixture-session",
      domain: base.hostname,
      path: "/",
    },
  ]);

  await page.goto(`/projects/${PROJECT_ID}/settings`, {
    waitUntil: "domcontentloaded",
  });

  // --- State 1: initial load ---
  await expect(
    page.getByRole("heading", { name: "Project settings" }),
  ).toBeVisible();
  await expect(page.getByText("platform/neura")).toBeVisible();
  await expect(page.getByText("#eng-roadmap")).toBeVisible();
  await page.waitForTimeout(400);
  await page.screenshot({ path: shot("01-initial.png"), fullPage: true });

  // --- State 2: add a 2nd GitHub repo ---
  await page.getByRole("button", { name: "Add repository" }).click();
  await expect(page.getByPlaceholder("Search repositories")).toBeVisible();
  await page.screenshot({ path: shot("02-github-picker.png"), fullPage: true });
  await page.getByText("platform/design-system").click();
  await expect(page.getByText("platform/design-system")).toBeVisible();
  // Header count should now read "2 bound" in the GitHub card.
  await page.waitForTimeout(400);
  await page.screenshot({ path: shot("03-github-added.png"), fullPage: true });

  // --- State 3: add a Linear project ---
  // Scope to <main> so the sidebar's own project-switcher combobox is excluded.
  const content = page.getByRole("main");
  await page.getByRole("button", { name: "Add Linear project" }).click();
  // Team select → option (options render in a radix portal, queried globally).
  await content.getByRole("combobox").filter({ hasText: "Select a team" }).click();
  await page.getByRole("option", { name: /Engineering/ }).click();
  // Project select.
  await content
    .getByRole("combobox")
    .filter({ hasText: "Select a project" })
    .click();
  await page.getByRole("option", { name: "Q3 Roadmap" }).click();
  await page.getByRole("button", { name: "Add project" }).click();
  await expect(page.getByText("lp_42")).toBeVisible();
  await page.waitForTimeout(400);
  await page.screenshot({ path: shot("04-linear-added.png"), fullPage: true });

  // --- State 4: remove the Slack channel, confirm it persists ---
  await page.getByRole("button", { name: "Remove #eng-roadmap" }).click();
  await expect(page.getByText("#eng-roadmap")).toHaveCount(0);

  // Persistence assertion: re-read GET project; slack bucket must be empty
  // and github must hold 2 bindings.
  const persisted = await page.evaluate(async (id) => {
    const res = await fetch(`/api/proxy/projects/${id}`);
    return res.json();
  }, PROJECT_ID);
  expect(persisted.integrations_by_type.slack ?? []).toHaveLength(0);
  expect(persisted.integrations_by_type.github).toHaveLength(2);
  expect(persisted.integrations_by_type.linear).toHaveLength(1);

  await page.waitForTimeout(300);
  await page.screenshot({ path: shot("05-after-remove.png"), fullPage: true });
});
