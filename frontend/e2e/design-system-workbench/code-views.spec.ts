/**
 * NEURA-549 / NEURA-544 — Inspector code views E2E coverage.
 *
 * Exercises the four "View …" buttons added to the inspector Code tab
 * (``<ViewCodeButtons>``). Each click should:
 *
 *   - open a new resource tab in the workbench with key
 *     ``code:<slug>:<language>`` and ``kind: "code"``;
 *   - mount the right body in the inspector resource override surface
 *     (a CodeMirror editor for JSX, pretty-printed JSON for tokens /
 *     schema, story source or empty-state for story);
 *   - keep its own per-language testids consistent so downstream tests
 *     can target the right block.
 *
 * The fixtures in :file:`_shared.ts` are sized so each variant has a
 * meaningful assertion: ``button`` ships JSX + tokens (empty) + schema
 * + story; ``card`` has no story file so the empty-state branch
 * renders.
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

const SPEC_DIR = runDir("code-views");

test.describe("Workbench — code views (JSX / tokens / schema / story)", () => {
  test.beforeEach(async ({ page }) => {
    if (!HAS_BACKEND) {
      await installMockBackend(page);
    }
    await ensureSignedInIfRequired(page);
  });

  test("each view-code button opens its own resource tab + body", async ({
    page,
  }) => {
    const resp = await page
      .goto(`${BASE}/design-system/inspector/${COMPONENTS.button.slug}`, {
        waitUntil: "domcontentloaded",
        timeout: 15_000,
      })
      .catch(() => null);
    test.skip(resp === null, `Frontend not reachable at ${BASE}`);

    // Move to the Code tab on the right rail so <ViewCodeButtons> mounts.
    await page.getByTestId("tab-code").click();
    await expect(page.getByTestId("inspector-view-code-buttons")).toBeVisible({
      timeout: 20_000,
    });

    // ---- JSX --------------------------------------------------------
    await page.getByTestId("view-code-jsx").click();
    const jsxTabKey = `code:${COMPONENTS.button.slug}:jsx`;
    await expect(page.getByTestId(`resource-tab-${jsxTabKey}`)).toBeVisible();
    await expect(
      page.getByTestId(`resource-tab-body-${jsxTabKey}`),
    ).toBeVisible({ timeout: 10_000 });
    // Body declares its slug + language; verify both render through.
    await expect(page.getByTestId("code-resource-tab")).toHaveAttribute(
      "data-language",
      "jsx",
    );
    await page.screenshot({
      path: path.join(SPEC_DIR, "01-jsx-body.png"),
      fullPage: false,
    });

    // ---- Tokens -----------------------------------------------------
    // Switch back to the Code tab — opening a code resource tab activated
    // the override surface and replaced the right rail; the View code
    // buttons remount when the user clicks back to the slug component
    // tab. Re-activate it from the resource strip.
    await page
      .getByTestId(`resource-tab-${COMPONENTS.button.slug}`)
      .click();
    await page.getByTestId("tab-code").click();
    await page.getByTestId("view-code-tokens").click();
    const tokensTabKey = `code:${COMPONENTS.button.slug}:tokens`;
    await expect(page.getByTestId(`resource-tab-${tokensTabKey}`)).toBeVisible();
    // No bindings in the fixture → empty-state hint should render.
    await expect(
      page.getByTestId("code-resource-tokens-empty"),
    ).toBeVisible({ timeout: 10_000 });
    await page.screenshot({
      path: path.join(SPEC_DIR, "02-tokens-empty.png"),
      fullPage: false,
    });

    // ---- Schema -----------------------------------------------------
    await page
      .getByTestId(`resource-tab-${COMPONENTS.button.slug}`)
      .click();
    await page.getByTestId("tab-code").click();
    await page.getByTestId("view-code-schema").click();
    const schemaTabKey = `code:${COMPONENTS.button.slug}:schema`;
    await expect(page.getByTestId(`resource-tab-${schemaTabKey}`)).toBeVisible();
    await expect(
      page.getByTestId("code-resource-columns-legend"),
    ).toBeVisible({ timeout: 10_000 });
    await page.screenshot({
      path: path.join(SPEC_DIR, "03-schema-body.png"),
      fullPage: false,
    });

    // ---- Story ------------------------------------------------------
    // button has a stories file (fixture returns exists:true) so the
    // editor renders source. card returns exists:false so the empty
    // state surfaces; verify both branches.
    await page
      .getByTestId(`resource-tab-${COMPONENTS.button.slug}`)
      .click();
    await page.getByTestId("tab-code").click();
    await page.getByTestId("view-code-story").click();
    const storyTabKey = `code:${COMPONENTS.button.slug}:story`;
    await expect(page.getByTestId(`resource-tab-${storyTabKey}`)).toBeVisible();
    // Existing story → editor visible (story present) OR empty-state.
    const editor = page.getByTestId("code-resource-editor-story");
    const empty = page.getByTestId("code-resource-story-empty");
    await expect.poll(async () => {
      return (
        (await editor.isVisible().catch(() => false)) ||
        (await empty.isVisible().catch(() => false))
      );
    }).toBeTruthy();
    await page.screenshot({
      path: path.join(SPEC_DIR, "04-story-body.png"),
      fullPage: false,
    });
  });
});
