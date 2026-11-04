/**
 * Productivity dashboard API client + SWR hooks (project 032).
 *
 * Built against "API contract v1" in
 * `docs/projects/032-productivity-dashboard/spec.md`. Every request goes
 * through the Next.js proxy at `/api/proxy/*`, which signs the caller's
 * identity into FastAPI; the backend enforces scope, the UI only mirrors it.
 *
 * ## Scope
 *
 * `user_ids` omitted means "the caller only". A list naming anyone else,
 * or the literal `all`, is admin-only and 403s otherwise. So the client
 * never *sends* a foreign id unless the capability probe said the caller
 * may view others — see `resolveUserScope` and `useCanViewOthers`.
 *
 * ## Cache keys
 *
 * SWR keys are the proxy URL. Builders emit params in a fixed order and
 * sort multi-valued ids so equal queries share one cache entry.
 */

import useSWR, { type SWRResponse } from "swr";

import { fetcherWithRetry } from "./fetcher-with-retry";

// ---------------------------------------------------------------------------
// Contract shapes
// ---------------------------------------------------------------------------

export type ProductivityGrain = "hour" | "day" | "week";

export interface ProductivityCapabilities {
  user_id: string;
  is_admin: boolean;
  can_view_others: boolean;
}

export interface ProductivityPerson {
  user_id: string;
  email: string | null;
  display_name: string | null;
  github_login: string | null;
  first_seen: string | null;
  last_seen: string | null;
}

export interface ProductivityPeopleResponse {
  people: ProductivityPerson[];
}

/** The summary keys listed in the contract, in the order the UI groups them. */
export const SUMMARY_KEYS = [
  "active_days",
  "human_prompts",
  "prompts_per_active_day",
  "slash_commands",
  "prompt_chars_median",
  "prompt_chars_mean",
  "prompt_chars_p90",
  "prompt_words_median",
  "prompts_over_500_chars_pct",
  "prompts_under_20_chars_pct",
  "total_chars_typed",
  "steered_sessions",
  "steered_sessions_per_active_day",
  "prompts_per_session_median",
  "prompts_per_session_mean",
  "prompts_per_session_p90",
  "subagent_runs",
  "headless_agent_runs",
  "agent_run_per_prompt_median_min",
  "agent_run_per_prompt_p90_min",
  "human_wait_median_min",
  "human_wait_p75_min",
  "engaged_hours",
  "engaged_hours_per_active_day",
  "agent_hours_all_sessions",
  "agent_hours_per_engaged_hour",
  "agent_questions_asked",
  "questions_per_100_prompts",
  "questions_answered_pct",
  "question_answer_latency_median_min",
  "picked_first_option_pct",
  "plan_approvals",
  "prs_opened",
  "prs_merged",
  "prs_merged_per_active_day",
  "median_hours_to_merge",
  "merged_lines_changed",
  "comments_per_pr_mean",
  "review_threads_per_pr_mean",
  "reviews_per_pr_mean",
  "agent_marked_prs_pct",
  "issues_opened",
  "prs_reviewed_for_others",
  "merged_prs_per_engaged_hour",
  "prompts_per_merged_pr",
  // Project 033 insights (estimated; `null` until the person has enough data).
  "clarity_score",
  "satisfied_rate",
  "preventable_comment_share",
] as const;

export type SummaryKey = (typeof SUMMARY_KEYS)[number];

export interface SummaryPerson {
  user_id: string;
  email: string | null;
  /** Unknown keys are tolerated; missing keys read as `null`. */
  metrics: Partial<Record<SummaryKey, number | null>> & Record<string, number | null>;
}

export interface ProductivitySummaryResponse {
  from: string;
  to: string;
  freshness: { computed_through: string | null };
  people: SummaryPerson[];
}

export type MetricAggregation = "sum" | "max" | "ratio" | "mean";

export interface ProductivityMetricDef {
  key: string;
  label: string;
  unit: string;
  description: string;
  aggregation: MetricAggregation;
}

export interface ProductivityMetricsResponse {
  metrics: ProductivityMetricDef[];
}

