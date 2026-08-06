import { expect, test } from "@playwright/test";

/**
 * Mobile foundation spec — re-homed under `playwright.mobile.config.ts`
 * (NEURA-503, Phase 1).
 *
 * Phase 0 ran these viewport-only via `page.setViewportSize`. Phase 1 moves
 * them to the device-emulated harness, so the project's `devices[...]` preset
 * drives viewport / DPR / user agent / touch support — never call
 * `page.setViewportSize` here.
 *
 * Project matrix (see `frontend/playwright.mobile.config.ts`):
 *   - iPhone SE     375x667    phone
 *   - iPhone 14     390x844    phone
 *   - Pixel 7       412x915    phone
 *   - iPad Mini     768x1024   tablet (sits exactly on Tailwind `md`, rail renders)
 *   - iPad Pro 11   834x1194   tablet
 *
 * Tailwind's `md` breakpoint is 768px. Anything <768 gets the mobile shell
 * (Sheet trigger), anything >=768 gets the desktop rail.
 *
 * Harness: see `docs/agent-e2e-testing.md` -- local HTTPS frontend at
 * https://localhost:7893 against production neura-auth / neura-api, with
 * an ephemeral Better Auth user per run.
 */

const BASE_URL = process.env.E2E_BASE_URL || "https://localhost:7893";
const TAILWIND_MD = 768;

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

// The sidebar test needs an authenticated session against neura-auth.
// We gate it on E2E_AUTH_AVAILABLE so CI (which doesn't carry prod secrets
// for security reasons) can still run the unauthed checks. Local runs
// against the runbook harness (https://localhost:7893 -> production
// neura-auth) should set E2E_AUTH_AVAILABLE=1 to enable the full suite.
const HAS_AUTH = process.env.E2E_AUTH_AVAILABLE === "1";

test.describe("mobile foundation (NEURA-503)", () => {
  test("sidebar surface matches the device class", async ({ page, viewport }, testInfo) => {
    test.skip(
      !HAS_AUTH,
      `[${testInfo.project.name}] sidebar test needs prod auth - set E2E_AUTH_AVAILABLE=1`
    );
    // `viewport` is set by the project's device preset. If it's null we're
    // misconfigured -- fail loudly rather than silently degrading.
    expect(viewport, "project must set viewport via device preset").not.toBeNull();
    const width = viewport!.width;
    const expectsRail = width >= TAILWIND_MD;

    await createEphemeralUser(page);
    await page.goto("/projects");
    await page.waitForLoadState("domcontentloaded");

    const rail = page.getByTestId("sidebar-rail");
    const trigger = page.getByTestId("mobile-nav-trigger");

    if (expectsRail) {
      // Tablet path: desktop rail visible, mobile trigger hidden.
      // iPad Mini (768x1024) sits exactly on `md` — rail must render.
      await expect(
        rail,
        `[${testInfo.project.name}] rail must render at >=md`
      ).toBeVisible();
      await expect(
        trigger,
        `[${testInfo.project.name}] mobile trigger must be hidden at >=md`
      ).toBeHidden();
    } else {
      // Phone path: rail hidden, Sheet trigger present and openable.
      await expect(
        rail,
        `[${testInfo.project.name}] rail must be hidden at <md`
      ).toBeHidden();
      await expect(
        trigger,
        `[${testInfo.project.name}] mobile trigger must be visible at <md`
      ).toBeVisible();

      await trigger.click();
      const sheet = page.getByTestId("mobile-sidebar-content");
      await expect(sheet).toBeVisible();
      // Deployment-plane global nav (project 029) — Chat is the primary entry.
      await expect(
        sheet.getByRole("link", { name: "Chat", exact: true })
      ).toBeVisible();
      await expect(
        sheet.getByRole("link", { name: "Todos", exact: true })
      ).toBeVisible();
    }
  });

  test("login page stacks the form on phone viewports", async ({ page, viewport }, testInfo) => {
    expect(viewport, "project must set viewport via device preset").not.toBeNull();
    const width = viewport!.width;

    // The stacked-form assertion is only meaningful below Tailwind `sm` (640px).
    // Tablets get the regular split-pane layout; skip them here to keep this
    // test honest about what it proves.
    test.skip(
      width >= 640,
      `[${testInfo.project.name}] stacked-form assertion is phone-only`
    );

    await page.goto("/login");
    await page.waitForLoadState("domcontentloaded");

    const form = page.getByPlaceholder("you@abhirupghosh.com");
    await expect(form).toBeVisible();

    // The input's bounding box should occupy roughly the full mobile width
    // (minus padding) — proves the BootLog split-pane is gone.
    const box = await form.boundingBox();
    expect(box, "login email input has a bounding box").not.toBeNull();
    if (box) {
      expect(box.width).toBeGreaterThan(width * 0.55);
    }
  });

  test("no horizontal page scroll", async ({ page, viewport }, testInfo) => {
    expect(viewport, "project must set viewport via device preset").not.toBeNull();

    await page.goto("/login");
    await page.waitForLoadState("domcontentloaded");

    const widths = await page.evaluate(() => ({
      scrollWidth: document.documentElement.scrollWidth,
      clientWidth: document.documentElement.clientWidth,
    }));

    // Allow 2px tolerance for sub-pixel rounding in Chromium.
    expect(
      widths.scrollWidth,
      `[${testInfo.project.name}] no horizontal overflow expected`
    ).toBeLessThanOrEqual(widths.clientWidth + 2);
  });
});

// Surface the harness URL once per project for triage / log inspection.
test.beforeAll(({}, testInfo) => {
  console.log(
    `[mobile/foundation] project=${testInfo.project.name} harness baseURL=${BASE_URL}`
  );
});
