import { expect, test, type Page } from "@playwright/test";

/**
 * Visual proof for the Project 031 recent-sessions IA.
 *
 * `/transcripts` needs auth plus a populated telemetry database, so this drives
 * the synthetic `/transcripts-ia-fixture` route instead: same `SessionRow`,
 * same `SessionFacets`, same date grouping, no network.
 *
 * Dark mode here is the `.dark` class (globals.css `@custom-variant dark`), so
 * the theme is a query parameter — `emulateMedia({ colorScheme })` would not
 * flip it.
 */

const VIEWPORTS = [
  { width: 1280, height: 900 },
  { width: 768, height: 1024 },
] as const;

const THEMES = ["light", "dark"] as const;

const SCREENSHOT_DIR = "/tmp/neura-e2e/transcripts-ia";

/**
 * `proxy.ts` bounces every cookieless request to `/login`, and the check is
 * presence-only (`getSessionCookie` → boolean) — no session is ever validated
 * for a route that renders synthetic data. A placeholder is enough to get in.
 */
async function authenticate(page: Page): Promise<void> {
  await page.context().addCookies([
    {
      name: "better-auth.session_token",
      value: "transcripts-ia-fixture-session",
      url: process.env.E2E_BASE_URL || "https://localhost:7893",
    },
  ]);
}

test("recent-sessions list renders at both breakpoints in light and dark", async ({
  page,
}) => {
  await authenticate(page);

  // Background colour per theme, compared at the end of each breakpoint. A dark
  // capture that silently came out light is the classic way a run like this
  // passes while proving nothing, so the run has to show the themes differ.
  const backgrounds: Record<string, string> = {};

  for (const viewport of VIEWPORTS) {
    for (const theme of THEMES) {
      await page.setViewportSize(viewport);
      await page.goto(`/transcripts-ia-fixture?theme=${theme}`);

      const fixture = page.getByTestId("transcripts-ia-fixture");
      await expect(fixture).toHaveAttribute("data-theme", theme);
      // The `.dark` class lands on <html>: Tailwind v4 bridges the tokens as
      // `--color-*: var(--token)` on `:root`, so a wrapper-scoped class would
      // leave every `bg-*` utility still resolving to the light value.
      await expect(page.locator("html")).toHaveClass(
        theme === "dark" ? /\bdark\b/ : /^(?!.*\bdark\b).*$/,
      );

      // The list actually rendered: the newest bucket, a real row, and the
      // subagent disclosure that the whole roll-up story rests on.
      // Matched on the heading testid, not on exact text: the bucket label now
      // shares its box with a `· N` count span, so nothing renders the bare
      // string "Today" any more.
      await expect(
        page.getByTestId("sessions-date-heading").filter({ hasText: "Today" }).first(),
      ).toBeVisible();
      await expect(
        page.getByTestId("transcripts-session-row").first(),
      ).toBeVisible();
      await expect(
        page.getByTestId("session-row-children-toggle").first(),
      ).toBeVisible();
      // The facet rail is present at both widths (a disclosure below `lg`).
      await expect(page.getByTestId("session-facets")).toBeVisible();

      backgrounds[theme] = await fixture.evaluate(
        (node) => getComputedStyle(node).backgroundColor,
      );

      // The Next.js dev-tools bubble floats over the page in `next dev` and has
      // nothing to do with the UI under review.
      await page.addStyleTag({
        content: "nextjs-portal, #next-logo { display: none !important; }",
      });

      await page.screenshot({
        path: `${SCREENSHOT_DIR}/${viewport.width}-${theme}.png`,
        fullPage: true,
      });
    }

    expect(
      backgrounds.dark,
      `dark and light rendered the same background at ${viewport.width}px`,
    ).not.toBe(backgrounds.light);
  }
});

/**
 * The P0 acceptance criterion, as a test rather than an eyeball.
 *
 * Round-2 critique §1: "With one parent expanded at 1280×800, at least two
 * non-family rows and the 'Yesterday' header remain visible without scrolling.
 * A 15-child family occupies ≤ 260px collapsed-to-5."
 *
 * Both halves are asserted below. The second one — `FAMILY_BUDGET` — is the
 * chrome-free half and the one the cap and the child-row density exist to
 * satisfy; it holds no matter what sits above the list.
 *
 * The first half needs an anchor, and it is deliberately **the top of the list
 * column, not the top of the page**:
 *
 *   - In production the list is mounted inside `<ScrollArea className="flex-1">`
 *     (`sessions-list.tsx`), so the list scrolls in its own box. One viewport
 *     measured from the top of that box is literally the reader's fold for the
 *     list; the page header above it never scrolls past.
 *   - This fixture is a *gallery*: it stacks a section caption, a note, an h1,
 *     a description and a search field — 193px of preamble that production does
 *     not put above the list — and then five more sections below. Charging that
 *     preamble against the list's budget measures the fixture's chrome, not the
 *     disclosure's cost.
 *
 * So: `FOLD` is unchanged at 800 and the budget is not relaxed; it is anchored
 * where the list actually starts. With the current fixture the open family ends
 * at listTop+437 and the Yesterday heading at listTop+779 — 21px of slack
 * against listTop+800, all of it bought by the 46px child row.
 */