export interface TimeseriesPoint {
  t: string;
  v: number;
}

export interface TimeseriesSeries {
  /** A user id, or `"ALL"` when `group=all`. */
  user_id: string;
  metric: string;
  points: TimeseriesPoint[];
}

export interface ProductivityTimeseriesResponse {
  grain: ProductivityGrain;
  series: TimeseriesSeries[];
}

export type BreakdownDim =
  | "repo"
  | "tool"
  | "length_bucket"
  | "session_class"
  | "question_tool"
  | "weekday_hour"
  | "hour_of_day";

export interface BreakdownRow {
  user_id: string;
  key: string;
  metrics: Record<string, number | null>;
}

export interface ProductivityBreakdownResponse {
  dim: BreakdownDim;
  rows: BreakdownRow[];
}

export interface CursorPage<T> {
  items: T[];
  next_cursor: string | null;
}

// Drill-down item shapes. The contract fixes the envelope and filters but
// not the item fields; these follow the data model section of the spec
// (`telemetry_fact_prompts`, `telemetry_fact_agent_questions`, …). Every
// field the UI reads is optional-tolerant (`?? "—"`), so an extra or
// missing column degrades a cell, not the page.

export interface PromptItem {
  id: string;
  user_id: string;
  session_id: string;
  ts: string;
  tool: string | null;
  repo: string | null;
  chars: number;
  words: number;
  agent_run_sec: number | null;
  human_wait_sec: number | null;
  preview: string | null;
}

export interface QuestionItem {
  id: string;
  user_id: string;
  session_id: string;
  ts: string;
  tool: string;
  repo: string | null;
  question_preview: string | null;
  answered: boolean;
  answer_latency_sec: number | null;
  answer_preview: string | null;
  picked_first_option: boolean | null;
}

export type PrState = "open" | "merged" | "closed";

export interface PrItem {
  repo: string;
  number: number;
  title: string;
  url: string;
  state: PrState;
  user_id: string | null;
  author_login: string | null;
  created_at: string;
  merged_at: string | null;
  lines_changed: number | null;
  comments: number | null;
  reviews: number | null;
  agent_marked: boolean | null;
}

export type SessionClass =
  | "interactive"
  | "claude_subagent_transcript"
  | "subagent_session"
  | "headless_agent"
  | "grok_agent"
  | "guardian_review";

export const SESSION_CLASSES: readonly SessionClass[] = [
  "interactive",
  "claude_subagent_transcript",
  "subagent_session",
  "headless_agent",
  "grok_agent",
  "guardian_review",
];

export interface SessionItem {
  session_id: string;
  user_id: string;
  tool: string | null;
  repo: string | null;
  session_class: SessionClass | string;
  started_at: string;
  ended_at: string | null;
  human_prompts: number | null;
  agent_minutes: number | null;
}

// ---------------------------------------------------------------------------
// Errors + fetcher
// ---------------------------------------------------------------------------

export class ProductivityApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
    this.name = "ProductivityApiError";
  }
}

const makeError = (status: number, body: string) => new ProductivityApiError(status, body);

export function productivityFetcher<T>(url: string): Promise<T> {
  return fetcherWithRetry<T, ProductivityApiError>(url, makeError);
}

// ---------------------------------------------------------------------------
// Scope + URL builders
// ---------------------------------------------------------------------------

export const PRODUCTIVITY_BASE = "/api/proxy/productivity";

/** Build a proxy path under `/api/proxy/productivity`. */
export function proxyPath(path: string): string {
  return `${PRODUCTIVITY_BASE}/${path.replace(/^\/+/, "")}`;
}

/**
 * Who a query is about.
 *
 * - `self` — omit `user_ids`; the backend answers for the caller.
 * - `users` — explicit ids (admin, or just the caller's own id).
 * - `all` — every user with telemetry (admin only).
 */
export type UserScope =
  | { kind: "self" }
  | { kind: "users"; ids: string[] }
  | { kind: "all" };

export const SELF_SCOPE: UserScope = { kind: "self" };

