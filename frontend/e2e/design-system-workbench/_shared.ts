/**
 * Shared helpers + fixtures for the design-system workbench E2E suite (NEURA-549).
 *
 * Two run modes share these helpers:
 *
 *   - **Live backend** (``E2E_HAS_BACKEND=1``): tests drive the real
 *     ``/api/proxy/design-system/...`` endpoints. Use this on a deploy
 *     slot with the design-system Postgres reachable.
 *
 *   - **Mocked backend** (default): tests intercept the proxy with
 *     ``page.route`` and inject deterministic fixtures so the workbench
 *     UI is exercised end-to-end without standing up the backend. This
 *     keeps the specs runnable in any sandbox / CI environment.
 *
 * Each spec opts into one mode via :func:`installMockBackend` (mocked)
 * or by asserting :const:`HAS_BACKEND` first and falling through to the
 * real proxy when the flag is set.
 */
import { mkdirSync } from "node:fs";
import path from "node:path";

import type { Page, Route } from "@playwright/test";

// ---------------------------------------------------------------------------
// Environment
// ---------------------------------------------------------------------------

export const BASE = process.env.E2E_BASE_URL ?? "http://localhost:7894";
export const HAS_BACKEND = process.env.E2E_HAS_BACKEND === "1";
export const HAS_AUTH = process.env.E2E_AUTH_AVAILABLE === "1" || HAS_BACKEND;

/**
 * Per-spec output directory under ``/tmp/neura-e2e/design-system-workbench/<spec>``.
 * Auto-created on import so screenshots and traces have a stable home
 * even before the first ``page.screenshot`` call.
 */
export function runDir(spec: string): string {
  const out = path.join(
    process.env.E2E_OUTPUT_DIR ?? "/tmp/neura-e2e/design-system-workbench",
    spec,
  );
  mkdirSync(out, { recursive: true });
  return out;
}

// ---------------------------------------------------------------------------
// Auth — opt-in. Mocked-backend mode skips auth entirely because the
// design-system proxy is intercepted before it hits Better Auth.
// ---------------------------------------------------------------------------

export async function ensureSignedInIfRequired(page: Page): Promise<void> {
  if (HAS_AUTH) {
    const stamp = Date.now();
    const email = `wb-${stamp}@abhirupghosh.com`;
    const password = `wb-${stamp}-pw!`;
    await page.request.post(`${BASE}/api/auth/sign-up/email`, {
      headers: {
        "Content-Type": "application/json",
        "x-forwarded-host": "neura.abhirupghosh.com",
        "x-forwarded-proto": "https",
      },
      data: { email, password, name: `Workbench Tester ${stamp}` },
    });
    return;
  }

  // Mocked-backend mode: Next's middleware (``src/proxy.ts``) performs
  // an optimistic ``!!getSessionCookie(request)`` check before routes
  // load. Plant a stub cookie value so non-/login routes pass that
  // gate; the actual session payload is served by the mocked
  // ``/api/auth/get-session`` handler installed in
  // :func:`installMockBackend`.
  const url = new URL(BASE);
  await page.context().addCookies([
    {
      name: "better-auth.session_token",
      value: "stub-session-cookie-for-e2e",
      domain: url.hostname,
      path: "/",
      httpOnly: false,
      secure: url.protocol === "https:",
      sameSite: "Lax",
    },
  ]);
}

// ---------------------------------------------------------------------------
// Component fixtures — three slugs covering the matrix Inspector cares
// about: a real prototype-bearing one (button), a typography pivot
// (heading), and a layout primitive (card).
// ---------------------------------------------------------------------------

export interface ComponentFixture {
  id: string;
  slug: string;
  name: string;
  category: string | null;
  status: string;
  version: number;
  description: string | null;
  props_schema: Record<string, unknown> | null;
  storybook_ref: string | null;
  canonical_prototype_id: string | null;
  created_by: string | null;
  created_at: string | null;
  updated_at: string | null;
  // Prose fields used by inspector.
  when_used?: string;
  how_behaves?: string;
  interactions?: string;
  information?: string;
}

