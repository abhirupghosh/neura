import { expect, test, type Page } from "@playwright/test";

/**
 * E2E for Lens 6 (Docs).
 *
 * The Docs lens is deliberately self-contained: the schema doc itself is
 * bundled at build time (`schema-docs.json`), and the only live data is
 * `/health` + per-table list endpoints. So this spec mocks Better Auth
 * + the design-system proxy with realistic fixtures and exercises the
 * full surface — TOC, scrolling, anchor load, embedded preview, fields
 * collapsible.
 */

const baseURL = process.env.E2E_BASE_URL || "https://localhost:7893";

const SESSION = {
  session: {
    id: "docs-session",
    token: "docs-session-token",
    userId: "docs-user",
    expiresAt: "2099-01-01T00:00:00.000Z",
  },
  user: {
    id: "docs-user",
    name: "Docs Lens E2E",
    email: "docs-e2e@abhirupghosh.com",
    role: "admin",
    isActive: true,
  },
};

const HEALTH_FIXTURE = {
  ok: true,
  row_counts: {
    components: 56,
    sections: 20,
    prototypes: 76,
    screens: 0,
    pages: 0,
    flows: 0,
    tokens: 0,
    block_states: 0,
    animations: 0,
    action_sequences: 0,
    sequence_steps: 0,
  },
  pool_status: "ready",
  error: null,
};

const COMPONENTS_FIXTURE = [
  { slug: "primary-button", name: "Primary Button", status: "approved" },
  { slug: "secondary-button", name: "Secondary Button", status: "approved" },
  { slug: "text-input", name: "Text Input", status: "draft" },
  { slug: "checkbox", name: "Checkbox", status: "proposed" },
  { slug: "select-menu", name: "Select Menu", status: "approved" },
];

async function setupMocks(page: Page) {
  await page.context().addCookies([
    {
      name: "better-auth.session_token",
      value: "docs-session-token",
      url: baseURL,
    },
  ]);

  await page.route("**/api/auth/**", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(SESSION),
    });
  });

  await page.route("**/api/proxy/design-system/health", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(HEALTH_FIXTURE),
    });
  });

  await page.route(
    /\/api\/proxy\/design-system\/components(\?|$)/,
    async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(COMPONENTS_FIXTURE),
      });
    },
  );

  // Other list endpoints — return [] so the page renders the empty
  // callout where appropriate.
  await page.route(
    /\/api\/proxy\/design-system\/(sections|screens|pages|flows|sequences)(\?|\/|$)/,
    async (route) => {
      const url = route.request().url();
      if (url.includes("/sections")) {
        // Sections are seeded (20 rows) — return 5 to exercise both
        // "view all" links and the live-data preview row.
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify(
            Array.from({ length: 5 }, (_, i) => ({
              slug: `section-${i + 1}`,
              name: `Sample Section ${i + 1}`,
              status: i === 0 ? "approved" : "draft",
            })),
          ),
        });
      } else {
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify([]),
        });
      }
    },
  );
}

test("docs lens renders the 14-table TOC with live counts", async ({
  page,
}) => {
  await setupMocks(page);
  await page.goto("/design-system/docs");

  // Page header is rendered immediately from the bundled schema-docs.json.
  await expect(
    page.getByRole("heading", { name: "Design System Schema" }),
  ).toBeVisible();

  // TOC has all 14 entries.
  const toc = page.getByTestId("docs-toc");
  await expect(toc).toBeVisible();
  const tocLinks = toc.locator('a[data-testid^="toc-link-"]');
  await expect(tocLinks).toHaveCount(14);

  // Components count badge surfaces the health fixture.
  const componentsTocLink = page.getByTestId("toc-link-components");
  await expect(componentsTocLink).toContainText("Components");
  await expect(componentsTocLink).toContainText("56");
});

test("clicking a TOC entry smooth-scrolls to that section", async ({
  page,
}) => {
  await setupMocks(page);
  await page.goto("/design-system/docs");

  // Wait for hydration — the TOC entries render server-side but the
  // onClick handler only fires after the page is interactive. A `body[data-react-hydrated]`
  // attribute would be cleaner; in this codebase we settle for waiting on
  // the live preview (which depends on a useEffect-triggered SWR fetch).
  await expect(page.getByTestId("docs-toc")).toBeVisible();
  await expect(page.getByTestId("preview-row-components")).toBeVisible();

  // Sequence steps is the last section (16) — guaranteed to be off the
  // first viewport. Clicking the TOC entry should bring the section
  // into view via smooth scroll and update the URL hash.
  const lastSection = page.getByTestId("section-sequence_steps");
  await expect(lastSection).toBeAttached();

  await page.getByTestId("toc-link-sequence_steps").click();

  // Hash updates synchronously in `handleJump` — this is the fastest
  // signal that the handler fired.
  await expect.poll(() => page.url()).toContain("#sequence_steps");

  // Smooth scroll completes within ~500ms.
  await expect(lastSection).toBeInViewport({ ratio: 0.05 });
});

test("components section shows the embedded live preview with 5 cards", async ({
  page,
}) => {
  await setupMocks(page);
  await page.goto("/design-system/docs#components");

  // Wait for SWR to settle. The preview row should hold exactly 5
  // cards from the fixture.
  const previewRow = page.getByTestId("preview-row-components");
  await expect(previewRow).toBeVisible();
  await expect(previewRow.locator('[data-testid="preview-card"]')).toHaveCount(
    5,
  );

  // First card matches the fixture.
  await expect(previewRow.getByText("Primary Button")).toBeVisible();

  // "View all (56)" link points at the catalog deep-link.
  const viewAll = page.getByTestId("view-all-components");
  await expect(viewAll).toBeVisible();
  await expect(viewAll).toContainText("View all (56)");
});

test("empty tables show the 0-rows callout", async ({ page }) => {
  await setupMocks(page);
  await page.goto("/design-system/docs");

  // Screens has 0 rows + a list endpoint that returns [], so we render
  // the soft callout.
  await page.getByTestId("toc-link-screens").click();
  const callout = page.getByTestId("empty-callout-screens");
  await expect(callout).toBeVisible();
  await expect(callout).toContainText("0 rows today");
});

test("fields collapsible toggles open and lists the parsed fields", async ({
  page,
}) => {
  await setupMocks(page);
  await page.goto("/design-system/docs");

  // Wait for the live preview row to settle before interacting with the
  // collapsible — SWR cascades a few re-renders that would otherwise
  // race the click handler.
  await expect(page.getByTestId("preview-row-components")).toBeVisible();

  const fields = page.getByTestId("fields-table-components");
  await fields.scrollIntoViewIfNeeded();

  const toggle = fields.getByRole("button", { name: /Fields \(\d+\)/ });
  await expect(toggle).toHaveAttribute("aria-expanded", "false");

  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-expanded", "true");

  // Schema-docs.json parses 17 fields for `components`; the `id` copy
  // button is the first row.
  await expect(page.getByTestId("field-copy-id")).toBeVisible();
});

test("loading with an anchor hash scrolls to that section", async ({
  page,
}) => {
  await setupMocks(page);
  await page.goto("/design-system/docs#prototypes");

  const prototypesSection = page.getByTestId("section-prototypes");
  await expect(prototypesSection).toBeInViewport({ ratio: 0.1 });
});
