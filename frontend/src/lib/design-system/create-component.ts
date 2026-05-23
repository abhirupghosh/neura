/**
 * Typed helpers for the Phase 9 ``POST /api/design-system/components``
 * route and the slug-availability probe the create-component wizard
 * uses for inline validation.
 *
 * Everything goes through ``/api/proxy/...`` — the shared
 * ``API_AUTH_TOKEN`` is attached server-side, and per-user identity
 * rides through via the Better Auth session cookie. The browser never
 * sees a bearer.
 */

import {
  designSystemFetcher,
  designSystemMutate,
  DesignSystemFetchError,
} from "./fetcher";
import type {
  BlockStatus,
  ComponentCategory,
  DSComponent,
} from "./types";

/**
 * Body shape for ``POST /api/design-system/components``. Mirrors the
 * Pydantic ``ComponentCreate`` model on the backend (Phase 9 / NEURA-520).
 *
 * The four prose fields are NOT NULL on the table and required by the
 * wizard. ``props_schema`` / ``default_props`` are optional and default
 * to empty objects server-side when omitted.
 */
export interface ComponentCreateInput {
  slug: string;
  name: string;
  status?: BlockStatus;
  category?: ComponentCategory;
  when_used: string;
  how_behaves: string;
  interactions: string;
  information: string;
  props_schema?: Record<string, unknown>;
  default_props?: Record<string, unknown>;
}

/**
 * POST ``/api/design-system/components``. Returns the created
 * component as the backend stamps it (``status='draft'`` by default,
 * ``created_by`` set from the per-user header).
 */
export async function createComponent(
  input: ComponentCreateInput,
): Promise<DSComponent> {
  return designSystemMutate<DSComponent>("POST", "/components", input);
}

/**
 * Probe ``GET /api/design-system/components/{slug}`` to see whether a
 * slug is free.
 *
 * - 404 → free (returns ``true``).
 * - 200 → taken (returns ``false``).
 * - Any other error is rethrown so the caller can decide whether to
 *   surface a "couldn't check" warning.
 *
 * Designed for inline form validation: the wizard debounces the input
 * before calling this so we don't hammer the backend on every
 * keystroke.
 */
export async function checkSlugAvailable(slug: string): Promise<boolean> {
  try {
    await designSystemFetcher<DSComponent>(`/components/${slug}`);
    return false;
  } catch (err) {
    if (err instanceof DesignSystemFetchError && err.status === 404) {
      return true;
    }
    throw err;
  }
}

// ---------- Slug helpers (pure, shared with the wizard) ----------

/**
 * Convert a free-form display name into a kebab-case slug suitable for
 * the ``components.slug`` column. Lowercases, swaps non-alphanumerics
 * for dashes, collapses runs, trims edges. The resulting string
 * matches ``^[a-z][a-z0-9-]*$`` so long as the input contains at least
 * one ASCII letter.
 */
export function deriveSlugFromName(name: string): string {
  return name
    .normalize("NFKD")
    .replace(/[̀-ͯ]/g, "") // strip diacritics
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    // The first character must be a letter; if the name starts with a
    // digit, prefix with a `c-` so the regex still passes.
    .replace(/^([0-9])/, "c-$1");
}

/**
 * Server-side regex mirror — ``^[a-z][a-z0-9-]*$``. Returns ``true``
 * when the slug is shaped correctly. The wizard runs this before
 * firing ``checkSlugAvailable`` to keep network noise down.
 */
export const SLUG_PATTERN = /^[a-z][a-z0-9-]*$/;

export function isValidSlug(slug: string): boolean {
  return SLUG_PATTERN.test(slug);
}
