import { expect, test, type Locator, type Page } from "@playwright/test";

/**
 * Visual verification for the conversation reader.
 *
 * The reader has no logged-in browser in this workstream, so
 * `/transcript-preview` mounts the REAL `ConversationView` against the
 * synthetic fixture — SWR seeded, no network, no auth — and this spec is how
 * the design gets *looked at* rather than assumed. Modelled on
 * `e2e/source-pill.spec.ts`, which covers the other auth-free fixture route.
 *
 * Because the preview now renders the shipped component inside the shipped
 * layout classes, the assertions here cover things no unit test can reach:
 * that the height chain actually resolves in a browser (the virtualised
 * column measures non-zero), and that the sticky header survives scrolling
 * the COLUMN rather than the window.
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
  /*
   * A generous first wait, on purpose. The route is streamed: the boundary
   * arrives as `<div hidden id="S:0">` and only becomes visible when React's
   * client bundle boots and swaps it in. Against a DEV server compiling on
   * demand — and with Playwright running these tests in parallel against one
   * of them — that first boot has been seen to take tens of seconds, while an
   * idle server does it in under a second. The default 15s expect timeout
   * turns that into a flake that looks like "the page does not render".
   */
  await expect(page.getByTestId("transcript-preview")).toBeVisible({ timeout: 90_000 });
  // The real view, not a static column: wait for the chrome and the
  // virtualised column, so nothing below races the first measured layout.
  await expect(page.getByTestId("transcripts-conversation")).toBeVisible();
  await expect(page.getByTestId("conversation-session-header")).toBeVisible();
  await expect(page.getByTestId("transcripts-conversation-list")).toBeVisible();
  // Fonts and the markdown pipeline settle a beat after hydration; without
  // this the first capture of a run is a half-styled page.
  await page.waitForLoadState("networkidle");
}

/** Text that only ever appears inside the first tool call's folded result. */
const FIRST_RESULT_TEXT = "no retry, no ceiling";

test("the reader reads as a conversation", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await openPreview(page);

  /*
   * P0-1, and the reason this route mounts the real component: the column
   * only scrolls if the height chain from `(dashboard)/layout.tsx` down to
   * `ConversationList` resolves. A broken link in that chain collapses the
   * box to the ~0px the virtualiser then renders nothing into, which no unit
   * test sees — happy-dom measures every box as 0 and the list falls back to
   * a synthetic viewport height.
   *
   * Asserted as the chain rather than as one number: the shell is
   * height-definite (`main` is exactly the viewport), and the column inside
   * it is the thing that overflows. How much is LEFT for the column after the
   * chrome above it is a separate question, and it has its own test below.
   */
  const list = page.getByTestId("transcripts-conversation-list");
  const listBox = await list.boundingBox();
  expect(listBox).not.toBeNull();
  expect(listBox!.height).toBeGreaterThan(0);

  const mainBox = await page.getByTestId("transcript-preview").boundingBox();
  expect(mainBox!.height).toBe(900);
  // The column owns the scroll — it is shorter than its content, and the
  // document itself does not scroll.
  const listMetrics = await list.evaluate((node) => ({
    scrollHeight: node.scrollHeight,
    clientHeight: node.clientHeight,
  }));
  expect(listMetrics.scrollHeight).toBeGreaterThan(listMetrics.clientHeight);
  expect(
    await page.evaluate(
      () => document.documentElement.scrollHeight <= document.documentElement.clientHeight,
    ),
  ).toBe(true);

  // The human's words are the spine of the page: if the first prompt is not
  // findable by scanning, nothing below it is either. Visible WITHOUT
  // scrolling — a first prompt below the fold means the chrome above it grew.
  const firstPrompt = page.getByTestId("conversation-prompt-card").first();
  await expect(firstPrompt).toBeVisible();
  const promptBox = await firstPrompt.boundingBox();
  expect(promptBox).not.toBeNull();
  expect(promptBox!.y).toBeLessThan(900);

  // Tool calls are one line until asked. The result body must be absent from
  // the DOM, not merely clipped — `hidden` content still matches `getByText`.
  // Done while the list is still at the top, where the first card is mounted.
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

  /*
   * The session header is the only thing anchoring a reader four thousand
   * pixels down. If it scrolls away, the page stops saying whose work it is.
   *
   * The wheel is aimed at the LIST, not the window: the column owns the
   * scroll now, so scrolling the document moves nothing and the assertion
   * would pass vacuously.
   */
  const header = page.getByTestId("conversation-session-header");
  await list.hover();
  await page.mouse.wheel(0, 4000);
  await page.waitForTimeout(300);
  expect(await list.evaluate((node) => node.scrollTop)).toBeGreaterThan(0);
  await expect(header).toBeVisible();
  const box = await header.boundingBox();
  expect(box).not.toBeNull();
  expect(box!.y).toBeLessThan(120);

  /*
   * Structural markers are single quiet rules, and the fixture compacts
   * exactly once. Two would mean the fold emitted a boundary per event rather
   * than per compaction; zero means the marker lost its label.
   *
   * Reached by SCROLLING rather than asserted on the first screen: the
   * compaction boundary and the rewind group sit two thirds of the way down a
   * VIRTUALISED list, so neither is in the DOM until the reader gets there.
   * That is the substantive difference between this preview and the static
   * column it replaced, and a spec that asserted on the whole list at once
   * would have been asserting the old page.
   *
   * Case-insensitive on purpose: the label is the BUILDER's (`MARKER_LABELS`,
   * sentence case) and the rule renders it `uppercase` in CSS, so pinning the
   * casing here would pin two unrelated decisions.
   */
  await scrollListUntilFound(page, list, page.getByText(/^context compacted$/i));
  await expect(page.getByText(/^context compacted$/i)).toHaveCount(1);

  // A rewound run says so in words, never by dashed borders alone.
  const rewind = page.getByTestId("conversation-rewind-group").first();
  await scrollListUntilFound(page, list, rewind);
  await expect(rewind).toContainText("undone by a rewind");
});

