import { expect, test } from "@playwright/test";

/**
 * Playwright coverage for Lens 4 — Sequences.
 *
 * Today the `action_sequences` table is empty, so the index lens shows the
 * teaching hero with two dialog launchers and the schema-preview card. The
 * detail page is exercised through the `?demo=1` fixture branch because no
 * real slugs exist.
 *
 * We stub:
 *   - Better-Auth (`/api/auth/**`) so the dashboard layout accepts the
 *     test session without going to the real auth backend.
 *   - The design-system health probe and sequences list endpoints, so the
 *     topbar shows the connected pill and the index renders the empty
 *     hero (not a loading skeleton or an error state).
 */

const baseURL = process.env.E2E_BASE_URL || "https://localhost:7893";

async function bootstrap(page: import("@playwright/test").Page) {
  await page.context().addCookies([
    {
      name: "better-auth.session_token",
      value: "design-system-sequences-fixture-session",
      url: baseURL,
    },
  ]);

  await page.route("**/api/auth/**", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        session: {
          id: "session-1",
          token: "design-system-sequences-fixture-session",
          userId: "user-1",
          expiresAt: "2099-01-01T00:00:00.000Z",
        },
        user: {
          id: "user-1",
          name: "Lens 4 fixture",
          email: "lens-4@abhirupghosh.com",
          role: "admin",
          isActive: true,
        },
      }),
    });
  });

  // Health probe — drives the connected pill in the topbar.
  await page.route("**/api/proxy/design-system/health", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        ok: true,
        row_counts: { components: 0, action_sequences: 0 },
        pool_status: "idle",
        error: null,
      }),
    });
  });

  // Empty list — drives the empty-state hero on the index lens.
  await page.route("**/api/proxy/design-system/sequences*", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify([]),
    });
  });
}

test.describe("Lens 4 — Sequences", () => {
  test("index empty state renders the hero and schema preview", async ({ page }) => {
    await bootstrap(page);
    await page.goto("/design-system/sequences");

    // Hero copy
    await expect(
      page.getByRole("heading", { name: "Canonical user journeys." }),
    ).toBeVisible();
    await expect(page.getByTestId("sequences-empty-hero")).toBeVisible();

    // Both invitation cards exist.
    await expect(page.getByText("Read the proposal", { exact: false })).toBeVisible();
    await expect(
      page.getByText("Seed the first sequence", { exact: false }),
    ).toBeVisible();

    // Schema preview lists both tables.
    const preview = page.getByTestId("sequences-schema-preview");
    await expect(preview).toBeVisible();
    await expect(preview).toContainText("action_sequences");
    await expect(preview).toContainText("sequence_steps");
  });

  test("opens the proposal dialog with explainer content", async ({ page }) => {
    await bootstrap(page);
    await page.goto("/design-system/sequences");

    await page.getByText("Read the proposal", { exact: false }).click();

    const dialog = page.getByTestId("sequences-proposal-dialog");
    await expect(dialog).toBeVisible();
    await expect(dialog).toContainText("Action sequences");
    await expect(dialog).toContainText("decision point");
    await expect(dialog).toContainText("Signal");
  });

  test("opens the seed-handoff dialog and exposes a copy button", async ({
    page,
  }) => {
    await bootstrap(page);
    await page.goto("/design-system/sequences");

    await page.getByText("Seed the first sequence", { exact: false }).click();

    const dialog = page.getByTestId("sequences-seed-handoff-dialog");
    await expect(dialog).toBeVisible();
    await expect(dialog).toContainText("Your mission");
    await expect(dialog).toContainText("review_draft");
    await expect(page.getByTestId("seed-handoff-copy-button")).toBeVisible();
  });

  test("demo mode renders the fixture journey tree", async ({ page }) => {
    await bootstrap(page);
    await page.goto("/design-system/sequences/demo?demo=1");

    // Header
    await expect(
      page.getByRole("heading", {
        name: /QA agent uses an AI-suggested reply draft/i,
      }),
    ).toBeVisible();
    await expect(page.getByText("demo fixture", { exact: false })).toBeVisible();

    // Timeline + at least one step node + Signal 2 chip.
    await expect(page.getByTestId("journey-timeline")).toBeVisible();
    await expect(page.getByTestId("step-node-step-review")).toBeVisible();
    await expect(page.getByTestId("signal-chip-signal_2").first()).toBeVisible();
  });

  test("clicking a step opens the drawer with row fields", async ({ page }) => {
    await bootstrap(page);
    await page.goto("/design-system/sequences/demo?demo=1");

    await page.getByTestId("step-node-step-edit-apply").click();

    const drawer = page.getByTestId("step-drawer");
    await expect(drawer).toBeVisible();
    await expect(drawer).toContainText("action_id");
    await expect(drawer).toContainText("on_kind");
    await expect(drawer).toContainText("emits_signal");
  });
});
