import { useState } from "react";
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

export function parseMeshError(status: number, body: string): string {
  try {
    const parsed = JSON.parse(body) as { detail?: unknown; error?: unknown };
    if (typeof parsed.detail === "string" && parsed.detail) return parsed.detail;
    if (Array.isArray(parsed.detail)) {
      const msgs = parsed.detail
        .map((item) => (item && typeof item === "object" && "msg" in item ? String(item.msg) : ""))
        .filter(Boolean);
      if (msgs.length > 0) return msgs.join("; ");
    }
    if (typeof parsed.error === "string" && parsed.error) return parsed.error;
  } catch {
    // Plain-text response body
  }
  return body.trim() || `HTTP ${status}`;
}

export function agentMeshFetcher<T>(url: string): Promise<T> {
  return fetcherWithRetry<T, AgentMeshApiError>(
    url,
    (status, body) => new AgentMeshApiError(status, parseMeshError(status, body)),
  );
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

export function shouldRetryMeshError(error: unknown): boolean {
  if (error instanceof AgentMeshApiError) {
    return error.status >= 500;
  }
  return true;
}

export function useAgentSessions(
  filters: AgentSessionFilters = {},
): SWRResponse<SessionsResponse, AgentMeshApiError | Error> {
  const [pollStopped, setPollStopped] = useState(false);
  return useSWR<SessionsResponse, AgentMeshApiError | Error>(
    buildSessionsUrl(filters),
    agentMeshFetcher,
    {
      refreshInterval: pollStopped ? 0 : 5_000,
      revalidateOnFocus: false,
      keepPreviousData: true,
      shouldRetryOnError: shouldRetryMeshError,
      onError: (err) => {
        if (err instanceof AgentMeshApiError && (err.status === 404 || err.status === 401)) {
          setPollStopped(true);
        }
      },
      onSuccess: () => {
        setPollStopped(false);
      },
    },
  );
}
