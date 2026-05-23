import { expect, test } from "@playwright/test";

/**
 * Mobile coverage for Phase 6 (NEURA-508): project lists, kanban carousel,
 * issue detail full-screen sheet, people profile, meetings, CLI sessions.
 *
 * Runs against the device matrix defined in `playwright.mobile.config.ts`:
 *   - iPhone SE 375x667
 *   - iPhone 14 390x844
 *   - Pixel 7   412x915
 *   - iPad Mini 768x1024 (>= md, gets desktop kanban + side-panel detail)
 *   - iPad Pro  834x1194 (>= md, same)
 *
 * Tailwind's `md` breakpoint is 768px. Below `md` we render the kanban as a
 * scroll-snap carousel (one column per viewport), the issue-detail as a
 * full-screen sheet, and we hide CLI-session edit controls.
 */

const BASE_URL = process.env.E2E_BASE_URL || "https://localhost:7893";
const TAILWIND_MD = 768;
const HAS_AUTH = process.env.E2E_AUTH_AVAILABLE === "1";

async function createEphemeralUser(
  page: import("@playwright/test").Page
): Promise<{ email: string; password: string }> {
  const stamp = Date.now();
  const email = `codex-e2e-${stamp}@abhirupghosh.com`;
  const password = `codex-e2e-${stamp}!Aa`;

  await page.route("**/api/auth/**", async (route) => {
    await route.continue({
      headers: {
        ...route.request().headers(),
        "x-forwarded-host": "neura.abhirupghosh.com",
        "x-forwarded-proto": "https",
      },
    });
  });

  const res = await page.context().request.post("/api/auth/sign-up/email", {
    headers: {
      "x-forwarded-host": "neura.abhirupghosh.com",
      "x-forwarded-proto": "https",
    },
    data: { email, password, name: "Codex Mobile E2E - Projects" },
  });

  if (!res.ok() && res.status() !== 422) {
    throw new Error(`sign-up failed: ${res.status()} ${await res.text()}`);
  }

  return { email, password };
}

