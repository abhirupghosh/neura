/**
 * Typed helpers for PATCH writes on the five block hierarchy kinds
 * (component / section / screen / page / flow). Pairs with the
 * backend REST writes shipped in Phase 9 (NEURA-520):
 *
 *   PATCH /api/design-system/components/{slug}
 *   PATCH /api/design-system/sections/{slug}
 *   PATCH /api/design-system/screens/{slug}
 *   PATCH /api/design-system/pages/{slug}
 *   PATCH /api/design-system/flows/{slug}
 *
 * Every helper goes through ``/api/proxy/...`` so the per-user
 * Better Auth identity rides through without the browser ever
 * seeing a bearer. A 403 ``per_user_required`` response means
 * the visitor is unauthenticated and the field must fall back
 * to read-only — see :mod:`prose-tab.tsx` for the in-UI surface.
 */

import { designSystemMutate, DesignSystemFetchError } from "./fetcher";
import type {
  BlockBase,
  BlockKind,
  BlockStatus,
  DSComponent,
  Flow,
  Page,
  Screen,
  Section,
} from "./types";

// ---------- Routing ----------

/**
 * Subset of :type:`BlockKind` that exposes a PATCH route in the
 * REST surface. ``token`` / ``animation`` / ``sequence`` have
 * dedicated routes and are handled elsewhere.
 */
export type EditableBlockKind = "component" | "section" | "screen" | "page" | "flow";

const KIND_PATH: Record<EditableBlockKind, string> = {
  component: "components",
  section: "sections",
  screen: "screens",
  page: "pages",
  flow: "flows",
};

export function isEditableBlockKind(kind: BlockKind): kind is EditableBlockKind {
  return kind === "component" || kind === "section" || kind === "screen" || kind === "page" || kind === "flow";
}

// ---------- Patch body shape ----------

/**
 * Fields shared across every block PATCH input. Mirrors
 * :class:`_RestBlockPatchBase` + :class:`_RestProsePatchMixin` in
 * ``src/neura/design_system/inputs.py``. The backend enforces
 * length floors / ceilings (prose 20–4000 chars); we widen to
 * ``string`` here so the UI can hold intermediate drafts and
 * surface the validation error if the trimmed value falls below
 * the floor.
 */
export interface BlockPatchBody {
  name?: string;
  status?: BlockStatus;
  when_used?: string;
  how_behaves?: string;
  interactions?: string;
  information?: string;
  props_schema?: Record<string, unknown> | null;
  default_props?: Record<string, unknown> | null;
}

/**
 * Kind-specific extras the backend accepts. The four prose fields
 * are mixed in through ``BlockPatchBody`` because every kind
 * except :type:`Flow` carries them.
 */
export interface ComponentPatchExtras {
  category?: DSComponent["category"];
  tags?: string[];
  storybook_ref?: string;
  component_path?: string;
  description?: string;
}

export interface SectionPatchExtras {
  shell_area?: Section["shell_area"];
  layout_config?: Record<string, unknown>;
  storybook_ref?: string;
  description?: string;
}

export interface ScreenPatchExtras {
  description?: string;
  position_in_screen?: string;
  is_default_screen?: boolean;
  purpose?: string;
  storybook_ref?: string;
}

export interface PagePatchExtras {
  description?: string;
  route_path?: string;
  purpose?: string;
}

export interface FlowPatchExtras {
  description?: string;
  user_persona?: string;
  success_criteria?: string;
  design_principles?: string;
  anti_patterns?: string;
  use_cases?: string[];
  actions_summary?: Record<string, unknown>;
}

// Discriminated union ties each kind to its concrete return shape so
// callers don't have to cast. ``patchBlock`` resolves the right one.
export type BlockOfKind<K extends EditableBlockKind> = {
  component: DSComponent;
  section: Section;
  screen: Screen;
  page: Page;
  flow: Flow;
}[K];

// ---------- Helper ----------

/**
 * PATCH a single block via the REST write surface. Returns the
 * server's authoritative row so SWR caches can replace the
 * optimistic write with the round-tripped value (and pick up
 * server-managed fields like ``version`` / ``updated_at``).
 *
 * Throws :class:`DesignSystemFetchError` on non-2xx — callers
 * should branch on ``error.status === 403`` for the per-user
 * read-only fall back and on ``>= 400`` otherwise.
 */
export async function patchBlock<K extends EditableBlockKind>(
  kind: K,
  slug: string,
  patch: BlockPatchBody & Partial<
    ComponentPatchExtras &
    SectionPatchExtras &
    ScreenPatchExtras &
    PagePatchExtras &
    FlowPatchExtras
  >,
): Promise<BlockOfKind<K>> {
  const path = `/${KIND_PATH[kind]}/${slug}`;
  return designSystemMutate<BlockOfKind<K>>("PATCH", path, patch);
}

/**
 * Convenience predicate for the per-user gating UX. Treats a
 * ``DesignSystemFetchError`` with HTTP 403 as the "sign in to
 * edit" trigger; anything else bubbles up as a generic write
 * failure (toast + revert).
 */
export function isPerUserRequiredError(err: unknown): err is DesignSystemFetchError {
  return err instanceof DesignSystemFetchError && err.status === 403;
}

/**
 * Build the SWR cache key the matching ``useComponent`` / ``useSection``
 * / ``useScreen`` / ``usePage`` / ``useFlow`` hook uses. Callers pass
 * this to ``mutate(...)`` for optimistic updates.
 */
export function blockCacheKey(kind: EditableBlockKind, slug: string): string {
  return `/${KIND_PATH[kind]}/${slug}`;
}

/**
 * Build the ``/full`` SWR cache key, when present. Use after a
 * successful PATCH to invalidate the materialized-view backed
 * detail payload alongside the bare block.
 */
export function blockFullCacheKey(kind: EditableBlockKind, slug: string): string {
  return `/${KIND_PATH[kind]}/${slug}/full`;
}

// Re-export for ergonomics — callers usually want both the helper
// and the typed error class side-by-side.
export type { BlockBase };
