/**
 * Mapping from schema-docs table names to live-data behavior in the
 * Docs lens. The schema doc enumerates 14 tables; only a subset has
 * first-class list endpoints (`/components`, `/sections`, etc.). For
 * the rest we still want to render the section, but the embedded
 * preview falls back to the row count from `/health` and a
 * "no list endpoint" note.
 */

export type EntityKey =
  | "components"
  | "sections"
  | "screens"
  | "pages"
  | "flows"
  | "design_tokens"
  | "prototypes"
  | "action_sequences"
  // Tables without a first-class list endpoint — still rendered, but
  // their preview just shows the health row-count.
  | "block_states"
  | "animations"
  | "state_transitions"
  | "actions"
  | "revisions"
  | "sequence_steps";

/**
 * Human-readable display name (used in TOC + section header). We keep
 * this separate from the raw Postgres `table_name` so we can hyphenate /
 * capitalize without mutating the schema-docs payload.
 */
export const ENTITY_DISPLAY: Record<EntityKey, string> = {
  design_tokens: "Design tokens",
  components: "Components",
  sections: "Sections",
  pages: "Pages",
  screens: "Screens",
  flows: "Flows",
  prototypes: "Prototypes",
  block_states: "Block states",
  animations: "Animations",
  state_transitions: "State transitions",
  actions: "Actions",
  revisions: "Revisions",
  action_sequences: "Action sequences",
  sequence_steps: "Sequence steps",
};

/**
 * Which `row_counts` key in `/health` corresponds to each table.
 * Mostly the table name verbatim, but a few backend keys use shorter
 * aliases (kept here so the mapping is in one place).
 */
export const ENTITY_HEALTH_KEY: Record<EntityKey, string> = {
  design_tokens: "tokens",
  components: "components",
  sections: "sections",
  pages: "pages",
  screens: "screens",
  flows: "flows",
  prototypes: "prototypes",
  block_states: "block_states",
  animations: "animations",
  state_transitions: "state_transitions",
  actions: "actions",
  revisions: "revisions",
  action_sequences: "action_sequences",
  sequence_steps: "sequence_steps",
};

/**
 * Tables backed by a list endpoint usable for the embedded-preview row.
 * Returning `null` means "render the empty-state card instead of trying
 * to fetch a list".
 */
export function getListEndpoint(key: EntityKey): string | null {
  switch (key) {
    case "components":
      return "/components?limit=5";
    case "sections":
      return "/sections?limit=5";
    case "screens":
      return "/screens?limit=5";
    case "pages":
      return "/pages?limit=5";
    case "flows":
      return "/flows?limit=5";
    case "action_sequences":
      return "/sequences?limit=5";
    default:
      return null;
  }
}

/**
 * Deep-link target for the "View all (N) →" affordance under the live
 * preview. Mostly hops into the Catalog lens; tokens go to the dedicated
 * Tokens lens since they don't fit the block hierarchy.
 */
export function getViewAllHref(key: EntityKey): string {
  switch (key) {
    case "components":
      return "/design-system/catalog?entity=components";
    case "sections":
      return "/design-system/catalog?entity=sections";
    case "screens":
      return "/design-system/catalog?entity=screens";
    case "pages":
      return "/design-system/catalog?entity=pages";
    case "flows":
      return "/design-system/catalog?entity=flows";
    case "design_tokens":
      return "/design-system/tokens";
    case "action_sequences":
    case "sequence_steps":
      return "/design-system/sequences";
    case "prototypes":
      return "/design-system/catalog?entity=prototypes";
    default:
      return `/design-system/table?entity=${key}`;
  }
}

/**
 * Stable, lower-cased anchor slug for in-page navigation. We deliberately
 * use the table name (not the schema-docs `anchor` which prepends the
 * section number) so URLs like `/design-system/docs#components` survive
 * v2.x reshuffles.
 */
export function getAnchorId(tableName: string): string {
  return tableName.toLowerCase();
}
