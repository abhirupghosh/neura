/**
 * TypeScript mirror of the Pydantic v2 models in
 * `src/neura/design_system/models.py`. Keep both files in sync.
 *
 * The shape is *the contract* the seven lens subagents build against;
 * field names match Postgres columns exactly. Where the backend widens an
 * enum to `str`, we widen the TS type to `string` too.
 */

// ---------- Enums (literal unions) ----------

export type BlockStatus =
  | "draft"
  | "proposed"
  | "approved"
  | "rejected"
  | "deprecated";

export type BlockKind =
  | "flow"
  | "page"
  | "screen"
  | "section"
  | "component"
  | "token"
  | "animation"
  | "sequence";

export type ComponentCategory =
  | "form"
  | "navigation"
  | "feedback"
  | "data_display"
  | "layout"
  | "overlay"
  | "utility"
  | "typography"
  | "media"
  | "disclosure"
  | "action";

export type ShellArea =
  | "main"
  | "sidebar_left"
  | "sidebar_right"
  | "header"
  | "modal"
  | "footer_bar";

export type Surface = "extension" | "workshop" | "both";

export type TokenFamily =
  | "color"
  | "typography"
  | "spacing"
  | "radius"
  | "shadow"
  | "motion"
  | "opacity"
  | "z_index"
  | "breakpoint"
  | "icon";

export type PrototypeSource =
  | "llm_generated"
  | "sketch"
  | "rendered"
  | "figma"
  | "screenshot"
  | "video";

export type PrototypeModel =
  | "claude_opus_4_7"
  | "dalle_3"
  | "figma_export"
  | "storybook_capture"
  | "other";

export type SequenceSignal = "signal_1" | "signal_2" | "signal_3";

// ---------- Shared block shape ----------

export interface BlockBase {
  id: string; // UUID
  slug: string;
  name: string;
  when_used: string;
  how_behaves: string;
  interactions: string;
  information: string;
  status: BlockStatus;
  version: number;
  created_by: string | null;
  created_at: string | null;
  updated_at: string | null;
  canonical_prototype_id: string | null;
}

// ---------- Hierarchy ----------

export interface DSComponent extends BlockBase {
  category: ComponentCategory | null;
  tags: string[];
  component_path: string | null;
  props_schema: Record<string, unknown> | null;
  default_props: Record<string, unknown> | null;
  storybook_ref: string | null;
  description: string | null;
}

export interface Section extends BlockBase {
  shell_area: ShellArea | null;
  layout_config: Record<string, unknown> | null;
  parent_section_id: string | null;
  storybook_ref: string | null;
  description: string | null;
}

export interface Screen extends BlockBase {
  screen_position: string | null;
  surface: Surface | null;
  page_id: string | null;
  is_default_screen: boolean;
  description: string | null;
  storybook_ref: string | null;
  purpose: string | null;
}

export interface Page extends BlockBase {
  surface: Surface | null;
  parent_page_id: string | null;
  route_path: string | null;
  purpose: string | null;
  description: string | null;
}

export interface Flow extends BlockBase {
  user_persona: string | null;
  surface: Surface | null;
  success_criteria: string | null;
  design_principles: string | null;
  anti_patterns: string | null;
  feature_area: string | null;
  actions_summary: Record<string, unknown> | null;
  use_cases: string[];
  description: string | null;
}

// ---------- Tokens / Sequences / Prototypes ----------

export interface Token {
  id: string;
  family: TokenFamily;
  name: string;
  value: Record<string, unknown>;
  description: string | null;
  usage_notes: string | null;
  alias_of: string | null;
  canonical_prototype_id: string | null;
  status: BlockStatus;
  version: number;
  created_at: string | null;
  updated_at: string | null;
}

