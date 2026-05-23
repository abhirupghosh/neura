/**
 * NEURA-549 / NEURA-547 — Storybook embed + Chromatic pop-out coverage.
 *
 * Three flows:
 *
 *   1. Component with a usable ``storybook_ref`` → clicking the primary
 *      "Open in Storybook" action opens an embedded resource tab whose
 *      ``<iframe>`` ``src`` includes the resolved story id.
 *   2. Same component's secondary "Open in Chromatic" link uses
 *      ``target="_blank"`` and ``href`` points at the canonical
 *      Storybook URL.
 *   3. A component without a ``storybook_ref`` → the primary button
 *      stays disabled with a descriptive ``title``/tooltip.
 *
 * The buttons live in two places — the inspector ``<RenditionHero>``
 * canvas header and the embedded ``<StorybookResourceTab>`` toolbar.
 * The hero is the entry point the designer sees first, so we drive
 * that one; the resource-tab toolbar is reachable from there once the
 * tab opens.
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

const SPEC_DIR = runDir("storybook-embed");

test.describe("Storybook embed + Chromatic pop-out", () => {
  test.beforeEach(async ({ page }) => {
    if (!HAS_BACKEND) {
      await installMockBackend(page);
    }
    await ensureSignedInIfRequired(page);
  });

  test("button: Open in Storybook embeds the iframe; Chromatic link pops new tab", async ({
    page,
  }) => {
    const slug = COMPONENTS.button.slug;
    const resp = await page
      .goto(`${BASE}/design-system/inspector/${slug}`, {
        waitUntil: "domcontentloaded",
        timeout: 15_000,
      })
      .catch(() => null);
    test.skip(resp === null, `Frontend not reachable at ${BASE}`);

    // The hero ships in two flavours (desktop + mobile inline) that
    // share the same testid; pin to the first visible one.
    const heroBtn = page.getByTestId("rendition-hero-storybook-link").first();
    await heroBtn.waitFor({ state: "visible", timeout: 20_000 });
    await expect(heroBtn).toBeEnabled();

    // -- Chromatic secondary link: target=_blank + href present.
    const chromatic = page.getByTestId("rendition-hero-chromatic-link").first();
    await expect(chromatic).toBeVisible();
    await expect(chromatic).toHaveAttribute("target", "_blank");
    const href = await chromatic.getAttribute("href");
    expect(href).toBeTruthy();
    // The canonical url is built off the design-system config's
    // storybook_url + the resolved story id.
    expect(href).toMatch(/storybook\.example\.com/);
    expect(href).toContain("ui-button--primary");

    // -- Primary action opens an embedded resource tab.
    await heroBtn.click();
    const sbTabKey = `sb:${slug}`;
    await expect(page.getByTestId(`resource-tab-${sbTabKey}`)).toBeVisible({
      timeout: 10_000,
    });
    await expect(page.getByTestId("storybook-resource-tab")).toBeVisible();
    const iframe = page.getByTestId("storybook-resource-tab-iframe");
    await expect(iframe).toBeVisible();
    const src = await iframe.getAttribute("src");
    expect(src).toBeTruthy();
    expect(src).toContain("ui-button--primary");

    await page.screenshot({
      path: path.join(SPEC_DIR, "01-storybook-embedded.png"),
      fullPage: false,
    });
  });

  test("heading (no storybook_ref): primary button is disabled with the expected tooltip", async ({
    page,
  }) => {
    const slug = COMPONENTS.heading.slug; // ``storybook_ref: null`` in fixtures.
    const resp = await page
      .goto(`${BASE}/design-system/inspector/${slug}`, {
        waitUntil: "domcontentloaded",
        timeout: 15_000,
      })
      .catch(() => null);
    test.skip(resp === null, `Frontend not reachable at ${BASE}`);

    // The hero ships in two flavours (desktop + mobile inline) that
    // share the same testid; pin to the first visible one.
    const heroBtn = page.getByTestId("rendition-hero-storybook-link").first();
    await heroBtn.waitFor({ state: "visible", timeout: 20_000 });
    await expect(heroBtn).toBeDisabled();
    const title = await heroBtn.getAttribute("title");
    expect(title).toMatch(/storybook_ref/);

    // The Chromatic link is absent when no story id is resolvable —
    // there's nothing to open. (Hero ships in desktop + mobile so
    // either both render or both stay hidden; assert zero of either.)
    await expect(
      page.getByTestId("rendition-hero-chromatic-link"),
    ).toHaveCount(0);

    await page.screenshot({
      path: path.join(SPEC_DIR, "02-storybook-disabled.png"),
      fullPage: false,
    });
  });
});
