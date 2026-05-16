/**
 * Typed JSON shapes for what the design-system `screen_full` and
 * `section_full` materialized views actually return — captured 1:1 from
 * live prod (`https://api.neura.abhirupghosh.com/api/design-system`).
 *
 * The Python contract is in `src/neura/design_system/models.py`; the
 * generic `Record<string, unknown>[]` in
 * `frontend/src/lib/design-system/types.ts` is fine for cataloguing but
 * insufficient when you actually want to *render* a payload. These
 * narrower types are what the renderer consumes.
 */
import type {
  ComponentCategory,
  ShellArea,
} from "@/lib/design-system/types";

/** Base row shape shared by every block (component/section/screen/page). */
export interface BaseRow {
  id: string;
  slug: string;
  name: string;
  status: string;
  when_used?: string | null;
  how_behaves?: string | null;
  interactions?: string | null;
  information?: string | null;
  description?: string | null;
  storybook_ref?: string | null;
}

/** A component row as it appears nested in `section_full.components[].component`. */
export interface ComponentRow extends BaseRow {
  category: ComponentCategory | null;
  tags: string[];
  component_path: string | null;
  props_schema: Record<string, unknown> | null;
  default_props: Record<string, unknown> | null;
}

/** A section row as it appears nested in `screen_full.sections[].section`. */
export interface SectionRow extends BaseRow {
  shell_area: ShellArea | null;
  layout_config: Record<string, unknown> | null;
  parent_section_id: string | null;
}

/**
 * The `section_components` junction shape returned inside
 * `section_full.components[]`. The component lives one level deeper so
 * the junction's per-position overrides (`props_override`, `slot_name`)
 * don't collide with the component's base columns.
 */
export interface SectionComponentRow {
  /**
   * Junction row id (``section_components.id``). Required for the
   * Phase-12 composition editor — the read views were extended to surface
   * this so the UI can issue ``PATCH /section-components/{junction_id}``
   * / ``DELETE …`` / ``POST …/reorder`` without re-fetching.
   *
   * Optional in the type so older payloads that haven't been refreshed
   * keep type-checking.
   */
  id?: string;
  position: number;
  slot_name: string | null;
  props_override: Record<string, unknown> | null;
  agent_notes: string | null;
  component: ComponentRow;
}

/**
 * The `screen_sections` junction shape returned inside
 * `screen_full.sections[]`. Like the section→component junction but with
 * an extra `shell_area` override (a section can be hoisted into a
 * different shell area on this particular screen).
 */
export interface ScreenSectionRow {
  /** Junction row id (``screen_sections.id``). See {@link SectionComponentRow.id}. */
  id?: string;
  position: number;
  slot_name: string | null;
  shell_area: ShellArea | null;
  props_override: Record<string, unknown> | null;
  config_override: Record<string, unknown> | null;
  section: SectionRow;
}

/** Shell areas the renderer lays out in document order (top → bottom). */
export const SHELL_AREA_ORDER: readonly ShellArea[] = [
  "header",
  "sidebar_left",
  "main",
  "sidebar_right",
  "footer_bar",
  "modal",
] as const;

/** The catch-all area when a section declares neither junction-level nor base shell_area. */
export const DEFAULT_SHELL_AREA: ShellArea = "main";
