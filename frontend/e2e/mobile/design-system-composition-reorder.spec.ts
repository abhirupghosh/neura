/**
 * Mobile E2E for the touch-friendly composition reorder (Phase 15 /
 * NEURA-528).
 *
 * Phase 12 (PR #125) shipped HTML5 native drag-and-drop on the
 * Relationships tab. Native drag does not fire on touch devices, so
 * Phase 15 added explicit up/down arrow buttons next to every junction
 * row. This spec drives those buttons on a phone-sized viewport and
 * asserts:
 *   - the buttons are tappable (≥44×44),
 *   - tapping "Move up" fires the reorder POST with the swapped order,
 *   - the row visibly moves to the new slot.
 *
 * We intercept ``/api/proxy/design-system/...`` so the spec is
 * deterministic regardless of which env the seeded ``chat-composer-bar``
 * section is in.
 *
 * Artifacts (screenshots, MP4 video) land in
 *   /tmp/neura-e2e/phase15-<run-id>/
 * per the agent-e2e-testing runbook.
 */
import { expect, test } from "@playwright/test";
import { mkdirSync } from "node:fs";
import path from "node:path";

const RUN_DIR = path.join(
  "/tmp/neura-e2e",
  `phase15-${process.env.E2E_RUN_ID ?? Date.now()}`,
);
mkdirSync(RUN_DIR, { recursive: true });

const HAS_AUTH = process.env.E2E_AUTH_AVAILABLE === "1";
const SECTION_SLUG = "chat-composer-bar";

async function ensureSignedIn(page: import("@playwright/test").Page) {
  const stamp = Date.now();
  const email = `codex-e2e-phase15-${stamp}@abhirupghosh.com`;
  const password = `phase15-${stamp}-pw!Aa`;
  const res = await page.context().request.post("/api/auth/sign-up/email", {
    headers: {
      "x-forwarded-host": "neura.abhirupghosh.com",
      "x-forwarded-proto": "https",
    },
    data: { email, password, name: `Phase 15 Mobile Tester ${stamp}` },
  });
  if (!res.ok() && res.status() !== 422) {
    throw new Error(`sign-up failed: ${res.status()} ${await res.text()}`);
  }
}

function makeFixture(): Record<string, unknown> {
  return {
    id: "sec-1",
    slug: SECTION_SLUG,
    name: "Chat composer bar",
    status: "approved",
    version: 1,
    when_used: "",
    how_behaves: "",
    interactions: "",
    information: "",
    created_by: null,
    created_at: null,
    updated_at: null,
    canonical_prototype_id: null,
    shell_area: "main",
    layout_config: null,
    parent_section_id: null,
    components: [
      {
        id: "j-a",
        position: 1,
        slot_name: null,
        props_override: null,
        agent_notes: null,
        component: { id: "c-a", slug: "button", name: "Button" },
      },
      {
        id: "j-b",
        position: 2,
        slot_name: null,
        props_override: null,
        agent_notes: null,
        component: { id: "c-b", slug: "input-text", name: "Input" },
      },
      {
        id: "j-c",
        position: 3,
        slot_name: null,
        props_override: null,
        agent_notes: null,
        component: { id: "c-c", slug: "spinner", name: "Spinner" },
      },
    ],
    child_sections: [],
    states: [],
    prototypes: [],
    actions: [],
    animations: [],
    revisions: [],
  };
}