/**
 * Clamp a requested scope to what the caller may ask for. Fails closed:
 * without `canViewOthers`, `all` and any id other than `ownUserId`
 * collapse to `self` (so a non-admin never sends a request the backend
 * would 403, and never sees a colleague's label over their own data).
 *
 * `dropped` reports that something was removed, for the page banner.
 */
export function resolveUserScope(
  requested: UserScope,
  canViewOthers: boolean,
  ownUserId: string | undefined,
): { scope: UserScope; dropped: boolean } {
  if (requested.kind === "self") return { scope: requested, dropped: false };
  if (canViewOthers) {
    if (requested.kind === "users" && requested.ids.length === 0) {
      return { scope: SELF_SCOPE, dropped: false };
    }
    return { scope: requested, dropped: false };
  }
  if (requested.kind === "all") return { scope: SELF_SCOPE, dropped: true };
  const foreign = requested.ids.filter((id) => id !== ownUserId);
  return { scope: SELF_SCOPE, dropped: foreign.length > 0 };
}

/** `user_ids` query value, or `undefined` to omit it (caller only). */
export function userIdsParam(scope: UserScope): string | undefined {
  if (scope.kind === "self") return undefined;
  if (scope.kind === "all") return "all";
  if (scope.ids.length === 0) return undefined;
  return Array.from(new Set(scope.ids)).sort().join(",");
}

type ParamValue = string | number | boolean | null | undefined;

function withQuery(path: string, params: [string, ParamValue][]): string {
  const qs = new URLSearchParams();
  for (const [k, v] of params) {
    if (v === undefined || v === null || v === "") continue;
    qs.set(k, String(v));
  }
  const q = qs.toString();
  return q ? `${proxyPath(path)}?${q}` : proxyPath(path);
}

/** Time window shared by every read. ISO-8601 UTC; either end optional. */
export interface ProductivityWindow {
  from?: string;
  to?: string;
  tz?: string;
}

function windowParams(w: ProductivityWindow): [string, ParamValue][] {
  return [
    ["from", w.from],
    ["to", w.to],
    // `UTC` is the server default; omitting it keeps keys short and stable.
    ["tz", w.tz && w.tz !== "UTC" ? w.tz : undefined],
  ];
}

export function buildSummaryUrl(scope: UserScope, w: ProductivityWindow): string {
  return withQuery("summary", [["user_ids", userIdsParam(scope)], ...windowParams(w)]);
}

export interface TimeseriesParams extends ProductivityWindow {
  metrics: string[];
  grain: ProductivityGrain;
  group?: "user" | "all";
}

export function buildTimeseriesUrl(scope: UserScope, p: TimeseriesParams): string {
  return withQuery("timeseries", [
    ["user_ids", userIdsParam(scope)],
    ["metrics", p.metrics.join(",")],
    ["grain", p.grain],
    ...windowParams(p),
    ["group", p.group === "all" ? "all" : undefined],
  ]);
}

export interface BreakdownParams extends ProductivityWindow {
  dim: BreakdownDim;
}

export function buildBreakdownUrl(scope: UserScope, p: BreakdownParams): string {
  return withQuery("breakdown", [
    ["dim", p.dim],
    ["user_ids", userIdsParam(scope)],
    ...windowParams(p),
  ]);
}

export type DrilldownKind = "prompts" | "questions" | "prs" | "sessions";

export interface DrilldownFilters {
  prompts: { repo?: string; tool?: string; min_chars?: number; q?: string };
  questions: { tool?: string; answered?: boolean };
  prs: { repo?: string; state?: PrState };
  sessions: { session_class?: string; repo?: string; tool?: string };
}

export interface DrilldownItems {
  prompts: PromptItem;
  questions: QuestionItem;
  prs: PrItem;
  sessions: SessionItem;
}

export const DRILLDOWN_MAX_LIMIT = 500;

