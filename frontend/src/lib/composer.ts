/**
 * Composer state model + URL (de)serialization for `/transcripts/analytics`
 * (NEURA-652 Phase 6).
 *
 * The analytics surface is built around a single `ComposerState` shape
 * — primitive (what aggregate to fetch), dimension(s) (group_by), time
 * window, bucket grain, viz (which chart), and a small filter row.
 *
 * The whole state round-trips through the URL so every view is a
 * shareable link. The four locked v1 presets are defined here as
 * `presetTemplates` and act as both the entry points in the left rail
 * and the templates the user forks via "Save preset".
 *
 * Design notes that informed the contract:
 *
 *   - Tuple semantics. `ComposerState` is comparable by structural
 *     equality (no nested refs). That keeps preset matching cheap in
 *     the rail.
 *   - URL keys are short. `primitive=p&dim=d&window=w&bucket=b&viz=v`
 *     so a shared link fits in a Slack DM without truncation.
 *   - Windows are relative strings (`24h`, `7d`, `30d`), not absolute
 *     `from`/`to` pairs. A shared link sent yesterday should still
 *     mean "the last 7 days from when the recipient opens it" — not a
 *     frozen window. Absolute `from`/`to` are reserved for the
 *     drill-down state.
 */

// ---------------------------------------------------------------------------
// Primitives + enums
// ---------------------------------------------------------------------------

/**
 * Which `/agg/*` endpoint feeds the composer. The user-facing label
 * for each is in `PRIMITIVE_LABELS` below.
 */
export type Primitive =
  | "sessions"
  | "tool_calls"
  | "skill_invocations"
  | "tokens"
  | "failures"
  | "parallelism";

/**
 * Pivot dimension — which CAGG column the rollup groups by. Some are
 * only valid for some primitives; the composer disables invalid
 * combinations at render time.
 */
export type Dimension =
  | "none"
  | "time"
  | "tool_canonical"
  | "skill_name"
  | "model"
  | "user"
  | "repo"
  | "error_kind";

/**
 * Relative time windows. Avoids the leap-DST headaches of "last X
 * days computed at composer-mount-time" — we resolve `now - window`
 * fresh on every fetch.
 */
export type Window = "24h" | "7d" | "30d" | "90d";

/** Output bucket grain — pass-through to the CAGG handler. */
export type Bucket = "hour" | "day" | "week";

/**
 * Visualisation choice. `stacked-bar` is the default for most
 * (primitive × time × group_by) combinations.
 */
export type Viz =
  | "stacked-bar"
  | "line"
  | "area"
  | "heatmap"
  | "gantt"
  | "table";

export interface ComposerFilters {
  /** Filter to one repo (matches `repo_name` on the agg row). */
  repo?: string;
  /** Filter to one user (matches `user_id`). Empty = "anyone". */
  user?: string;
  /**
   * Failure-mining toggle. When `true`, the composer hides successful
   * rows and shows only the failure metrics.
   */
  error?: boolean;
}

export interface ComposerState {
  primitive: Primitive;
  dimension: Dimension;
  /** Optional second pivot — used only by the heatmap viz today. */
  secondary_dimension?: Dimension;
  window: Window;
  bucket: Bucket;
  viz: Viz;
  filters: ComposerFilters;
}

export type PresetKey =
  | "tool-skill-roadmap"
  | "team-productivity"
  | "failure-mining"
  | "per-engineer-coaching";

// ---------------------------------------------------------------------------
// User-facing copy (kept colocated so the composer renders consistent
// labels across the dropdowns, the rail, and the saved-views list)
// ---------------------------------------------------------------------------

export const PRIMITIVE_LABELS: Record<Primitive, string> = {
  sessions: "Sessions",
  tool_calls: "Tool calls",
  skill_invocations: "Skill invocations",
  tokens: "Tokens",
  failures: "Failures",
  parallelism: "Parallelism",
};

export const DIMENSION_LABELS: Record<Dimension, string> = {
  none: "None (totals)",
  time: "Time",
  tool_canonical: "Tool",
  skill_name: "Skill",
  model: "Model",
  user: "User",
  repo: "Repo",
  error_kind: "Error kind",
};

