/**
 * Telemetry continuous-aggregate API client + SWR hooks (NEURA-652).
 *
 * Wraps the five `/api/telemetry/agg/*` endpoints (NEURA-649) plus the
 * `/parallelism` and `/transitions*` endpoints (NEURA-651). All requests
 * route through the Next.js server-side proxy at `/api/proxy/*`, which
 * signs the per-user identity into FastAPI via HMAC.
 *
 * ## Why two separate hooks per "kind"
 *
 * The backend returns a uniform envelope (`AggResponse`) with an
 * open-ended `dimensions: Record<string, unknown>` / `metrics:
 * Record<string, number>` per row. Each CAGG carries a different set
 * of dimension + metric columns, so we expose strongly-typed wrappers
 * (`useTelemetryAggTools`, `useTelemetryAggSkills`, …) that the
 * composer + chart code consume directly — the type signature
 * documents which columns to expect.
 *
 * Aggregation column reference (matches `agg_rollup` in
 * `src/neura/db/repositories/telemetry_agg_repo.py`):
 *
 * | kind     | dimensions                                      | metrics                                                              |
 * |----------|------------------------------------------------|----------------------------------------------------------------------|
 * | sessions | `{ user_id?, repo_name? }`                     | `{ sessions, distinct_users }`                                       |
 * | tools    | `{ user_id?, repo_name?, tool_name_canonical }`| `{ tool_calls, tool_errors }`                                        |
 * | skills   | `{ user_id?, repo_name?, skill_name, skill_source }`| `{ invocations }`                                                |
 * | tokens   | `{ user_id?, repo_name?, gen_ai_request_model }`| `{ input_tokens, output_tokens, cache_read_tokens, cache_create_tokens }` |
 * | failures | `{ user_id?, repo_name? }`                     | `{ hook_blocks, tool_denials, interruptions, tool_errors }`          |
 *
 * Cache strategy: SWR keys are the proxy URL with query string. We use
 * a 60s refresh for the latest day and disable focus revalidation —
 * the data is bucketed and changes slowly enough that focus thrash is
 * not worth it. Charts subscribe directly; the loading / error state
 * is propagated up by SWR's standard shape.
 */

import useSWR, { type SWRResponse } from "swr";

import { fetcherWithRetry } from "./fetcher-with-retry";

// ---------------------------------------------------------------------------
// Shared shapes mirroring `schemas/telemetry_agg.py`
// ---------------------------------------------------------------------------

/** Bucket grain the rollup is computed at. */
export type BucketGrain = "hour" | "day" | "week";

/** Pivot dimension; some are only valid for some kinds. */
export type GroupByKey = "user" | "repo" | "tool" | "skill" | "model" | "none";

/**
 * Open-ended envelope row. Each CAGG decorates `dimensions` and
 * `metrics` with kind-specific columns — the row-level type aliases
 * below narrow these for the chart code.
 */
export interface AggBucketRow<
  D extends Record<string, unknown> = Record<string, unknown>,
  M extends Record<string, number> = Record<string, number>,
> {
  /** ISO-8601 timestamp at the start of the bucket. */
  bucket: string;
  dimensions: D;
  metrics: M;
}

/**
 * Envelope returned by every `/api/telemetry/agg/*` endpoint. The
 * `from` / `to` are the resolved window the server queried (may
 * differ from the caller's hints if either was omitted).
 */
export interface AggResponse<
  D extends Record<string, unknown> = Record<string, unknown>,
  M extends Record<string, number> = Record<string, number>,
> {
  rows: AggBucketRow<D, M>[];
  bucket: BucketGrain;
  from: string;
  to: string;
  total_buckets: number;
  total_dimensions: number;
}

/** Shared query parameter shape. */
export interface AggParams {
  bucket?: BucketGrain;
  from?: string;
  to?: string;
  user_id?: string;
  repo_name?: string;
  group_by?: GroupByKey;
  limit?: number;
}

