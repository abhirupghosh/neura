import { expect, test, type Page } from "@playwright/test";

import { NOW, OWN_ID, PEOPLE, fulfil, type Scenario } from "./fixtures/productivity-fixtures";

/**
 * Visual regression pass for the `/productivity` dashboard (project 032).
 *
 * Drives the real pages with `/api/proxy/productivity/**` intercepted and
 * answered from production-scale synthetic data (see
 * `fixtures/productivity-fixtures.ts`), so no backend or real session is
 * needed. Captures every tab for an admin viewing the whole team and a
 * non-admin viewing themselves, at desktop and phone widths, plus dark mode
 * and the empty / loading / error states.
 *
 * Asserts the one layout rule that regresses silently: the document never
 * scrolls sideways. Wide tables must scroll inside their own container.
 *
 *   E2E_BASE_URL=http://127.0.0.1:7911 E2E_RECORD_VIDEO=off \
 *     npx playwright test e2e/productivity-visual.spec.ts
 */

const OUT = process.env.PRODUCTIVITY_SCREENSHOT_DIR || "/tmp/neura-e2e/productivity-visual";

const TABS = [
  { slug: "overview", path: "/productivity" },
  { slug: "trends", path: "/productivity/trends" },
  { slug: "patterns", path: "/productivity/patterns" },
  { slug: "repos", path: "/productivity/repos" },
  { slug: "questions", path: "/productivity/questions" },
  { slug: "output", path: "/productivity/output" },
  { slug: "prompts", path: "/productivity/prompts" },
  { slug: "sessions", path: "/productivity/sessions" },
] as const;

const VIEWPORTS = {
  desktop: { width: 1440, height: 900 },
  mobile: { width: 390, height: 844 },
} as const;

type Role = "admin" | "self";

async function setup(page: Page, role: Role, scenario: Scenario, theme: "light" | "dark" = "light") {
  await page.clock.setFixedTime(NOW);
  const base = process.env.E2E_BASE_URL || "https://localhost:7893";
  // `proxy.ts` only checks the cookie is present (see transcripts-ia.spec.ts).
  await page.context().addCookies([
    { name: "better-auth.session_token", value: "productivity-visual", url: base },
  ]);
  await page.addInitScript((t) => localStorage.setItem("neura-theme", t), theme);
  await page.route("**/api/auth/get-session**", (route) =>
    route.fulfill({
      contentType: "application/json",
      body: JSON.stringify({
        session: { id: "s", userId: OWN_ID, expiresAt: "2099-01-01T00:00:00Z" },
        user: { id: OWN_ID, email: PEOPLE[0].email, name: PEOPLE[0].display_name },
      }),
    }),
  );
  // Anything else the chrome asks the backend for: empty, never an error toast.
  await page.route("**/api/proxy/**", (route) =>
    route.fulfill({ contentType: "application/json", body: "{}" }),
  );
  await page.route("**/api/proxy/productivity/**", (route) => fulfil(route, role === "admin", scenario));
}

test("metric (i) shows its definition on hover, keyboard focus and tap", async ({ page, browser }) => {
  await setup(page, "admin", "data");
  await page.setViewportSize(VIEWPORTS.desktop);
  await page.goto(`/productivity${query("admin")}`);
  await settle(page, "data");

  const info = page.getByRole("button", { name: "About Active days" }).first();
  const definition = page.locator("[data-slot=metric-info-content]");

  await info.hover();
  await expect(definition).toBeVisible();
  await expect(definition).toHaveText("Days with at least one human prompt.");
  await page.screenshot({ path: `${OUT}/tooltip.png` });

  // Clicking must not dismiss it (the Base UI tooltip closed on press).
  await info.click();
  await expect(definition).toBeVisible();
  await page.keyboard.press("Escape");
  await page.mouse.move(0, 0);
  await expect(definition).toHaveCount(0);

  // Keyboard: Shift+Tab back onto the (i) from the next one.
  await page.getByRole("button", { name: "About Human prompts" }).first().focus();
  await page.keyboard.press("Shift+Tab");
  await expect(info).toBeFocused();
  await expect(definition).toHaveText("Days with at least one human prompt.");
  await page.screenshot({ path: `${OUT}/tooltip-focus.png` });
  await page.keyboard.press("Tab");
  await expect(definition).not.toHaveText("Days with at least one human prompt.");

  // Touch: a tap opens it (phones have no hover).
  const ctx = await browser.newContext({
    baseURL: process.env.E2E_BASE_URL || "https://localhost:7893",
    ignoreHTTPSErrors: true,
    hasTouch: true,
    isMobile: true,
    viewport: VIEWPORTS.mobile,
  });
  const phone = await ctx.newPage();
  await setup(phone, "admin", "data");
  await phone.goto(`/productivity${query("admin")}`);
  await settle(phone, "data");
  await phone.getByRole("button", { name: "About Active days" }).first().tap();
  await expect(phone.locator("[data-slot=metric-info-content]")).toHaveText(
    "Days with at least one human prompt.",
  );
  await phone.screenshot({ path: `${OUT}/tooltip-tap.png` });
  await ctx.close();
});

