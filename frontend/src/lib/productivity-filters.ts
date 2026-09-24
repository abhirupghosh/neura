/**
 * URL state for `/productivity/*` (project 032).
 *
 * Every filter lives in the query string so any view is a shareable link:
 *
 *   ?u=<id,id|all>&range=7d|30d|90d|custom&from=YYYY-MM-DD&to=YYYY-MM-DD
 *    &grain=hour|day|week&tz=<IANA>&repo=<r>&tool=<t>
 *
 * plus the Trends chart-builder keys:
 *
 *   &m=<metric,metric>&chart=line|area|bar&roll=0|3|7&org=1
 *
 * Parsing clamps every value to its allowed set; unknown values fall back
 * to defaults rather than reaching the API.
 */

import type { ProductivityGrain, ProductivityWindow, UserScope } from "@/lib/api/productivity";

export type RangePreset = "7d" | "30d" | "90d" | "custom";
export type TrendsChartType = "line" | "area" | "bar";
export type RollingWindow = 0 | 3 | 7;

export const RANGE_PRESETS: readonly RangePreset[] = ["7d", "30d", "90d", "custom"];
export const RANGE_LABELS: Record<RangePreset, string> = {
  "7d": "7 days",
  "30d": "30 days",
  "90d": "90 days",
  custom: "Custom",
};
export const GRAINS: readonly ProductivityGrain[] = ["hour", "day", "week"];
export const GRAIN_LABELS: Record<ProductivityGrain, string> = {
  hour: "Hour",
  day: "Day",
  week: "Week",
};
export const CHART_TYPES: readonly TrendsChartType[] = ["line", "area", "bar"];
export const CHART_TYPE_LABELS: Record<TrendsChartType, string> = {
  line: "Line",
  area: "Area",
  bar: "Bar",
};
export const ROLLING_WINDOWS: readonly RollingWindow[] = [0, 3, 7];

/** Max metrics in one Trends view — each renders its own panel. */
export const MAX_TREND_METRICS = 6;

export interface ProductivityFilters {
  people: UserScope;
  range: RangePreset;
  /** `YYYY-MM-DD`, only meaningful when `range === "custom"`. */
  from?: string;
  to?: string;
  grain: ProductivityGrain;
  tz: string;
  repo?: string;
  tool?: string;
}

export interface TrendsState {
  metrics: string[];
  chart: TrendsChartType;
  rolling: RollingWindow;
  orgTotal: boolean;
}

export const DEFAULT_FILTERS: ProductivityFilters = {
  people: { kind: "self" },
  range: "30d",
  grain: "day",
  tz: "UTC",
};

export const DEFAULT_TRENDS: TrendsState = {
  metrics: ["human_prompts", "engaged_hours"],
  chart: "line",
  rolling: 0,
  orgTotal: false,
};

const DATE_RE = /^\d{4}-\d{2}-\d{2}$/;
// Conservative IANA shape: letters, digits, `/`, `_`, `-`, `+`.
const TZ_RE = /^[A-Za-z][A-Za-z0-9_+\-/]{0,63}$/;
const ID_RE = /^[A-Za-z0-9_.@:-]{1,128}$/;
const METRIC_RE = /^[a-z][a-z0-9_]{0,63}$/;

function pick<T extends string | number>(raw: string | null, allowed: readonly T[], fallback: T): T {
  if (raw === null) return fallback;
  const hit = allowed.find((a) => String(a) === raw);
  return hit ?? fallback;
}

function cleanText(raw: string | null): string | undefined {
  const v = raw?.trim();
  return v ? v.slice(0, 200) : undefined;
}

export function parsePeople(raw: string | null): UserScope {
  if (!raw) return { kind: "self" };
  if (raw === "all") return { kind: "all" };
  const ids = Array.from(
    new Set(
      raw
        .split(",")
        .map((s) => s.trim())
        .filter((s) => ID_RE.test(s)),
    ),
  );
  return ids.length ? { kind: "users", ids } : { kind: "self" };
}

export function serializePeople(scope: UserScope): string | undefined {
  if (scope.kind === "self") return undefined;
  if (scope.kind === "all") return "all";
  return scope.ids.length ? scope.ids.join(",") : undefined;
}