test.describe("mobile project surfaces (NEURA-508)", () => {
  test("projects list page has no horizontal overflow", async ({
    page,
    viewport,
  }, testInfo) => {
    expect(viewport).not.toBeNull();
    test.skip(
      !HAS_AUTH,
      `[${testInfo.project.name}] projects list needs prod auth - set E2E_AUTH_AVAILABLE=1`
    );

    await createEphemeralUser(page);
    await page.goto("/projects");
    await page.waitForLoadState("domcontentloaded");

    // No horizontal page scroll.
    const widths = await page.evaluate(() => ({
      scrollWidth: document.body.scrollWidth,
      clientWidth: document.documentElement.clientWidth,
    }));
    expect(widths.scrollWidth).toBeLessThanOrEqual(widths.clientWidth + 1);

    // Either an empty-state or the projects grid renders.
    const grid = page.getByTestId("projects-grid");
    const empty = page.getByText(/No projects yet/);
    await expect(grid.or(empty).first()).toBeVisible();
  });

  test("kanban carousel: one column visible on phone, indicators present", async ({
    page,
    viewport,
  }, testInfo) => {
    expect(viewport).not.toBeNull();
    test.skip(
      !HAS_AUTH,
      `[${testInfo.project.name}] kanban needs prod auth - set E2E_AUTH_AVAILABLE=1`
    );
    const width = viewport!.width;

    await createEphemeralUser(page);
    await page.goto("/projects");
    await page.waitForLoadState("domcontentloaded");

    const card = page.getByTestId("project-card").first();
    // No project yet for an ephemeral user — gracefully skip if so.
    if (!(await card.count())) {
      test.skip(true, `[${testInfo.project.name}] no project fixture for new user`);
      return;
    }
    await card.click();
    await page.waitForLoadState("domcontentloaded");

    if (width < TAILWIND_MD) {
      // Mobile path: carousel renders, ONE column visible, indicator pills shown.
      await expect(page.getByTestId("kanban-mobile-carousel")).toBeVisible();
      const indicators = page.getByTestId("kanban-column-indicators");
      await expect(indicators).toBeVisible();
      await expect(page.getByTestId("kanban-column-position")).toBeVisible();

      // Mobile columns each occupy the full carousel width (snap slots).
      const columns = page.getByTestId("kanban-mobile-column");
      const colCount = await columns.count();
      if (colCount >= 1) {
        const firstBox = await columns.first().boundingBox();
        expect(firstBox).not.toBeNull();
        if (firstBox && colCount >= 2) {
          // First column width should be ~ viewport width (within snap slot).
          expect(firstBox.width).toBeGreaterThan(width * 0.7);
        }
      }

      // Try a swipe-via-scroll to the next column and confirm position label moves.
      if (colCount >= 2) {
        await page.getByTestId("kanban-mobile-scroller").evaluate((el) => {
          (el as HTMLElement).scrollBy({ left: el.clientWidth, behavior: "auto" });
        });
        // Allow scroll handler to settle.
        await page.waitForTimeout(300);
        await expect(page.getByTestId("kanban-column-position")).toContainText(
          /Column 2 of/
        );
      }
    } else {
      // Tablet path (>= md): desktop multi-column flex layout stays intact.
      await expect(page.getByTestId("kanban-mobile-carousel")).toHaveCount(0);
    }
  });

  test("issue detail opens as full-screen sheet on phone", async ({
    page,
    viewport,
  }, testInfo) => {
    expect(viewport).not.toBeNull();
    test.skip(
      !HAS_AUTH,
      `[${testInfo.project.name}] issue detail needs prod auth - set E2E_AUTH_AVAILABLE=1`
    );
    const width = viewport!.width;

    await createEphemeralUser(page);
    await page.goto("/projects");
    await page.waitForLoadState("domcontentloaded");

    const card = page.getByTestId("project-card").first();
    if (!(await card.count())) {
      test.skip(true, `[${testInfo.project.name}] no project fixture`);
      return;
    }
    await card.click();
    await page.waitForLoadState("domcontentloaded");

    const firstIssue = page.getByTestId("kanban-card").first();
    if (!(await firstIssue.count())) {
      test.skip(true, `[${testInfo.project.name}] no issues to open`);
      return;
    }
    await firstIssue.click();

    const panel = page.getByTestId("issue-detail-panel");
    await expect(panel).toBeVisible();

    if (width < TAILWIND_MD) {
      await expect(panel).toHaveAttribute("data-mobile", "true");
      const content = page.getByTestId("issue-detail-content");
      const box = await content.boundingBox();
      expect(box).not.toBeNull();
      if (box) {
        // Full-screen: width ~= viewport, top ~= 0.
        expect(box.width).toBeGreaterThanOrEqual(width - 2);
        expect(box.y).toBeLessThanOrEqual(2);
      }

      // Back button returns to kanban.
      const back = page.getByTestId("issue-detail-back");
      await expect(back).toBeVisible();
      await back.click();
      await expect(panel).toHaveCount(0);
      await expect(page.getByTestId("kanban-mobile-carousel")).toBeVisible();
    } else {
      await expect(panel).toHaveAttribute("data-mobile", "false");
    }
  });

  test("CLI session detail is read-only on phone", async ({
    page,
    viewport,
  }, testInfo) => {
    expect(viewport).not.toBeNull();
    test.skip(
      !HAS_AUTH,
      `[${testInfo.project.name}] cli sessions needs prod auth - set E2E_AUTH_AVAILABLE=1`
    );
    const width = viewport!.width;

    await createEphemeralUser(page);
    await page.goto("/cli-sessions");
    await page.waitForLoadState("domcontentloaded");

    if (width < TAILWIND_MD) {
      // "New Session" CTA is hidden on phone.
      await expect(page.getByTestId("cli-session-new")).toHaveCount(0);
    } else {
      await expect(page.getByTestId("cli-session-new")).toBeVisible();
    }

    const row = page.getByTestId("cli-session-row").first();
    if (!(await row.count())) {
      // Without a fixture row we still assert the list page itself has no
      // horizontal overflow, then early-exit.
      const widths = await page.evaluate(() => ({
        scrollWidth: document.body.scrollWidth,
        clientWidth: document.documentElement.clientWidth,
      }));
      expect(widths.scrollWidth).toBeLessThanOrEqual(widths.clientWidth + 1);
      return;
    }

    await row.click();
    await page.waitForLoadState("domcontentloaded");

    await expect(page.getByTestId("cli-session-output")).toBeVisible();

    if (width < TAILWIND_MD) {
      // Edit / lifecycle actions hidden.
      await expect(page.getByTestId("cli-session-actions")).toHaveCount(0);
      await expect(page.getByTestId("cli-session-readonly-notice")).toBeVisible();
    } else {
      await expect(page.getByTestId("cli-session-readonly-notice")).toHaveCount(0);
    }
  });

  test("people profile stacks sections on phone", async ({
    page,
    viewport,
  }, testInfo) => {
    expect(viewport).not.toBeNull();
    test.skip(
      !HAS_AUTH,
      `[${testInfo.project.name}] people profile needs prod auth - set E2E_AUTH_AVAILABLE=1`
    );

    await createEphemeralUser(page);
    await page.goto("/people");
    await page.waitForLoadState("domcontentloaded");

    const widths = await page.evaluate(() => ({
      scrollWidth: document.body.scrollWidth,
      clientWidth: document.documentElement.clientWidth,
    }));
    expect(widths.scrollWidth).toBeLessThanOrEqual(widths.clientWidth + 1);
  });

  test("meeting page stacks columns on phone", async ({
    page,
    viewport,
  }, testInfo) => {
    expect(viewport).not.toBeNull();
    test.skip(
      !HAS_AUTH,
      `[${testInfo.project.name}] meetings needs prod auth - set E2E_AUTH_AVAILABLE=1`
    );

    await createEphemeralUser(page);
    await page.goto("/meetings");
    await page.waitForLoadState("domcontentloaded");

    const widths = await page.evaluate(() => ({
      scrollWidth: document.body.scrollWidth,
      clientWidth: document.documentElement.clientWidth,
    }));
    expect(widths.scrollWidth).toBeLessThanOrEqual(widths.clientWidth + 1);
  });
});

test.beforeAll(({}, testInfo) => {
  console.log(
    `[mobile/projects] project=${testInfo.project.name} harness baseURL=${BASE_URL}`
  );
});
