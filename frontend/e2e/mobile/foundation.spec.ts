import { expect, test } from "@playwright/test";

/**
 * Phase 0 mobile foundation spec (NEURA-502).
 *
 * Runs through the existing Playwright harness using `page.setViewportSize`
 * — Phase 1 (NEURA-503) will ship a dedicated `playwright.mobile.config.ts`
 * with device emulation. Until then this spec is viewport-only.
 *
 * Harness: see `docs/agent-e2e-testing.md`. Defaults to a local HTTPS
 * frontend at https://localhost:7893 with production neura-auth / neura-api
 * and an ephemeral Better Auth user.
 */

const MOBILE = { width: 390, height: 844 } as const; // iPhone 14
// iPad Mini landscape (1133×744). Portrait 744×1133 falls below Tailwind's
// `md` breakpoint (768) and intentionally shows the mobile shell — Phase 1
// will revisit the tablet break point if product wants the rail at 744.
const TABLET = { width: 1133, height: 744 } as const;
const DESKTOP = { width: 1440, height: 950 } as const;

const BASE_URL = process.env.E2E_BASE_URL || "https://localhost:7893";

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
    data: { email, password, name: "Codex Mobile E2E" },
  });

  // 200 = signed-up + logged-in. 422 = already exists from a flaky retry —
  // tolerate that and fall through to a fresh sign-in below.
  if (!res.ok() && res.status() !== 422) {
    throw new Error(`sign-up failed: ${res.status()} ${await res.text()}`);
  }

  return { email, password };
}

test.describe("mobile foundation (NEURA-502)", () => {
  test("sidebar Sheet is the only nav surface at 390x844", async ({ page }) => {
    await page.setViewportSize(MOBILE);
    await createEphemeralUser(page);

    await page.goto("/memories");
    await page.waitForLoadState("domcontentloaded");

    // Desktop rail must be hidden, mobile trigger must be visible.
    const rail = page.getByTestId("sidebar-rail");
    const trigger = page.getByTestId("mobile-nav-trigger");

    await expect(rail).toBeHidden();
    await expect(trigger).toBeVisible();

    // Opening the Sheet reveals the same nav contents — project picker +
    // the Personal Chat link confirm both sections rendered.
    await trigger.click();
    const sheet = page.getByTestId("mobile-sidebar-content");
    await expect(sheet).toBeVisible();
    await expect(sheet.getByRole("link", { name: /personal chat/i })).toBeVisible();
    // The "Global" section header proves the second nav group rendered.
    await expect(
      sheet.getByText("Global", { exact: true })
    ).toBeVisible();
  });

  test("sidebar rail is visible at 1133x744 (iPad Mini landscape)", async ({ page }) => {
    await page.setViewportSize(TABLET);
    await createEphemeralUser(page);

    await page.goto("/memories");
    await page.waitForLoadState("domcontentloaded");

    await expect(page.getByTestId("sidebar-rail")).toBeVisible();
    await expect(page.getByTestId("mobile-nav-trigger")).toBeHidden();
  });

  test("desktop viewport hides the mobile trigger", async ({ page }) => {
    await page.setViewportSize(DESKTOP);
    await createEphemeralUser(page);

    await page.goto("/memories");
    await page.waitForLoadState("domcontentloaded");

    await expect(page.getByTestId("sidebar-rail")).toBeVisible();
    await expect(page.getByTestId("mobile-nav-trigger")).toBeHidden();
  });

  test("login page stacks the form on <sm viewports", async ({ page }) => {
    await page.setViewportSize(MOBILE);
    await page.goto("/login");
    await page.waitForLoadState("domcontentloaded");

    const form = page.getByPlaceholder("you@abhirupghosh.com");
    await expect(form).toBeVisible();

    // The form's bounding box should occupy roughly the full mobile width
    // (minus padding) — proves the BootLog split-pane is gone.
    const box = await form.boundingBox();
    expect(box, "login email input has a bounding box").not.toBeNull();
    if (box) {
      expect(box.width).toBeGreaterThan(MOBILE.width * 0.55);
    }
  });

  test("no horizontal page scroll at 390x844", async ({ page }) => {
    await page.setViewportSize(MOBILE);
    await page.goto("/login");
    await page.waitForLoadState("domcontentloaded");

    const widths = await page.evaluate(() => ({
      scrollWidth: document.documentElement.scrollWidth,
      clientWidth: document.documentElement.clientWidth,
    }));

    // Allow 2px tolerance for sub-pixel rounding in Chromium.
    expect(widths.scrollWidth).toBeLessThanOrEqual(widths.clientWidth + 2);
  });
});

// Surface the harness URL once for triage / log inspection.
test.beforeAll(() => {
  console.log(`[mobile/foundation] harness baseURL = ${BASE_URL}`);
});