/**
 * Wheel the conversation column down until `target` is in the DOM.
 *
 * The rows are windowed, so "is it on the page?" is only answerable by
 * walking the list the way a reader does. Starts from wherever the column
 * already is and gives up at the bottom rather than after a fixed count, so a
 * row that genuinely is not there fails as "not found" instead of as a
 * timeout somewhere else.
 */
async function scrollListUntilFound(
  page: Page,
  list: Locator,
  target: Locator,
): Promise<void> {
  await list.hover();
  for (let step = 0; step < 60; step += 1) {
    if ((await target.count()) > 0) return;
    const atEnd = await list.evaluate(
      (node) => node.scrollTop + node.clientHeight >= node.scrollHeight - 2,
    );
    if (atEnd) break;
    await page.mouse.wheel(0, 400);
    await page.waitForTimeout(80);
  }
  // One last look: the final wheel may have mounted it.
  await expect(target).toHaveCount(1);
}

/*
 * The other half of P0-1: a column that resolves to a height is not the same
 * as a column with room to read in. At 1280×900 the chrome above it must
 * leave the conversation at least 500px.
 *
 * This measured ~376px and carried a `test.fail()` marker while
 * `SessionHeader` rendered one chip per child session — the fixture carries
 * the 110 children the critic measured on the real parent, so the header
 * alone took ~450px. The header now folds that list behind a disclosure and
 * clips itself to 88px, so the marker is gone and the number is asserted
 * straight.
 */
test("the conversation column has room to read in at 1280x900", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await openPreview(page);

  const listBox = await page.getByTestId("transcripts-conversation-list").boundingBox();
  expect(listBox).not.toBeNull();
  expect(listBox!.height).toBeGreaterThanOrEqual(500);
});

/*
 * The header's own budget, at the width where it is scarcest.
 *
 * Two separate failures live here and neither is reachable from a unit test.
 * The identity clip is what keeps a 110-child session from burying the
 * conversation, and it is only real if a browser applies the clip. The
 * horizontal one is subtler: at 390px the bar measured `scrollWidth 394 >
 * 390` — four pixels of it outside the viewport with nothing to scroll them
 * into view.
 */
