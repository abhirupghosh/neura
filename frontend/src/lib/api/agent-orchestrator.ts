/**
 * Typed client helpers + SWR hooks for the agent-orchestrator ticket API
 * (project 013). Backed by ``api_agent_orchestrator.py``.
 *
 * Kept surface after board/Linear kanban dead-wood cleanup:
 * - ``GET /api/tickets/{id}/timeline`` — per-ticket timeline payload.
 * - ``GET /api/tickets/{id}/claim-history`` — claim history SoT rows.
 *
 * All requests route through the Next.js server-side proxy at
 * ``/api/proxy/...`` so the shared ``API_AUTH_TOKEN`` and signed user-id
 * header never reach the browser.
 *
 * The SWR hooks below poll every 15s — the orchestrator overlay is
 * cheap (one DB round-trip per repo) and 15s is the human-noticeable
 * threshold for "live" agent activity (matches Slack's typing
 * indicator cadence).
 */

import useSWR from "swr";

const FIFTEEN_SECONDS_MS = 15_000;

// ---------------------------------------------------------------------------
// Types — mirror the Pydantic response models in api_agent_orchestrator.py
// ---------------------------------------------------------------------------

export interface TimelineProgressEntry {
  id: string;
  summary: string;
  details: string | null;
  created_at: string;
  agent_user_id: string | null;
  mirrored_to_linear: boolean;
  mirrored_to_slack: boolean;
  slack_thread_ts: string | null;
  slack_channel: string | null;
  linear_comment_id: string | null;
}

export interface TimelineQuestionEntry {
  question_id: string;
  prompt: string;
  created_at: string;
  slack_message_ts: string | null;
}

export interface TimelineLearningEntry {
  id: string;
  kind: string;
  severity: string;
  title: string | null;
  body: string;
  tags: string[];
  created_at: string;
}

export interface TimelineResponse {
  linear_issue_id: string;
  progress: TimelineProgressEntry[];
  open_questions: TimelineQuestionEntry[];
  learnings: TimelineLearningEntry[];
}

export interface ClaimHistoryEntry {
  id: string;
  claim_token: string;
  claimed_by_user_id: string;
  claimed_by_user_name: string | null;
  claimed_at: string;
  last_heartbeat_at: string;
  released_at: string | null;
  released_reason: string | null;
  claim_ttl_seconds: number;
}

export interface ClaimHistoryResponse {
  linear_issue_id: string;
  entries: ClaimHistoryEntry[];
  /** Constant identifier for the SoT table — rendered in the provenance footer. */
  source: string;
  /** Server-side timestamp at which the rows were read. */
  fetched_at: string;
}

// ---------------------------------------------------------------------------
// Fetcher (mirrors the api.ts apiFetch convention)
// ---------------------------------------------------------------------------

async function fetchJson<T>(path: string): Promise<T> {
  // Match the apiFetch convention in ``frontend/src/lib/api.ts``:
  // SWR keys read ``/api/<resource>`` so they look right in DevTools and
  // line up with the FastAPI URL, but the Next proxy at ``/api/proxy/*``
  // already prepends ``/api`` on the backend side. Strip the leading
  // ``/api`` so ``/api/tickets/...`` becomes ``/api/proxy/tickets/...``
  // and the backend gets a single ``/api`` prefix, not ``/api/api``.
  const proxyPath = path.startsWith("/api/")
    ? `/api/proxy/${path.slice(5)}`
    : `/api/proxy${path}`;
  const res = await fetch(proxyPath, {
    headers: { "Content-Type": "application/json" },
  });
  if (!res.ok) {
    throw new Error(`API ${res.status}`);
  }
  return res.json() as Promise<T>;
}

// ---------------------------------------------------------------------------
// SWR hooks
// ---------------------------------------------------------------------------

/**
 * Fetch the per-ticket timeline (drawer payload). Polled only while
 * the drawer is open — the caller should pass ``null`` to pause.
 */
export function useTicketTimeline(linearIssueId: string | null) {
  return useSWR<TimelineResponse>(
    linearIssueId
      ? `/api/tickets/${encodeURIComponent(linearIssueId)}/timeline`
      : null,
    fetchJson,
    {
      refreshInterval: FIFTEEN_SECONDS_MS,
      revalidateOnFocus: true,
    }
  );
}

/**
 * Fetch the per-ticket claim history (active + released rows). Sourced
 * directly from ``agent_orchestrator.ticket_claim`` — the canonical SoT
 * for "who holds this ticket". Polled at the same 15s cadence as the
 * other drawer hooks so a fresh claim / release surfaces without a
 * manual refresh.
 */
export function useTicketClaimHistory(linearIssueId: string | null) {
  return useSWR<ClaimHistoryResponse>(
    linearIssueId
      ? `/api/tickets/${encodeURIComponent(linearIssueId)}/claim-history`
      : null,
    fetchJson,
    {
      refreshInterval: FIFTEEN_SECONDS_MS,
      revalidateOnFocus: true,
    }
  );
}