// ---------------------------------------------------------------------------
// Per-kind dimension / metric typings
// ---------------------------------------------------------------------------

// NOTE on the `& Record<string, unknown>` intersections below: the
// envelope row type `AggBucketRow<D, M>` constrains `D` to
// `Record<string, unknown>`. A plain interface with optional named
// fields doesn't satisfy that constraint (TS rejects it because a
// future caller could add an unknown key). The intersection retains
// the documented shape *and* the open-ended index signature.
export type SessionsDimensions = {
  user_id?: string;
  repo_name?: string;
} & Record<string, unknown>;
export type SessionsMetrics = {
  sessions: number;
  distinct_users: number;
} & Record<string, number>;
export type SessionsRow = AggBucketRow<SessionsDimensions, SessionsMetrics>;

export type ToolsDimensions = {
  user_id?: string;
  repo_name?: string;
  tool_name_canonical?: string;
} & Record<string, unknown>;
export type ToolsMetrics = {
  tool_calls: number;
  tool_errors: number;
} & Record<string, number>;
export type ToolsRow = AggBucketRow<ToolsDimensions, ToolsMetrics>;

export type SkillsDimensions = {
  user_id?: string;
  repo_name?: string;
  skill_name?: string;
  skill_source?: string;
} & Record<string, unknown>;
export type SkillsMetrics = {
  invocations: number;
} & Record<string, number>;
export type SkillsRow = AggBucketRow<SkillsDimensions, SkillsMetrics>;

export type TokensDimensions = {
  user_id?: string;
  repo_name?: string;
  gen_ai_request_model?: string;
} & Record<string, unknown>;
export type TokensMetrics = {
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  cache_create_tokens: number;
} & Record<string, number>;
export type TokensRow = AggBucketRow<TokensDimensions, TokensMetrics>;

export type FailuresDimensions = {
  user_id?: string;
  repo_name?: string;
} & Record<string, unknown>;
export type FailuresMetrics = {
  hook_blocks: number;
  tool_denials: number;
  interruptions: number;
  tool_errors: number;
} & Record<string, number>;
export type FailuresRow = AggBucketRow<FailuresDimensions, FailuresMetrics>;

// ---------------------------------------------------------------------------
// Parallelism + transitions shapes (NEURA-651)
// ---------------------------------------------------------------------------

export interface ParallelismRow {
  user_id: string;
  /** ISO date `YYYY-MM-DD` */
  day: string;
  peak_concurrent_sessions: number;
  total_overlap_minutes: number;
  longest_overlap_minutes: number;
  sessions_with_overlap: number;
  sessions_total: number;
  computed_at: string;
}

export interface ParallelismResponse {
  rows: ParallelismRow[];
}

export type TransitionNodeType = "tool" | "skill" | "event_type";

export interface TransitionRow {
  session_id: string;
  from_event_id: string;
  to_event_id: string;
  from_node_type: TransitionNodeType;
  from_node: string;
  to_node_type: TransitionNodeType;
  to_node: string;
  gap_seconds: number;
  is_identical_repeat: boolean;
  occurred_at: string;
}

export interface TransitionResponse {
  rows: TransitionRow[];
}

export interface AggregatedTransitionRow {
  from_node: string;
  to_node: string;
  count: number;
  mean_gap_seconds: number;
  identical_repeat_count: number;
}

export interface AggregatedTransitionResponse {
  rows: AggregatedTransitionRow[];
}

// ---------------------------------------------------------------------------
// Fetcher
// ---------------------------------------------------------------------------

/**
 * Lightweight error class so callers can branch on 401/404/503 in the
 * UI (most importantly: 503 surfaces the "telemetry not wired in this
 * environment" state without crashing the page).
 */
export class TelemetryAggApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
    this.name = "TelemetryAggApiError";
  }
}

