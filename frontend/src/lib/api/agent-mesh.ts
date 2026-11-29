import { useState } from "react";
import useSWR, { type SWRResponse } from "swr";

import { fetcherWithRetry } from "./fetcher-with-retry";

export const AGENT_TOOLS = ["claude", "codex", "grok", "antigravity", "gemini", "t3", "devin"] as const;
export type AgentTool = (typeof AGENT_TOOLS)[number];
export type AgentSurface = "terminal" | "background" | "t3" | "app_server" | "hosted";
export type AgentState = "busy" | "idle" | "waiting" | "unknown" | "gone";
export type AgentReach = "wake" | "next_turn" | "notify_only";
export type HostKind = "daemon" | "hosted";
export type DaemonStatus = "online" | "stale";

export const AGENT_TOOL_LABEL: Record<AgentTool, string> = {
  claude: "Claude",
  codex: "Codex",
  grok: "Grok",
  antigravity: "Antigravity",
  gemini: "Gemini",
  t3: "T3 Code",
  devin: "Devin",
};
export const AGENT_SURFACE_LABEL: Record<AgentSurface, string> = {
  t3: "T3 Code",
  terminal: "Terminal",
  background: "Background",
  app_server: "App Server",
  hosted: "Hosted",
};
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

export const MESSAGE_KINDS = ["question", "announcement", "request", "handoff", "note", "reply"] as const;
export type MessageKind = (typeof MESSAGE_KINDS)[number];
export type DeliveryRoute = "wake" | "hook" | "slack";
export type DeliveryStatus = "pending" | "dispatched" | "delivered" | "failed" | "expired";

export interface DeliveryView {
  delivery_id: string; recipient_user_id: string; session_id: string | null;
  route: DeliveryRoute; status: DeliveryStatus; escalated_at?: string | null;
}
export interface MessageView {
  id: string; tenant_id: string; thread_id: string; reply_to: string | null; depth: number;
  kind: MessageKind; body: string; from_type: "agent" | "human" | "system"; from_user_id: string;
  from_session_id: string | null; to_type: "session" | "ticket" | "user"; to_ref: string;
  wake_requested: boolean; idempotency_key: string | null; created_at: string; deliveries: DeliveryView[];
}
export interface MessagesResponse { messages: MessageView[] }
export interface SendAgentMessageBody {
  to: { session_id: string }; kind: MessageKind; body: string; reply_to?: string | null; wake: boolean;
  idempotency_key?: string;
}
export interface SendMessageResponse { message_id: string; thread_id: string; deliveries: DeliveryView[] }
export interface DndResponse { dnd_until: string | null }

const MESSAGES_PATH = "/api/proxy/agent-mesh/messages";
const DND_PATH = "/api/proxy/agent-mesh/prefs/dnd";

export function sessionMessagesKey(sessionId: string): string {
  return `${MESSAGES_PATH}?session_id=${encodeURIComponent(sessionId)}`;
}

export function useSessionMessages(
  sessionId: string | null,
): SWRResponse<MessagesResponse, AgentMeshApiError | Error> {
  const [pollStopped, setPollStopped] = useState(false);
  return useSWR<MessagesResponse, AgentMeshApiError | Error>(
    sessionId ? sessionMessagesKey(sessionId) : null,
    agentMeshFetcher,
    {
      refreshInterval: pollStopped ? 0 : 5_000,
      revalidateOnFocus: false,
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

export function useAgentDnd(
  enabled = true,
): SWRResponse<DndResponse, AgentMeshApiError | Error> {
  return useSWR<DndResponse, AgentMeshApiError | Error>(
    enabled ? DND_PATH : null,
    agentMeshFetcher,
    { revalidateOnFocus: false, shouldRetryOnError: shouldRetryMeshError },
  );
}

async function writeMesh<T>(path: string, method: "POST" | "PUT", body: unknown): Promise<T> {
  const res = await fetch(path, {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const text = await res.text();
  if (!res.ok) throw new AgentMeshApiError(res.status, parseMeshError(res.status, text));
  return JSON.parse(text) as T;
}

export function sendAgentMessage(body: SendAgentMessageBody): Promise<SendMessageResponse> {
  return writeMesh(MESSAGES_PATH, "POST", body);
}

export function setDnd(minutes: number): Promise<DndResponse> {
  return writeMesh(DND_PATH, "PUT", { minutes });
}