export function buildDrilldownUrl<K extends DrilldownKind>(
  kind: K,
  scope: UserScope,
  w: ProductivityWindow,
  filters: DrilldownFilters[K],
  page: { limit?: number; cursor?: string | null } = {},
): string {
  const limit = page.limit ? Math.min(Math.max(1, page.limit), DRILLDOWN_MAX_LIMIT) : undefined;
  const filterEntries = Object.entries(filters as Record<string, ParamValue>).sort(([a], [b]) =>
    a.localeCompare(b),
  );
  return withQuery(kind, [
    ["user_ids", userIdsParam(scope)],
    ["from", w.from],
    ["to", w.to],
    ...filterEntries,
    ["limit", limit],
    ["cursor", page.cursor ?? undefined],
  ]);
}

// ---------------------------------------------------------------------------
// Hooks
// ---------------------------------------------------------------------------

const READ_SWR_OPTS = {
  revalidateOnFocus: false,
  // The backend recomputes hourly; a 5 min refresh is plenty.
  refreshInterval: 300_000,
  dedupingInterval: 8_000,
  keepPreviousData: true,
} as const;

const STATIC_SWR_OPTS = {
  revalidateOnFocus: false,
  dedupingInterval: 300_000,
} as const;

export function useProductivityCapabilities(): SWRResponse<
  ProductivityCapabilities,
  ProductivityApiError
> {
  return useSWR<ProductivityCapabilities, ProductivityApiError>(
    proxyPath("capabilities"),
    productivityFetcher,
    STATIC_SWR_OPTS,
  );
}

/**
 * May the caller view other people? `false` while loading and on *any*
 * error — SWR keeps stale `data` next to a fresh `error`, so `error` is
 * checked first (same reasoning as `useCanReadOrg` in `telemetry-agg`).
 */
export function useCanViewOthers(): boolean {
  const { data, error } = useProductivityCapabilities();
  if (error) return false;
  return data?.can_view_others === true;
}

/** The caller's own id; `undefined` while loading or on error (fail closed). */
export function useProductivityOwnUserId(): string | undefined {
  const { data, error } = useProductivityCapabilities();
  if (error) return undefined;
  return data?.user_id;
}

export function useProductivityPeople(
  enabled = true,
): SWRResponse<ProductivityPeopleResponse, ProductivityApiError> {
  return useSWR<ProductivityPeopleResponse, ProductivityApiError>(
    enabled ? proxyPath("people") : null,
    productivityFetcher,
    STATIC_SWR_OPTS,
  );
}

export function useProductivityMetrics(): SWRResponse<
  ProductivityMetricsResponse,
  ProductivityApiError
> {
  return useSWR<ProductivityMetricsResponse, ProductivityApiError>(
    proxyPath("metrics"),
    productivityFetcher,
    STATIC_SWR_OPTS,
  );
}

export function useProductivitySummary(
  scope: UserScope,
  w: ProductivityWindow,
  enabled = true,
): SWRResponse<ProductivitySummaryResponse, ProductivityApiError> {
  return useSWR<ProductivitySummaryResponse, ProductivityApiError>(
    enabled ? buildSummaryUrl(scope, w) : null,
    productivityFetcher,
    READ_SWR_OPTS,
  );
}

export function useProductivityTimeseries(
  scope: UserScope,
  p: TimeseriesParams,
  enabled = true,
): SWRResponse<ProductivityTimeseriesResponse, ProductivityApiError> {
  const key = enabled && p.metrics.length > 0 ? buildTimeseriesUrl(scope, p) : null;
  return useSWR<ProductivityTimeseriesResponse, ProductivityApiError>(
    key,
    productivityFetcher,
    READ_SWR_OPTS,
  );
}

export function useProductivityBreakdown(
  scope: UserScope,
  p: BreakdownParams,
  enabled = true,
): SWRResponse<ProductivityBreakdownResponse, ProductivityApiError> {
  return useSWR<ProductivityBreakdownResponse, ProductivityApiError>(
    enabled ? buildBreakdownUrl(scope, p) : null,
    productivityFetcher,
    READ_SWR_OPTS,
  );
}

