/**
 * Mobile E2E for the Graph + Table lens fallbacks (NEURA-529, Phase 16).
 *
 * The two specs in this file lock in the central contract for the new
 * mobile-native lists that replaced the "Open on desktop" notice:
 *
 *   1. /design-system/graph (<lg=1024)
 *      - The `MobileDesktopNotice` placeholder is NOT in the DOM.
 *      - `graph-mobile-list` IS visible.
 *      - Tapping a known component card navigates to
 *        `/design-system/inspector/{slug}` and the Inspector mounts.
 *
 *   2. /design-system/table (<md=768)
 *      - Same shape: placeholder absent, `table-mobile-list` present,
 *        tap a row card → Inspector deep link.
 *
 * The spec runs on every device project in playwright.mobile.config.ts,
 * but the graph assertion uses iPhone SE (375x667 < lg) as its
 * canonical evidence target. The table assertion fires below md only
 * (iPad Mini / iPad Pro 11 stay on the desktop table).
 *
 * Evidence: MP4 video lands in `playwright.mobile.config.ts`'s
 * `outputDir`. Per-test screenshots are written to
 * `E2E_MOBILE_SCREENSHOT_DIR` when set.
 *
 * Auth: every test signs in via the same ephemeral Better Auth user
 * pattern as `foundation.spec.ts`.
 */
import { expect, test } from "@playwright/test";

const HAS_AUTH = process.env.E2E_AUTH_AVAILABLE === "1";
const TAILWIND_MD = 768;
const TAILWIND_LG = 1024;

async function createEphemeralUser(
  page: import("@playwright/test").Page,
): Promise<void> {
  const stamp = Date.now();
  const email = `codex-e2e-mobile-ds-gt-${stamp}@abhirupghosh.com`;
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
    data: { email, password, name: "Codex DS Graph+Table Mobile" },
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
  expect(widths.scrollWidth).toBeLessThanOrEqual(widths.clientWidth + 2);
}

test.describe("graph + table mobile (NEURA-529)", () => {
  test.beforeEach(async ({ page }, testInfo) => {
    test.skip(
      !HAS_AUTH,
      `[${testInfo.project.name}] needs prod auth — set E2E_AUTH_AVAILABLE=1`,
    );
    await createEphemeralUser(page);
  });

  test("graph: card list replaces placeholder; tap → Inspector", async ({
    page,
    viewport,
  }, testInfo) => {
    expect(viewport).not.toBeNull();
    const width = viewport!.width;
    test.skip(
      width >= TAILWIND_LG,
      `[${testInfo.project.name}] mobile list only renders <lg`,
    );

    await page.goto("/design-system/graph");
    await page.waitForLoadState("domcontentloaded");

    // 1. Placeholder is gone.
    await expect(
      page.getByTestId("graph-mobile-placeholder"),
      `[${testInfo.project.name}] phase 16 removed the placeholder`,
    ).toHaveCount(0);

    // 2. Card list is up.
    const list = page.getByTestId("graph-mobile-list");
    await expect(
      list,
      `[${testInfo.project.name}] graph mobile list must render`,
    ).toBeVisible();

    // The mobile shell itself must not overflow the viewport — the
    // Inspector page can have wider preview content that produces a
    // legitimate horizontal scroll, so we check the no-overflow
    // contract here on the list view (before tapping in).
    await noHorizontalScroll(page);

    // Evidence shot: full list view.
    const screenshotDir = process.env.E2E_MOBILE_SCREENSHOT_DIR;
    if (screenshotDir) {
      await page.screenshot({
        path: `${screenshotDir}/graph-mobile-list-${testInfo.project.name.replace(/\s+/g, "-")}.png`,
        fullPage: false,
      });
    }

    // 3. Tap the `button` card — it's a canonical seeded component slug.
    const buttonCard = page.getByTestId("graph-mobile-card-button");
    // Some lower environments may not have `button` seeded; fall back to
    // the first available card so the spec is robust across deployments.
    let cardToTap = buttonCard;
    if ((await buttonCard.count()) === 0) {
      cardToTap = page
        .locator("button[data-testid^='graph-mobile-card-']")
        .first();
    }
    await expect(cardToTap).toBeVisible();
    const cardTestId = await cardToTap.getAttribute("data-testid");
    const slug = cardTestId!.replace("graph-mobile-card-", "");
    await cardToTap.click();

    // 4. URL changed to the Inspector deep link.
    await page.waitForURL(`**/design-system/inspector/${slug}`);
    expect(page.url()).toContain(`/design-system/inspector/${slug}`);

    // 5. Inspector mounted — assert on a stable anchor present in the
    // detail page. The mobile tabs container is the cleanest target
    // because it's guaranteed at <lg and was hardened by Phase 5.
    if (width < TAILWIND_LG) {
      await expect(page.getByTestId("inspector-mobile-tabs")).toBeVisible({
        timeout: 20_000,
      });
    }

    if (screenshotDir) {
      await page.screenshot({
        path: `${screenshotDir}/graph-mobile-after-tap-${testInfo.project.name.replace(/\s+/g, "-")}.png`,
        fullPage: false,
      });
    }
  });

  test("table: card list replaces placeholder; tap → Inspector", async ({
    page,
    viewport,
  }, testInfo) => {
    expect(viewport).not.toBeNull();
    const width = viewport!.width;
    test.skip(
      width >= TAILWIND_MD,
      `[${testInfo.project.name}] mobile list only renders <md`,
    );

    await page.goto("/design-system/table");
    await page.waitForLoadState("domcontentloaded");

    // 1. Placeholder is gone.
    await expect(
      page.getByTestId("table-mobile-placeholder"),
      `[${testInfo.project.name}] phase 16 removed the placeholder`,
    ).toHaveCount(0);

    // 2. Card list is up.
    const list = page.getByTestId("table-mobile-list");
    await expect(
      list,
      `[${testInfo.project.name}] table mobile list must render`,
    ).toBeVisible();

    // No horizontal page-scroll on the list view itself — the Inspector
    // we navigate into may have wider preview content (designed-for
    // badge, prototype hero) that produces a legitimate horizontal
    // scroll, so we check the no-overflow contract before tapping in.
    await noHorizontalScroll(page);

    const screenshotDir = process.env.E2E_MOBILE_SCREENSHOT_DIR;
    if (screenshotDir) {
      await page.screenshot({
        path: `${screenshotDir}/table-mobile-list-${testInfo.project.name.replace(/\s+/g, "-")}.png`,
        fullPage: false,
      });
    }

    // 3. Tap the first row card.
    const firstCard = page
      .locator("button[data-testid^='table-mobile-card-']")
      .first();
    await expect(firstCard).toBeVisible();
    const testId = await firstCard.getAttribute("data-testid");
    const slug = testId!.replace("table-mobile-card-", "");
    await firstCard.click();

    // 4. URL → Inspector deep link.
    await page.waitForURL(`**/design-system/inspector/${slug}`);
    expect(page.url()).toContain(`/design-system/inspector/${slug}`);

    // 5. Inspector renders.
    if (width < TAILWIND_LG) {
      await expect(page.getByTestId("inspector-mobile-tabs")).toBeVisible({
        timeout: 20_000,
      });
    }

    if (screenshotDir) {
      await page.screenshot({
        path: `${screenshotDir}/table-mobile-after-tap-${testInfo.project.name.replace(/\s+/g, "-")}.png`,
        fullPage: false,
      });
    }
  });
});