/**
 * Backwards-compatible alias. The hooks below pass `fetcherWithRetry`
 * directly with the agg-specific error factory; this thin wrapper keeps
 * the export available for any external import that still references
 * `fetcher` directly.
 */
async function fetcher<T>(path: string): Promise<T> {
  return fetcherWithRetry<T, TelemetryAggApiError>(
    path,
    (status, body) => new TelemetryAggApiError(status, body),
  );
}

// ---------------------------------------------------------------------------
// Shared URL builder
// ---------------------------------------------------------------------------

/**
 * Serialize `AggParams` into a deterministic query string. The order
 * matters for SWR cache hits — `URLSearchParams` preserves insertion
 * order, so we always emit the same keys in the same order.
 */
function buildAggUrl(kind: string, params: AggParams): string {
  const qs = new URLSearchParams();
  if (params.bucket) qs.set("bucket", params.bucket);
  if (params.from) qs.set("from", params.from);
  if (params.to) qs.set("to", params.to);
  if (params.user_id) qs.set("user_id", params.user_id);
  if (params.repo_name) qs.set("repo_name", params.repo_name);
  if (params.group_by) qs.set("group_by", params.group_by);
  if (params.limit) qs.set("limit", String(params.limit));
  const q = qs.toString();
  return q
    ? `/api/proxy/telemetry/agg/${kind}?${q}`
    : `/api/proxy/telemetry/agg/${kind}`;
}

// Standard SWR options for the agg endpoints. 60s refresh keeps the
// "last 24h" dashboards live without saturating the backend; longer
// windows still pick up updates on tab focus when explicitly opted in.
// `dedupingInterval: 8000` (NEURA-654) collapses the 20-30 req/5s burst
// that happens when the composer flips between presets — each hook
// remounts with a fresh URL but SWR dedupes the in-flight request
// against the cache for 8s, taking the burst from ~25 to ~5 round-trips.
const AGG_SWR_OPTS = {
  revalidateOnFocus: false,
  refreshInterval: 60_000,
  dedupingInterval: 8_000,
} as const;

// ---------------------------------------------------------------------------
// SWR hooks — one per kind
// ---------------------------------------------------------------------------

export function useTelemetryAggSessions(
  params: AggParams = {},
): SWRResponse<AggResponse<SessionsDimensions, SessionsMetrics>, TelemetryAggApiError> {
  const path = buildAggUrl("sessions", params);
  return useSWR<AggResponse<SessionsDimensions, SessionsMetrics>, TelemetryAggApiError>(
    path,
    fetcher,
    AGG_SWR_OPTS,
  );
}

export function useTelemetryAggTools(
  params: AggParams = {},
): SWRResponse<AggResponse<ToolsDimensions, ToolsMetrics>, TelemetryAggApiError> {
  const path = buildAggUrl("tools", params);
  return useSWR<AggResponse<ToolsDimensions, ToolsMetrics>, TelemetryAggApiError>(
    path,
    fetcher,
    AGG_SWR_OPTS,
  );
}

export function useTelemetryAggSkills(
  params: AggParams = {},
): SWRResponse<AggResponse<SkillsDimensions, SkillsMetrics>, TelemetryAggApiError> {
  const path = buildAggUrl("skills", params);
  return useSWR<AggResponse<SkillsDimensions, SkillsMetrics>, TelemetryAggApiError>(
    path,
    fetcher,
    AGG_SWR_OPTS,
  );
}

export function useTelemetryAggTokens(
  params: AggParams = {},
): SWRResponse<AggResponse<TokensDimensions, TokensMetrics>, TelemetryAggApiError> {
  const path = buildAggUrl("tokens", params);
  return useSWR<AggResponse<TokensDimensions, TokensMetrics>, TelemetryAggApiError>(
    path,
    fetcher,
    AGG_SWR_OPTS,
  );
}

