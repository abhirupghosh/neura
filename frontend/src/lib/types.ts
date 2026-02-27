// Types matching backend Pydantic models

export interface TaskResponse {
  id: string;
  title: string;
  description: string;
  assigned_to: string;
  status: "pending" | "in_progress" | "completed";
  result: string | null;
  created_at: string;
  updated_at: string;
}

export interface SessionResponse {
  session_id: string;
  agent_name: string;
  status: string;
  created_at: string;
}

export interface ActionResponse {
  action_id: string;
  session_id: string;
  action_type: string;
  payload: Record<string, unknown>;
  timestamp: string;
}

export interface MemoryEntry {
  key: string;
  value: string;
  namespace: string;
  created_at: string;
}

export interface ChatSession {
  id: string;
  participants: string[];
  last_message: string;
  last_activity: string;
  source: string;
  message_count: number;
}

export interface ChatMessage {
  id: string;
  session_id: string;
  role: "user" | "assistant" | "system";
  content: string;
  timestamp: string;
}

export interface Workspace {
  id: string;
  name: string;
  description: string;
  participants: string[];
  thread_count: number;
  created_at: string;
}

// SSE event types for live chat
export type SSEEventType =
  | "thinking"
  | "text_delta"
  | "tool_call"
  | "tool_result"
  | "agent_delegate"
  | "complete"
  | "error"
  | "heartbeat";

export interface SSEEvent {
  event: SSEEventType;
  data: unknown;
  id?: string;
}

export interface ToolCallEvent {
  tool_name: string;
  input: string;
}

export interface ToolResultEvent {
  tool_name: string;
  output: string;
}

export interface AgentDelegateEvent {
  agent_type: string;
  prompt: string;
}

// Chat playground message with intermediate outputs
export interface PlaygroundMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  timestamp: string;
  toolCalls?: ToolCallEvent[];
  toolResults?: ToolResultEvent[];
  agentDelegations?: AgentDelegateEvent[];
  isStreaming?: boolean;
}
