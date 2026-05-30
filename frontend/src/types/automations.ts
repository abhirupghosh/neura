/**
 * Frontend types for the Automations primitive (project 014, Phase 2).
 *
 * Mirrors the Pydantic models in:
 *   - ``src/neura/server/api_automations.py`` (``AutomationRunResponse``)
 *   - ``src/neura/automations/kinds/github_ship_brief.py`` (block schemas)
 *
 * Per ADR-0019 §3, the final brief is persisted as a single assistant
 * ``conversation_messages`` row with the typed Brief JSON inside the
 * existing ``tool_calls`` JSONB column, behind a sentinel envelope
 * ``{"_kind": "structured_brief", "brief": {...}}``. ``finish_reason =
 * 'structured_brief'`` flags this variant for renderer routing.
 *
 * Corrective system messages (from the strike-1 validation retry) are
 * persisted as ``role='user'`` with ``finish_reason='automation_system'``
 * — render those as a small system banner, not a user bubble.
 *
 * The fallback path (strike 2) emits a single
 * ``system.cost_cap_or_fallback`` block whose ``raw_blocks`` carries the
 * agent's last-attempt JSON for forensic inspection.
 */

// ---------------------------------------------------------------------------
// API: GET /automations/runs/{run_id}
// ---------------------------------------------------------------------------

/**
 * Run row returned by the backend run-lookup endpoint. The frontend
 * uses ``chat_id`` to deep-link into the chat thread and
 * ``langfuse_trace_id`` for the "View Langfuse trace" pill.
 */
export interface AutomationRun {
  id: string;
  automation_id: string;
  scheduled_for: string;
  started_at: string | null;
  finished_at: string | null;
  status: string;
  chat_id: number | null;
  langfuse_trace_id: string | null;
  cost_usd: number;
  tokens_in: number;
  tokens_out: number;
  error: Record<string, unknown> | null;
  /** Model id surfaced by the backend (Phase 3 / NEURA-614). */
  model: string | null;
}

// ---------------------------------------------------------------------------
// API: GET /automations (list) — query params
// ---------------------------------------------------------------------------

/** Query params passed to ``GET /api/automations``. */
export interface AutomationListFilters {
  scope?: "org" | "user";
  paused?: boolean;
}

// ---------------------------------------------------------------------------
// API: POST /automations + PATCH /automations/{id}
// ---------------------------------------------------------------------------

export interface AutomationModelConfig {
  provider?: string;
  model_id?: string;
  reasoning_effort?: string | null;
  max_output_tokens?: number;
  fallback_model?: string | null;
}

export interface AutomationToolGrants {
  mcp_servers?: string[];
  per_server_budget?: Record<string, number>;
  dollar_cap?: number;
}

export interface AutomationCreatePayload {
  kind: string;
  kind_version?: number;
  scope: "org" | "user";
  name: string;
  description?: string | null;
  schedule_cron?: string;
  schedule_tz?: string;
  inputs: Record<string, unknown>;
  model_config?: AutomationModelConfig;
  tool_grants?: AutomationToolGrants;
  fan_out?: Record<string, unknown> | null;
  paused?: boolean;
}

export interface AutomationPatchPayload {
  name?: string;
  description?: string | null;
  schedule_cron?: string;
  schedule_tz?: string;
  paused?: boolean;
  inputs?: Record<string, unknown>;
  model_config?: AutomationModelConfig;
  tool_grants?: AutomationToolGrants;
}

// ---------------------------------------------------------------------------
// API: GET /automations/_kinds + /automations/_defaults/{kind}/{version}
// ---------------------------------------------------------------------------

export interface AutomationKindSummary {
  name: string;
  version: number;
}

export interface AutomationKindsResponse {
  kinds: AutomationKindSummary[];
}

/**
 * Minimal JSON-schema shape we render from. The backend emits
 * Pydantic's standard JSON-schema dialect; we only consume the
 * properties + required + ``$defs`` we need for the create form. Any
 * unknown keyword is passed through verbatim so we don't lock the
 * generator into a tiny subset.
 */
export interface JSONSchemaProperty {
  type?: string | string[];
  title?: string;
  description?: string;
  default?: unknown;
  enum?: unknown[];
  format?: string;
  items?: JSONSchemaProperty;
  properties?: Record<string, JSONSchemaProperty>;
  required?: string[];
  minimum?: number;
  maximum?: number;
  exclusiveMinimum?: number;
  exclusiveMaximum?: number;
  minLength?: number;
  maxLength?: number;
  minItems?: number;
  maxItems?: number;
  $ref?: string;
  anyOf?: JSONSchemaProperty[];
  oneOf?: JSONSchemaProperty[];
  [extra: string]: unknown;
}

export interface JSONSchema {
  type?: string;
  title?: string;
  description?: string;
  properties?: Record<string, JSONSchemaProperty>;
  required?: string[];
  $defs?: Record<string, JSONSchemaProperty>;
  [extra: string]: unknown;
}

export interface KindDefaultsResponse {
  kind: string;
  version: number;
  default_model_config: AutomationModelConfig;
  default_tool_grants: AutomationToolGrants;
  default_schedule_cron: string;
  default_schedule_tz: string;
  inputs_schema: JSONSchema;
}