export function useTelemetryAggFailures(
  params: AggParams = {},
): SWRResponse<AggResponse<FailuresDimensions, FailuresMetrics>, TelemetryAggApiError> {
  const path = buildAggUrl("failures", params);
  return useSWR<AggResponse<FailuresDimensions, FailuresMetrics>, TelemetryAggApiError>(
    path,
    fetcher,
    AGG_SWR_OPTS,
  );
}

// ---------------------------------------------------------------------------
// Parallelism + transitions
// ---------------------------------------------------------------------------

export interface ParallelismParams {
  user_id?: string;
  from?: string;
  to?: string;
  limit?: number;
}

export function useTelemetryParallelism(
  params: ParallelismParams = {},
): SWRResponse<ParallelismResponse, TelemetryAggApiError> {
  const qs = new URLSearchParams();
  if (params.user_id) qs.set("user_id", params.user_id);
  if (params.from) qs.set("from", params.from);
  if (params.to) qs.set("to", params.to);
  if (params.limit) qs.set("limit", String(params.limit));
  const q = qs.toString();
  const path = q
    ? `/api/proxy/telemetry/parallelism?${q}`
    : `/api/proxy/telemetry/parallelism`;
  return useSWR<ParallelismResponse, TelemetryAggApiError>(path, fetcher, AGG_SWR_OPTS);
}

/**
 * Per-session transition graph (used by the Gantt on session detail).
 * Passes null to SWR when `sessionId` is falsy so the hook short-circuits.
 */
export function useTelemetryTransitions(
  sessionId: string | null | undefined,
): SWRResponse<TransitionResponse, TelemetryAggApiError> {
  const path = sessionId
    ? `/api/proxy/telemetry/transitions?session_id=${encodeURIComponent(sessionId)}`
    : null;
  return useSWR<TransitionResponse, TelemetryAggApiError>(path, fetcher, AGG_SWR_OPTS);
}

/**
 * Org-wide Markov rollup (stretch — failures preset can ship without
 * it). Same query shape as the agg endpoints.
 */
export function useTelemetryTransitionsAggregated(
  params: ParallelismParams = {},
): SWRResponse<AggregatedTransitionResponse, TelemetryAggApiError> {
  const qs = new URLSearchParams();
  if (params.user_id) qs.set("user_id", params.user_id);
  if (params.from) qs.set("from", params.from);
  if (params.to) qs.set("to", params.to);
  if (params.limit) qs.set("limit", String(params.limit));
  const q = qs.toString();
  const path = q
    ? `/api/proxy/telemetry/transitions/aggregated?${q}`
    : `/api/proxy/telemetry/transitions/aggregated`;
  return useSWR<AggregatedTransitionResponse, TelemetryAggApiError>(
    path,
    fetcher,
    AGG_SWR_OPTS,
  );
}

// Re-export the URL builder for test code + the composer's share-link feature.
export { buildAggUrl };

// ---------------------------------------------------------------------------
// Batch endpoint (NEURA-655)
// ---------------------------------------------------------------------------
//
// `POST /api/telemetry/agg/batch` lets a preset fan multiple sub-queries
// out in one round-trip. Cuts our worst-case preset (per-engineer
// coaching: sessions + tools + org-tools + parallelism = 4 hooks) down
// to a single SWR cache entry and one network call.
//
// The per-primitive hooks above stay alive on purpose — the composer's
// live-query path mutates the query rapidly with each composer edit
// and batching there would add latency (every keystroke = a refetch
// of the *whole* batch). Presets are the right place to batch: their
// queries change together when the window or filter changes, which is
// exactly the round-trip the batch saves.

/** Primitive supported by the batch endpoint. */
export type BatchPrimitive =
  | "sessions"
  | "tools"
  | "skills"
  | "tokens"
  | "failures"
  | "parallelism"
  | "transitions"
  | "transitions_aggregated";

