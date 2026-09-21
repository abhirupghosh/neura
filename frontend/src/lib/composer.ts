/**
 * Composer state model + URL (de)serialization for `/transcripts/analytics`
 * (NEURA-652 Phase 6).
 *
 * The analytics surface is built around a single `ComposerState` shape
 * — primitive (which aggregate the preset fetches), dimension
 * (group_by), time window, bucket grain, and a small filter row.
 *
 * Every field here is one the backend actually receives. There is
 * deliberately no `viz` ("which chart") field: each preset owns its
 * own chart, so a viz selector would have been a control that changed
 * the URL and nothing else. Same for a second pivot dimension — no
 * consumer reads one.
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
 *   - URL keys are short. `primitive=p&dim=d&window=w&bucket=b`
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
  /**
   * Which aggregate the active preset fetches. Preset-owned — the
   * composer surfaces it read-only — but it still constrains the
   * dimension option list, so it lives in the tuple and the URL.
   */
  primitive: Primitive;
  dimension: Dimension;
  window: Window;
  bucket: Bucket;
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

export const PRESET_LABELS: Record<PresetKey, string> = {
  "tool-skill-roadmap": "Tool/Skill investment",
  "team-productivity": "Team productivity",
  "failure-mining": "Failure mining",
  "per-engineer-coaching": "Per-engineer coaching",
};

/**
 * The label to actually render, given what the caller may read.
 *
 * `Team productivity` is the only preset name that makes a claim about
 * the data's scope, and for a non-admin that claim is false: the
 * queries behind it are `scope=self`, so the chart is one engineer's
 * activity under a team heading. Every other preset name describes the
 * *metric* (failures, tool mix), which is true at either scope.
 *
 * Kept next to `PRESET_LABELS` rather than folded into it because the
 * raw map is still the canonical key → name table (saved views, tests,
 * anything that needs a name without a role in hand).
 */
export function presetLabel(key: PresetKey, canReadOrg: boolean): string {
  if (key === "team-productivity" && !canReadOrg) return "My activity";
  return PRESET_LABELS[key];
}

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
    filters: {},
  },
  "team-productivity": {
    primitive: "sessions",
    dimension: "time",
    window: "7d",
    bucket: "day",
    filters: {},
  },
  "failure-mining": {
    primitive: "failures",
    dimension: "time",
    window: "24h",
    bucket: "hour",
    filters: { error: true },
  },
  "per-engineer-coaching": {
    primitive: "sessions",
    dimension: "user",
    window: "30d",
    bucket: "day",
    filters: {},
  },
};

/** What loads when the user hits `/transcripts/analytics` cold. */
export const DEFAULT_PRESET: PresetKey = "team-productivity";

/**
 * Per-primitive valid dimension set. Mirrors the `group_by` rules the
 * `/agg/*` handlers enforce via `kind_supports_group_by` — asking for
 * a dimension outside this set is a 422 (`unsupported`, per slot, on
 * the batch path).
 *
 * Lives here rather than in `composer.tsx` because `deserializeFromUrl`
 * needs it too: a hand-edited or stale link can name a dimension the
 * active preset's primitive cannot group by, and the composer's
 * dropdown is not the only way state arrives.
 */
export const VALID_DIMENSIONS: Record<Primitive, Dimension[]> = {
  sessions: ["none", "time", "user", "repo"],
  tool_calls: ["none", "time", "tool_canonical", "user", "repo"],
  skill_invocations: ["none", "time", "skill_name", "user", "repo"],
  tokens: ["none", "time", "model", "user", "repo"],
  failures: ["none", "time", "user", "repo", "error_kind"],
  parallelism: ["none", "user"],
};

/**
 * Presets whose queries hardcode their `group_by`, so the Dimension
 * control cannot change anything they issue.
 *
 * Per-engineer coaching is intrinsically per-user (the P50 ghost needs
 * a per-user breakdown) and its tools slot is intrinsically per-tool,
 * so both are pinned in the component. Leaving the dropdown live there
 * gave the user a control that rewrote the URL and produced
 * byte-identical queries and charts — the same class of dead control
 * the `viz` / `dim2` removal was about. The composer renders it as a
 * read-only statement instead, the way it already does `primitive`.
 */
export const PRESETS_WITH_FIXED_DIMENSION: ReadonlySet<PresetKey> = new Set([
  "per-engineer-coaching",
]);

// ---------------------------------------------------------------------------
// URL (de)serialization
// ---------------------------------------------------------------------------

const URL_KEYS = {
  preset: "preset",
  primitive: "primitive",
  dimension: "dim",
  window: "window",
  bucket: "bucket",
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
 * (primitive × dimension × window × bucket) tuple.
 */
export function serializeToUrl(
  state: ComposerState,
  presetKey?: PresetKey,
): URLSearchParams {
  const qs = new URLSearchParams();
  if (presetKey) qs.set(URL_KEYS.preset, presetKey);
  qs.set(URL_KEYS.primitive, state.primitive);
  qs.set(URL_KEYS.dimension, state.dimension);
  qs.set(URL_KEYS.window, state.window);
  qs.set(URL_KEYS.bucket, state.bucket);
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
 *
 * Only the named `URL_KEYS` are read, so params retired from the
 * contract (`viz`, `dim2` — shipped in NEURA-652, removed once it was
 * clear nothing consumed them) are silently ignored: an old shared
 * link still opens, it just drops the dead keys on the next write.
 *
 * Two values are *derived* rather than trusted, because the URL can
 * name a combination that cannot be rendered:
 *
 * - `primitive` follows the named preset. The preset chooses the
 *   component, and the component chooses the aggregate; the composer
 *   surfaces `primitive` read-only for exactly that reason. Honouring
 *   an independent `?primitive=` let `?preset=failure-mining&
 *   primitive=tokens` render the failures preset while the composer
 *   advertised "Tokens" and offered token dimensions — with no control
 *   on screen able to repair the mismatch. The URL value is only
 *   consulted when no valid preset was named (a saved view).
 * - `dimension` is clamped to that primitive's `VALID_DIMENSIONS`. The
 *   same stale link could otherwise seed a `group_by` the CAGG does
 *   not support, which is a 422 the user cannot clear from the UI.
 */
export function deserializeFromUrl(params: URLSearchParams): {
  state: ComposerState;
  presetKey: PresetKey | undefined;
} {
  const presetKey = params.get(URL_KEYS.preset) as PresetKey | null;
  const knownPreset = presetKey && presetKey in presetTemplates ? presetKey : null;
  const base = knownPreset
    ? presetTemplates[knownPreset]
    : presetTemplates[DEFAULT_PRESET];

  // A named preset owns its primitive; without one (a saved view) the
  // URL is the only source there is.
  const primitive = knownPreset
    ? base.primitive
    : ((params.get(URL_KEYS.primitive) as Primitive | null) ?? base.primitive);
  const requestedDimension =
    (params.get(URL_KEYS.dimension) as Dimension | null) ?? base.dimension;
  const valid = VALID_DIMENSIONS[primitive] ?? [];
  const dimension = valid.includes(requestedDimension)
    ? requestedDimension
    : base.dimension;
  const window =
    (params.get(URL_KEYS.window) as Window | null) ?? base.window;
  const bucket =
    (params.get(URL_KEYS.bucket) as Bucket | null) ?? base.bucket;

  const filters: ComposerFilters = {
    repo: params.get(URL_KEYS.filterRepo) || undefined,
    user: params.get(URL_KEYS.filterUser) || undefined,
    error: params.get(URL_KEYS.filterError) === "1" || undefined,
  };

  return {
    state: {
      primitive,
      dimension,
      window,
      bucket,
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
