/**
 * Phase 11 / NEURA-522 — Token Library edit E2E.
 *
 * Walks the editable path described in the PRD:
 *
 *   1. Sign in as the ephemeral test user.
 *   2. Navigate /design-system/tokens.
 *   3. Click the "color" family.
 *   4. Edit a known color token (e.g. `primary-500`) — change the hex.
 *   5. Blur, wait 800ms for the PATCH to land.
 *   6. Reload the page.
 *   7. Assert the new value renders in the swatch.
 *
 * Runbook: see `docs/agent-e2e-testing.md`. The harness expects the local
 * Next.js dev server over HTTPS (Better Auth requires secure cookies) and
 * production `neura-auth` + `neura-api`. Screenshots and the MP4 video are
 * stored under `/tmp/neura-e2e/phase11-<RUN_ID>/` and are NOT committed.
 *
 * The spec uses the standard `getByTestId` selectors landed in Phase 11
 * (`family-tab-color`, `token-card-color-{name}-hex-input`, `…-swatch`).
 * Two execution modes are supported:
 *
 *   - Live mode (default): no fetch stubbing, talks to neura-api.
 *   - Stub mode (`E2E_STUBS=1`): mocks the design-system endpoints so the
 *     spec can run in CI without a live database. Useful when the
 *     ephemeral user fixture is unavailable.
 */

import { expect, test, type Page } from "@playwright/test";

const baseURL = process.env.E2E_BASE_URL || "https://127.0.0.1:3003";
const runId = process.env.E2E_RUN_ID || new Date().toISOString().replace(/[:.]/g, "-");
const artifactDir =
  process.env.E2E_ARTIFACT_DIR || `/tmp/neura-e2e/phase11-${runId}`;

const TEST_TOKEN_NAME = process.env.E2E_TOKEN_NAME || "primary-500";
const ORIGINAL_HEX = process.env.E2E_TOKEN_ORIGINAL_HEX || "#7c3aed";
const NEW_HEX = process.env.E2E_TOKEN_NEW_HEX || "#ff5722";

const useStubs = process.env.E2E_STUBS === "1";

async function bypassAuthStub(page: Page) {
  await page.context().addCookies([
    {
      name: "better-auth.session_token",
      value: "phase11-edit-fixture-session",
      url: baseURL,
    },
  ]);
  await page.route("**/api/auth/**", async (route) => {
    if (route.request().url().includes("/get-session")) {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          session: {
            id: "session-1",
            token: "phase11-edit-fixture-session",
            userId: "user-1",
            expiresAt: "2026-12-31T00:00:00.000Z",
          },
          user: {
            id: "user-1",
            name: "Phase 11 Editor",
            email: "phase11@abhirupghosh.com",
            role: "admin",
            isActive: true,
          },
        }),
      });
      return;
    }
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: "{}",
    });
  });
}

/**
 * In stub mode the spec runs against a fake design-system endpoint that
 * holds a single editable color token in memory. PATCH overwrites the
 * stored value so the reload-and-assert path works without a real DB.
 */
async function installStubs(page: Page) {
  let storedHex = ORIGINAL_HEX;
  await page.route(
    "**/api/proxy/design-system/tokens/families/color",
    (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify([
          {
            id: "color-primary-500",
            family: "color",
            name: TEST_TOKEN_NAME,
            value: { hex_fallback: storedHex, hex: storedHex, l: 0.62, c: 0.21, h: 295, a: 1 },
            description: null,
            usage_notes: null,
            alias_of: null,
            canonical_prototype_id: null,
            status: "approved",
            version: 1,
            created_at: null,
            updated_at: null,
          },
        ]),
      }),
  );
  await page.route("**/api/proxy/design-system/tokens/families", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(["color"]),
    }),
  );
  await page.route(
    "**/api/proxy/design-system/tokens/*",
    async (route) => {
      if (route.request().method() === "PATCH") {
        const body = JSON.parse(route.request().postData() || "{}");
        const next = (body.value ?? {}) as Record<string, unknown>;
        if (typeof next.hex === "string") storedHex = next.hex;
        if (typeof next.hex_fallback === "string") storedHex = next.hex_fallback;
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({
            id: "color-primary-500",
            family: "color",
            name: TEST_TOKEN_NAME,
            value: { ...next, hex: storedHex, hex_fallback: storedHex },
            description: null,
            usage_notes: null,
            alias_of: null,
            canonical_prototype_id: null,
            status: "approved",
            version: 2,
            created_at: null,
            updated_at: new Date().toISOString(),
          }),
        });
        return;
      }
      await route.fallback();
    },
  );
}

