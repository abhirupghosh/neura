/**
 * Phase 10 / NEURA-521 — inline prose + status editing on the Inspector.
 *
 * Validates the click → edit → blur autosave loop end-to-end against
 * a live backend + Postgres. The spec:
 *
 *   1. Signs up an ephemeral Better Auth user (per-user identity is
 *      a hard prerequisite — the REST PATCH 403s without it).
 *   2. Loads the Inspector for the well-known seed component
 *      ``button``.
 *   3. Records the original ``when_used`` value (so the spec can
 *      restore it after, leaving the seed clean for subsequent runs).
 *   4. Clicks the read-only chip, types a deterministic new value
 *      into the textarea, blurs by clicking outside, and waits for
 *      the "Saving…" indicator to clear.
 *   5. Reloads the page. The new value must persist (proves the
 *      PATCH round-tripped to Postgres).
 *   6. Confirms the value via the proxy API (`GET
 *      /api/proxy/design-system/components/button`) — equivalent to
 *      the direct DB query the runbook calls out, but stays inside
 *      the public surface.
 *   7. Restores the original value so the seed is back to its known
 *      baseline.
 *
 * Screenshots land in ``E2E_OUTPUT_DIR`` (default
 * ``/tmp/neura-e2e/playwright``) and video at the same path under
 * the spec's auto-generated folder.
 */
import { expect, test } from "@playwright/test";

const BASE = process.env.E2E_BASE_URL ?? "https://localhost:7893";

interface EphemeralUser {
  email: string;
  password: string;
}

async function ensureSignedIn(
  page: import("@playwright/test").Page,
): Promise<EphemeralUser> {
  const stamp = Date.now();
  const email = `phase10-${stamp}@abhirupghosh.com`;
  const password = `phase10-${stamp}-pw!`;
  const res = await page.request.post(`${BASE}/api/auth/sign-up/email`, {
    headers: {
      "Content-Type": "application/json",
      "x-forwarded-host": "neura.abhirupghosh.com",
      "x-forwarded-proto": "https",
    },
    data: { email, password, name: `Phase 10 Tester ${stamp}` },
  });
  expect(
    res.ok(),
    `sign-up failed: ${res.status()} ${await res.text()}`,
  ).toBeTruthy();
  return { email, password };
}

async function getComponentJSON(
  page: import("@playwright/test").Page,
  slug: string,
): Promise<Record<string, unknown>> {
  const res = await page.request.get(
    `${BASE}/api/proxy/design-system/components/${slug}`,
  );
  expect(res.ok(), `component fetch failed: ${res.status()}`).toBeTruthy();
  return (await res.json()) as Record<string, unknown>;
}

test.describe("Inspector inline prose edit", () => {
  test("edits when_used, persists across reload, surfaces via API", async ({
    page,
  }, testInfo) => {
    await ensureSignedIn(page);
    const slug = "button";

    // Capture the canonical value so the test can restore it on teardown
    // and assert against a known baseline mid-run.
    const before = await getComponentJSON(page, slug);
    const originalWhenUsed = (before.when_used as string) ?? "";

    await page.goto(`${BASE}/design-system/inspector/${slug}`);
    await expect(page.getByTestId("prose-section-when_used")).toBeVisible({
      timeout: 15_000,
    });

    // Screenshot the read-only chip before any edit.
    await page.screenshot({
      path: testInfo.outputPath("01-before-edit.png"),
      fullPage: false,
    });

    // Click the chip — toggles into the textarea.
    await page.getByTestId("prose-display-when_used").click();
    const editor = page.getByTestId("prose-editor-when_used");
    await expect(editor).toBeVisible();
    await expect(editor).toBeFocused();

    const stamp = Date.now();
    const nextValue = `Phase 10 inline edit at ${stamp}. Use this affordance when the surface needs a tappable commit on a primary action with one or more secondary alternatives.`;
    await editor.fill(nextValue);

    // Screenshot the in-progress edit.
    await page.screenshot({
      path: testInfo.outputPath("02-during-edit.png"),
      fullPage: false,
    });

    // Blur by clicking outside — this is the canonical "I'm done"
    // signal. The chip should re-appear and ``Saving…`` should clear.
    await page.locator("body").click({ position: { x: 5, y: 5 } });

    // Wait for the "Saving…" indicator to vanish (request settled).
    await expect(
      page.getByTestId("prose-saving-when_used"),
    ).toHaveCount(0, { timeout: 15_000 });

    // The chip is back, showing the new value.
    await expect(page.getByTestId("prose-display-when_used")).toBeVisible();
    await expect(page.getByTestId("prose-display-when_used")).toContainText(
      `Phase 10 inline edit at ${stamp}`,
    );

    // Hard reload — proves the value was persisted, not just held in
    // the SWR cache.
    await page.reload();
    await expect(page.getByTestId("prose-display-when_used")).toContainText(
      `Phase 10 inline edit at ${stamp}`,
      { timeout: 15_000 },
    );

    // Screenshot post-reload to prove persistence visually.
    await page.screenshot({
      path: testInfo.outputPath("03-after-reload.png"),
      fullPage: false,
    });

    // API cross-check — equivalent to a direct DB query against the
    // local Postgres but stays inside the proxy surface.
    const after = await getComponentJSON(page, slug);
    expect(after.when_used).toContain(`Phase 10 inline edit at ${stamp}`);

    // Teardown — restore the original value so the seed stays clean.
    if (originalWhenUsed) {
      const restore = await page.request.patch(
        `${BASE}/api/proxy/design-system/components/${slug}`,
        {
          headers: { "Content-Type": "application/json" },
          data: { when_used: originalWhenUsed },
        },
      );
      expect(
        restore.ok(),
        `restore failed: ${restore.status()}`,
      ).toBeTruthy();
    }
  });

  test("status dropdown updates the row and reverts cleanly", async ({
    page,
  }, testInfo) => {
    await ensureSignedIn(page);
    const slug = "button";

    const before = await getComponentJSON(page, slug);
    const originalStatus = (before.status as string) ?? "draft";

    await page.goto(`${BASE}/design-system/inspector/${slug}`);
    await expect(page.getByTestId("prose-status-select")).toBeVisible({
      timeout: 15_000,
    });

    await page.screenshot({
      path: testInfo.outputPath("04-status-before.png"),
      fullPage: false,
    });

    // Pick a different status — ``proposed`` is the safe intermediate
    // since it doesn't trigger publish-side flows.
    const targetStatus =
      originalStatus === "proposed" ? "draft" : "proposed";
    await page
      .getByTestId("prose-status-select")
      .selectOption({ value: targetStatus });

    // Wait for the saving indicator to clear.
    await expect(page.getByTestId("prose-status-saving")).toHaveCount(0, {
      timeout: 15_000,
    });

    await page.reload();
    await expect(page.getByTestId("prose-status-select")).toHaveValue(
      targetStatus,
      { timeout: 15_000 },
    );

    await page.screenshot({
      path: testInfo.outputPath("05-status-after.png"),
      fullPage: false,
    });

    // Restore original via API.
    const restore = await page.request.patch(
      `${BASE}/api/proxy/design-system/components/${slug}`,
      {
        headers: { "Content-Type": "application/json" },
        data: { status: originalStatus },
      },
    );
    expect(restore.ok()).toBeTruthy();
  });
});