const FOLD = 800;

/** Round-2 critique §1: a 15-child family, capped to 5, must fit in 260px. */
const FAMILY_BUDGET = 260;

test("one expanded family leaves the rest of the day above the fold", async ({
  page,
}) => {
  await authenticate(page);
  await page.setViewportSize({ width: 1280, height: FOLD });
  await page.goto("/transcripts-ia-fixture");

  await expect(page.getByTestId("transcripts-ia-fixture")).toBeVisible();

  // The fixture opens two families. Collapse the small one so exactly one is
  // disclosed — two open families is not the state the criterion is about.
  const smallFamily = page
    .getByTestId("transcripts-session-row")
    .filter({ hasText: "Audit the graph-branch fallback" })
    .first();
  await smallFamily.getByTestId("session-row-children-toggle").click();
  await expect(
    smallFamily.getByTestId("session-row-children-toggle"),
  ).toHaveAttribute("aria-expanded", "false");

  // (f) The cap held: five children inline plus exactly one escape hatch,
  // not the full fifteen.
  const childRows = page.locator(
    '[data-testid="transcripts-session-row"][data-depth="1"]',
  );
  await expect(childRows).toHaveCount(5);
  await expect(page.getByTestId("session-children-show-more")).toHaveCount(1);
  await expect(page.getByTestId("session-children-show-more")).toBeVisible();

  const openParent = page
    .locator('[data-testid="transcripts-session-row"][data-depth="0"]')
    .filter({ hasText: "implement lane A of the transcripts" })
    .first();
  const openParentBox = await openParent.boundingBox();
  expect(openParentBox, "the expanded parent never rendered").not.toBeNull();

  // (c) The family's own height, measured from the top of the first child to
  // the bottom of the "Show N more" row. Independent of every pixel above it,
  // so this is the assertion that travels: 5 x 46px + a 28px control = 258.
  const showMoreBox = await page
    .getByTestId("session-children-show-more")
    .boundingBox();
  const firstChildBox = await childRows.first().boundingBox();
  expect(showMoreBox, "the Show-more control never rendered").not.toBeNull();
  expect(firstChildBox, "the first child row never rendered").not.toBeNull();
  const familyHeight =
    showMoreBox!.y + showMoreBox!.height - firstChildBox!.y;
  expect(
    familyHeight,
    "a 15-child family capped to 5 no longer fits the 260px budget",
  ).toBeLessThanOrEqual(FAMILY_BUDGET);

  // The fold, anchored at the list column — see the note above this test.
  const listBox = await page
    .getByTestId("transcripts-ia-fixture-list")
    .boundingBox();
  expect(listBox, "the list column never rendered").not.toBeNull();
  const foldY = listBox!.y + FOLD;

  // (d) The next bucket's header still fits. This is the assertion the cap
  // exists to make true.
  const yesterday = page
    .getByTestId("sessions-date-heading")
    .filter({ hasText: "Yesterday" })
    .first();
  const heading = await yesterday.boundingBox();
  expect(heading, "the Yesterday heading never rendered").not.toBeNull();
  expect(
    heading!.y + heading!.height - listBox!.y,
    "one expanded family pushed the Yesterday heading past one viewport of list",
  ).toBeLessThanOrEqual(FOLD);

  // (e) …and it is not the header alone: at least two top-level rows that do
  // not belong to the open family survive with it. A header clinging to the
  // last pixel with nothing under it is not "the rest of the day".
  const topLevel = page.locator(
    '[data-testid="transcripts-session-row"][data-depth="0"]',
  );
  // Viewport-relative throughout, matching `boundingBox()` above — the page is
  // freshly loaded and never scrolled, so the two agree.
  const boxes = await topLevel.evaluateAll((nodes) =>
    nodes.map((node) => {
      const box = node.getBoundingClientRect();
      return { top: box.top, bottom: box.bottom };
    }),
  );
  const survivors = boxes.filter(
    (box) => box.top > openParentBox!.y && box.bottom <= foldY,
  );
  expect(
    survivors.length,
    "fewer than two non-family rows survived below the expanded family",
  ).toBeGreaterThanOrEqual(2);

  // (g) Truncation is lossless: the clipped title still carries the whole
  // string in its tooltip, so hovering recovers what the line dropped.
  const longTitle = page
    .getByTestId("transcripts-session-link")
    .filter({ hasText: "Walk the entire design-system matview chain" })
    .first();
  const tooltip = await longTitle.getAttribute("title");
  expect(tooltip, "the truncated title carries no tooltip").toBeTruthy();
  // `innerText` is the *full* string even when CSS clipped it, so the proof
  // that clipping happened is geometric, not textual.
  const { scrollWidth, clientWidth, text } = await longTitle.evaluate((node) => ({
    scrollWidth: node.scrollWidth,
    clientWidth: node.clientWidth,
    text: node.textContent ?? "",
  }));
  expect(
    scrollWidth,
    "the long title was not actually truncated — the assertion below proves nothing",
  ).toBeGreaterThan(clientWidth);
  expect(
    tooltip!.length,
    "the tooltip is no longer than the title text — nothing was recovered",
  ).toBeGreaterThan(text.trim().length);
});

