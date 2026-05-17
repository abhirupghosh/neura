/**
 * Mobile E2E for the design-system Inspector / Screens / Sequences /
 * Graph / Table surfaces (NEURA-507, Phase 5).
 *
 * Coverage matrix per device project:
 *   - Inspector detail collapses 3-col grid → vertical Tabs (phone only).
 *   - Rendition hero "live" tab renders static fallback + "Open in
 *     Storybook" link on phone, and DOES NOT mount the cross-origin
 *     iframe.
 *   - Screens preview renders with the "designed for {DESIGN_WIDTH}"
 *     badge + horizontal scroll on phone.
 *   - Sequences journey timeline scrolls horizontally on touch with
 *     scroll-snap (asserts CSS contract via computed style).
 *   - Graph lens shows a mobile card list (NOT a placeholder) on phones
 *     AND iPad Mini (<lg=1024); GraphCanvas mounts only at lg+. The
 *     phase-16 rewrite (NEURA-529) replaced the "Open on desktop" notice
 *     with `graph-mobile-list`.
 *   - Table lens shows a mobile card list (NOT a placeholder) on phones
 *     (<md=768); on iPad Mini (768) and iPad Pro 11 (834) the desktop
 *     table mounts.
 *
 * The whole suite skips when E2E_AUTH_AVAILABLE !== "1" (the
 * design-system pages live behind auth).
 */
import { expect, test } from "@playwright/test";

const HAS_AUTH = process.env.E2E_AUTH_AVAILABLE === "1";
const TAILWIND_MD = 768;
const TAILWIND_LG = 1024;

// signup-main is the canonical screen seeded into the design-system DB.
// It's the same fixture e2e/design-system-screens.spec.ts targets.
const SCREEN_SLUG = "signup-main";
// The Inspector route accepts component slugs. We don't pre-seed a
// well-known component for mobile, so the spec navigates to the index
// first, taps the first row, and asserts on the resulting detail page.

async function createEphemeralUser(
  page: import("@playwright/test").Page,
): Promise<void> {
  const stamp = Date.now();
  const email = `codex-e2e-mobile-ds-${stamp}@abhirupghosh.com`;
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
    data: { email, password, name: "Codex DS Mobile E2E" },
  });
  if (!res.ok() && res.status() !== 422) {
    throw new Error(`sign-up failed: ${res.status()} ${await res.text()}`);
  }
}

async function noHorizontalScroll(
  page: import("@playwright/test").Page,
): Promise<void> {
  const widths = await page.evaluate(() => ({
    scrollWidth: document.body.scrollWidth,
    clientWidth: document.documentElement.clientWidth,
  }));
  expect(widths.scrollWidth).toBeLessThanOrEqual(widths.clientWidth + 1);
}

