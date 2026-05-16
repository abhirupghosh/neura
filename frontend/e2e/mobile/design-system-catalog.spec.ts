import { expect, test } from "@playwright/test";

/**
 * Mobile design-system surfaces — NEURA-506 (Phase 4 of mobile initiative).
 *
 * Covers `/design-system/catalog`, `/design-system/tokens`, and
 * `/design-system/docs` across the five device presets defined in
 * `frontend/playwright.mobile.config.ts`. The lens-tab tests rely on the
 * design-system layout's responsive nav (chip tab-bar at `<md`, left rail
 * at `>=md`), so each assertion gates on viewport width to stay honest
 * about what's actually on screen.
 *
 * Auth: every test signs in via the same ephemeral Better Auth user
 * pattern as `foundation.spec.ts` — kept inline rather than extracted into
 * a fixture so this spec stays self-contained while wave-2 ships in
 * parallel.
 */

const TAILWIND_MD = 768;
const TAILWIND_LG = 1024;
const HAS_AUTH = process.env.E2E_AUTH_AVAILABLE === "1";

async function createEphemeralUser(
  page: import("@playwright/test").Page,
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
    data: { email, password, name: "Codex DS Mobile E2E" },
  });

  if (!res.ok() && res.status() !== 422) {
    throw new Error(`sign-up failed: ${res.status()} ${await res.text()}`);
  }

  return { email, password };
}

async function assertNoHorizontalScroll(
  page: import("@playwright/test").Page,
  viewport: { width: number; height: number },
  label: string,
): Promise<void> {
  // Allow the scroll-width tolerance the foundation spec uses (≤ +1px) plus
  // a defensive +1 for sub-pixel rounding under different DPRs (Pixel 7's
  // 2.625 DPR was the prior offender).
  const widths = await page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    bodyScrollWidth: document.body.scrollWidth,
    clientWidth: document.documentElement.clientWidth,
  }));
  const max = Math.max(widths.scrollWidth, widths.bodyScrollWidth);
  expect(max, `${label}: no horizontal page scroll`).toBeLessThanOrEqual(
    viewport.width + 2,
  );
}