function query(role: Role, extra = ""): string {
  const base = role === "admin" ? "?u=all&range=90d" : "?range=90d";
  return base + extra;
}

/** Full-page capture. On desktop the scroll container is `<main>`, not the document. */
async function capture(page: Page, file: string, viewport: { width: number; height: number }) {
  const h = await page.evaluate(() => {
    const main = document.querySelector("main");
    return Math.max(document.documentElement.scrollHeight, main ? main.scrollHeight + 8 : 0);
  });
  await page.setViewportSize({ width: viewport.width, height: Math.max(viewport.height, h) });
  await page.screenshot({ path: `${OUT}/${file}.png`, fullPage: true });
  await page.setViewportSize(viewport);
}

async function settle(page: Page, scenario: Scenario) {
  await expect(page.getByRole("heading", { name: "Productivity", level: 1 })).toBeVisible();
  if (scenario === "data") {
    await expect(page.getByTestId("panel-skeleton")).toHaveCount(0, { timeout: 30_000 });
  }
  await page.waitForTimeout(400);
}

async function assertNoSidewaysScroll(page: Page) {
  const overflow = await page.evaluate(() => {
    const doc = document.documentElement;
    const main = document.querySelector("main");
    // Name the widest offenders so a failure says *what* pokes out.
    const offenders = Array.from(document.querySelectorAll<HTMLElement>("body *"))
      .filter((el) => el.getBoundingClientRect().right > doc.clientWidth + 1)
      .filter((el) => !el.closest("[data-slot=table-container], .overflow-x-auto, nav"))
      .slice(0, 5)
      .map((el) => `${el.tagName.toLowerCase()}.${String(el.className).slice(0, 60)}`);
    return {
      doc: doc.scrollWidth - doc.clientWidth,
      main: main ? main.scrollWidth - main.clientWidth : 0,
      offenders,
    };
  });
  const where = `${page.url()} ${overflow.offenders.join(" | ")}`;
  expect(overflow.doc, `document scrolls sideways: ${where}`).toBeLessThanOrEqual(1);
  expect(overflow.main, `<main> scrolls sideways: ${where}`).toBeLessThanOrEqual(1);
}

for (const role of ["admin", "self"] as const) {
  for (const [vpName, viewport] of Object.entries(VIEWPORTS)) {
    test(`${role} ${vpName}: every tab renders with data`, async ({ page }) => {
      await setup(page, role, "data");
      await page.setViewportSize(viewport);
      for (const tab of TABS) {
        await page.goto(tab.path + query(role));
        await settle(page, "data");
        await assertNoSidewaysScroll(page);
        await capture(page, `${role}-${vpName}-${tab.slug}`, viewport);
      }
    });
  }
}

test("admin trends: org total and hourly grain", async ({ page }) => {
  await setup(page, "admin", "data");
  const vp = VIEWPORTS.desktop;
  await page.setViewportSize(vp);
  await page.goto(`/productivity/trends${query("admin", "&org=1&m=human_prompts,engaged_hours")}`);
  await settle(page, "data");
  await capture(page, "admin-desktop-trends-org", vp);
  await page.goto(`/productivity/trends?u=all&range=30d&grain=hour&tz=Asia/Kolkata&m=human_prompts`);
  await settle(page, "data");
  await capture(page, "admin-desktop-trends-hourly-ist", vp);
  await page.goto(`/productivity/trends${query("admin", "&grain=week&chart=bar&m=agent_hours_per_engaged_hour,avg_prompt_chars")}`);
  await settle(page, "data");
  await capture(page, "admin-desktop-trends-weekly-bar", vp);
});

for (const theme of ["dark"] as const) {
  test(`admin ${theme}: overview, trends, patterns`, async ({ page }) => {
    await setup(page, "admin", "data", theme);
    for (const [vpName, vp] of Object.entries(VIEWPORTS)) {
      await page.setViewportSize(vp);
      for (const slug of ["overview", "trends", "patterns"] as const) {
        const tab = TABS.find((t) => t.slug === slug)!;
        await page.goto(tab.path + query("admin"));
        await settle(page, "data");
        await expect(page.locator("html")).toHaveClass(/\bdark\b/);
        await capture(page, `admin-${vpName}-${slug}-${theme}`, vp);
      }
    }
  });
}

/**
 * Insight panels (project 033): the drawer, compare modes and lens swaps,
 * for both roles, both widths and both themes. Drawer shots are viewport
 * captures (the sheet is fixed; a full-page capture would stretch it).
 */