/** Sub-query in a batch request. */
export interface BatchAggQuery {
  primitive: BatchPrimitive;
  // Loose shape — the backend revalidates against the matching
  // per-primitive schema. Strongly typing this would require N
  // discriminated arms for marginal ergonomic gain in the presets.
  params: Record<string, unknown>;
}

/** Per-item failure on a sub-query. */
export interface BatchAggError {
  code: string;
  message: string;
}

/** One slot of the batch response. Exactly one of response/error is set. */
export interface BatchAggResponseItem<T = unknown> {
  primitive: BatchPrimitive;
  response: T | null;
  error: BatchAggError | null;
}

/** Full batch response. ``responses[i]`` pairs to ``queries[i]``. */
export interface BatchAggResponse {
  responses: BatchAggResponseItem[];
}

/**
 * Stable serialization of a queries list into an SWR cache key.
 *
 * The order of keys *inside* each `params` object matters here —
 * `JSON.stringify` is insertion-order-stable, so two equivalent
 * objects with different key orders would mint different cache
 * keys. We sort each `params`'s keys before stringifying to keep
 * the hash insertion-order-independent. Without this, callers
 * that build params via different code paths (literal object vs
 * spread) would never hit the same cache entry.
 */
function batchCacheKey(queries: BatchAggQuery[]): string {
  const norm = queries.map((q) => ({
    primitive: q.primitive,
    params: Object.fromEntries(
      Object.entries(q.params)
        // Drop undefined values so `{ foo: undefined }` and `{}` hash to
        // the same key — the backend treats them identically anyway.
        .filter(([, v]) => v !== undefined)
        .sort(([a], [b]) => a.localeCompare(b)),
    ),
  }));
  return `/api/proxy/telemetry/agg/batch::${JSON.stringify(norm)}`;
}

async function batchFetcher(key: string): Promise<BatchAggResponse> {
  // The cache key embeds the body; we re-derive the body from the key
  // suffix so SWR's single-arg fetcher contract holds.
  const sep = "::";
  const idx = key.indexOf(sep);
  if (idx < 0) {
    throw new TelemetryAggApiError(500, "Malformed batch cache key");
  }
  const queries = JSON.parse(key.slice(idx + sep.length)) as Array<{
    primitive: BatchPrimitive;
    params: Record<string, unknown>;
  }>;
  const res = await fetch("/api/proxy/telemetry/agg/batch", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ queries }),
  });
  if (!res.ok) {
    const body = await res.text().catch(() => "");
    throw new TelemetryAggApiError(res.status, body || `API error ${res.status}`);
  }
  return res.json() as Promise<BatchAggResponse>;
}

/**
 * Hook for `POST /api/telemetry/agg/batch`. The query list is hashed
 * (insertion-order-independent) into the SWR cache key, so two
 * equivalent batch calls from different presets / re-renders share
 * one cache entry.
 *
 * Pass an empty list to disable the hook (mirrors `useTelemetryTransitions`'s
 * null short-circuit).
 */
export function useTelemetryAggBatch(
  queries: BatchAggQuery[],
): SWRResponse<BatchAggResponse, TelemetryAggApiError> {
  const key = queries.length > 0 ? batchCacheKey(queries) : null;
  return useSWR<BatchAggResponse, TelemetryAggApiError>(
    key,
    batchFetcher,
    AGG_SWR_OPTS,
  );
}

/**
 * Type-narrowed helper for ergonomic per-query extraction in presets.
 * Returns `null` when the slot errored, the index is out of range, or
 * the response hasn't arrived yet — callers handle nulls the same way
 * SWR's `data` returns `undefined` before the first fetch.
 */
export function selectFromBatch<T>(
  response: BatchAggResponse | undefined,
  index: number,
): T | null {
  if (!response) return null;
  const item = response.responses[index];
  if (!item || item.error || item.response === null) return null;
  return item.response as T;
}

// Exported for test coverage of the cache-key stability contract.
export { batchCacheKey };