export interface ActionSequence {
  id: string;
  slug: string;
  name: string;
  description: string;
  feature_area: string | null;
  starts_on_kind: BlockKind | null;
  starts_on_id: string | null;
  ends_on_kind: BlockKind | null;
  ends_on_id: string | null;
  when_used: string;
  user_goal: string;
  preconditions: string | null;
  expected_outcome: string | null;
  emits_signals: SequenceSignal[];
  canonical_prototype_id: string | null;
  status: BlockStatus;
  version: number;
  created_by: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface SequenceStep {
  id: string;
  sequence_id: string;
  parent_step_id: string | null;
  branch_label: string | null;
  position: number;
  action_id: string | null;
  on_kind: BlockKind;
  on_id: string;
  precondition_state_id: string | null;
  postcondition_state_id: string | null;
  branch_condition: Record<string, unknown> | null;
  emits_signal: SequenceSignal | null;
  input_example: Record<string, unknown> | null;
  notes: string | null;
  created_at: string | null;
}

export interface ActionSequenceWithSteps extends ActionSequence {
  steps: SequenceStep[];
}

// ---------- Block code (migration 007) ----------

/**
 * Languages the ``block_code`` table accepts. Mirrors the CHECK constraint
 * on the Postgres side and the ``BlockCodeLanguage`` Literal in
 * ``src/neura/design_system/models.py``.
 */
export type BlockCodeLanguage = "react_tsx" | "html" | "css" | "tailwind";

export const BLOCK_CODE_LANGUAGES: ReadonlyArray<BlockCodeLanguage> = [
  "react_tsx",
  "html",
  "css",
  "tailwind",
];

/**
 * Kinds that may carry source code (subset of ``BlockKind``). Tokens /
 * animations / sequences are intentionally excluded — they only have
 * metadata, no implementation.
 */
export type BlockCodeKind = "component" | "section" | "screen" | "page" | "flow";

/**
 * Versioned source code for a design-system block. Mirrors the
 * ``BlockCode`` Pydantic model in ``src/neura/design_system/models.py``.
 */
export interface BlockCode {
  id: string;
  target_kind: BlockKind;
  target_id: string;
  language: BlockCodeLanguage;
  source: string;
  version: number;
  is_current: boolean;
  status: BlockStatus;
  parent_id: string | null;
  created_by: string | null;
  created_at: string;
}

// ---------- Code views (NEURA-544) ----------

/**
 * Source of a component's Storybook ``*.stories.tsx`` file. Mirrors the
 * ``ComponentStories`` Pydantic model — returned by
 * ``GET /components/{slug}/stories``. When the file doesn't exist (no
 * ``component_path``, repo not configured, or the file is missing on
 * disk) the endpoint still returns HTTP 200 with ``exists: false`` and
 * a fallback ``path`` so the workbench can render an empty-state.
 */
export interface ComponentStories {
  path: string;
  language: "tsx";
  source: string;
  exists: boolean;
}

/**
 * One column from a canonical block table. Mirrors ``SchemaColumn`` on
 * the backend. ``fk_to`` carries the referenced table when the column
 * is a foreign key, otherwise ``null``.
 */
export interface SchemaColumn {
  name: string;
  type: string;
  nullable: boolean;
  is_jsonb: boolean;
  fk_to: string | null;
}

/**
 * Raw canonical row + column metadata for one block. Returned by
 * ``GET /{plural}/{slug}/schema-row`` for component / section / screen /
 * page / flow. ``row`` is the untyped JSON projection so the workbench
 * can render fields it doesn't know about ahead of time.
 */
export interface SchemaRow {
  kind: BlockCodeKind;
  row: Record<string, unknown>;
  columns: SchemaColumn[];
  updated_at: string | null;
  version: number | null;
}

/**
 * One ``component_tokens`` row — a single (component prop → token)
 * binding. Mirrors ``ComponentTokenBinding`` on the backend.
 */
export interface ComponentTokenBinding {
  component_id: string;
  token_id: string;
  token_family: string;
  token_name: string;
  prop_name: string;
  created_at: string;
}

export interface Prototype {
  id: string;
  target_kind: BlockKind;
  target_id: string;
  source: PrototypeSource;
  image_url: string;
  video_url: string | null;
  thumbnail_url: string | null;
  is_live_rendition: boolean;
  prompt: string | null;
  model: PrototypeModel | null;
  parent_id: string | null;
  notes: string | null;
  created_by: string | null;
  created_at: string | null;
  // Set when the prototype was generated as part of a shotgun run
  // (migration 008). Optional so older rows still type-check.
  run_id?: string | null;
  variant_index?: number | null;
}

// ---------- Prototype shotgun (migration 008 / Phase 3) ----------

export type PrototypeRunStatus =
  | "pending"
  | "running"
  | "completed"
  | "failed"
  | "cancelled";

export type PrototypeVote = "thumbs_up" | "thumbs_down";

export type ShotgunImageSize =
  | "1024x1024"
  | "1024x1536"
  | "1536x1024";

export const SHOTGUN_IMAGE_SIZES: ReadonlyArray<ShotgunImageSize> = [
  "1024x1024",
  "1024x1536",
  "1536x1024",
];

export interface PrototypeRun {
  id: string;
  target_kind: string;
  target_id: string;
  model: string;
  count: number;
  focus_prompt: string | null;
  prompt_context: Record<string, unknown> | null;
  status: PrototypeRunStatus;
  parent_run_id: string | null;
  error: string | null;
  created_by: string | null;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
}

export interface PrototypeFeedback {
  id: string;
  prototype_id: string;
  user_id: string;
  vote: PrototypeVote | null;
  rank: number | null;
  comment: string | null;
  created_at: string;
  updated_at: string;
}

export interface PrototypeRunWithVariants extends PrototypeRun {
  variants: Prototype[];
  feedback_by_prototype: Record<string, PrototypeFeedback[]>;
}

// ---------- Materialized views ----------

export interface BlockFull extends BlockBase {
  canonical_image_url: string | null;
  states: Record<string, unknown>[];
  prototypes: Record<string, unknown>[];
  actions: Record<string, unknown>[];
  animations: Record<string, unknown>[];
  revisions: Record<string, unknown>[];
}

export interface ComponentFull extends BlockFull {
  category: ComponentCategory | null;
  tags: string[];
  component_path: string | null;
  props_schema: Record<string, unknown> | null;
  default_props: Record<string, unknown> | null;
}

export interface SectionFull extends BlockFull {
  shell_area: ShellArea | null;
  layout_config: Record<string, unknown> | null;
  parent_section_id: string | null;
  components: Record<string, unknown>[];
  child_sections: Record<string, unknown>[];
}

export interface ScreenFull extends BlockFull {
  screen_position: string | null;
  surface: Surface | null;
  page_id: string | null;
  sections: Record<string, unknown>[];
}

export interface PageFull extends BlockFull {
  route_path: string | null;
  surface: Surface | null;
  purpose: string | null;
  screens: Record<string, unknown>[];
}

export interface FlowFull extends BlockFull {
  user_persona: string | null;
  surface: Surface | null;
  success_criteria: string | null;
  design_principles: string | null;
  anti_patterns: string | null;
  feature_area: string | null;
  pages: Record<string, unknown>[];
  /**
   * ``flow_flows`` junction view — parent → child nesting, ordered by
   * ``(branch_label NULLS FIRST, position)``. Added for the Phase-12
   * composition editor. Optional so older typed reads still compile.
   */
  child_flows?: Record<string, unknown>[];
}

// ---------- Meta ----------

export interface HealthReport {
  ok: boolean;
  row_counts: Record<string, number>;
  pool_status: string;
  error: string | null;
}

export interface DesignSystemConfig {
  storybook_url: string | null;
}

export type LensKey =
  | "catalog"
  | "inspector"
  | "tokens"
  | "sequences"
  | "graph"
  | "docs"
  | "table";

export interface ComponentFilters {
  status?: BlockStatus | "" | null;
  category?: ComponentCategory | "" | null;
  search?: string;
}
