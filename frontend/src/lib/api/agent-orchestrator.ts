/**
 * Typed client helpers + SWR hooks for the agent-orchestrator board API
 * (project 013, PR 5). Backed by ``api_agent_orchestrator.py``.
 *
 * Three endpoints:
 * - ``GET /api/projects/{id}/board`` — Linear issues + per-issue overlay.
 * - ``GET /api/tickets/{id}/board`` — parent + sub-issues with overlay.
 * - ``GET /api/tickets/{id}/timeline`` — drawer payload.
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
const DEFAULT_BOARD_LIMIT = 100;

// ---------------------------------------------------------------------------
// Types — mirror the Pydantic response models in api_agent_orchestrator.py
// ---------------------------------------------------------------------------

export interface ClaimOverlay {
  status: "open" | "claimed" | "released";
  claim_token: string | null;
  claimed_by_user_id: string | null;
  claimed_by_user_name: string | null;
  claimed_at: string | null;
  last_heartbeat_at: string | null;
  released_at: string | null;
  released_reason: string | null;
}

export interface ProgressOverlay {
  summary: string;
  created_at: string;
  mirrored_to_linear: boolean;
  mirrored_to_slack: boolean;
  slack_thread_ts: string | null;
}

export interface IssueOverlay {
  linear_issue_id: string;
  claim: ClaimOverlay;
  latest_progress: ProgressOverlay | null;
  open_questions_count: number;
  linked_repos: string[];
  recent_learnings_count: number;
}

export interface LinearIssueLite {
  id: string;
  identifier: string;
  title: string;
  description?: string | null;
  state_id: string;
  state_name: string;
  state_type: string;
  assignee_id: string;
  assignee_name: string;
  priority: number;
  project_id: string;
  team_id: string;
  parent_id: string | null;
  labels_json: string;
  url: string;
  sort_order: number;
  created_at: string | null;
  updated_at: string | null;
}

export interface BoardIssueWithOverlay {
  issue: LinearIssueLite;
  overlay: IssueOverlay;
}

export interface ProjectBoardResponse {
  project_id: string;
  issues: BoardIssueWithOverlay[];
}

export interface TicketBoardResponse {
  parent: BoardIssueWithOverlay;
  sub_issues: BoardIssueWithOverlay[];
}

export interface TeamSummary {
  id: string;
  name: string;
  key: string;
  issue_count: number;
}

export interface TeamListResponse {
  teams: TeamSummary[];
}

export interface TeamBoardIssueRow {
  issue: LinearIssueLite;
  overlay: IssueOverlay;
  /** Number of direct Linear sub-issues — drives the drill-in chip. */
  child_count: number;
}

export interface TeamBoardResponse {
  team: TeamSummary;
  issues: TeamBoardIssueRow[];
}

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
// Five-column "Agent activity" view — the heart of the new kanban toggle
// ---------------------------------------------------------------------------

export type AgentColumnId =
  | "open"
  | "claimed"
  | "in_progress"
  | "awaiting_human"
  | "done";

export interface AgentColumn {
  id: AgentColumnId;
  name: string;
  color: string;
  issues: BoardIssueWithOverlay[];
}

const AGENT_COLUMN_DEFS: Omit<AgentColumn, "issues">[] = [
  { id: "open", name: "Open", color: "#64748b" },
  { id: "claimed", name: "Claimed", color: "#0ea5e9" },
  { id: "in_progress", name: "In Progress", color: "#a855f7" },
  { id: "awaiting_human", name: "Awaiting Human", color: "#f59e0b" },
  { id: "done", name: "Done", color: "#22c55e" },
];

/**
 * Classify a Linear issue + orchestrator overlay into one of the five
 * Agent-activity columns. Pure function — exported so tests and the
 * KanbanBoard reducer can share the logic.
 *
 * Precedence (most-specific wins):
 * 1. Done (issue state completed/canceled, OR claim released as
 *    ``workflow_terminal``).
 * 2. Awaiting Human (active claim + open_questions_count > 0).
 * 3. In Progress (active claim + at least one progress row).
 * 4. Claimed (active claim, no progress yet).
 * 5. Open (no active claim, issue state ∈ backlog/unstarted/triage).
 *
 * Any issue that doesn't match falls into ``open`` so the board never
 * silently drops a card.
 */
export function classifyAgentColumn(row: BoardIssueWithOverlay): AgentColumnId {
  const { issue, overlay } = row;
  const stateType = (issue.state_type || "").toLowerCase();

  if (stateType === "completed" || stateType === "canceled") {
    return "done";
  }
  if (
    overlay.claim.released_reason === "workflow_terminal" &&
    overlay.claim.status !== "claimed"
  ) {
    return "done";
  }

  const isActiveClaim = overlay.claim.status === "claimed";
  if (isActiveClaim) {
    if (overlay.open_questions_count > 0) {
      return "awaiting_human";
    }
    if (overlay.latest_progress !== null) {
      return "in_progress";
    }
    return "claimed";
  }

  return "open";
}

