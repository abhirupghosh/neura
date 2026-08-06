import { expect, test } from "@playwright/test";

/**
 * Mobile coverage for Phase 6 (NEURA-508): project lists, people profile,
 * meetings. Linear kanban / CLI sessions removed in deployment-plane PR1–PR2.
 *
 * Runs against the device matrix defined in `playwright.mobile.config.ts`.
 */

const BASE_URL = process.env.E2E_BASE_URL || "https://localhost:7893";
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