export const COMPONENTS: Record<string, ComponentFixture> = {
  button: {
    id: "cmp-button",
    slug: "button",
    name: "Button",
    category: "controls",
    status: "approved",
    version: 1,
    description: "Primary call-to-action surface.",
    props_schema: {
      background: { type: "color" },
      label: { type: "string" },
      disabled: { type: "boolean" },
    },
    storybook_ref: "?path=/story/ui-button--primary",
    canonical_prototype_id: "proto-button-1",
    created_by: "seed",
    created_at: "2025-01-01T00:00:00Z",
    updated_at: "2025-01-02T00:00:00Z",
    when_used: "Used everywhere users take action.",
    how_behaves: "Clickable, focusable, ripples on press.",
    interactions: "Hover, focus, active, disabled.",
    information: "Conveys an actionable affordance.",
  },
  heading: {
    id: "cmp-heading",
    slug: "heading",
    name: "Heading",
    category: "typography",
    status: "approved",
    version: 1,
    description: "Section title.",
    props_schema: { level: { type: "number" }, text: { type: "string" } },
    storybook_ref: null,
    canonical_prototype_id: null,
    created_by: "seed",
    created_at: "2025-01-01T00:00:00Z",
    updated_at: "2025-01-02T00:00:00Z",
  },
  card: {
    id: "cmp-card",
    slug: "card",
    name: "Card",
    category: "layout",
    status: "approved",
    version: 1,
    description: "Surface for grouped content.",
    props_schema: { padding: { type: "spacing" } },
    storybook_ref: "ui-card--default",
    canonical_prototype_id: null,
    created_by: "seed",
    created_at: "2025-01-01T00:00:00Z",
    updated_at: "2025-01-02T00:00:00Z",
  },
};

export const COMPONENT_LIST = Object.values(COMPONENTS);

/**
 * Build a deterministic BlockCode row list for a given slug. The
 * inspector Code tab + the workbench code-resource tab both consume
 * this shape — array of per-language rows with at least one row
 * flagged ``is_current``.
 */
export function codeRowsFor(slug: string): Array<Record<string, unknown>> {
  return [
    {
      id: `bc-${slug}-react_tsx-v1`,
      kind: "component",
      block_id: COMPONENTS[slug]?.id ?? slug,
      slug,
      language: "react_tsx",
      version: 1,
      source: `// JSX source for ${slug}\nexport const ${slug} = () => null;\n`,
      author_id: null,
      created_at: "2025-01-02T00:00:00Z",
      is_current: true,
      status: "approved",
    },
  ];
}

// ---------------------------------------------------------------------------
// Token fixtures
// ---------------------------------------------------------------------------

export const TOKEN_FAMILIES = [
  "color",
  "spacing",
  "typography",
  "radius",
];

export const TOKENS_BY_FAMILY: Record<string, Array<Record<string, unknown>>> = {
  color: [
    {
      id: "tok-color-primary-500",
      family: "color",
      name: "primary-500",
      value: "#4F46E5",
      description: "Primary brand colour",
      status: "approved",
      version: 1,
    },
    {
      id: "tok-color-bg-default",
      family: "color",
      name: "bg-default",
      value: "#FFFFFF",
      description: null,
      status: "approved",
      version: 1,
    },
  ],
  spacing: [
    {
      id: "tok-spacing-md",
      family: "spacing",
      name: "md",
      value: "12px",
      description: null,
      status: "approved",
      version: 1,
    },
  ],
  typography: [],
  radius: [],
};

// ---------------------------------------------------------------------------
// Mock backend installer — wires page.route handlers for every endpoint
// the workbench surface touches during the NEURA-549 specs.
// ---------------------------------------------------------------------------

export interface MockState {
  /** Per-component (slug → bindings list). Mutated by PUT/DELETE. */
  bindings: Map<string, Array<Record<string, unknown>>>;
  /** Captured network mutations — exposed to tests for assertions. */
  calls: {
    putBindings: Array<{ slug: string; propName: string; tokenId: string }>;
    deleteBindings: Array<{ slug: string; propName: string }>;
  };
}

export function createMockState(): MockState {
  return {
    bindings: new Map(),
    calls: { putBindings: [], deleteBindings: [] },
  };
}

/**
 * Fulfill a route with a JSON body + 200 status. Centralised so we can
 * add CORS or content-type tweaks in one place if needed.
 */