/**
 * Bin a flat list of board rows into the five Agent-activity columns.
 * Order within each column preserves the input order (which already
 * comes back from the backend in Linear's ``sort_order``).
 */
export function binAgentColumns(
  rows: BoardIssueWithOverlay[]
): AgentColumn[] {
  const buckets: Record<AgentColumnId, BoardIssueWithOverlay[]> = {
    open: [],
    claimed: [],
    in_progress: [],
    awaiting_human: [],
    done: [],
  };
  for (const row of rows) {
    buckets[classifyAgentColumn(row)].push(row);
  }
  return AGENT_COLUMN_DEFS.map((def) => ({
    ...def,
    issues: buckets[def.id],
  }));
}

// ---------------------------------------------------------------------------
// SWR hooks
// ---------------------------------------------------------------------------

export function buildProjectAgentBoardPath(projectId: string): string {
  return `/api/projects/${projectId}/board?view=summary&limit=${DEFAULT_BOARD_LIMIT}`;
}

export function buildTicketAgentBoardPath(linearIssueId: string): string {
  // ticket_id may be owner/repo#number — encode so / and # stay one path segment.
  return `/api/tickets/${encodeURIComponent(linearIssueId)}/board?view=summary&limit=${DEFAULT_BOARD_LIMIT}`;
}

export function buildTeamBoardPath(teamId: string): string {
  return `/api/teams/${teamId}/board?view=summary&limit=${DEFAULT_BOARD_LIMIT}`;
}

/**
 * Fetch the project-scoped board overlay. Polls every 15s while the
 * tab is visible (SWR auto-pauses on hidden tabs).
 */
export function useProjectAgentBoard(projectId: string | null) {
  return useSWR<ProjectBoardResponse>(
    projectId ? buildProjectAgentBoardPath(projectId) : null,
    fetchJson,
    {
      refreshInterval: FIFTEEN_SECONDS_MS,
      revalidateOnFocus: true,
    }
  );
}

/**
 * Fetch the ticket-scoped board (parent + sub-issues). Same 15s poll.
 */
export function useTicketAgentBoard(linearIssueId: string | null) {
  return useSWR<TicketBoardResponse>(
    linearIssueId ? buildTicketAgentBoardPath(linearIssueId) : null,
    fetchJson,
    {
      refreshInterval: FIFTEEN_SECONDS_MS,
      revalidateOnFocus: true,
    }
  );
}

/**
 * Fetch the Linear-team list for the central board picker. The list
 * is sourced from the ``linear_teams`` cache filtered to teams with at
 * least one cached issue — empty teams would dead-end the dropdown.
 *
 * Polled every 15s like the board itself so a newly-onboarded team
 * appears in the picker without a manual refresh.
 */
export function useTeams() {
  return useSWR<TeamListResponse>("/api/teams/board", fetchJson, {
    refreshInterval: FIFTEEN_SECONDS_MS,
    revalidateOnFocus: true,
  });
}

/**
 * Fetch the per-team board (root issues + overlay + child_count). The
 * frontend uses ``child_count`` to branch between "open drawer" and
 * "drill into ``/tickets/{identifier}/board``". 15s poll matches the
 * other board hooks.
 */
export function useTeamBoard(teamId: string | null) {
  return useSWR<TeamBoardResponse>(
    teamId ? buildTeamBoardPath(teamId) : null,
    fetchJson,
    {
      refreshInterval: FIFTEEN_SECONDS_MS,
      revalidateOnFocus: true,
    }
  );
}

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

// ---------------------------------------------------------------------------
// Local-storage column-mode toggle
// ---------------------------------------------------------------------------

export type ColumnMode = "linear_states" | "agent_activity";

const COLUMN_MODE_KEY = "neura.kanban.column_mode";

export function readColumnMode(): ColumnMode {
  if (typeof window === "undefined") return "linear_states";
  const v = window.localStorage.getItem(COLUMN_MODE_KEY);
  return v === "agent_activity" ? "agent_activity" : "linear_states";
}

export function writeColumnMode(mode: ColumnMode): void {
  if (typeof window === "undefined") return;
  window.localStorage.setItem(COLUMN_MODE_KEY, mode);
}

// ---------------------------------------------------------------------------
// Last-selected team for the central board entry
// ---------------------------------------------------------------------------

const LAST_TEAM_KEY = "neura.board.last_team_id";

export function readLastTeamId(): string | null {
  if (typeof window === "undefined") return null;
  return window.localStorage.getItem(LAST_TEAM_KEY);
}

export function writeLastTeamId(teamId: string): void {
  if (typeof window === "undefined") return;
  window.localStorage.setItem(LAST_TEAM_KEY, teamId);
}