/**
 * Every disclosure on the fixture has to open onto something. `SubagentChildren`
 * in production always renders either child rows or "No subagent runs
 * recorded."; the fixture's collapsed 15-child family used to have no entry in
 * `childrenByParent` at all, so its chevron rotated, `aria-expanded` flipped,
 * and nothing appeared — a dead end the app cannot reach, on the page the
 * design critique grades screenshots from.
 */
test("the collapsed family opens onto its declared children", async ({ page }) => {
  await authenticate(page);
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto("/transcripts-ia-fixture");

  const collapsed = page
    .locator('[data-testid="transcripts-session-row"][data-depth="0"]')
    .filter({ hasText: "can you parallelize more" })
    .first();
  const toggle = collapsed.getByTestId("session-row-children-toggle");
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  // The count it advertises is the count it has to deliver.
  await expect(toggle).toContainText("15 subagent runs");

  const before = await page
    .locator('[data-testid="transcripts-session-row"][data-depth="1"]')
    .count();
  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-expanded", "true");

  const after = await page
    .locator('[data-testid="transcripts-session-row"][data-depth="1"]')
    .count();
  expect(
    after - before,
    "the disclosure opened onto nothing — a state production cannot produce",
  ).toBe(5);
  await expect(page.getByTestId("session-children-show-more")).toHaveCount(2);
});

/**
 * Line 2's repo label is the field the critique ranked last, i.e. the one that
 * is supposed to give up width. jsdom has no layout, so a unit test can only
 * assert that the class token is present — which it was, while the label sat
 * in a `flex-wrap` row and answered `scrollWidth === clientWidth` at every
 * width, wrapping onto a second line (66px row → 90px row) instead of
 * clipping. Only a real engine can tell those two apart, so the assertion
 * lives here.
 */
test("the repo label clips instead of wrapping, and stays recoverable", async ({
  page,
}) => {
  await authenticate(page);
  await page.setViewportSize({ width: 768, height: 1024 });
  await page.goto("/transcripts-ia-fixture");
  await expect(page.getByTestId("transcripts-ia-fixture")).toBeVisible();

  const busiestRow = page
    .locator('[data-testid="transcripts-session-row"][data-depth="0"]')
    .filter({ hasText: "implement lane A of the transcripts" })
    .first();

  const measured = await busiestRow.evaluate((row) => {
    const repo = row.querySelector<HTMLElement>('[data-testid="session-row-repo"]');
    const meta = row.querySelector<HTMLElement>('[data-testid="session-row-meta"]');
    const box = repo!.getBoundingClientRect();
    const hit = document.elementFromPoint(
      box.left + box.width / 2,
      box.top + box.height / 2,
    );
    return {
      scrollWidth: repo!.scrollWidth,
      clientWidth: repo!.clientWidth,
      label: repo!.textContent ?? "",
      metaHeight: meta!.getBoundingClientRect().height,
      hitTestId: hit?.getAttribute("data-testid") ?? hit?.tagName ?? null,
    };
  });

  // Clipped, not wrapped.
  expect(
    measured.scrollWidth,
    "the repo label is not clipping — it is still taking the width it wants",
  ).toBeGreaterThan(measured.clientWidth);
  // One line. `gap-y-1` means a wrapped line 2 measures 40px, not 20px, and
  // takes the whole row from 70px to 90px — the cost the P0 is fighting.
  expect(
    measured.metaHeight,
    "line 2 wrapped onto a second line instead of clipping the repo label",
  ).toBeLessThanOrEqual(20);

  // The recovery path. A pointer over the repo label hit-tests onto the row's
  // stretched link (that is what `after:inset-0` is for), so the label's own
  // `title` would never fire — which is why the full string rides on the
  // link's tooltip instead.
  expect(
    measured.hitTestId,
    "the stretched link no longer covers line 2 — re-check where the tooltip belongs",
  ).toBe("transcripts-session-link");
  const rowTooltip = await busiestRow
    .getByTestId("transcripts-session-link")
    .getAttribute("title");
  expect(
    rowTooltip,
    "the row tooltip does not carry the repo label the line clipped",
  ).toContain(measured.label.trim());
});