export function parseFilters(qs: URLSearchParams): ProductivityFilters {
  const range = pick(qs.get("range"), RANGE_PRESETS, DEFAULT_FILTERS.range);
  const from = qs.get("from");
  const to = qs.get("to");
  const tz = qs.get("tz");
  const custom = range === "custom";
  return {
    people: parsePeople(qs.get("u")),
    range,
    from: custom && from && DATE_RE.test(from) ? from : undefined,
    to: custom && to && DATE_RE.test(to) ? to : undefined,
    grain: pick(qs.get("grain"), GRAINS, DEFAULT_FILTERS.grain),
    tz: tz && TZ_RE.test(tz) ? tz : DEFAULT_FILTERS.tz,
    repo: cleanText(qs.get("repo")),
    tool: cleanText(qs.get("tool")),
  };
}

export function parseTrends(qs: URLSearchParams): TrendsState {
  const rawMetrics = qs.get("m");
  const metrics = rawMetrics
    ? Array.from(new Set(rawMetrics.split(",").filter((m) => METRIC_RE.test(m)))).slice(
        0,
        MAX_TREND_METRICS,
      )
    : DEFAULT_TRENDS.metrics;
  return {
    metrics: metrics.length ? metrics : DEFAULT_TRENDS.metrics,
    chart: pick(qs.get("chart"), CHART_TYPES, DEFAULT_TRENDS.chart),
    rolling: pick(qs.get("roll"), ROLLING_WINDOWS, 0),
    orgTotal: qs.get("org") === "1",
  };
}

/**
 * Write filters (and optionally trends) back to a query string. Defaults
 * are omitted so the canonical URL for the default view is bare.
 * Keys not owned here (anything else on `base`) are preserved.
 */
export function serializeFilters(
  filters: ProductivityFilters,
  trends?: TrendsState,
  base?: URLSearchParams,
): URLSearchParams {
  const qs = new URLSearchParams(base);
  for (const k of ["u", "range", "from", "to", "grain", "tz", "repo", "tool"]) qs.delete(k);
  const set = (k: string, v: string | undefined) => {
    if (v !== undefined && v !== "") qs.set(k, v);
  };
  set("u", serializePeople(filters.people));
  if (filters.range !== DEFAULT_FILTERS.range) set("range", filters.range);
  if (filters.range === "custom") {
    set("from", filters.from);
    set("to", filters.to);
  }
  if (filters.grain !== DEFAULT_FILTERS.grain) set("grain", filters.grain);
  if (filters.tz !== DEFAULT_FILTERS.tz) set("tz", filters.tz);
  set("repo", filters.repo);
  set("tool", filters.tool);
  if (trends) {
    for (const k of ["m", "chart", "roll", "org"]) qs.delete(k);
    set("m", trends.metrics.join(","));
    if (trends.chart !== DEFAULT_TRENDS.chart) set("chart", trends.chart);
    if (trends.rolling !== 0) set("roll", String(trends.rolling));
    if (trends.orgTotal) set("org", "1");
  }
  return qs;
}

const DAY_MS = 86_400_000;
const HOUR_MS = 3_600_000;

/**
 * Resolve the range to ISO-8601 UTC bounds.
 *
 * Presets anchor `from` on the current hour (floored) so the SWR key is
 * stable across renders within the hour, and omit `to` (server default:
 * now). Custom dates are whole UTC days, `to` inclusive (sent as the next
 * midnight). A missing custom end falls back to the server default.
 */
export function resolveWindow(filters: ProductivityFilters, now: Date = new Date()): ProductivityWindow {
  const tz = filters.tz;
  if (filters.range === "custom") {
    const from = filters.from ? `${filters.from}T00:00:00Z` : undefined;
    const to = filters.to
      ? new Date(Date.parse(`${filters.to}T00:00:00Z`) + DAY_MS).toISOString()
      : undefined;
    return { from, to, tz };
  }
  const days = filters.range === "7d" ? 7 : filters.range === "90d" ? 90 : 30;
  const hour = Math.floor(now.getTime() / HOUR_MS) * HOUR_MS;
  return { from: new Date(hour - days * DAY_MS).toISOString(), tz };
}

// ---------------------------------------------------------------------------
// Saved Trends views (localStorage)
// ---------------------------------------------------------------------------

export const SAVED_VIEWS_KEY = "neura:productivity:saved-views";
export const MAX_SAVED_VIEWS = 20;