const INSIGHT_VIEWS = [
  { slug: "prompts-drawer", path: "/productivity/prompts", extra: "&ip=clarity&ik=says_how_to_verify", drawer: true },
  { slug: "prompts-impact-thirds", path: "/productivity/prompts", extra: "&ip=clarity&il=impact&ic=thirds", drawer: false },
  { slug: "sessions-team", path: "/productivity/sessions", extra: "&ic=team", drawer: false },
  { slug: "sessions-drawer", path: "/productivity/sessions", extra: "&ip=sessions&ik=abandoned", drawer: true },
  { slug: "output-causes-drawer", path: "/productivity/output", extra: "&ip=review&ik=spec_gap", drawer: true },
  { slug: "output-themes-drawer", path: "/productivity/output", extra: "&ip=review&il=themes&ik=theme-null-neura-py", drawer: true },
] as const;

for (const role of ["admin", "self"] as const) {
  for (const theme of ["light", "dark"] as const) {
    test(`insights ${role} ${theme}: panels, compare modes and drawers`, async ({ page }) => {
      await setup(page, role, "data", theme);
      for (const [vpName, vp] of Object.entries(VIEWPORTS)) {
        await page.setViewportSize(vp);
        for (const view of INSIGHT_VIEWS) {
          await page.goto(view.path + query(role, view.extra));
          await settle(page, "data");
          const drawer = page.getByTestId("insight-drawer");
          if (view.drawer) {
            await expect(drawer).toBeVisible();
            await expect(drawer.getByTestId("drawer-skeleton")).toHaveCount(0, { timeout: 30_000 });
            await page.waitForTimeout(300);
            await page.screenshot({ path: `${OUT}/insights-${role}-${vpName}-${theme}-${view.slug}.png` });
          } else {
            await expect(drawer).toHaveCount(0);
            await assertNoSidewaysScroll(page);
            await capture(page, `insights-${role}-${vpName}-${theme}-${view.slug}`, vp);
          }
        }
      }
    });
  }
}

test("insights: lens swap keeps the layout; bar click opens the drawer; copy the draft", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await setup(page, "self", "data");
  await page.setViewportSize(VIEWPORTS.desktop);
  await page.goto(`/productivity/output${query("self")}`);
  await settle(page, "data");
  const panel = page.getByTestId("insight-review");
  const box = async () => (await panel.getByTestId("insight-headline").boundingBox())?.y;
  const before = await box();
  await panel.getByRole("button", { name: "Recurring themes" }).click();
  await expect(panel).toHaveAttribute("data-lens", "themes");
  await expect(panel.getByTestId("insight-bars")).toBeVisible();
  expect(await box()).toBe(before);
  await panel.getByRole("button", { name: /^Optional values used without a check/ }).click();
  await expect(page).toHaveURL(/ik=theme-null-neura-py/);
  const draft = page.getByTestId("draft-block");
  await expect(draft).toContainText(".claude/rules/null-handling.md");
  await draft.getByRole("button", { name: "Copy draft" }).click();
  await expect(draft).toContainText("Copied");
  const clip = await page.evaluate(() => navigator.clipboard.readText());
  expect(clip).toContain("name: null-handling-neura");
  await page.screenshot({ path: `${OUT}/insights-copy.png` });
});

test("trends picks up the project 033 metrics", async ({ page }) => {
  await setup(page, "self", "data");
  const vp = VIEWPORTS.desktop;
  await page.setViewportSize(vp);
  await page.goto(`/productivity/trends${query("self", "&m=clarity_score,satisfied_rate,review_comments_per_pr")}`);
  await settle(page, "data");
  await expect(page.getByRole("heading", { name: "Prompt clarity score", level: 2 })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Sessions ending satisfied", level: 2 })).toBeVisible();
  await capture(page, "insights-self-desktop-light-trends", vp);
});

for (const scenario of ["empty", "loading", "error"] as const) {
  test(`states: ${scenario}`, async ({ page }) => {
    await setup(page, "admin", scenario);
    for (const [vpName, vp] of Object.entries(VIEWPORTS)) {
      await page.setViewportSize(vp);
      for (const slug of ["overview", "patterns", "prompts", "output"] as const) {
        const tab = TABS.find((t) => t.slug === slug)!;
        await page.goto(tab.path + query("admin"));
        await settle(page, scenario);
        // SWR retries errors a few times before surfacing them.
        if (scenario === "error") {
          await expect(page.getByRole("button", { name: /retry/i }).first()).toBeVisible({
            timeout: 30_000,
          });
        }
        await assertNoSidewaysScroll(page);
        await capture(page, `state-${scenario}-${vpName}-${slug}`, vp);
      }
    }
  });
}
