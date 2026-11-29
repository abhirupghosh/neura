import useSWR, { type SWRResponse } from "swr";

import { fetcherWithRetry } from "./fetcher-with-retry";

export const AGENT_TOOLS = ["claude", "codex", "grok", "gemini", "t3", "devin"] as const;
export type AgentTool = (typeof AGENT_TOOLS)[number];
export type AgentSurface = "terminal" | "background" | "t3" | "app_server" | "hosted";
export type AgentState = "busy" | "idle" | "waiting" | "unknown" | "gone";
export type AgentReach = "wake" | "next_turn" | "notify_only";
export type HostKind = "daemon" | "hosted";
export type DaemonStatus = "online" | "stale";

export const AGENT_STATE_LABEL: Record<AgentState, string> = {
  busy: "Working", idle: "Idle", waiting: "Waiting on owner", unknown: "Unknown", gone: "Ended",
};
export const AGENT_REACH_LABEL: Record<AgentReach, string> = {
  wake: "Wakeable", next_turn: "Next turn", notify_only: "Notify only",
};
export const AGENT_REACH_TITLE: Record<AgentReach, string> = {
  wake: "An idle session can be started on a message.",
  next_turn: "Hooks deliver at the next event.",
  notify_only: "No hooks and no adapter.",
};

export interface SessionView {
  session_id: string; tool: AgentTool; external_session_id: string; surface: AgentSurface;
  state: AgentState; reach: AgentReach; name: string | null; repo: string | null;
  branch: string | null; ticket_id: string | null; started_at: string | null;
  last_activity_at: string | null; pending_messages: number;
}
export interface HostOwner { user_id: string; email: string; name: string }
export interface HostView {
  host_id: string; hostname: string; kind: HostKind; os: string | null; owner: HostOwner;
  daemon_status: DaemonStatus; last_seen_at: string; capabilities: string[]; sessions: SessionView[];
}
export interface SessionsResponse { hosts: HostView[] }

export class AgentMeshApiError extends Error {
  constructor(readonly status: number, message: string) {
    super(message);
    this.name = "AgentMeshApiError";
  }
}

export function agentMeshFetcher<T>(url: string): Promise<T> {
  return fetcherWithRetry<T, AgentMeshApiError>(url, (status, body) => new AgentMeshApiError(status, body));
}

const SESSIONS_PATH = "/api/proxy/agent-mesh/sessions";
const QUERY_KEYS = ["ticket_id", "repo", "user_id", "tool", "state", "include_gone"] as const;

export interface AgentSessionFilters {
  ticket_id?: string; repo?: string; user_id?: string;
  tool?: AgentTool; state?: AgentState; include_gone?: boolean;
}

export function buildSessionsUrl(filters: AgentSessionFilters = {}): string {
  const qs = new URLSearchParams();
  for (const key of QUERY_KEYS) {
    const value = filters[key];
    if (value === undefined || value === "" || value === false) continue;
    qs.set(key, value === true ? "true" : value);
  }
  const query = qs.toString();
  return query ? `${SESSIONS_PATH}?${query}` : SESSIONS_PATH;
}

export function useAgentSessions(filters: AgentSessionFilters = {}): SWRResponse<SessionsResponse, AgentMeshApiError> {
  return useSWR<SessionsResponse, AgentMeshApiError>(buildSessionsUrl(filters), agentMeshFetcher, {
    refreshInterval: 5_000, revalidateOnFocus: false,
  });
}