export const WINDOW_LABELS: Record<Window, string> = {
  "24h": "Last 24 hours",
  "7d": "Last 7 days",
  "30d": "Last 30 days",
  "90d": "Last 90 days",
};

export const BUCKET_LABELS: Record<Bucket, string> = {
  hour: "Hour",
  day: "Day",
  week: "Week",
};

export const VIZ_LABELS: Record<Viz, string> = {
  "stacked-bar": "Stacked bar",
  line: "Line",
  area: "Area",
  heatmap: "Heatmap",
  gantt: "Gantt",
  table: "Table",
};

export const PRESET_LABELS: Record<PresetKey, string> = {
  "tool-skill-roadmap": "Tool/Skill investment",
  "team-productivity": "Team productivity",
  "failure-mining": "Failure mining",
  "per-engineer-coaching": "Per-engineer coaching",
};

// ---------------------------------------------------------------------------
// The 4 locked v1 presets
// ---------------------------------------------------------------------------

/**
 * Phase 5.5 sign-off defaults: Team productivity is the landing
 * preset; 7-day window default; Failure mining is the only preset
 * that defaults to 24h.
 */
export const presetTemplates: Record<PresetKey, ComposerState> = {
  "tool-skill-roadmap": {
    primitive: "tool_calls",
    dimension: "tool_canonical",
    window: "30d",
    bucket: "day",
    viz: "stacked-bar",
    filters: {},
  },
  "team-productivity": {
    primitive: "sessions",
    dimension: "time",
    window: "7d",
    bucket: "day",
    viz: "line",
    filters: {},
  },
  "failure-mining": {
    primitive: "failures",
    dimension: "time",
    window: "24h",
    bucket: "hour",
    viz: "stacked-bar",
    filters: { error: true },
  },
  "per-engineer-coaching": {
    primitive: "sessions",
    dimension: "user",
    window: "30d",
    bucket: "day",
    viz: "line",
    filters: {},
  },
};

/** What loads when the user hits `/transcripts/analytics` cold. */
export const DEFAULT_PRESET: PresetKey = "team-productivity";

// ---------------------------------------------------------------------------
// URL (de)serialization
// ---------------------------------------------------------------------------

const URL_KEYS = {
  preset: "preset",
  primitive: "primitive",
  dimension: "dim",
  secondary: "dim2",
  window: "window",
  bucket: "bucket",
  viz: "viz",
  filterRepo: "repo",
  filterUser: "user_id",
  filterError: "err",
} as const;

/**
 * Encode a `ComposerState` as URL search params. Omits keys equal to
 * the preset's default value so a shared link stays terse, but only
 * when a `preset` was named.
 *
 * Callers typically wire this into `router.replace()` on Composer
 * change events, so the browser back-button restores the previous
 * (primitive × dimension × window × bucket × viz) tuple.
 */
export function serializeToUrl(
  state: ComposerState,
  presetKey?: PresetKey,
): URLSearchParams {
  const qs = new URLSearchParams();
  if (presetKey) qs.set(URL_KEYS.preset, presetKey);
  qs.set(URL_KEYS.primitive, state.primitive);
  qs.set(URL_KEYS.dimension, state.dimension);
  if (state.secondary_dimension)
    qs.set(URL_KEYS.secondary, state.secondary_dimension);
  qs.set(URL_KEYS.window, state.window);
  qs.set(URL_KEYS.bucket, state.bucket);
  qs.set(URL_KEYS.viz, state.viz);
  if (state.filters.repo) qs.set(URL_KEYS.filterRepo, state.filters.repo);
  if (state.filters.user) qs.set(URL_KEYS.filterUser, state.filters.user);
  if (state.filters.error) qs.set(URL_KEYS.filterError, "1");
  return qs;
}

/**
 * Decode a query string into `{state, presetKey}`. Falls back to the
 * `DEFAULT_PRESET` template when the params are missing or
 * inconsistent. Never throws — the analytics page should always
 * render *something*, even from a half-typed URL.
 */