test("the session header fits its budget at 390x844", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await openPreview(page);

  const header = page.getByTestId("conversation-session-header");
  const height = await header.evaluate((node) => node.getBoundingClientRect().height);
  // Below `sm` the header is three rows: the repo, the view toggle, then
  // when the session ran. Measured 129px at 390px. 132 leaves a pixel of
  // font rounding and still fails if a fourth row appears.
  expect(height).toBeLessThanOrEqual(132);

  // Measured on the clipped content wrapper rather than the header: the
  // header is the clip's parent, so its own scrollWidth cannot see the
  // overflow this is about.
  const overflow = await header.evaluate((node) => {
    const body = node.querySelector(":scope > div") as HTMLElement;
    return body.scrollWidth - body.clientWidth;
  });
  expect(overflow).toBeLessThanOrEqual(0);

  // The fold is the reason the height fits, so name it — otherwise a header
  // that lost its child list entirely would pass this test.
  await expect(page.getByTestId("conversation-header-subagents")).toBeVisible();
  await expect(page.getByTestId("conversation-header-children")).toHaveCount(0);
});

test("desktop light at 1280", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await openPreview(page);

  // Above the fold is what actually decides whether the page reads as a
  // conversation. A full-page capture flatters any layout — and here the two
  // are the same picture anyway, because the column owns the scroll and the
  // document is exactly one viewport tall.
  await page.screenshot({ path: `${SHOT_DIR}/above-the-fold-1280.png`, fullPage: false });
  await page.screenshot({ path: `${SHOT_DIR}/desktop-light-1280.png`, fullPage: true });

  /*
   * ...and one capture from INSIDE the conversation.
   *
   * The two above open on the first prompt, which is where a reader starts
   * but is not where the row design lives: neither necessarily contains a
   * tool card, a marker or a rewind group. Scrolling the column is how a
   * reader reaches those, so the camera does the same.
   */
  const list = page.getByTestId("transcripts-conversation-list");
  await list.evaluate((node) => node.scrollTo({ top: 1200 }));
  await page.waitForTimeout(400);
  await page.screenshot({ path: `${SHOT_DIR}/mid-session-1280.png`, fullPage: false });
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

test("phone light at 390", async ({ page }) => {
  // 390 is an iPhone 14. Below `md` the shell is NOT height-definite, so the
  // column stops owning the scroll and the page scrolls as a whole — the only
  // thing asserted here is that the header chrome still fits its width.
  await page.setViewportSize({ width: 390, height: 844 });
  await openPreview(page);

  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(1);

  await page.screenshot({ path: `${SHOT_DIR}/narrow-390.png`, fullPage: false });
});

test("every tool card open, plumbing shown", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });

  /*
   * Plumbing is a filter on rows, not a separate section, so the honest check
   * that `?plumbing=1` did anything is that it produced MORE ROWS.
   *
   * Not by counting `[data-row-kind]`: the list is virtualised, so the number
   * of mounted rows is a property of the viewport (~14 either way) and that
   * comparison is vacuous. The virtualiser's total size — the column's
   * `scrollHeight` — is the measure that actually tracks the row count.
   */
  await openPreview(page);
  const quietHeight = await page
    .getByTestId("transcripts-conversation-list")
    .evaluate((node) => node.scrollHeight);

  // Plumbing ALONE, with no `?expand=tools`: expanding tool cards also grows
  // the column, so measuring the two together would not say which did it.
  await openPreview(page, "?plumbing=1");
  // The toggle's own label is the view's statement that it is on; the URL
  // control is a click on it, so this is what says the click landed.
  await expect(page.getByTestId("transcripts-show-plumbing")).toContainText("Hide plumbing");
  const loudHeight = await page
    .getByTestId("transcripts-conversation-list")
    .evaluate((node) => node.scrollHeight);
  expect(loudHeight).toBeGreaterThan(quietHeight);

  await openPreview(page, "?expand=tools&plumbing=1");
  await expect(page.getByTestId("transcripts-show-plumbing")).toContainText("Hide plumbing");

  // `?expand=tools` is applied by clicking headers after mount, so assert it
  // took effect rather than trusting the query string.
  await expect(
    page.getByTestId("conversation-tool-card").first().locator("button").first(),
  ).toHaveAttribute("aria-expanded", "true");

  // Shot from inside the conversation, for the same reason as
  // `mid-session-1280.png`: an expanded tool card the capture does not
  // contain is not evidence that the cards expanded.
  const list = page.getByTestId("transcripts-conversation-list");
  await list.evaluate((node) => node.scrollTo({ top: 900 }));
  await page.waitForTimeout(400);
  await page.screenshot({ path: `${SHOT_DIR}/expanded-tools-1280.png`, fullPage: false });
});