export interface TrendsView {
  id: string;
  name: string;
  trends: TrendsState;
  /** Grain is part of the view; people and dates stay with the page. */
  grain: ProductivityGrain;
  createdAt?: string;
}

/** Shipped views. Metric keys are from the contract's `/metrics` catalogue. */
export const DEFAULT_VIEWS: readonly TrendsView[] = [
  {
    id: "default:effort",
    name: "Effort",
    grain: "day",
    trends: { ...DEFAULT_TRENDS, metrics: ["human_prompts", "engaged_hours"] },
  },
  {
    id: "default:leverage",
    name: "Leverage",
    grain: "week",
    trends: { ...DEFAULT_TRENDS, metrics: ["agent_hours_per_engaged_hour"], rolling: 0 },
  },
  {
    id: "default:prompt-depth",
    name: "Prompt depth",
    grain: "day",
    trends: { ...DEFAULT_TRENDS, metrics: ["avg_prompt_chars"], rolling: 7 },
  },
  {
    id: "default:output",
    name: "Output",
    grain: "week",
    trends: { ...DEFAULT_TRENDS, metrics: ["prs_merged"], chart: "bar" },
  },
  {
    id: "default:questions",
    name: "Agent questions",
    grain: "day",
    trends: { ...DEFAULT_TRENDS, metrics: ["agent_questions_asked", "agent_questions_answered"] },
  },
];

function isTrendsView(v: unknown): v is TrendsView {
  if (!v || typeof v !== "object") return false;
  const o = v as Record<string, unknown>;
  const t = o.trends as Record<string, unknown> | undefined;
  return (
    typeof o.id === "string" &&
    typeof o.name === "string" &&
    !!t &&
    Array.isArray(t.metrics) &&
    t.metrics.every((m) => typeof m === "string")
  );
}

export function loadSavedViews(storage: Pick<Storage, "getItem"> | undefined): TrendsView[] {
  if (!storage) return [];
  try {
    const raw = storage.getItem(SAVED_VIEWS_KEY);
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    // Re-clamp through the URL parser so a hand-edited entry can't smuggle
    // an invalid chart type or metric key into the query string.
    return parsed.filter(isTrendsView).map((v) => {
      const qs = new URLSearchParams();
      qs.set("m", v.trends.metrics.join(","));
      qs.set("chart", String(v.trends.chart));
      qs.set("roll", String(v.trends.rolling));
      if (v.trends.orgTotal) qs.set("org", "1");
      return {
        id: v.id,
        name: v.name.slice(0, 80),
        trends: parseTrends(qs),
        grain: pick(v.grain ?? null, GRAINS, "day"),
        createdAt: v.createdAt,
      };
    });
  } catch {
    return [];
  }
}

export function persistSavedViews(
  storage: Pick<Storage, "setItem"> | undefined,
  views: TrendsView[],
): void {
  if (!storage) return;
  try {
    storage.setItem(SAVED_VIEWS_KEY, JSON.stringify(views.slice(0, MAX_SAVED_VIEWS)));
  } catch {
    /* private mode / quota: degrade silently */
  }
}

export function addSavedView(
  views: TrendsView[],
  name: string,
  trends: TrendsState,
  grain: ProductivityGrain,
  now: Date = new Date(),
): TrendsView[] {
  const trimmed = name.trim().slice(0, 80);
  if (!trimmed) return views;
  const next: TrendsView = {
    id: `v_${now.getTime().toString(36)}`,
    name: trimmed,
    trends,
    grain,
    createdAt: now.toISOString(),
  };
  // Same name replaces the older entry rather than duplicating it.
  return [next, ...views.filter((v) => v.name !== trimmed)].slice(0, MAX_SAVED_VIEWS);
}

export function removeSavedView(views: TrendsView[], id: string): TrendsView[] {
  return views.filter((v) => v.id !== id);
}

// ---------------------------------------------------------------------------
// Series helpers
// ---------------------------------------------------------------------------

/** Trailing rolling mean; the first `n-1` points average what exists. */
export function rollingMean(values: number[], n: number): number[] {
  if (n <= 1) return values;
  const out: number[] = [];
  let sum = 0;
  for (let i = 0; i < values.length; i++) {
    sum += values[i];
    if (i >= n) sum -= values[i - n];
    out.push(sum / Math.min(i + 1, n));
  }
  return out;
}