async function ensureSignedInLive(page: Page) {
  // Live mode (default): sign up an ephemeral Better Auth user so the
  // proxy-attached cookies satisfy the auth gate. Mirrors the pattern
  // used by every other Phase 10-14 spec.
  const stamp = Date.now();
  const email = `phase11-${stamp}@abhirupghosh.com`;
  const password = `phase11-${stamp}-pw!`;
  const res = await page.request.post(`${baseURL}/api/auth/sign-up/email`, {
    headers: {
      "Content-Type": "application/json",
      "x-forwarded-host": "neura.abhirupghosh.com",
      "x-forwarded-proto": "https",
    },
    data: { email, password, name: `Phase 11 Tester ${stamp}` },
  });
  expect(
    res.ok(),
    `sign-up failed: ${res.status()} ${await res.text()}`,
  ).toBeTruthy();
}

test.describe("phase 11 — token library edit", () => {
  test.beforeEach(async ({ page }) => {
    if (useStubs) {
      await bypassAuthStub(page);
      await installStubs(page);
    } else {
      await ensureSignedInLive(page);
    }
  });

  test("user can edit a color token hex and the new value persists on reload", async ({
    page,
  }) => {
    await page.goto(`${baseURL}/design-system/tokens`);
    await expect(page.getByTestId("tokens-page")).toBeVisible();
    await page.screenshot({
      path: `${artifactDir}/01-tokens-page-loaded.png`,
      fullPage: true,
    });

    // Step 3 — select the color family.
    await page.getByTestId("family-tab-color").click();
    await expect(page).toHaveURL(/family=color/);

    // Step 4 — edit the hex on a known color token.
    const hexInputTestId = `token-card-${TEST_TOKEN_NAME}-hex-input`;
    const swatchTestId = `token-card-${TEST_TOKEN_NAME}-swatch`;
    await expect(page.getByTestId(hexInputTestId)).toBeVisible();
    await page.screenshot({
      path: `${artifactDir}/02-color-family-before-edit.png`,
      fullPage: true,
    });

    const hexInput = page.getByTestId(hexInputTestId);
    await hexInput.fill(NEW_HEX);

    // Step 5 — blur to trigger PATCH and wait for the network round-trip.
    await hexInput.blur();
    await page.waitForTimeout(800);
    await page.screenshot({
      path: `${artifactDir}/03-after-blur.png`,
      fullPage: true,
    });

    // Step 6 — navigate fresh to the tokens page with family=color so
    // the assertion runs against a server-render, not a cached SWR
    // mount. ``page.reload()`` alone occasionally lands on the
    // ``/design-system`` shell page instead of the tokens lens when
    // the route group renders before SWR has rehydrated.
    await page.goto(`${baseURL}/design-system/tokens?family=color`);
    await expect(page.getByTestId("tokens-page")).toBeVisible({
      timeout: 15_000,
    });
    // Wait for the card to mount before reading the value — the
    // family panel fetches via SWR and the input renders only once
    // the family has resolved.
    await expect(page.getByTestId(hexInputTestId)).toBeVisible({
      timeout: 15_000,
    });
    await expect(page.getByTestId(hexInputTestId)).toHaveValue(NEW_HEX);

    // Step 7 — assert the swatch background reflects the new value.
    // The browser normalises inline ``background-color: #ff5722`` into
    // ``rgb(255, 87, 34)`` when serialising the ``style`` attribute, so
    // we accept either the literal hex or the equivalent rgb() form.
    const swatchStyle = await page.getByTestId(swatchTestId).getAttribute("style");
    const styleLower = (swatchStyle ?? "").toLowerCase();
    const hexToRgb = (hex: string) => {
      const m = hex.replace("#", "");
      const r = parseInt(m.slice(0, 2), 16);
      const g = parseInt(m.slice(2, 4), 16);
      const b = parseInt(m.slice(4, 6), 16);
      return `rgb(${r}, ${g}, ${b})`;
    };
    const matchesHex = styleLower.includes(NEW_HEX.toLowerCase());
    const matchesRgb = styleLower.includes(hexToRgb(NEW_HEX).toLowerCase());
    expect(matchesHex || matchesRgb).toBeTruthy();

    await page.screenshot({
      path: `${artifactDir}/04-after-reload.png`,
      fullPage: true,
    });
  });
});