/*
 * ---------------------------------------------------------------------------
 * Round-2 critique acceptance.
 *
 * Everything below needs a REAL CASCADE, which is exactly why the round-1
 * heading fix shipped green and rendered at 24px: `prose-h2:` compiles to a
 * zero-specificity `:where()` rule, Streamdown emits its own `text-2xl` on
 * the element, and no unit test in jsdom can see which of the two won. These
 * assertions read `getComputedStyle`.
 * ---------------------------------------------------------------------------
 */

/** Wheel the column until a locator has at least one match, then return it. */
async function reveal(page: Page, target: Locator): Promise<Locator> {
  await scrollListUntilFound(page, page.getByTestId("transcripts-conversation-list"), target);
  return target;
}

test("markdown headings stay under the page title", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await openPreview(page);

  const heading = await reveal(
    page,
    page.locator("[data-testid=conversation-text-block] h2").first(),
  );
  const sizes = await heading.evaluate((node) => {
    const h2 = getComputedStyle(node).fontSize;
    const h3 = node.parentElement?.querySelector("h3");
    return { h2, h3: h3 ? getComputedStyle(h3).fontSize : null };
  });
  // A transcript has no headline. 15px for an h2, under the 14px-ish page
  // identity rather than three times it.
  expect(sizes.h2).toBe("15px");
});

test("an edit card opens onto its diff", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await openPreview(page);

  const edit = await reveal(
    page,
    page.getByTestId("conversation-tool-card").filter({ hasText: "+12 −3" }).first(),
  );
  await edit.locator("button").first().click();

  const pane = page.getByTestId("conversation-diff-pane");
  await expect(pane).toBeVisible();
  expect(await pane.locator(".diff-add").count()).toBeGreaterThan(0);
  expect(await pane.locator(".diff-del").count()).toBeGreaterThan(0);

  // The picture is the point: a pane that exists in the DOM and renders as
  // an undifferentiated grey block is not the fix anybody asked for.
  await page.screenshot({ path: `${SHOT_DIR}/edit-diff-1280.png`, fullPage: false });
});

test("a plumbing run opens onto what it actually says", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await openPreview(page, "?plumbing=1");

  const marker = await reveal(
    page,
    page.locator("[data-testid=conversation-marker][data-variant=system]").first(),
  );
  await marker.locator("button").first().click();

  const entries = page.getByTestId("conversation-marker-entries").first();
  await expect(entries).toBeVisible();
  // Never the event type over again — the numbers and identifiers are the
  // whole reason anyone opens one of these rows.
  await expect(entries).toContainText(/model|cwd|in \d|turn|permission/i);
  await page.screenshot({ path: `${SHOT_DIR}/plumbing-detail-1280.png`, fullPage: false });
});

test("neutral status chips stay secondary in dark mode", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await openPreview(page, "?theme=dark");

  const chip = await reveal(page, page.locator("[data-status-kind=lines]").first());
  const relative = await chip.evaluate((node) => {
    /*
     * Measured by PAINTING each colour into a 1×1 canvas and reading the
     * pixel back, rather than by regexing the computed string. This theme
     * resolves to `oklab(…)` / `lab(…)`, whose three numbers are not r,g,b —
     * reading them as if they were is how a chip at 7:1 measured 1.2.
     */
    const ctx = document.createElement("canvas").getContext("2d")!;
    const rgb = (value: string): [number, number, number] => {
      ctx.clearRect(0, 0, 1, 1);
      ctx.fillStyle = value;
      ctx.fillRect(0, 0, 1, 1);
      const [r, g, b] = ctx.getImageData(0, 0, 1, 1).data;
      return [r, g, b];
    };
    const luminance = (value: string) =>
      rgb(value)
        .map((channel) => channel / 255)
        .map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4))
        .reduce((sum, c, index) => sum + c * [0.2126, 0.7152, 0.0722][index], 0);

    // The chip is transparent, so its background is whatever is painted
    // behind it — walk up until something actually paints.
    let surface: HTMLElement | null = node as HTMLElement;
    let background = "";
    while (surface) {
      const value = getComputedStyle(surface).backgroundColor;
      if (!/rgba\(0, 0, 0, 0\)|transparent/.test(value)) {
        background = value;
        break;
      }
      surface = surface.parentElement;
    }
    const fg = luminance(getComputedStyle(node).color);
    const bg = luminance(background || "#000000");
    const [hi, lo] = fg > bg ? [fg, bg] : [bg, fg];
    return (hi + 0.05) / (lo + 0.05);
  });

  // Readable (AA at small text), but nowhere near the ~17:1 near-white chip
  // that used to out-rank the title beside it.
  expect(relative).toBeGreaterThanOrEqual(4.5);
  expect(relative).toBeLessThanOrEqual(12);
});