// ---------------------------------------------------------------------------
// API: POST /automations/{id}/run
// ---------------------------------------------------------------------------

export interface RunNowResponse {
  run_id: string;
  enqueued: boolean;
}

/**
 * Automation row (parent of runs). Phase 2 uses ``kind`` +
 * ``kind_version`` to dispatch through the block registry for older
 * runs whose envelope omits the kind discriminator.
 */
export interface Automation {
  id: string;
  kind: string;
  kind_version: number;
  scope: string;
  owner_user_id: string;
  name: string;
  description: string | null;
  schedule_cron: string;
  schedule_tz: string;
  next_run_at: string;
  paused: boolean;
  inputs: Record<string, unknown>;
  model_config: Record<string, unknown>;
  tool_grants: Record<string, unknown>;
  fan_out: Record<string, unknown> | null;
  created_at: string | null;
  updated_at: string | null;
}

// ---------------------------------------------------------------------------
// Structured-brief envelope (lives inside ConversationMessage.tool_calls)
// ---------------------------------------------------------------------------

export const STRUCTURED_BRIEF_KIND = "structured_brief" as const;

/**
 * Minimal block contract — every block carries a string ``type``
 * discriminator. Per-kind block interfaces extend this and narrow
 * ``type`` to a literal.
 */
export interface BriefBlockBase {
  type: string;
  [extra: string]: unknown;
}

export interface StructuredBriefBody {
  blocks: BriefBlockBase[];
}

/**
 * The envelope persisted in ``conversation_messages.tool_calls`` for
 * messages with ``finish_reason='structured_brief'``. ``kind`` and
 * ``kind_version`` are optional — older messages may rely on the
 * surrounding run row to supply them, in which case the renderer
 * fetches the run and falls back through ``useAutomationRun``.
 */
export interface StructuredBriefEnvelope {
  _kind: typeof STRUCTURED_BRIEF_KIND;
  brief: StructuredBriefBody;
  kind?: string;
  kind_version?: number;
}

// ---------------------------------------------------------------------------
// GitHubShipBrief — block schemas (kind="github_ship_brief", version=1)
// ---------------------------------------------------------------------------

export interface ShipSummaryBlock extends BriefBlockBase {
  type: "github_ship_brief.ship_summary";
  headline: string;
  window_hours: number;
  pr_count: number;
  repo_count: number;
  contributor_count: number;
}

export interface PRCardBlock extends BriefBlockBase {
  type: "github_ship_brief.pr_card";
  repo: string;
  pr_number: number;
  title: string;
  author: string;
  merged_at: string;
  additions: number;
  deletions: number;
  summary_one_line: string;
  notable: boolean;
}

export interface AuthorTallyRow {
  author: string;
  pr_count: number;
  additions: number;
  deletions: number;
}

export interface AuthorTallyBlock extends BriefBlockBase {
  type: "github_ship_brief.author_tally";
  rows: AuthorTallyRow[];
}

// ---------------------------------------------------------------------------
// TodoDailyBrief — block schemas (kind="todo_daily_brief", version=1)
//
// Mirrors the Pydantic blocks in
// ``src/neura/automations/kinds/todo_daily_brief.py``. The summary card plus
// three list blocks (open / overdue / captured-today) render as reply-to-act
// cards: each item carries a 1-based ``ordinal`` the user references in a
// natural-language follow-up ("done #1, snooze #2 to Friday"), which the chat
// agent executes against the owner-scoped to-do MCP write tools.
// ---------------------------------------------------------------------------

/** One to-do row inside a TodoDailyBrief list block. */
export interface TodoBriefItem {
  ordinal: number;
  todo_id: string;
  title: string;
  status: string;
  due_at: string | null;
  due_is_inferred: boolean;
  priority_score: number | null;
  captured_at: string | null;
}

export interface TodoBriefSummaryBlock extends BriefBlockBase {
  type: "todo_daily_brief.summary";
  headline: string;
  open_count: number;
  overdue_count: number;
  captured_today_count: number;
  window_hours: number;
}

export interface TodoOpenListBlock extends BriefBlockBase {
  type: "todo_daily_brief.todo_open_list";
  items: TodoBriefItem[];
  truncated: boolean;
}

export interface TodoOverdueBlock extends BriefBlockBase {
  type: "todo_daily_brief.todo_overdue";
  items: TodoBriefItem[];
  truncated: boolean;
}

export interface TodoCapturedTodayBlock extends BriefBlockBase {
  type: "todo_daily_brief.todo_captured_today";
  items: TodoBriefItem[];
  truncated: boolean;
}

// ---------------------------------------------------------------------------
// System fallback block (kind-agnostic; the runner emits this when the
// brief fails strike-2 validation per spec §Open-questions item 8)
// ---------------------------------------------------------------------------

export interface SystemCostCapOrFallbackBlock extends BriefBlockBase {
  type: "system.cost_cap_or_fallback";
  reason: string;
  raw_blocks?: unknown;
}

// ---------------------------------------------------------------------------
// Finish reasons consumed by the chat renderer
// ---------------------------------------------------------------------------

export const FINISH_REASON_STRUCTURED_BRIEF = "structured_brief" as const;
export const FINISH_REASON_AUTOMATION_SYSTEM = "automation_system" as const;