test.describe("design-system mobile (NEURA-506)", () => {
  test.skip(
    !HAS_AUTH,
    "needs prod auth - set E2E_AUTH_AVAILABLE=1 with the e2e harness running",
  );

  test("catalog: chip-bar replaces desktop rail on phone, filtering and navigation work", async ({
    page,
    viewport,
  }, testInfo) => {
    expect(viewport, "project must set viewport via device preset").not.toBeNull();
    const width = viewport!.width;
    const isPhone = width < TAILWIND_MD;

    await createEphemeralUser(page);
    await page.goto("/design-system/catalog");
    await page.waitForLoadState("domcontentloaded");

    // Wait for the lens shell to be present before probing for the
    // responsive surfaces — the catalog grid + chipbar/rail mount inside it.
    await expect(page.getByTestId("catalog-lens")).toBeVisible();

    const chipBar = page.getByTestId("catalog-filter-chipbar");
    const rail = page.getByTestId("catalog-filter-rail");

    if (isPhone) {
      await expect(
        chipBar,
        `[${testInfo.project.name}] phone shows chip-bar`,
      ).toBeVisible();
      await expect(
        rail,
        `[${testInfo.project.name}] phone hides desktop filter rail`,
      ).toBeHidden();

      // Tap the first available status chip and verify the grid responds.
      // We don't assert a specific count delta because the catalog is live
      // data — only that the catalog count text re-renders without errors.
      const firstChip = chipBar.locator("[data-testid^=chip-status-]").first();
      if (await firstChip.count()) {
        await firstChip.click();
        await expect(page.getByTestId("catalog-count")).toBeVisible();
      }
    } else {
      // Tablet (>=md): desktop rail visible, chip bar hidden.
      await expect(
        rail,
        `[${testInfo.project.name}] tablet shows desktop rail`,
      ).toBeVisible();
      await expect(
        chipBar,
        `[${testInfo.project.name}] tablet hides mobile chip-bar`,
      ).toBeHidden();
    }

    // Tap a card and verify the URL changes to `/design-system/inspector/...`
    // (we don't assert the inspector renders — it's owned by Phase 5).
    const firstCard = page.getByTestId("component-card").first();
    if (await firstCard.count()) {
      const href = await firstCard.getAttribute("href");
      await firstCard.click();
      await page.waitForURL(`**${href}`);
      expect(page.url(), "navigated to inspector deep link").toContain(href!);
      await page.goBack();
    }

    await assertNoHorizontalScroll(
      page,
      viewport!,
      `[${testInfo.project.name}] /design-system/catalog`,
    );

    // Evidence screenshot — only on phone projects where the new chip-bar
    // is the load-bearing change. Tablet+ get the existing rail snapshot.
    const screenshotDir = process.env.E2E_MOBILE_SCREENSHOT_DIR;
    if (screenshotDir && isPhone) {
      await page.screenshot({
        path: `${screenshotDir}/catalog-${testInfo.project.name.replace(/\s+/g, "-")}.png`,
        fullPage: false,
      });
    }
  });

  test("tokens: family selector becomes a top dropdown on phone, family pane renders", async ({
    page,
    viewport,
  }, testInfo) => {
    expect(viewport, "project must set viewport via device preset").not.toBeNull();
    const width = viewport!.width;
    const isPhone = width < TAILWIND_MD;

    await createEphemeralUser(page);
    await page.goto("/design-system/tokens");
    await page.waitForLoadState("domcontentloaded");

    await expect(page.getByTestId("tokens-lens")).toBeVisible();

    const mobileSelect = page.getByTestId("token-family-mobile-select");

    if (isPhone) {
      await expect(
        mobileSelect,
        `[${testInfo.project.name}] phone shows native select picker`,
      ).toBeVisible();

      // Verify the rail aside is hidden — we look for one of the
      // `family-rail-*` buttons (any one will do).
      const railButton = page.getByTestId("family-rail-color");
      await expect(
        railButton,
        `[${testInfo.project.name}] phone hides desktop family rail`,
      ).toBeHidden();

      // Switch to a different family via the native select; URL should
      // pick up `?family=`.
      await mobileSelect.selectOption("typography");
      await expect(page).toHaveURL(/family=typography/);
    } else {
      await expect(
        mobileSelect,
        `[${testInfo.project.name}] tablet hides mobile select`,
      ).toBeHidden();
      await expect(
        page.getByTestId("family-rail-color"),
        `[${testInfo.project.name}] tablet shows desktop rail`,
      ).toBeVisible();
    }

    await assertNoHorizontalScroll(
      page,
      viewport!,
      `[${testInfo.project.name}] /design-system/tokens`,
    );

    const screenshotDir = process.env.E2E_MOBILE_SCREENSHOT_DIR;
    if (screenshotDir && isPhone) {
      await page.screenshot({
        path: `${screenshotDir}/tokens-${testInfo.project.name.replace(/\s+/g, "-")}.png`,
        fullPage: false,
      });
    }
  });

  test("docs: TOC chip-select sticky at top on phone, chip tap scrolls", async ({
    page,
    viewport,
  }, testInfo) => {
    expect(viewport, "project must set viewport via device preset").not.toBeNull();
    const width = viewport!.width;
    const isPhone = width < TAILWIND_MD;

    await createEphemeralUser(page);
    await page.goto("/design-system/docs");
    await page.waitForLoadState("domcontentloaded");

    const tocMobile = page.getByTestId("docs-toc-mobile");
    const tocDesktop = page.getByTestId("docs-toc");

    if (isPhone) {
      await expect(
        tocMobile,
        `[${testInfo.project.name}] phone shows mobile TOC chip-bar`,
      ).toBeVisible();
      await expect(
        tocDesktop,
        `[${testInfo.project.name}] phone hides desktop TOC sidebar`,
      ).toBeHidden();

      // Tap one chip (any) and verify the scroll changes (URL hash
      // updates via the page's `onJump` handler).
      const chips = tocMobile.locator("[data-testid^=toc-chip-]");
      const chipCount = await chips.count();
      expect(chipCount, "at least one TOC chip rendered").toBeGreaterThan(0);

      // Pick a chip past the first so a scroll actually happens.
      const targetChip = chips.nth(Math.min(2, chipCount - 1));
      const targetTestId = await targetChip.getAttribute("data-testid");
      await targetChip.click();

      // Hash should update to the chip's anchor; we read the URL after a
      // short settle for the `replaceState` to flush.
      await page.waitForTimeout(300);
      expect(page.url(), `tap on ${targetTestId} updated hash`).toMatch(/#/);
    } else {
      await expect(
        tocDesktop,
        `[${testInfo.project.name}] tablet shows desktop TOC sidebar`,
      ).toBeVisible();
      await expect(
        tocMobile,
        `[${testInfo.project.name}] tablet hides mobile TOC chip-bar`,
      ).toBeHidden();
    }

    await assertNoHorizontalScroll(
      page,
      viewport!,
      `[${testInfo.project.name}] /design-system/docs`,
    );

    const screenshotDir = process.env.E2E_MOBILE_SCREENSHOT_DIR;
    if (screenshotDir && isPhone) {
      await page.screenshot({
        path: `${screenshotDir}/docs-${testInfo.project.name.replace(/\s+/g, "-")}.png`,
        fullPage: false,
      });
    }
  });

  test("layout: lens tab-bar swaps for desktop rail on phone", async ({
    page,
    viewport,
  }, testInfo) => {
    expect(viewport, "project must set viewport via device preset").not.toBeNull();
    const width = viewport!.width;
    // Phase 7 audit (NEURA-509): the DS lens rail was demoted from `md:block`
    // to `lg:block` because tablets at 768/834px would otherwise stack two
    // sidebars (Neura rail + DS rail = ~460px of chrome) and crush the
    // content column. The chip-bar now serves everything below `lg`.
    const isBelowLg = width < TAILWIND_LG;

    await createEphemeralUser(page);
    await page.goto("/design-system/catalog");
    await page.waitForLoadState("domcontentloaded");

    const tabbar = page.getByTestId("design-system-lens-tabbar");

    if (isBelowLg) {
      await expect(
        tabbar,
        `[${testInfo.project.name}] <lg shows lens tab-bar`,
      ).toBeVisible();

      // Tapping the Tokens chip should navigate cleanly.
      await tabbar.getByTestId("lens-tab-tokens").click();
      await page.waitForURL("**/design-system/tokens**");
      await expect(page.getByTestId("tokens-lens")).toBeVisible();
    } else {
      await expect(
        tabbar,
        `[${testInfo.project.name}] >=lg hides mobile lens tab-bar`,
      ).toBeHidden();
    }

    await assertNoHorizontalScroll(
      page,
      viewport!,
      `[${testInfo.project.name}] tab-bar nav`,
    );
  });
});
