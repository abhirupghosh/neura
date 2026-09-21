import { expect, test, type Page } from "@playwright/test";

/**
 * Visual verification for the conversation reader.
 *
 * The reader has no logged-in browser in this workstream, so `/transcript-preview`
 * renders the synthetic fixture with no network and no auth, and this spec is
 * how the design gets *looked at* rather than assumed. Modelled on
 * `e2e/source-pill.spec.ts`, which covers the other auth-free fixture route.
 *
 * It is deliberately both a camera and a test: the screenshots are the
 * deliverable, but a screenshot of a page that silently stopped folding tool
 * results is indistinguishable from a screenshot of a working one.
 *
 * The behavioural assertions live in ONE test and the captures in their own,
 * rather than assert-then-shoot inside each. A shared row component drifting
 * away from the conversation model should turn one test red, not blind the
 * design loop — when the page is broken is exactly when someone needs to see
 * a picture of it.
 *
 * Local run (never production, never `infisical run`):
 *
 *   cd frontend && bun run dev --port 7894
 *   cd frontend && E2E_BASE_URL=http://127.0.0.1:7894 bun run e2e:transcript-preview
 */

const BASE_URL = process.env.E2E_BASE_URL || "http://127.0.0.1:7894";
const SHOT_DIR = process.env.E2E_OUTPUT_DIR || "/tmp/neura-e2e/conversation-view";

/**
 * `/transcript-preview` needs no backend, but it is NOT public: `src/proxy.ts`
 * redirects every path without a session cookie to `/login`, fixture routes
 * included. A dummy cookie is enough — the proxy's check is an optimistic
 * cookie-presence test and the page fetches nothing. Same workaround as
 * `source-pill.spec.ts`.
 */
async function openPreview(page: Page, query = ""): Promise<void> {
  await page.context().addCookies([
    {
      name: "better-auth.session_token",
      value: "transcript-preview-fixture-session",
      url: BASE_URL,
    },
  ]);
  await page.goto(`/transcript-preview${query}`);
  await expect(page.getByTestId("transcript-preview")).toBeVisible();
  // Fonts and the markdown pipeline settle a beat after hydration; without
  // this the first capture of a run is a half-styled page.
  await page.waitForLoadState("networkidle");
}

/** Text that only ever appears inside the first tool call's folded result. */
const FIRST_RESULT_TEXT = "no retry, no ceiling";

test("the reader reads as a conversation", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await openPreview(page);

  // The human's words are the spine of the page: if the first prompt is not
  // findable by scanning, nothing below it is either.
  await expect(page.getByTestId("conversation-prompt-card").first()).toBeVisible();

  // Structural markers are single quiet rules, and the fixture compacts
  // exactly once. Two would mean the fold emitted a boundary per event
  // rather than per compaction; zero means the marker lost its label.
  // Case-insensitive on purpose: the label is the BUILDER's
  // (`MARKER_LABELS`, sentence case) and the rule renders it `uppercase` in
  // CSS, so pinning the casing here would pin two unrelated decisions.
  await expect(page.getByText(/^context compacted$/i)).toHaveCount(1);

  // A rewound run says so in words, never by dashed borders alone.
  await expect(page.getByTestId("conversation-rewind-group").first()).toContainText(
    "undone by a rewind",
  );

  // Tool calls are one line until asked. The result body must be absent from
  // the DOM, not merely clipped — `hidden` content still matches `getByText`.
  const firstToolHeader = page
    .getByTestId("conversation-tool-card")
    .first()
    .locator("button")
    .first();
  await expect(firstToolHeader).toHaveAttribute("aria-expanded", "false");
  await expect(page.getByText(FIRST_RESULT_TEXT)).toHaveCount(0);

  await firstToolHeader.click();
  await expect(firstToolHeader).toHaveAttribute("aria-expanded", "true");
  await expect(page.getByText(FIRST_RESULT_TEXT)).toBeVisible();

  // The session header is the only thing anchoring a reader four thousand
  // pixels down. If it scrolls away, the page stops saying whose work it is.
  const header = page.getByTestId("preview-session-header");
  await page.mouse.wheel(0, 4000);
  await page.waitForTimeout(300);
  await expect(header).toBeVisible();
  const box = await header.boundingBox();
  expect(box).not.toBeNull();
  expect(box!.y).toBeLessThan(120);
});

test("desktop light at 1280", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await openPreview(page);

  // Above the fold is what actually decides whether the page reads as a
  // conversation. A full-page capture flatters any layout.
  await page.screenshot({ path: `${SHOT_DIR}/above-the-fold-1280.png`, fullPage: false });
  await page.screenshot({ path: `${SHOT_DIR}/desktop-light-1280.png`, fullPage: true });
});

test("desktop dark at 1280", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await openPreview(page, "?theme=dark");
  await expect(page.getByTestId("transcript-preview")).toHaveAttribute("data-theme", "dark");
  await page.screenshot({ path: `${SHOT_DIR}/desktop-dark-1280.png`, fullPage: true });
});

test("narrow light at 768", async ({ page }) => {
  await page.setViewportSize({ width: 768, height: 1000 });
  await openPreview(page);

  // 768 is exactly Tailwind `md`. Anything overflowing the viewport here is a
  // horizontal scrollbar on a real tablet.
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(1);

  await page.screenshot({ path: `${SHOT_DIR}/narrow-light-768.png`, fullPage: true });
});

test("narrow dark at 768", async ({ page }) => {
  await page.setViewportSize({ width: 768, height: 1000 });
  await openPreview(page, "?theme=dark");
  await page.screenshot({ path: `${SHOT_DIR}/narrow-dark-768.png`, fullPage: true });
});

test("every tool card open, plumbing shown", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });

  // Plumbing is a filter on rows, not a separate section, so the only honest
  // check that `?plumbing=1` did anything is that it produced more rows.
  await openPreview(page);
  const quietRows = await page.locator("[data-row-kind]").count();

  await openPreview(page, "?expand=tools&plumbing=1");
  expect(await page.locator("[data-row-kind]").count()).toBeGreaterThan(quietRows);

  // `?expand=tools` is applied by clicking headers after mount, so assert it
  // took effect rather than trusting the query string.
  await expect(
    page.getByTestId("conversation-tool-card").first().locator("button").first(),
  ).toHaveAttribute("aria-expanded", "true");

  await page.screenshot({ path: `${SHOT_DIR}/expanded-tools-1280.png`, fullPage: true });
});