export function useProductivityDrilldown<K extends DrilldownKind>(
  kind: K,
  scope: UserScope,
  w: ProductivityWindow,
  filters: DrilldownFilters[K],
  page: { limit?: number; cursor?: string | null },
  enabled = true,
): SWRResponse<CursorPage<DrilldownItems[K]>, ProductivityApiError> {
  return useSWR<CursorPage<DrilldownItems[K]>, ProductivityApiError>(
    enabled ? buildDrilldownUrl(kind, scope, w, filters, page) : null,
    productivityFetcher,
    { ...READ_SWR_OPTS, keepPreviousData: false },
  );
}

// ---------------------------------------------------------------------------
// Insights (project 033, `docs/projects/033-prompt-quality-and-rework/insights-ui.md`)
// ---------------------------------------------------------------------------

export type InsightPanelKey = "clarity" | "sessions" | "review";

export const INSIGHT_PANELS: readonly InsightPanelKey[] = ["clarity", "sessions", "review"];

/** Lenses per panel, in display order. The first is the default. */
export const INSIGHT_LENSES = {
  clarity: ["coverage", "impact", "task_type"],
  sessions: ["outcomes", "failure_modes", "by_clarity"],
  review: ["causes", "preventable", "themes", "unattributed"],
} as const satisfies Record<InsightPanelKey, readonly string[]>;

export type InsightLens<P extends InsightPanelKey = InsightPanelKey> =
  (typeof INSIGHT_LENSES)[P][number];

export type InsightCompare = "none" | "team" | "thirds";
export const INSIGHT_COMPARES: readonly InsightCompare[] = ["none", "team", "thirds"];

export type InsightUnit = "pct" | "score" | "count";

/**
 * One bar. With `compare=thirds`, `value` is the person's top clarity
 * third and `compare_value` the bottom third; with `compare=team`,
 * `compare_value` is the team median.
 */
export interface InsightRow {
  key: string;
  label: string;
  value: number | null;
  n: number;
  compare_value: number | null;
  team_median: number | null;
  lift: number | null;
  estimated: boolean;
}

export interface InsightResponse {
  panel: InsightPanelKey;
  lens: string;
  compare: InsightCompare;
  estimated: boolean;
  n: number;
  enough_data: boolean;
  headline: {
    value: number | null;
    unit: InsightUnit;
    label: string;
    team_median: number | null;
  };
  takeaway: string | null;
  rows: InsightRow[];
}

export const CLARITY_CRITERIA = [
  "names_components",
  "states_done_criteria",
  "says_how_to_verify",
  "states_constraints",
  "gives_context",
] as const;

export type ClarityCriterion = (typeof CLARITY_CRITERIA)[number];

/**
 * A span the backend matched in the prompt text: `[start, end)` character
 * offsets into `ClarityExampleItem.text`, tagged with the criterion.
 */
export interface ClarityHighlight {
  start: number;
  end: number;
  criterion?: string | null;
}

export type SessionOutcome = "satisfied" | "partial" | "not" | "abandoned" | "unclear";

export interface ClarityExampleItem {
  session_id: string;
  prompt_index: number;
  ts: string;
  tool: string | null;
  repo: string | null;
  /** Full prompt; the backend only sends it to the owner or an admin. */
  text: string | null;
  spec_score: number | null;
  criteria: Partial<Record<ClarityCriterion, number | null>>;
  outcome: string | null;
  /** Offset spans into `text`; absent / malformed means no highlighting. */
  highlights?: ClarityHighlight[] | null;
  /** `text` was cut at the backend cap (~20k chars). */
  text_truncated?: boolean;
  /** `events` = full prompt from the event log; `preview` = only a preview was stored. */
  text_source?: "events" | "preview" | string;
  task_type?: string | null;
}

export interface SessionExampleItem {
  session_id: string;
  ts: string;
  tool: string | null;
  repo: string | null;
  outcome: string | null;
  outcome_confidence: number | null;
  first_prompt_preview: string | null;
  failure_modes: string[];
  prompts: number | null;
  task_type?: string | null;
  /** Session clarity score, 0-100 (estimated). */
  clarity?: number | null;
}

