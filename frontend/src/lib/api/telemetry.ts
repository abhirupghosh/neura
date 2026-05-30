/**
 * Telemetry API client + SWR hooks for the `/transcripts` UI (NEURA-651).
 *
 * Mirrors the shapes returned by `src/neura/server/api_telemetry.py`:
 *
 *   GET /api/telemetry/sessions?tool=&cursor=&limit=
 *     → { sessions: TelemetrySession[]; next_cursor: string | null }
 *
 *   GET /api/telemetry/sessions/{id}/events?after_seq=&limit=
 *     → { events: TelemetryEvent[]; next_after_seq: number | null }
 *     → 404 when the session belongs to a different user.
 *
 * All fetches route through the Next.js server-side proxy at
 * `/api/proxy/*`, which signs the per-user identity into FastAPI via
 * HMAC. Callers never see the API auth token directly.
 */

import useSWR from "swr";

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export type TelemetryTool = "claude" | "codex";

/** The 12 enum values accepted by `telemetry_events.type`. */
export type TelemetryEventType =
  | "user_message"
  | "assistant_message"
  | "system_message"
  | "tool_call"
  | "tool_result"
  | "subagent_spawn"
  | "permission_mode_change"
  | "plan_update"
  | "interruption"
  | "agent_question"
  | "hook_event"
  | "tool_denial";

export interface TelemetrySession {
  id: string;
  user_id: string;
  device_id: string | null;
  tool: TelemetryTool;
  external_session_id: string;
  started_at: string | null;
  last_event_at: string | null;
  cwd: string | null;
  repo_owner: string | null;
  repo_name: string | null;
  branch: string | null;
  base_commit: string | null;
  created_at: string;
}

export interface TelemetryEvent {
  id: string;
  session_id: string;
  seq: number;
  type: TelemetryEventType;
  /** The original JSONL line emitted by the daemon, verbatim. */
  payload: Record<string, unknown>;
  occurred_at: string;
  ingested_at: string;
}

export interface SessionListResponse {
  sessions: TelemetrySession[];
  next_cursor: string | null;
}

export interface EventListResponse {
  events: TelemetryEvent[];
  next_after_seq: number | null;
}

// ---------------------------------------------------------------------------
// Fetcher
// ---------------------------------------------------------------------------

/**
 * Lightweight typed wrapper around `fetch`. The Next.js dashboard runs in
 * the browser, so we resolve the proxy path relative to the current origin
 * (matches the pattern in `frontend/src/lib/api.ts`).
 *
 * On 404 the caller wants to render a "not found" state, so we surface the
 * status by attaching it to the thrown Error — SWR's `error` will then
 * carry `{ status: 404 }` for the page to branch on.
 */
class TelemetryApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
    this.name = "TelemetryApiError";
  }
}

async function fetcher<T>(path: string): Promise<T> {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
  });
  if (!res.ok) {
    const body = await res.text().catch(() => "");
    throw new TelemetryApiError(res.status, body || `API error ${res.status}`);
  }
  return res.json() as Promise<T>;
}

// ---------------------------------------------------------------------------
// SWR hooks
// ---------------------------------------------------------------------------

export interface UseTelemetrySessionsOptions {
  tool?: TelemetryTool;
  cursor?: string;
  limit?: number;
}

/**
 * Fetch one page of telemetry sessions for the authenticated user.
 *
 * Pages are composed client-side: the page that owns this hook collects
 * pages in a state array and re-invokes with the most recent
 * `next_cursor`. This keeps the hook itself dumb and cacheable.
 */
export function useTelemetrySessions(opts: UseTelemetrySessionsOptions = {}) {
  const { tool, cursor, limit = 50 } = opts;
  const qs = new URLSearchParams();
  if (tool) qs.set("tool", tool);
  if (cursor) qs.set("cursor", cursor);
  qs.set("limit", String(limit));
  const path = `/api/proxy/telemetry/sessions?${qs.toString()}`;
  return useSWR<SessionListResponse, TelemetryApiError>(path, fetcher, {
    revalidateOnFocus: false,
    refreshInterval: 15000,
  });
}

export interface UseTelemetryEventsOptions {
  afterSeq?: number;
  limit?: number;
}

/**
 * Fetch one page of events for a session. When `sessionId` is falsy the
 * hook short-circuits — SWR treats the null key as "do not fetch yet".
 */
export function useTelemetryEvents(
  sessionId: string | null | undefined,
  opts: UseTelemetryEventsOptions = {},
) {
  const { afterSeq, limit = 200 } = opts;
  const qs = new URLSearchParams();
  if (typeof afterSeq === "number") qs.set("after_seq", String(afterSeq));
  qs.set("limit", String(limit));
  const path = sessionId
    ? `/api/proxy/telemetry/sessions/${sessionId}/events?${qs.toString()}`
    : null;
  return useSWR<EventListResponse, TelemetryApiError>(path, fetcher, {
    revalidateOnFocus: false,
  });
}

export { TelemetryApiError };