export function deserializeFromUrl(params: URLSearchParams): {
  state: ComposerState;
  presetKey: PresetKey | undefined;
} {
  const presetKey = params.get(URL_KEYS.preset) as PresetKey | null;
  const base =
    presetKey && presetKey in presetTemplates
      ? presetTemplates[presetKey]
      : presetTemplates[DEFAULT_PRESET];

  const primitive =
    (params.get(URL_KEYS.primitive) as Primitive | null) ?? base.primitive;
  const dimension =
    (params.get(URL_KEYS.dimension) as Dimension | null) ?? base.dimension;
  const secondary_dimension =
    (params.get(URL_KEYS.secondary) as Dimension | null) ?? base.secondary_dimension;
  const window =
    (params.get(URL_KEYS.window) as Window | null) ?? base.window;
  const bucket =
    (params.get(URL_KEYS.bucket) as Bucket | null) ?? base.bucket;
  const viz = (params.get(URL_KEYS.viz) as Viz | null) ?? base.viz;

  const filters: ComposerFilters = {
    repo: params.get(URL_KEYS.filterRepo) || undefined,
    user: params.get(URL_KEYS.filterUser) || undefined,
    error: params.get(URL_KEYS.filterError) === "1" || undefined,
  };

  return {
    state: {
      primitive,
      dimension,
      secondary_dimension: secondary_dimension ?? undefined,
      window,
      bucket,
      viz,
      filters,
    },
    presetKey: presetKey ?? undefined,
  };
}

// ---------------------------------------------------------------------------
// Time window resolution
// ---------------------------------------------------------------------------

const WINDOW_MS: Record<Window, number> = {
  "24h": 24 * 60 * 60 * 1000,
  "7d": 7 * 24 * 60 * 60 * 1000,
  "30d": 30 * 24 * 60 * 60 * 1000,
  "90d": 90 * 24 * 60 * 60 * 1000,
};

/**
 * Resolve a relative `Window` into concrete `{from, to}` ISO strings.
 * Always anchored to `new Date()` at call time so a shared link keeps
 * meaning "the last 7 days from when you opened it".
 *
 * Both timestamps are rounded down to the nearest minute. The
 * downstream CAGGs are hourly buckets — sub-minute precision adds no
 * analytical value, but it does cause the SWR cache key to drift on
 * every render (ms-precision `now()`), which fires a fresh
 * `/api/telemetry/agg/batch` request per render and overwhelms the
 * rate limiter (root cause of the 429 storm reported post-NEURA-655).
 *
 * The `now` arg exists for tests that want to freeze the clock.
 */
export function resolveWindow(
  window: Window,
  now: Date = new Date(),
): { from: string; to: string } {
  const MINUTE_MS = 60_000;
  const anchor = Math.floor(now.getTime() / MINUTE_MS) * MINUTE_MS;
  const to = new Date(anchor).toISOString();
  const from = new Date(anchor - WINDOW_MS[window]).toISOString();
  return { from, to };
}

// ---------------------------------------------------------------------------
// Composer → AggParams projection
// ---------------------------------------------------------------------------

/**
 * Backend's `group_by` literal — narrowed to the exact six values the
 * `/api/telemetry/agg/*` route handlers accept (mirrors the
 * `GroupByKey` Literal in `schemas/telemetry_agg.py`). Exported so
 * preset call-sites don't need `as never` to satisfy
 * `AggParams.group_by`.
 */
export type BackendGroupBy = "user" | "repo" | "tool" | "skill" | "model" | "none";

/**
 * Translate a `Dimension` into the backend's `group_by` literal. The
 * `time` dimension is special: it's the implicit grouping every CAGG
 * provides via `bucket`, so we pass `undefined` to avoid
 * double-grouping. `error_kind` is a metric column on the failures
 * CAGG, not a pivot — also `undefined`.
 *
 * The return type is the narrowed `BackendGroupBy | undefined` (not
 * `string | undefined`) so AggParams.group_by stays type-safe at the
 * call site without casts.
 */
export function dimensionToGroupBy(
  dim: Dimension,
): BackendGroupBy | undefined {
  switch (dim) {
    case "tool_canonical":
      return "tool";
    case "skill_name":
      return "skill";
    case "model":
      return "model";
    case "user":
      return "user";
    case "repo":
      return "repo";
    case "none":
      return "none";
    case "time":
    case "error_kind":
      return undefined;
  }
}
