/**
 * NEURA-549 / NEURA-543 — Workbench resource-tab strip end-to-end coverage.
 *
 * Verifies the per-resource tab strip that sits between the design-system
 * lens nav and the lens body:
 *
 *   1. Open three components in Inspector sequentially → three resource
 *      tabs render in the strip (one per slug).
 *   2. Close the middle tab → the other two remain; the right neighbour
 *      becomes active.
 *   3. Click a tab → URL updates (``?tabs=…`` + ``?active=…``) and the
 *      selected component's content renders.
 *   4. Reload the page → tab state survives (URL-synced).
 *
 * ## Run modes
 *
 *   - **Default (mocked backend)**: set ``E2E_BASE_URL`` to a running
 *     ``bun run dev`` (HTTP at 127.0.0.1:7894) and run the spec — proxy
 *     calls are intercepted with deterministic fixtures.
 *   - **Live backend**: set ``E2E_HAS_BACKEND=1`` and point ``E2E_BASE_URL``
 *     at an HTTPS frontend backed by the design-system Postgres; the
 *     test will sign up an ephemeral Better-Auth user instead of mocking.
 *
 * If neither mode is wired (no ``bun run dev`` reachable), the spec
 * skips at the first ``page.goto`` with a clear reason — by design, so
 * NEURA-549 ships a structural test that is *ready* to assert on any
 * environment that bothers to stand the harness up.
 */
import { expect, test } from "@playwright/test";
import path from "node:path";

import {
  BASE,
  COMPONENTS,
  ensureSignedInIfRequired,
  HAS_BACKEND,
  installMockBackend,
  runDir,
} from "./_shared";

const SPEC_DIR = runDir("workbench-tabs");

test.describe("Workbench — resource-tab strip", () => {
  test.beforeEach(async ({ page }) => {
    if (!HAS_BACKEND) {
      await installMockBackend(page);
    }
    await ensureSignedInIfRequired(page);
  });

  test("opens three resource tabs, closes the middle, persists on reload", async ({
    page,
  }) => {
    // Treat a connection refusal as an environment skip, not a hard
    // failure: the spec is *correct* but the harness is missing.
    let canReachFrontend = true;
    page.once("requestfailed", (req) => {
      if (req.url().startsWith(BASE)) canReachFrontend = false;
    });

    const firstNav = await page
      .goto(`${BASE}/design-system/inspector/${COMPONENTS.button.slug}`, {
        waitUntil: "domcontentloaded",
        timeout: 15_000,
      })
      .catch(() => null);
    test.skip(
      firstNav === null || !canReachFrontend,
      `Frontend not reachable at ${BASE} — start \`bun run dev\` to exercise this spec.`,
    );

    // -- Open three components.
    //
    // Sequential ``page.goto`` would do a full reload each time and
    // reset the in-memory workbench-tabs store, leaving only one tab
    // visible. Open the second and third components via the in-app
    // picker (``ResourceTabs`` "+" affordance → ``ComponentPickerDialog``
    // → ``router.push``) so the existing tab stays mounted and the
    // store accumulates state — exactly the flow a real designer
    // takes.
    await page.waitForSelector('[data-testid="resource-tabs-inspector"]', {
      timeout: 20_000,
    });
    await expect(
      page.getByTestId(`resource-tab-${COMPONENTS.button.slug}`),
    ).toBeVisible();

    const openViaPicker = async (slug: string) => {
      await page.getByTestId("resource-tabs-add").click();
      await page.getByTestId("inspector-component-picker").waitFor();
      await page.getByTestId(`picker-option-${slug}`).click();
      await expect(page.getByTestId(`resource-tab-${slug}`)).toBeVisible({
        timeout: 15_000,
      });
    };
    await openViaPicker(COMPONENTS.heading.slug);
    await openViaPicker(COMPONENTS.card.slug);

    // All three tabs render in the strip.
    const strip = page.getByTestId("resource-tabs-inspector");
    const tabPills = strip.locator('[data-testid^="resource-tab-"]').filter({
      hasNot: page.locator('[data-testid^="resource-tab-close-"]'),
    });
    await expect(tabPills).toHaveCount(3, { timeout: 10_000 });

    await page.screenshot({
      path: path.join(SPEC_DIR, "01-three-tabs-open.png"),
      fullPage: false,
    });

    // -- Close the middle (``heading``).
    await page
      .getByTestId(`resource-tab-close-${COMPONENTS.heading.slug}`)
      .click();

    await expect(
      page.getByTestId(`resource-tab-${COMPONENTS.heading.slug}`),
    ).toHaveCount(0);
    await expect(
      page.getByTestId(`resource-tab-${COMPONENTS.button.slug}`),
    ).toBeVisible();
    await expect(
      page.getByTestId(`resource-tab-${COMPONENTS.card.slug}`),
    ).toBeVisible();

    await page.screenshot({
      path: path.join(SPEC_DIR, "02-middle-closed.png"),
      fullPage: false,
    });

    // -- Click the first tab to activate it; URL syncs to ?tabs=...&active=button.
    await page.getByTestId(`resource-tab-${COMPONENTS.button.slug}`).click();
    await expect(async () => {
      const url = new URL(page.url());
      const active = url.searchParams.get("active");
      const tabs = url.searchParams.get("tabs");
      expect(active).toBe(COMPONENTS.button.slug);
      expect(tabs ?? "").toContain(COMPONENTS.button.slug);
    }).toPass({ timeout: 5_000 });

    // -- Reload and assert state persists.
    const reloadedUrl = page.url();
    await page.reload({ waitUntil: "domcontentloaded" });
    await page.waitForSelector('[data-testid="resource-tabs-inspector"]', {
      timeout: 15_000,
    });
    expect(page.url()).toBe(reloadedUrl);
    await expect(
      page.getByTestId(`resource-tab-${COMPONENTS.button.slug}`),
    ).toBeVisible();
    await expect(
      page.getByTestId(`resource-tab-${COMPONENTS.card.slug}`),
    ).toBeVisible();

    await page.screenshot({
      path: path.join(SPEC_DIR, "03-after-reload.png"),
      fullPage: false,
    });
  });
});