export interface ReviewExampleItem {
  comment_id: string;
  pr: { repo: string; number: number; title: string | null; url: string };
  body_preview: string | null;
  path: string | null;
  reviewer_kind: string | null;
  class: string | null;
  cause: string | null;
  preventable_p: number | null;
  /** Deterministic: resolved, commented lines changed, or an affirming reply; null = unknown. */
  comment_addressed?: boolean | null;
  missing: string | null;
  /** Why no session was linked (`UNATTRIBUTED_LABELS` keys); null when linked. */
  unattributed?: string | null;
  originating_prompt_preview: string | null;
  /** Closest preceding prompt in the originating session, full (up to 4k chars). */
  originating_prompt?: string | null;
  originating_prompt_at?: string | null;
  originating_prompt_truncated?: boolean;
  /** Set when the prompt is withheld because it belongs to another person. */
  originating_prompt_note?: string | null;
  ts?: string | null;
}

export type ThemeDraftTarget = "claude_rule" | "agents_md" | "checklist" | "prompt_habit";

export interface ThemeExemplar {
  comment_id: string;
  pr_url: string;
  path: string | null;
  body_preview: string | null;
}

export interface ThemeItem {
  id: string;
  title: string;
  slip_type: string;
  path_area: string | null;
  n_comments: number;
  n_prs: number;
  n_authors: number;
  addressed_rate: number | null;
  preventable_share: number | null;
  score: number;
  last_seen: string | null;
  exemplars: ThemeExemplar[];
  draft: {
    target: string;
    path_glob: string | null;
    /** Repo-relative file for the draft; `null` for a prompt habit (see `note`). Absent on older backends. */
    target_path?: string | null;
    note?: string | null;
    markdown: string;
  };
}

export interface ThemesResponse {
  items: ThemeItem[];
}

/** Drawer item by panel; the review `themes` lens returns `ThemeItem`s. */
export type InsightExampleItem =
  | ClarityExampleItem
  | SessionExampleItem
  | ReviewExampleItem
  | ThemeItem;

export const INSIGHT_EXAMPLES_MAX_LIMIT = 50;

export interface InsightParams extends ProductivityWindow {
  panel: InsightPanelKey;
  lens: string;
  compare: InsightCompare;
}

export function buildInsightsUrl(scope: UserScope, p: InsightParams): string {
  return withQuery("insights", [
    ["panel", p.panel],
    ["lens", p.lens],
    ["compare", p.compare],
    ["user_ids", userIdsParam(scope)],
    ...windowParams(p),
  ]);
}

export interface InsightExamplesParams extends ProductivityWindow {
  panel: InsightPanelKey;
  lens: string;
  key: string;
  /** Clarity only: `asc` = lowest scoring first. */
  order?: "asc" | "desc";
  limit?: number;
  cursor?: string | null;
}

export function buildInsightExamplesUrl(scope: UserScope, p: InsightExamplesParams): string {
  const limit = p.limit
    ? Math.min(Math.max(1, Math.floor(p.limit)), INSIGHT_EXAMPLES_MAX_LIMIT)
    : undefined;
  return withQuery("insights/examples", [
    ["panel", p.panel],
    ["lens", p.lens],
    ["key", p.key],
    ["order", p.order],
    ["user_ids", userIdsParam(scope)],
    ["from", p.from],
    ["to", p.to],
    ["limit", limit],
    ["cursor", p.cursor ?? undefined],
  ]);
}

export interface ThemesParams extends ProductivityWindow {
  repo?: string;
  limit?: number;
}

export function buildThemesUrl(scope: UserScope, p: ThemesParams): string {
  return withQuery("themes", [
    ["user_ids", userIdsParam(scope)],
    ["repo", p.repo],
    ["from", p.from],
    ["to", p.to],
    ["limit", p.limit],
  ]);
}

export function useProductivityInsights(
  scope: UserScope,
  p: InsightParams,
  enabled = true,
): SWRResponse<InsightResponse, ProductivityApiError> {
  return useSWR<InsightResponse, ProductivityApiError>(
    enabled ? buildInsightsUrl(scope, p) : null,
    productivityFetcher,
    // Never show one query's response under another's labels (lens swap,
    // compare, scope or window change): wait for the matching response.
    { ...READ_SWR_OPTS, keepPreviousData: false },
  );
}