async function fulfillJson(route: Route, body: unknown): Promise<void> {
  await route.fulfill({
    status: 200,
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
}

/**
 * Install the full mock-backend surface. Tests call this in
 * ``beforeEach`` to get a deterministic backend for the duration of a
 * single navigation cycle.
 *
 * Why per-test (not a global ``beforeAll``)? Playwright resets the
 * page between tests, so route handlers from a previous test are torn
 * down automatically. Calling once per test keeps each test
 * self-contained — easier to reason about.
 */
export async function installMockBackend(
  page: Page,
  state: MockState = createMockState(),
): Promise<MockState> {
  // ---- session/auth — return a stub session so /design-system pages
  // ---- don't redirect to /login.
  await page.route("**/api/auth/get-session", async (route) =>
    fulfillJson(route, {
      user: {
        id: "user-stub",
        email: "wb@abhirupghosh.com",
        name: "Workbench Tester",
      },
      session: { id: "sess-stub", token: "stub" },
    }),
  );

  // ---- design-system config — drives storybook url + lens config.
  await page.route(
    "**/api/proxy/design-system/config",
    async (route) =>
      fulfillJson(route, {
        storybook_url: "https://storybook.example.com",
        chromatic_url: "https://chromatic.example.com",
        repo_url: "https://github.com/example/ds",
      }),
  );

  // ---- components — list + per-slug detail.
  // Match the bare ``/components`` and the ``/components?…`` variants
  // explicitly — Playwright's glob ``**/path`` only matches an exact
  // pathname-end, not pathname+search.
  await page.route(
    /\/api\/proxy\/design-system\/components(?:\?[^/]*)?$/,
    async (route) => fulfillJson(route, COMPONENT_LIST),
  );
  for (const slug of Object.keys(COMPONENTS)) {
    await page.route(
      new RegExp(`/api/proxy/design-system/components/${slug}(?:\\?|$)`),
      async (route) => fulfillJson(route, COMPONENTS[slug]),
    );
  }
  // Catch-all for ``/health`` and other low-priority probes — return
  // an empty 200 so the proxy doesn't surface a 401 banner during
  // the catalog render.
  await page.route(
    "**/api/proxy/design-system/health",
    async (route) => fulfillJson(route, { ok: true }),
  );

  // ---- prototypes — empty array is enough for the workbench specs.
  await page.route(
    /\/api\/proxy\/design-system\/prototypes\?/,
    async (route) => fulfillJson(route, []),
  );

  // ---- tokens — families + by-family lookup + single-token-by-id.
  //
  // Match order matters here: the more-specific ``/tokens/families/...``
  // and ``/tokens/families`` routes are registered before the catch-all
  // ``/tokens/<id>`` so Playwright resolves them first.
  await page.route(
    "**/api/proxy/design-system/tokens/families",
    async (route) => fulfillJson(route, TOKEN_FAMILIES),
  );
  await page.route(
    /\/api\/proxy\/design-system\/tokens\/families\/([^/?]+)/,
    async (route) => {
      const url = new URL(route.request().url());
      const family = url.pathname.split("/").pop() ?? "";
      await fulfillJson(route, TOKENS_BY_FAMILY[family] ?? []);
    },
  );

  // ---- single-token lookup — used by token resource tabs.
  await page.route(
    /\/api\/proxy\/design-system\/tokens\/([^/?]+)/,
    async (route, request) => {
      const url = new URL(request.url());
      // Ignore ``/tokens/families`` and ``/tokens/families/<x>`` — those
      // are caught by the routes above, but Playwright matches *all*
      // handlers in registration order so we still get hit here on
      // teardown / replays.
      if (url.pathname.includes("/tokens/families")) {
        await route.fallback();
        return;
      }
      const id = url.pathname.split("/").pop() ?? "";
      const all = Object.values(TOKENS_BY_FAMILY).flat() as Array<
        Record<string, unknown>
      >;
      const hit = all.find((t) => t.id === id);
      if (!hit) {
        await route.fulfill({ status: 404, body: "" });
      } else {
        await fulfillJson(route, hit);
      }
    },
  );

  // ---- component_tokens bindings — GET / PUT / DELETE.
  for (const slug of Object.keys(COMPONENTS)) {
    state.bindings.set(slug, []);

    await page.route(
      new RegExp(
        `/api/proxy/design-system/components/${slug}/tokens(?:\\?|$)`,
      ),
      async (route) => {
        if (route.request().method() === "GET") {
          await fulfillJson(route, state.bindings.get(slug) ?? []);
          return;
        }
        await route.fulfill({ status: 405, body: "" });
      },
    );

    await page.route(
      new RegExp(
        `/api/proxy/design-system/components/${slug}/tokens/([^/?]+)`,
      ),
      async (route) => {
        const url = new URL(route.request().url());
        const propName = url.pathname.split("/").pop() ?? "";
        const method = route.request().method();
        const rows = state.bindings.get(slug) ?? [];

        if (method === "PUT") {
          const body = route.request().postDataJSON?.() as
            | { token_id?: string }
            | undefined;
          const tokenId = body?.token_id ?? "";
          state.calls.putBindings.push({ slug, propName, tokenId });
          const all = Object.values(TOKENS_BY_FAMILY).flat() as Array<
            Record<string, unknown>
          >;
          const token = all.find((t) => t.id === tokenId);
          const next = rows.filter((r) => r.prop_name !== propName);
          next.push({
            component_id: COMPONENTS[slug].id,
            prop_name: propName,
            token_id: tokenId,
            token_family: token?.family ?? "color",
            token_name: token?.name ?? "unknown",
          });
          state.bindings.set(slug, next);
          await fulfillJson(route, next[next.length - 1]);
          return;
        }
        if (method === "DELETE") {
          state.calls.deleteBindings.push({ slug, propName });
          state.bindings.set(
            slug,
            rows.filter((r) => r.prop_name !== propName),
          );
          await fulfillJson(route, { ok: true });
          return;
        }
        await route.fulfill({ status: 405, body: "" });
      },
    );
  }

  // ---- code views — JSX / schema-row / stories.
  // ``listBlockCode`` returns BlockCode[]; ``listBlockCodeHistory``
  // returns the same shape filtered to one language. Both routes are
  // matched here so the inspector Code tab + the workbench code-resource
  // tab both render real source.
  await page.route(
    /\/api\/proxy\/design-system\/components\/([^/?]+)\/code\/history(?:\?|$)/,
    async (route) => {
      const slug = route.request().url().split("/components/")[1].split("/")[0];
      await fulfillJson(route, codeRowsFor(slug));
    },
  );
  await page.route(
    /\/api\/proxy\/design-system\/components\/([^/?]+)\/code(?:\?|$)/,
    async (route) => {
      const slug = route.request().url().split("/components/")[1].split("/")[0];
      await fulfillJson(route, codeRowsFor(slug));
    },
  );

  await page.route(
    /\/api\/proxy\/design-system\/components\/([^/?]+)\/schema-row/,
    async (route) => {
      const slug = route.request().url().split("/components/")[1].split("/")[0];
      await fulfillJson(route, {
        row: { id: COMPONENTS[slug]?.id, slug, name: COMPONENTS[slug]?.name },
        columns: [
          { name: "id", type: "uuid", nullable: false, is_jsonb: false, fk_to: null },
          { name: "slug", type: "text", nullable: false, is_jsonb: false, fk_to: null },
          { name: "name", type: "text", nullable: false, is_jsonb: false, fk_to: null },
        ],
        updated_at: "2025-01-02T00:00:00Z",
        version: 1,
      });
    },
  );

  await page.route(
    /\/api\/proxy\/design-system\/components\/([^/?]+)\/stories/,
    async (route) => {
      const slug = route.request().url().split("/components/")[1].split("/")[0];
      // ``card`` returns exists:false so the empty-state branch is
      // covered by tests; the others return source.
      if (slug === "card") {
        await fulfillJson(route, {
          exists: false,
          path: `stories/${slug}.stories.tsx`,
          source: null,
        });
        return;
      }
      await fulfillJson(route, {
        exists: true,
        path: `stories/${slug}.stories.tsx`,
        source: `import { ${slug} } from "../${slug}";\nexport default { component: ${slug} };\n`,
      });
    },
  );

  // ---- shotgun runs/variants. Single canned run so the masonry +
  // ---- lightbox specs have content to render.
  await page.route(
    /\/api\/proxy\/design-system\/components\/[^/?]+\/shotgun-runs(?:\?|$)/,
    async (route) => {
      await fulfillJson(route, [
        {
          id: "run-1",
          kind: "component",
          block_id: COMPONENTS.button.id,
          status: "succeeded",
          count: 3,
          model: "stub-image-v1",
          created_at: "2025-01-03T00:00:00Z",
          parent_run_id: null,
        },
      ]);
    },
  );
  await page.route(
    /\/api\/proxy\/design-system\/shotgun\/[^/?]+/,
    async (route) => {
      await fulfillJson(route, {
        id: "run-1",
        kind: "component",
        block_id: COMPONENTS.button.id,
        status: "succeeded",
        count: 3,
        model: "stub-image-v1",
        created_at: "2025-01-03T00:00:00Z",
        parent_run_id: null,
        variants: [
          {
            id: "proto-v1",
            run_id: "run-1",
            variant_index: 1,
            image_url: "https://placehold.co/640x480?text=Variant+1",
            thumbnail_url: null,
            prompt: "Variant 1 prompt",
            is_live_rendition: true,
          },
          {
            id: "proto-v2",
            run_id: "run-1",
            variant_index: 2,
            image_url: "https://placehold.co/640x480?text=Variant+2",
            thumbnail_url: null,
            prompt: "Variant 2 prompt",
            is_live_rendition: false,
          },
          {
            id: "proto-v3",
            run_id: "run-1",
            variant_index: 3,
            image_url: "https://placehold.co/640x480?text=Variant+3",
            thumbnail_url: null,
            prompt: "Variant 3 prompt",
            is_live_rendition: false,
          },
        ],
        feedback_by_prototype: {},
      });
    },
  );

  return state;
}