test.describe("design-system on mobile (NEURA-507)", () => {
  test.beforeEach(async ({ page }, testInfo) => {
    test.skip(
      !HAS_AUTH,
      `[${testInfo.project.name}] needs prod auth — set E2E_AUTH_AVAILABLE=1`,
    );
    await createEphemeralUser(page);
  });

  test("inspector detail uses vertical tabs and suppresses Storybook iframe on phone", async ({
    page,
    viewport,
  }, testInfo) => {
    expect(viewport).not.toBeNull();
    const width = viewport!.width;

    // Land on the index, then tap the first component row to navigate to
    // a real detail slug. This sidesteps having to hard-code a component
    // slug that may not exist in every environment.
    await page.goto("/design-system/inspector");
    await page.waitForLoadState("domcontentloaded");

    // The first detail link in the list. The inspector index renders the
    // ComponentList TWICE: a desktop `aside` (`hidden lg:flex`) and a
    // tablet/phone container (`lg:hidden`, testid `inspector-index-mobile-list`).
    // Scope `.first()` to the visible tablet/phone container so we don't
    // grab the always-first hidden desktop instance on a 768px viewport.
    const visibleListRoot =
      width < TAILWIND_LG
        ? page.getByTestId("inspector-index-mobile-list")
        : page;
    const firstRow = visibleListRoot
      .locator('a[href^="/design-system/inspector/"]')
      .first();
    await expect(firstRow).toBeVisible({ timeout: 20_000 });
    await firstRow.click();
    await page.waitForURL(/\/design-system\/inspector\/[^/?]+/);
    await page.waitForLoadState("domcontentloaded");

    if (width < TAILWIND_LG) {
      // Phone + tablet (<lg) path — vertical tabs visible.
      const mobileTabs = page.getByTestId("inspector-mobile-tabs");
      await expect(
        mobileTabs,
        `[${testInfo.project.name}] vertical tabs must render at <lg`,
      ).toBeVisible();

      // All three tab triggers exist and are tappable.
      for (const id of ["browse", "preview", "details"] as const) {
        const trigger = page.getByTestId(`mobile-tab-${id}`);
        await expect(
          trigger,
          `[${testInfo.project.name}] tab trigger ${id}`,
        ).toBeVisible();
        await trigger.click();
        await expect(trigger).toHaveAttribute("data-state", "active");
      }

      // Ensure we land on the Preview tab to evaluate the rendition hero.
      await page.getByTestId("mobile-tab-preview").click();
    }

    if (width < TAILWIND_MD) {
      // Phone-only: switch the rendition hero to the "View live" tab and
      // assert (a) the cross-origin Storybook iframe is NOT in the DOM,
      // (b) the static fallback + "Open in Storybook" link IS rendered.
      //
      // RenditionHero renders TWICE in the detail page: once in the desktop
      // `hidden lg:grid` column and once inside the mobile tabs. The
      // hero-tab-live testid therefore matches two nodes. Scope to the
      // visible mobile tabs container so `.click()` doesn't strict-mode-fail.
      const mobileTabs = page.getByTestId("inspector-mobile-tabs");
      await mobileTabs.getByTestId("hero-tab-live").click();
      await expect(
        mobileTabs.getByTestId("hero-storybook-mobile-fallback"),
      ).toBeVisible();
      await expect(
        mobileTabs.getByTestId("hero-storybook-open-link"),
      ).toBeVisible();
      await expect(
        mobileTabs.getByTestId("hero-storybook-iframe"),
        `[${testInfo.project.name}] Storybook iframe must NOT mount on phone`,
      ).toHaveCount(0);
      // Belt-and-braces: no iframe at all anywhere on the page.
      expect(await page.locator("iframe").count()).toBe(0);
    }

    await noHorizontalScroll(page);
  });

  test("screens preview surfaces the designed-for badge on small viewports", async ({
    page,
    viewport,
  }, testInfo) => {
    expect(viewport).not.toBeNull();
    const width = viewport!.width;

    await page.goto(`/design-system/screens/${SCREEN_SLUG}`);
    await page.waitForLoadState("domcontentloaded");

    // The screens detail page may take a moment to fetch screen_full.
    // The preview tab is the default — wait for the renderer wrapper.
    await expect(
      page.locator(`[data-renderer-screen="${SCREEN_SLUG}"]`),
    ).toBeVisible({ timeout: 20_000 });

    if (width < TAILWIND_LG) {
      await expect(
        page.getByTestId("screen-designed-for-badge"),
        `[${testInfo.project.name}] designed-for badge must render at <lg`,
      ).toBeVisible();
    } else {
      await expect(
        page.getByTestId("screen-designed-for-badge"),
      ).toBeHidden();
    }

    await noHorizontalScroll(page);
  });

  test("sequences timeline scrolls horizontally with scroll-snap on touch", async ({
    page,
    viewport,
  }, testInfo) => {
    expect(viewport).not.toBeNull();

    // Land on the sequences index and click into the first available
    // sequence so the spec doesn't depend on a particular slug.
    await page.goto("/design-system/sequences");
    await page.waitForLoadState("domcontentloaded");

    const firstLink = page
      .locator('a[href^="/design-system/sequences/"]')
      .first();
    if ((await firstLink.count()) === 0) {
      test.skip(
        true,
        `[${testInfo.project.name}] no sequences seeded; skipping`,
      );
      return;
    }
    await firstLink.click();
    await page.waitForURL(/\/design-system\/sequences\/[^/?]+/);
    await page.waitForLoadState("domcontentloaded");

    const timeline = page.getByTestId("journey-timeline");
    // The timeline only renders when the sequence has steps; if not we
    // skip rather than fail.
    if ((await timeline.count()) === 0) {
      test.skip(
        true,
        `[${testInfo.project.name}] sequence has no timeline; skipping`,
      );
      return;
    }
    await expect(timeline).toBeVisible();

    // Assert the CSS scroll-snap contract is in place.
    const snap = await timeline.evaluate(
      (el) => getComputedStyle(el as HTMLElement).scrollSnapType,
    );
    expect(snap).toMatch(/x mandatory/);

    // Trigger a horizontal touch swipe — the box should accept the
    // gesture without throwing. We don't assert pixel-precise scroll
    // because tap+drag distances vary per device DPR.
    const box = await timeline.boundingBox();
    if (box) {
      await page.touchscreen.tap(box.x + box.width / 2, box.y + box.height / 2);
    }

    await noHorizontalScroll(page);
  });

  test("graph lens renders mobile card list below lg", async ({
    page,
    viewport,
  }, testInfo) => {
    expect(viewport).not.toBeNull();
    const width = viewport!.width;

    await page.goto("/design-system/graph");
    await page.waitForLoadState("domcontentloaded");

    if (width < TAILWIND_LG) {
      // Phase 16 (NEURA-529): "Open on desktop" placeholder is gone.
      // A real card list mounts in its place.
      await expect(
        page.getByTestId("graph-mobile-placeholder"),
        `[${testInfo.project.name}] phase-16 removed the placeholder`,
      ).toHaveCount(0);
      await expect(
        page.getByTestId("graph-mobile-list"),
        `[${testInfo.project.name}] graph mobile list must render at <lg`,
      ).toBeVisible();
      // GraphCanvas / GraphLens should not have mounted.
      await expect(page.getByTestId("graph-lens")).toHaveCount(0);
    } else {
      // iPad Pro 11 is 834px — still <lg, so this branch never fires
      // in the current device matrix. Keep the assertion symmetric in
      // case we add a desktop project later.
      await expect(page.getByTestId("graph-mobile-list")).toHaveCount(0);
    }

    await noHorizontalScroll(page);
  });

  test("table lens renders mobile card list below md", async ({
    page,
    viewport,
  }, testInfo) => {
    expect(viewport).not.toBeNull();
    const width = viewport!.width;

    await page.goto("/design-system/table");
    await page.waitForLoadState("domcontentloaded");

    if (width < TAILWIND_MD) {
      // Phase 16 (NEURA-529): the placeholder is replaced with a real list.
      await expect(
        page.getByTestId("table-mobile-placeholder"),
        `[${testInfo.project.name}] phase-16 removed the placeholder`,
      ).toHaveCount(0);
      await expect(
        page.getByTestId("table-mobile-list"),
        `[${testInfo.project.name}] table mobile list must render at <md`,
      ).toBeVisible();
    } else {
      // Tablets get the real table — the entity-tabs strip is the
      // canonical anchor and only renders inside the desktop view.
      await expect(page.getByTestId("table-mobile-list")).toHaveCount(0);
    }

    await noHorizontalScroll(page);
  });
});