export function useInsightExamples(
  scope: UserScope,
  p: InsightExamplesParams,
  enabled = true,
): SWRResponse<CursorPage<InsightExampleItem>, ProductivityApiError> {
  return useSWR<CursorPage<InsightExampleItem>, ProductivityApiError>(
    enabled && p.key ? buildInsightExamplesUrl(scope, p) : null,
    productivityFetcher,
    { ...READ_SWR_OPTS, keepPreviousData: false },
  );
}

export function useProductivityThemes(
  scope: UserScope,
  p: ThemesParams,
  enabled = true,
): SWRResponse<ThemesResponse, ProductivityApiError> {
  return useSWR<ThemesResponse, ProductivityApiError>(
    enabled ? buildThemesUrl(scope, p) : null,
    productivityFetcher,
    READ_SWR_OPTS,
  );
}

// ---------------------------------------------------------------------------
// Efficiency score + calibration (project 035)
// ---------------------------------------------------------------------------

/** `scored`, `unknown` (too few useful sessions), or `calibrating` (gate closed). */
export type EfficiencyGrade = "scored" | "unknown" | "calibrating";

export interface EfficiencyGate {
  passed: boolean;
  pairs: number;
  people: number;
  bias_share: number | null;
  median_ratio: number | null;
  median_abs_error: number | null;
  reasons: string[];
}

export interface EfficiencyPerson {
  user_id: string;
  email: string | null;
  grade: EfficiencyGrade;
  score: number | null;
  efficiency: number | null;
  volume: number | null;
  useful_hours_per_cu: number | null;
  useful_hours_per_day: number | null;
  root_sessions: number;
  useful_sessions: number;
  useful_hours: number | null;
  compute_units: number;
  active_days: number;
  merged_prs: number;
  merged_prs_per_day: number | null;
  cu_per_merged_pr: number | null;
  stuck_loop_rate: number | null;
  unpriced_tokens: number;
  model_mix: Record<string, number>;
}

export interface EfficiencyResponse {
  from: string;
  to: string;
  min_useful_sessions: number;
  gate: EfficiencyGate;
  preview: boolean;
  github_available: boolean;
  team: {
    people_scored: number;
    median_hours_per_cu: number | null;
    median_hours_per_day: number | null;
    distribution: Record<string, number> | null;
  };
  people: EfficiencyPerson[];
}

export interface CalibrationCandidate {
  root_session_id: string;
  title: string;
  tool: string;
  repo_name: string | null;
  family_started_at: string | null;
  family_last_activity_at: string | null;
}

export function buildEfficiencyUrl(
  scope: UserScope,
  opts: { to?: string; preview?: boolean } = {},
): string {
  return withQuery("efficiency", [
    ["user_ids", userIdsParam(scope)],
    ["to", opts.to],
    ["preview", opts.preview ? true : undefined],
  ]);
}

export function useProductivityEfficiency(
  scope: UserScope,
  opts: { to?: string; preview?: boolean },
  enabled = true,
): SWRResponse<EfficiencyResponse, ProductivityApiError> {
  return useSWR<EfficiencyResponse, ProductivityApiError>(
    enabled ? buildEfficiencyUrl(scope, opts) : null,
    productivityFetcher,
    READ_SWR_OPTS,
  );
}

export const CALIBRATION_CANDIDATES_URL = proxyPath("calibration/candidates?limit=5");

export function useCalibrationCandidates(
  enabled = true,
): SWRResponse<CalibrationCandidate[], ProductivityApiError> {
  return useSWR<CalibrationCandidate[], ProductivityApiError>(
    enabled ? CALIBRATION_CANDIDATES_URL : null,
    productivityFetcher,
    STATIC_SWR_OPTS,
  );
}

/** Record the caller's own estimate for one of their session families. */
export async function submitCalibration(rootSessionId: string, hours: number): Promise<void> {
  const res = await fetch(proxyPath("calibration"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ root_session_id: rootSessionId, hours }),
  });
  if (!res.ok) throw makeError(res.status, await res.text());
}