test.describe("composition reorder on touch (NEURA-528)", () => {
  test.beforeEach(async ({ page }, testInfo) => {
    test.skip(
      !HAS_AUTH,
      `[${testInfo.project.name}] needs prod auth — set E2E_AUTH_AVAILABLE=1`,
    );
    await ensureSignedIn(page);
  });

  test("Move-up button on the 3rd row sends the swapped order and survives reload", async ({
    page,
  }, testInfo) => {
    // Capture the reorder POST so we can assert the body shape.
    const reorderPosts: { ordered_junction_ids?: string[] }[] = [];

    // First load: 3 rows in [j-a, j-b, j-c] order. Persisted order after
    // a successful POST is stored here so the second load (after reload)
    // serves the new order.
    let currentOrder: string[] = ["j-a", "j-b", "j-c"];

    await page.route(
      `**/api/proxy/design-system/sections/${SECTION_SLUG}/full`,
      async (route) => {
        const fixture = makeFixture();
        const base = fixture.components as Array<Record<string, unknown>>;
        const byId = new Map(base.map((c) => [c.id as string, c]));
        const reordered = currentOrder
          .map((id, idx) => {
            const row = byId.get(id);
            if (!row) return null;
            return { ...row, position: idx + 1 };
          })
          .filter(Boolean);
        await route.fulfill({
          status: 200,
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ ...fixture, components: reordered }),
        });
      },
    );

    await page.route(
      `**/api/proxy/design-system/sections/${SECTION_SLUG}/components/reorder`,
      async (route) => {
        const body = route.request().postDataJSON() as {
          ordered_junction_ids?: string[];
        };
        reorderPosts.push(body);
        const ids = body?.ordered_junction_ids ?? [];
        currentOrder = [...ids];
        await route.fulfill({
          status: 200,
          headers: { "content-type": "application/json" },
          body: JSON.stringify(
            ids.map((id, idx) => ({
              id,
              section_id: "sec-1",
              component_id: `comp-${id}`,
              position: idx + 1,
              slot_name: null,
              props_override: null,
              agent_notes: null,
            })),
          ),
        });
      },
    );

    await page.goto(
      `/design-system/inspector/${SECTION_SLUG}?tab=relationships`,
    );
    await page.waitForLoadState("domcontentloaded");

    // Capture "before" — phone-sized fullscreen view.
    await page.screenshot({
      path: path.join(
        RUN_DIR,
        `${testInfo.project.name.replace(/\s+/g, "_")}-01-before.png`,
      ),
      fullPage: true,
    });

    // The Inspector page may render the section-components list inside a
    // tab. We target the 3rd row's Move-up button by its data-testid.
    const moveUp3 = page.getByTestId("move-up-j-c").first();
    await moveUp3.waitFor({ state: "visible", timeout: 30_000 });

    // Tap-target check — both dimensions must be ≥ 44px on a phone.
    const box = await moveUp3.boundingBox();
    expect(box).not.toBeNull();
    expect(box!.width).toBeGreaterThanOrEqual(44);
    expect(box!.height).toBeGreaterThanOrEqual(44);

    // Trigger the reorder POST + wait for it. We tap (not click) so the
    // gesture path mirrors a real touch device.
    const postWait = page.waitForRequest((req) =>
      req
        .url()
        .includes(
          `/api/proxy/design-system/sections/${SECTION_SLUG}/components/reorder`,
        ),
    );
    await moveUp3.tap();
    await postWait;

    // The optimistic update moved j-c into the 2nd slot in-page.
    await expect
      .poll(async () => {
        const rows = await page
          .locator("[data-testid^='section-component-row-']")
          .all();
        const order: string[] = [];
        for (const r of rows) {
          const t = await r.getAttribute("data-testid");
          if (t) order.push(t.replace("section-component-row-", ""));
        }
        return order;
      })
      .toEqual(["j-a", "j-c", "j-b"]);

    // Reload — the persisted order now drives the section_full payload.
    await page.reload();
    await page.waitForLoadState("domcontentloaded");

    await expect
      .poll(async () => {
        const rows = await page
          .locator("[data-testid^='section-component-row-']")
          .all();
        const order: string[] = [];
        for (const r of rows) {
          const t = await r.getAttribute("data-testid");
          if (t) order.push(t.replace("section-component-row-", ""));
        }
        return order;
      })
      .toEqual(["j-a", "j-c", "j-b"]);

    await page.screenshot({
      path: path.join(
        RUN_DIR,
        `${testInfo.project.name.replace(/\s+/g, "_")}-02-after.png`,
      ),
      fullPage: true,
    });

    // Body shape — the POST carried the new ordered ids.
    expect(reorderPosts.length).toBeGreaterThanOrEqual(1);
    expect(reorderPosts[0].ordered_junction_ids).toEqual([
      "j-a",
      "j-c",
      "j-b",
    ]);
  });
});
