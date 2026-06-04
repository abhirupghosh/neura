/**
 * Evidence payload shapes + parsing helpers for the row-detail drawer.
 *
 * The backend `GET /database-rows/{family}/{id}/evidence` endpoint returns a
 * thin envelope ({@link DatabaseRowEvidence}) whose `row` / `events` / `actions`
 * / `test` members are `to_jsonb(...)` projections of raw DB rows. The shapes
 * below mirror the *actual* columns each family carries (see the per-family
 * evidence builders in `db/repositories/database_views.py`) so the renderer can
 * pull out structured fields — PR links, browser video paths, timelines — rather
 * than dumping JSON.
 *
 * Everything here is defensive: the payloads are loosely typed at the API
 * boundary (`Record<string, unknown>`), so each accessor narrows before use and
 * tolerates missing keys.
 */

import type { DatabaseRowEvidence } from "@/lib/api/database-views";

/** A `to_jsonb`-projected raw row: an open bag of columns. */
export type EvidenceRecord = Record<string, unknown>;

/**
 * Raw `code_sessions` / `agent_sessions` row carried in `evidence.row`. The two
 * families share a renderer, so this shape carries both cost columns
 * (`cost_usd` for code sessions, `total_cost_usd` for agent sessions) and the
 * agent-session `duration_ms`.
 */
export interface CodeSessionRow extends EvidenceRecord {
  id?: string;
  status?: string;
  runtime?: string;
  repo_full_name?: string;
  branch?: string;
  linear_issue_id?: string | null;
  pr_url?: string | null;
  cost_usd?: number | string | null;
  total_cost_usd?: number | string | null;
  duration_ms?: number | null;
  error?: unknown;
  trigger_source?: string | null;
  created_at?: string | null;
  started_at?: string | null;
  finished_at?: string | null;
}

/** Raw `code_session_events` / `agent_actions` row carried in a timeline list. */
export interface TimelineEventRow extends EvidenceRecord {
  id?: string;
  seq?: number;
  type?: string | null;
  action_type?: string | null;
  ts?: string | null;
  created_at?: string | null;
  payload?: unknown;
}

/** Raw `browser_test_runs` row carried in `evidence.row`. */
export interface BrowserRunRow extends EvidenceRecord {
  id?: string;
  status?: string;
  video_path?: string | null;
  screenshots_json?: string | null;
  report_json?: string | null;
  error_message?: string | null;
  duration_ms?: number | null;
  started_at?: string | null;
  completed_at?: string | null;
}

/** Parsed `report_json` for a browser run. */
export interface BrowserRunReport {
  target_url?: string;
  result?: string;
  started_at?: string;
  completed_at?: string;
  steps?: { index?: number; instruction?: string; status?: string }[];
  assertions?: { assertion?: string; passed?: boolean }[];
}

/** A normalized timeline entry the renderer can scan uniformly. */
export interface TimelineEntry {
  id: string;
  /** Primary label, e.g. the event/action type. */
  label: string;
  /** ISO timestamp, when available. */
  timestamp: string | null;
  /** Monotonic sequence index, when the source row carries one. */
  seq: number | null;
  /** The raw payload, surfaced behind a collapsible. */
  payload: unknown;
}

function asString(value: unknown): string | null {
  if (typeof value === "string" && value.length > 0) return value;
  if (typeof value === "number") return String(value);
  return null;
}

function asNumber(value: unknown): number | null {
  if (typeof value === "number" && Number.isFinite(value)) return value;
  if (typeof value === "string" && value.trim() !== "") {
    const parsed = Number(value);
    if (Number.isFinite(parsed)) return parsed;
  }
  return null;
}

/** A JSONB cell may already be parsed, or arrive as a TEXT JSON string. */
function parseMaybeJson<T>(value: unknown): T | null {
  if (value == null) return null;
  if (typeof value === "string") {
    const trimmed = value.trim();
    if (!trimmed) return null;
    try {
      return JSON.parse(trimmed) as T;
    } catch {
      return null;
    }
  }
  if (typeof value === "object") return value as T;
  return null;
}

