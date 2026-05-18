/**
 * NEURA-549 / NEURA-545 — Inspector token linking E2E coverage.
 *
 * Two flows covered:
 *
 *   1. **Click-to-navigate** — a token chip in the Tokens tab (or in
 *      the palette) opens a resource tab with key ``<family>:<name>``
 *      and ``kind: "token"``. The chip carries ``data-token-id``,
 *      ``data-token-family``, and ``data-token-name`` so we can find
 *      it deterministically without relying on text content.
 *
 *   2. **Drag-to-bind / unbind** — drag a palette chip onto a prop row
 *      in the Code tab and verify a ``PUT
 *      /components/{slug}/tokens/{prop}`` is issued, the bindings
 *      cache refreshes, and the resulting row can be unbound with a
 *      ``DELETE`` round-trip.
 *
 * The drop is dispatched via Playwright's pointer-event scripting
 * because HTML5 drag-and-drop is famously hard to simulate via the
 * built-in ``dragAndDrop`` helper — we emit ``dragstart`` on the
 * source, ``dragover`` and ``drop`` on the target with a real
 * ``DataTransfer`` payload. This matches the production parser in
 * :func:`parseTokenDragPayload`.
 */
import { expect, test } from "@playwright/test";
import path from "node:path";

import {
  BASE,
  COMPONENTS,
  createMockState,
  ensureSignedInIfRequired,
  HAS_BACKEND,
  installMockBackend,
  runDir,
  TOKENS_BY_FAMILY,
} from "./_shared";

const SPEC_DIR = runDir("token-linking");
const SLUG = COMPONENTS.button.slug;

test.describe("Workbench — token linking (click + drag)", () => {
  test("click a palette chip → opens a token resource tab", async ({ page }) => {
    if (!HAS_BACKEND) {
      await installMockBackend(page);
    }
    await ensureSignedInIfRequired(page);

    const resp = await page
      .goto(`${BASE}/design-system/inspector/${SLUG}`, {
        waitUntil: "domcontentloaded",
        timeout: 15_000,
      })
      .catch(() => null);
    test.skip(resp === null, `Frontend not reachable at ${BASE}`);

    await page.getByTestId("tab-tokens").click();
    await expect(page.getByTestId("inspector-tab-tokens")).toBeVisible({
      timeout: 20_000,
    });
    await expect(page.getByTestId("token-palette")).toBeVisible();

    const colorToken = TOKENS_BY_FAMILY.color[0];
    const chipSelector = `[data-token-family="${colorToken.family}"][data-token-name="${colorToken.name}"]`;
    const chip = page.locator(chipSelector).first();
    await chip.waitFor({ state: "visible", timeout: 10_000 });
    await chip.click();

    const tokenTabKey = `${colorToken.family}:${colorToken.name}`;
    await expect(page.getByTestId(`resource-tab-${tokenTabKey}`)).toBeVisible({
      timeout: 10_000,
    });

    await page.screenshot({
      path: path.join(SPEC_DIR, "01-token-tab-open.png"),
      fullPage: false,
    });
  });

  test("drag palette chip → prop row issues PUT, unbind issues DELETE", async ({
    page,
  }) => {
    const state = createMockState();
    if (!HAS_BACKEND) {
      await installMockBackend(page, state);
    }
    await ensureSignedInIfRequired(page);

    const resp = await page
      .goto(`${BASE}/design-system/inspector/${SLUG}`, {
        waitUntil: "domcontentloaded",
        timeout: 15_000,
      })
      .catch(() => null);
    test.skip(resp === null, `Frontend not reachable at ${BASE}`);

    // The PropsPanel drop targets live inside the Code tab.
    await page.getByTestId("tab-code").click();
    const propRow = page.getByTestId("prop-background");
    await propRow.waitFor({ state: "visible", timeout: 20_000 });

    // Find a draggable palette chip — easiest way is via the Tokens
    // tab so the palette is mounted. The palette stays in the DOM
    // when we switch back to Code; we only need to hold onto the
    // ``data-token-id`` for the drag payload.
    await page.getByTestId("tab-tokens").click();
    const colorToken = TOKENS_BY_FAMILY.color[0];
    const chipSelector = `[data-token-family="${colorToken.family}"][data-token-name="${colorToken.name}"][data-draggable="true"]`;
    const chip = page.locator(chipSelector).first();
    await chip.waitFor({ state: "visible", timeout: 10_000 });
    const tokenId = await chip.getAttribute("data-token-id");
    expect(tokenId).toBeTruthy();

    // Re-mount the Code tab so prop-background is visible for the drop.
    await page.getByTestId("tab-code").click();
    await propRow.waitFor({ state: "visible" });

    // Dispatch the HTML5 drag manually with the canonical payload.
    await propRow.evaluate(
      (el, payload) => {
        const dt = new DataTransfer();
        dt.setData(
          "application/x-design-system-token",
          JSON.stringify(payload),
        );
        const fireAt = (type: string) => {
          el.dispatchEvent(
            new DragEvent(type, {
              bubbles: true,
              cancelable: true,
              dataTransfer: dt,
            }),
          );
        };
        fireAt("dragenter");
        fireAt("dragover");
        fireAt("drop");
      },
      {
        tokenId,
        family: colorToken.family,
        name: colorToken.name,
      },
    );

    // PUT recorded in the mock state.
    await expect.poll(() => state.calls.putBindings.length).toBeGreaterThan(0);
    expect(state.calls.putBindings[0]).toMatchObject({
      slug: SLUG,
      propName: "background",
      tokenId,
    });

    // Bindings list refreshes with the new row.
    await page.getByTestId("tab-tokens").click();
    await expect(page.getByTestId("binding-row-background")).toBeVisible({
      timeout: 10_000,
    });

    await page.screenshot({
      path: path.join(SPEC_DIR, "02-bind-complete.png"),
      fullPage: false,
    });

    // Unbind → DELETE.
    await page.getByTestId("binding-unbind-background").click();
    await expect.poll(() => state.calls.deleteBindings.length).toBeGreaterThan(
      0,
    );
    expect(state.calls.deleteBindings[0]).toMatchObject({
      slug: SLUG,
      propName: "background",
    });
    await expect(page.getByTestId("binding-row-background")).toHaveCount(0);

    await page.screenshot({
      path: path.join(SPEC_DIR, "03-unbind-complete.png"),
      fullPage: false,
    });
  });
});
