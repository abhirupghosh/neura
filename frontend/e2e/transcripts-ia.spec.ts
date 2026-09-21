import { expect, test } from "@playwright/test";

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

test("recent-sessions list renders at both breakpoints in light and dark", async ({
  page,
}) => {
  await page.context().addCookies([
    {
      name: "better-auth.session_token",
      value: "transcripts-ia-fixture-session",
      url: process.env.E2E_BASE_URL || "https://localhost:7893",
    },
  ]);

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
      await expect(page.getByText("Today", { exact: true })).toBeVisible();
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