test("the phone header is opaque and the titles keep their tails", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await openPreview(page);

  // A two-row see-through header over scrolling prose reads as a bug, not as
  // depth: the prompt text stayed legible THROUGH the repo name.
  const alpha = await page
    .getByTestId("conversation-session-header")
    .evaluate((node) => {
      const background = getComputedStyle(node).backgroundColor;
      const parts = background.match(/[\d.]+/g)!.map(Number);
      return parts.length < 4 ? 1 : parts[3];
    });
  expect(alpha).toBe(1);

  const edit = await reveal(
    page,
    page.getByTestId("conversation-tool-card").filter({ hasText: "+12 −3" }).first(),
  );
  const title = edit.getByTestId("conversation-tool-title");
  const tail = title.locator("span").nth(1);
  // The basename and the churn are the two things the title exists to show,
  // and tail-truncation ate both: `Edit src/neura/server/webhooks_github.…`.
  await expect(tail).toHaveText(/webhooks_github\.py \+12 −3/);
  const clipped = await tail.evaluate((node) => node.scrollWidth - node.clientWidth);
  expect(clipped).toBeLessThanOrEqual(1);
});

test("every disclosure in the stream can be seen to have focus", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await openPreview(page, "?plumbing=1");

  // Walked rather than sampled: the six without a ring were exactly the ones
  // nobody had walked — `Thinking`, `Show less`, the rewind group.
  const list = page.getByTestId("transcripts-conversation-list");
  const unringed = new Set<string>();
  for (let step = 0; step < 40; step += 1) {
    for (const name of await list.evaluate((node) =>
      Array.from(node.querySelectorAll("button"))
        // Streamdown renders (and styles) its own copy control inside a code
        // fence; its ring comes from the scoped rule in `globals.css`, not
        // from a utility we can put on its className.
        .filter((button) => !button.closest(".conversation-markdown"))
        .filter((button) => !/focus-visible:ring/.test(button.className))
        .map((button) => button.textContent?.trim().slice(0, 40) || "(unnamed)"),
    )) {
      unringed.add(name);
    }
    const atEnd = await list.evaluate(
      (node) => node.scrollTop + node.clientHeight >= node.scrollHeight - 2,
    );
    if (atEnd) break;
    await list.evaluate((node) => node.scrollBy(0, 400));
    await page.waitForTimeout(60);
  }
  expect(Array.from(unringed)).toEqual([]);
});

test("every row's meta line carries a seq and a clock", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await openPreview(page);

  const metas = await page
    .getByTestId("transcripts-conversation-list")
    .evaluate((node) =>
      Array.from(node.querySelectorAll("[data-testid=conversation-row-meta]")).map(
        (span) => span.textContent?.trim() ?? "",
      ),
    );
  expect(metas.length).toBeGreaterThan(0);
  for (const meta of metas) {
    expect(meta).toMatch(/^#\d+ · \d{2}:\d{2}:\d{2}/);
  }
});

test("the plumbing toggle keeps its count in both states", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await openPreview(page, "?plumbing=1");
  await expect(page.getByTestId("transcripts-show-plumbing")).toHaveText(/plumbing \(\d+\)/);
});