/**
 * Narrow the `to_jsonb` envelope row to a typed shape. A single generic helper
 * serves every family (code/agent session, browser run, telemetry) — the
 * concrete interfaces ({@link CodeSessionRow}, {@link BrowserRunRow}, …) carry
 * the column documentation.
 */
function evidenceRow<T extends EvidenceRecord>(evidence: DatabaseRowEvidence): T {
  return (evidence.row ?? {}) as T;
}

export const codeSessionRow = (e: DatabaseRowEvidence): CodeSessionRow =>
  evidenceRow<CodeSessionRow>(e);
export const browserRunRow = (e: DatabaseRowEvidence): BrowserRunRow =>
  evidenceRow<BrowserRunRow>(e);

/** Parse a browser run's `screenshots_json` into an ordered name list. */
export function browserScreenshots(row: BrowserRunRow): string[] {
  const parsed = parseMaybeJson<unknown>(row.screenshots_json);
  if (Array.isArray(parsed)) {
    return parsed.filter((item): item is string => typeof item === "string");
  }
  return [];
}

/** Parse a browser run's `report_json` into a readable summary. */
export function browserReport(row: BrowserRunRow): BrowserRunReport | null {
  return parseMaybeJson<BrowserRunReport>(row.report_json);
}

/**
 * Render a session/action `error` column (JSONB or string) into a readable
 * single string for the formatted error block.
 */
export function errorText(value: unknown): string | null {
  if (value == null) return null;
  if (typeof value === "string") return value.trim() || null;
  if (typeof value === "object") {
    const record = value as Record<string, unknown>;
    const message = asString(record.message) ?? asString(record.error) ?? asString(record.detail);
    if (message) return message;
    try {
      return JSON.stringify(value, null, 2);
    } catch {
      return null;
    }
  }
  return String(value);
}

/** Coerce a cost column (numeric or TEXT numeric) into a number. */
export function costValue(value: unknown): number | null {
  return asNumber(value);
}

/** Coerce a duration_ms column into a number. */
export function durationValue(value: unknown): number | null {
  return asNumber(value);
}

/** Normalize a code-session-event / agent-action list into timeline entries. */
export function timelineEntries(rows: EvidenceRecord[] | undefined): TimelineEntry[] {
  if (!rows || rows.length === 0) return [];
  return rows.map((raw, index) => {
    const row = raw as TimelineEventRow;
    const label =
      asString(row.type) ?? asString(row.action_type) ?? asString(row.status) ?? "Event";
    const timestamp = asString(row.ts) ?? asString(row.created_at);
    const seq = asNumber(row.seq);
    const id = asString(row.id) ?? `${label}:${seq ?? index}`;
    return { id, label, timestamp, seq, payload: row.payload ?? null };
  });
}

/** A single telemetry/code event row surfaced as a one-entry timeline. */
export function singleEventTimeline(row: EvidenceRecord): TimelineEntry[] {
  return timelineEntries([row]);
}

/** True when a payload value carries something worth a collapsible. */
export function hasPayload(payload: unknown): boolean {
  if (payload == null) return false;
  if (typeof payload === "string") return payload.trim().length > 0;
  if (Array.isArray(payload)) return payload.length > 0;
  if (typeof payload === "object") return Object.keys(payload).length > 0;
  return true;
}

/** Pretty-print a payload for a collapsible block. */
export function payloadText(payload: unknown): string {
  if (typeof payload === "string") return payload;
  try {
    return JSON.stringify(payload, null, 2);
  } catch {
    return String(payload);
  }
}

/** Format an ISO timestamp into a locale string, tolerating bad input. */
export function formatTimestamp(value: string | null): string {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString();
}

/**
 * Derive a GitHub-style "owner/repo#123" affordance label from a PR url.
 * Falls back to host + path when it doesn't match the expected shape.
 */
export function prLinkLabel(url: string): string {
  try {
    const parsed = new URL(url);
    const match = parsed.pathname.match(/^\/([^/]+)\/([^/]+)\/pull\/(\d+)/);
    if (match) return `${match[1]}/${match[2]}#${match[3]}`;
    return parsed.host + parsed.pathname;
  } catch {
    return url;
  }
}
