// All API calls go through the Next.js server-side proxy at /api/proxy/*,
// which injects the API_AUTH_TOKEN header so the secret never reaches the browser.
// e.g. apiFetch("/api/tasks") → fetch("/api/proxy/tasks")
const API_BASE = process.env.NEXT_PUBLIC_API_URL || "";

function proxyPath(path: string): string {
  // Convert /api/foo/bar → /api/proxy/foo/bar
  if (path.startsWith("/api/")) {
    return `/api/proxy/${path.slice(5)}`;
  }
  return path;
}

async function apiFetch<T>(
  path: string,
  options: RequestInit = {}
): Promise<T> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(options.headers as Record<string, string>),
  };

  const res = await fetch(`${API_BASE}${proxyPath(path)}`, { ...options, headers });
  if (!res.ok) {
    const body = await res.text().catch(() => "");
    throw new Error(body || `API error ${res.status}`);
  }
  return res.json() as Promise<T>;
}

// ---------- Tasks ----------

import type {
  TaskResponse,
  SessionResponse,
  MemoryEntry,
  ChatSession,
  ChatMessage,
  Workspace,
  CLISessionResponse,
  CLISessionListResponse,
  CLIOutputEvent,
  CLISessionTool,
  CLISessionStatus,
  BrowserTest,
  BrowserTestRun,
  BrowserTestCredential,
  Project,
  ProjectIntegration,
  Artifact,
  ArtifactKind,
  ArtifactScope,
  FileMeta,
  FileScope,
  FileVisibility,
  ProjectMember,
  ProjectMemberCandidate,
  ProjectRole,
  GitHubRepo,
  GitHubContent,
  LinearTeam,
  LinearProject,
  LinearUser,
  LinearLabel,
  LinearWorkflowState,
  LinearIssue,
  LinearBoardResponse,
  LinearOAuthStatus,
  LinearAdminConfig,
  SlackOAuthStatus,
  SlackAdminConfig,
  GitHubAppAdminConfig,
  GitHubAppInstallation,
  DevinConnectionStatus,
  OrgBrainEntity,
  PrCompanion,
  AdminPurgeExecuteResponse,
  AdminPurgeLegalBasis,
  AdminPurgeMode,
  AdminPurgePreviewResponse,
  MeetingActionMutationResponse,
  MeetingBriefPreferenceMutationResponse,
  MeetingPayload,
  SlackChannel,
} from "./types";

// ---------- Tasks ----------
//
// The legacy global `listTasks`/`createTask` helpers were retired in PR 2
// of the tasks-linear-sync stack — the global `/api/tasks` endpoint they
// hit no longer exists. Tasks are now project-scoped; the per-project
// client helpers (`listProjectTasks`, `createProjectTask`, etc.) are
// added in PR 3 alongside the kanban UI.

// ---------- Sessions ----------

export async function listSessions(): Promise<SessionResponse[]> {
  const res = await apiFetch<{ sessions: SessionResponse[]; count: number }>(
    "/api/sessions"
  );
  return res.sessions;
}

export async function getSessionActions(sessionId: string) {
  return apiFetch<unknown[]>(`/api/sessions/${sessionId}/actions`);
}

// ---------- Memory ----------

export async function readMemory(
  namespace: string,
  key?: string
): Promise<MemoryEntry[]> {
  const qs = new URLSearchParams({ namespace });
  if (key) qs.set("key", key);
  const res = await apiFetch<{ entries: MemoryEntry[]; count: number }>(
    `/api/memory?${qs}`
  );
  return res.entries;
}

export async function writeMemory(data: {
  key: string;
  value: string;
  namespace: string;
}): Promise<MemoryEntry> {
  return apiFetch<MemoryEntry>("/api/memory", {
    method: "POST",
    body: JSON.stringify(data),
  });
}

export async function deleteMemory(
  namespace: string,
  key: string
): Promise<void> {
  const qs = new URLSearchParams({ namespace, key });
  const res = await fetch(
    `${API_BASE}/api/proxy/memory?${qs}`,
    { method: "DELETE", headers: { "Content-Type": "application/json" } }
  );
  if (!res.ok) {
    const errBody = await res.text().catch(() => "");
    throw new Error(errBody || `API error ${res.status}`);
  }
}

// ---------- Chats ----------

export async function listChats(_userId: string): Promise<ChatSession[]> {
  // Backend /api/chat/sessions does not filter by user; parameter kept for API compat
  void _userId;
  return apiFetch<ChatSession[]>("/api/chat/sessions");
}

export async function getChatMessages(
  chatId: string
): Promise<ChatMessage[]> {
  return apiFetch<ChatMessage[]>(`/api/chat/${chatId}/messages`);
}

// ---------- Workspaces ----------

export async function listWorkspaces(): Promise<Workspace[]> {
  return apiFetch<Workspace[]>("/api/workspaces");
}

export async function getWorkspace(id: string): Promise<Workspace> {
  return apiFetch<Workspace>(`/api/workspaces/${id}`);
}

// ---------- Org Brain ----------

export async function getOrgBrainEntity(
  entityId: string,
  tenantId?: string
): Promise<OrgBrainEntity> {
  const qs = tenantId ? `?${new URLSearchParams({ tenant_id: tenantId })}` : "";
  return apiFetch<OrgBrainEntity>(`/api/entities/${entityId}${qs}`);
}

export async function getPrCompanion(
  prNumber: number | string,
  options: { owner?: string | null; repo?: string | null } = {}
): Promise<PrCompanion> {
  // Prefer the repo-aware path so PR numbers stay unambiguous across repos.
  // Fall back to the legacy number-only path for callers that still don't
  // know the owner/repo (e.g. old GitHub comments redirected through the
  // backwards-compat shim).
  const owner = options.owner?.trim();
  const repo = options.repo?.trim();
  if (owner && repo) {
    return apiFetch<PrCompanion>(
      `/api/prs/${encodeURIComponent(owner)}/${encodeURIComponent(repo)}/${prNumber}`
    );
  }
  return apiFetch<PrCompanion>(`/api/prs/${prNumber}`);
}

export async function getMeeting(meetingId: string): Promise<MeetingPayload> {
  return apiFetch<MeetingPayload>(`/api/meetings/${meetingId}`);
}

export async function approveMeetingActionItem(
  meetingId: string,
  actionItemId: string
): Promise<MeetingActionMutationResponse> {
  return apiFetch<MeetingActionMutationResponse>(
    `/api/meetings/${meetingId}/action-items/${actionItemId}/approve`,
    { method: "POST", body: JSON.stringify({}) }
  );
}

export async function discardMeetingActionItem(
  meetingId: string,
  actionItemId: string
): Promise<MeetingActionMutationResponse> {
  return apiFetch<MeetingActionMutationResponse>(
    `/api/meetings/${meetingId}/action-items/${actionItemId}/discard`,
    { method: "POST", body: JSON.stringify({}) }
  );
}

export async function setMeetingBriefPreference(
  meetingId: string,
  enabled: boolean
): Promise<MeetingBriefPreferenceMutationResponse> {
  return apiFetch<MeetingBriefPreferenceMutationResponse>(
    `/api/meetings/${meetingId}/preferences/briefs`,
    { method: "POST", body: JSON.stringify({ enabled }) }
  );
}

// ---------- Admin Purge ----------

export async function previewAdminPurge(data: {
  user_id: string;
  mode: AdminPurgeMode;
  legal_basis?: AdminPurgeLegalBasis;
  legal_basis_text?: string;
}): Promise<AdminPurgePreviewResponse> {
  return apiFetch<AdminPurgePreviewResponse>("/api/admin/purge/preview", {
    method: "POST",
    body: JSON.stringify(data),
  });
}

export async function executeAdminPurge(data: {
  user_id: string;
  mode: AdminPurgeMode;
  legal_basis: AdminPurgeLegalBasis;
  legal_basis_text: string;
  confirm_email: string;
  admin_password: string;
}): Promise<AdminPurgeExecuteResponse> {
  return apiFetch<AdminPurgeExecuteResponse>("/api/admin/purge/execute", {
    method: "POST",
    body: JSON.stringify(data),
  });
}

// ---------- Live Chat ----------

export interface ChatSendResult {
  session_id: string;
  message?: {
    id: string;
    session_id: string;
    role: string;
    content: string;
    timestamp: string;
  } | null;
}

export async function sendChatMessage(data: {
  message: string;
  session_id?: string;
}): Promise<ChatSendResult> {
  return apiFetch<ChatSendResult>("/api/chat", {
    method: "POST",
    body: JSON.stringify(data),
  });
}

interface ChatSessionItem {
  session_id: string;
  title: string;
  created_at: string;
  message_count: number;
  source?: string;
}

export async function listChatSessions(): Promise<ChatSessionItem[]> {
  return apiFetch<ChatSessionItem[]>("/api/chat/sessions");
}

interface ChatMessageItem {
  id: string;
  session_id: string;
  role: string;
  content: string;
  timestamp: string;
  source?: string;
}

export async function getChatSessionMessages(
  sessionId: string
): Promise<ChatMessageItem[]> {
  return apiFetch<ChatMessageItem[]>(`/api/chat/${sessionId}/messages`);
}

export interface Conversation {
  id: number;
  user_id: string;
  project_id?: string | null;
  title: string;
  created_at?: string | null;
  updated_at?: string | null;
  // Automations primitive (project 014, Phase 2). When non-null the
  // chat is backed by an ``AutomationRun`` and the frontend renders
  // the run-metadata pill + expands tool calls by default.
  automation_run_id?: string | null;
  automation_id?: string | null;
}

export interface ConversationSourcePill {
  id: string;
  label: string;
  source_system: string;
  excerpt: string;
  url?: string | null;
  confidence?: number | null;
  asker_visibility?:
    | string
    | {
        visible?: boolean | null;
        label?: string | null;
        reason?: string | null;
      }
    | null;
}

export interface ConversationGraphContext {
  entities: Array<{
    id: string;
    type: string;
    label: string;
    subtitle?: string | null;
    source_system?: string | null;
  }>;
  trace: Array<{
    id: string;
    title: string;
    description?: string | null;
    source_system?: string | null;
    url?: string | null;
  }>;
}

export interface ConversationPerAskerAddendum {
  id: string;
  text: string;
  reason?: string | null;
  sources?: Array<ConversationSourcePill | string> | null;
}

export interface ConversationMessage {
  id: number;
  conversation_id: number;
  author_user_id?: string | null;
  role: "user" | "assistant" | "tool";
  content: string;
  model?: string | null;
  status?: "streaming" | "complete" | "interrupted" | "errored";
  finish_reason?: string | null;
  error_type?: string | null;
  error_message?: string | null;
  tool_calls?: Array<Record<string, unknown>> | null;
  attachments?: Array<Record<string, unknown>> | null;
  cited_entity_ids?: string[] | null;
  source_pills?: ConversationSourcePill[] | null;
  graph_context?: ConversationGraphContext | null;
  per_asker_addenda?: ConversationPerAskerAddendum[] | null;
  suggested_followups?: string[] | null;
  langfuse_trace_id?: string | null;
  langfuse_observation_id?: string | null;
  created_at?: string | null;
  // Automations primitive (project 014, Phase 2). Set when the message
  // belongs to an automation chat — carries the dispatch triple for
  // the BriefBlockRegistry without a round-trip. Optional so existing
  // (non-automation) chats parse unchanged.
  automation_kind?: string | null;
  automation_kind_version?: number | null;
}

export type ConversationMessageFeedbackValue = "thumbs_up" | "thumbs_down";

export interface ConversationMessageFeedback {
  id: number;
  conversation_id: number;
  message_id: number;
  user_id?: string | null;
  source: string;
  value: ConversationMessageFeedbackValue;
  score: number;
  langfuse_trace_id?: string | null;
  langfuse_observation_id?: string | null;
  langfuse_score_id?: string | null;
  created_at?: string | null;
}

export interface ChatDefaults {
  default_model: string;
  default_reasoning_effort: "low" | "medium" | "high";
}

export type ConversationSSEEvent =
  | { type: "message.created"; message_id: string; role: "assistant" }
  | { type: "message.delta"; message_id: string; delta: string }
  | { type: "tool.start"; call_id: string; tool_name: string; arguments: Record<string, unknown> }
  | { type: "tool.result"; call_id: string; result: unknown; error: Record<string, unknown> | null }
  | { type: "done"; message_id: string; model: string; title_updated?: string | null }
  | { type: "error"; error_type: string; message: string; http_status?: number | null };

export async function createConversation(data: {
  title?: string;
  project_id?: string | null;
}): Promise<Conversation> {
  return apiFetch<Conversation>("/api/chats", {
    method: "POST",
    body: JSON.stringify(data),
  });
}

export async function listConversations(
  projectId?: string,
  opts: { personalOnly?: boolean } = {}
): Promise<Conversation[]> {
  const params = new URLSearchParams();
  if (projectId) params.set("project_id", projectId);
  if (opts.personalOnly) params.set("personal_only", "true");
  const qs = params.toString() ? `?${params.toString()}` : "";
  return apiFetch<Conversation[]>(`/api/chats${qs}`);
}

export async function getConversation(id: number): Promise<Conversation> {
  return apiFetch<Conversation>(`/api/chats/${id}`);
}

export async function getConversationMessages(id: number): Promise<ConversationMessage[]> {
  return apiFetch<ConversationMessage[]>(`/api/chats/${id}/messages`);
}

export async function getChatDefaults(): Promise<ChatDefaults> {
  return apiFetch<ChatDefaults>("/api/chats/defaults");
}

export async function sendConversationMessage(
  conversationId: number,
  data: {
    message: string;
    model?: string;
    reasoning_effort?: string;
    attachments?: Array<{ artifact_id: number }> | null;
  }
): Promise<Response> {
  const res = await fetch(`${API_BASE}${proxyPath(`/api/chats/${conversationId}/messages`)}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
  if (!res.ok) {
    const errBody = await res.text().catch(() => "");
    throw new Error(errBody || `API error ${res.status}`);
  }
  return res;
}

export async function submitConversationMessageFeedback(
  conversationId: number,
  messageId: number,
  value: ConversationMessageFeedbackValue
): Promise<ConversationMessageFeedback> {
  return apiFetch<ConversationMessageFeedback>(
    `/api/chats/${conversationId}/messages/${messageId}/feedback`,
    {
      method: "POST",
      body: JSON.stringify({ value }),
    }
  );
}

export async function patchConversation(
  id: number,
  data: { title?: string; project_id?: string | null }
): Promise<Conversation> {
  return apiFetch<Conversation>(`/api/chats/${id}`, {
    method: "PATCH",
    body: JSON.stringify(data),
  });
}

export async function deleteConversation(id: number): Promise<void> {
  const res = await fetch(`${API_BASE}${proxyPath(`/api/chats/${id}`)}`, {
    method: "DELETE",
    headers: { "Content-Type": "application/json" },
  });
  if (!res.ok) {
    const errBody = await res.text().catch(() => "");
    throw new Error(errBody || `API error ${res.status}`);
  }
}

export async function listArtifacts(params: {
  scope: ArtifactScope;
  projectId?: string;
  kind?: ArtifactKind;
}): Promise<Artifact[]> {
  const qs = new URLSearchParams({ scope: params.scope });
  if (params.projectId) qs.set("project_id", params.projectId);
  if (params.kind) qs.set("kind", params.kind);
  return apiFetch<Artifact[]>(`/api/artifacts?${qs}`);
}

export async function createArtifact(data: {
  scope: ArtifactScope;
  project_id?: string | null;
  kind: ArtifactKind;
  name: string;
  content: string;
  metadata?: Record<string, unknown> | null;
}): Promise<Artifact> {
  return apiFetch<Artifact>("/api/artifacts", {
    method: "POST",
    body: JSON.stringify(data),
  });
}

export async function patchArtifact(
  id: number,
  data: {
    scope?: ArtifactScope;
    project_id?: string | null;
    name?: string;
    content?: string;
    metadata?: Record<string, unknown> | null;
  }
): Promise<Artifact> {
  return apiFetch<Artifact>(`/api/artifacts/${id}`, {
    method: "PATCH",
    body: JSON.stringify(data),
  });
}

export async function deleteArtifact(id: number): Promise<void> {
  const res = await fetch(`${API_BASE}${proxyPath(`/api/artifacts/${id}`)}`, {
    method: "DELETE",
    headers: { "Content-Type": "application/json" },
  });
  if (!res.ok) {
    const errBody = await res.text().catch(() => "");
    throw new Error(errBody || `API error ${res.status}`);
  }
}

// ---------- Files (binary uploads) ----------

export async function uploadFile(args: {
  file: File;
  projectId?: string | null;
  visibility?: FileVisibility;
}): Promise<FileMeta> {
  const form = new FormData();
  form.append("file", args.file);
  form.append("visibility", args.visibility ?? "private");
  if (args.projectId) {
    form.append("project_id", args.projectId);
  }
  // IMPORTANT: do NOT set Content-Type — the browser must set the multipart
  // boundary itself. Manually setting "multipart/form-data" without the
  // boundary breaks server-side parsing.
  const res = await fetch(`${API_BASE}${proxyPath("/api/files")}`, {
    method: "POST",
    body: form,
  });
  if (!res.ok) {
    const errBody = await res.text().catch(() => "");
    throw new Error(errBody || `API error ${res.status}`);
  }
  return res.json() as Promise<FileMeta>;
}

export async function listFiles(args: {
  scope: FileScope;
  projectId?: string;
}): Promise<FileMeta[]> {
  const qs = new URLSearchParams({ scope: args.scope });
  if (args.projectId) qs.set("project_id", args.projectId);
  return apiFetch<FileMeta[]>(`/api/files?${qs}`);
}

export async function getFile(id: number): Promise<FileMeta> {
  return apiFetch<FileMeta>(`/api/files/${id}`);
}

export async function deleteFile(id: number): Promise<void> {
  const res = await fetch(`${API_BASE}${proxyPath(`/api/files/${id}`)}`, {
    method: "DELETE",
    headers: { "Content-Type": "application/json" },
  });
  if (!res.ok) {
    const errBody = await res.text().catch(() => "");
    throw new Error(errBody || `API error ${res.status}`);
  }
}

// ---------- Browser Tests ----------

export async function listBrowserTests(tag?: string): Promise<BrowserTest[]> {
  const qs = tag ? `?tag=${tag}` : "";
  return apiFetch<BrowserTest[]>(`/api/browser-tests${qs}`);
}

export async function createBrowserTest(data: {
  name: string;
  target_url: string;
  instructions: string;
  description?: string;
  assertions?: string[];
  credential_id?: string | null;
  timeout_seconds?: number;
  viewport_width?: number;
  viewport_height?: number;
  tags?: string[];
}): Promise<BrowserTest> {
  return apiFetch<BrowserTest>("/api/browser-tests", {
    method: "POST",
    body: JSON.stringify(data),
  });
}

export async function getBrowserTest(testId: string): Promise<BrowserTest> {
  return apiFetch<BrowserTest>(`/api/browser-tests/${testId}`);
}

export async function deleteBrowserTest(testId: string): Promise<void> {
  const res = await fetch(`${API_BASE}${proxyPath(`/api/browser-tests/${testId}`)}`, {
    method: "DELETE",
    headers: { "Content-Type": "application/json" },
  });
  if (!res.ok) {
    const errBody = await res.text().catch(() => "");
    throw new Error(errBody || `API error ${res.status}`);
  }
}

export async function triggerBrowserTestRun(
  testId: string
): Promise<BrowserTestRun> {
  return apiFetch<BrowserTestRun>(`/api/browser-tests/${testId}/run`, {
    method: "POST",
  });
}

export async function listBrowserTestRuns(
  testId: string
): Promise<BrowserTestRun[]> {
  const res = await apiFetch<{ runs: BrowserTestRun[]; count: number }>(
    `/api/browser-tests/${testId}/runs`
  );
  return res.runs;
}

export function getBrowserTestVideoUrl(runId: string): string {
  return `${API_BASE}${proxyPath(`/api/browser-tests/runs/${runId}/video`)}`;
}

export function getBrowserTestScreenshotUrl(
  runId: string,
  index: number
): string {
  return `${API_BASE}${proxyPath(`/api/browser-tests/runs/${runId}/screenshots/${index}`)}`;
}

export async function listCredentials(): Promise<BrowserTestCredential[]> {
  const res = await apiFetch<{
    credentials: BrowserTestCredential[];
    count: number;
  }>("/api/browser-tests/credentials");
  return res.credentials;
}

export async function createCredential(data: {
  name: string;
  domain: string;
  username: string;
  password: string;
  extra_fields?: Record<string, string>;
}): Promise<BrowserTestCredential> {
  return apiFetch<BrowserTestCredential>("/api/browser-tests/credentials", {
    method: "POST",
    body: JSON.stringify(data),
  });
}

export async function deleteCredential(credId: string): Promise<void> {
  const res = await fetch(
    `${API_BASE}${proxyPath(`/api/browser-tests/credentials/${credId}`)}`,
    { method: "DELETE", headers: { "Content-Type": "application/json" } }
  );
  if (!res.ok) {
    const errBody = await res.text().catch(() => "");
    throw new Error(errBody || `API error ${res.status}`);
  }
}

// ---------- SSE ----------

export function connectSSE(
  sessionId: string,
  onEvent: (event: string, data: unknown) => void,
  onError?: (err: Event) => void
): EventSource {
  // Route through the proxy so the auth token is added server-side.
  // EventSource doesn't support custom headers, but the proxy handles auth.
  const url = `${API_BASE}/api/proxy/chat/${sessionId}/stream`;
  const es = new EventSource(url);

  es.onmessage = (e) => {
    try {
      const data = JSON.parse(e.data);
      onEvent(data._event || "message", data);
    } catch {
      onEvent("message", e.data);
    }
  };

  // Listen for typed events
  for (const type of [
    "thinking",
    "text_delta",
    "tool_call",
    "tool_result",
    "agent_delegate",
    "complete",
    "error",
  ]) {
    es.addEventListener(type, (e: MessageEvent) => {
      try {
        onEvent(type, JSON.parse(e.data));
      } catch {
        onEvent(type, e.data);
      }
    });
  }

  if (onError) {
    es.onerror = onError;
  }

  return es;
}

// ---------- CLI Sessions ----------

export async function listCLISessions(
  tool?: CLISessionTool,
  status?: CLISessionStatus
): Promise<CLISessionResponse[]> {
  const qs = new URLSearchParams();
  if (tool) qs.set("tool", tool);
  if (status) qs.set("status", status);
  const query = qs.toString() ? `?${qs}` : "";
  const res = await apiFetch<CLISessionListResponse>(
    `/api/v1/cli-sessions/${query}`
  );
  return res.sessions;
}

export async function getCLISession(id: string): Promise<CLISessionResponse> {
  return apiFetch<CLISessionResponse>(`/api/v1/cli-sessions/${id}`);
}

export async function createCLISession(data: {
  prompt: string;
  tool?: string;
  name?: string;
  base_branch?: string;
}): Promise<CLISessionResponse> {
  return apiFetch<CLISessionResponse>("/api/v1/cli-sessions/", {
    method: "POST",
    body: JSON.stringify(data),
  });
}

export async function resumeCLISession(
  id: string,
  data: { prompt: string }
): Promise<CLISessionResponse> {
  return apiFetch<CLISessionResponse>(`/api/v1/cli-sessions/${id}/resume`, {
    method: "POST",
    body: JSON.stringify(data),
  });
}

export async function stopCLISession(id: string): Promise<void> {
  const res = await fetch(`${API_BASE}/api/proxy/v1/cli-sessions/${id}/stop`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
  });
  if (!res.ok) {
    const errBody = await res.text().catch(() => "");
    throw new Error(errBody || `API error ${res.status}`);
  }
}

export async function destroyCLISession(id: string): Promise<void> {
  const res = await fetch(`${API_BASE}/api/proxy/v1/cli-sessions/${id}`, {
    method: "DELETE",
    headers: { "Content-Type": "application/json" },
  });
  if (!res.ok) {
    const errBody = await res.text().catch(() => "");
    throw new Error(errBody || `API error ${res.status}`);
  }
}

export function connectCLISSE(
  sessionId: string,
  onEvent: (event: CLIOutputEvent) => void,
  onError?: (err: Event) => void
): EventSource {
  const url = `${API_BASE}/api/proxy/v1/cli-sessions/${sessionId}/stream`;
  const es = new EventSource(url);

  for (const type of ["json", "stdout", "stderr", "exit"] as const) {
    es.addEventListener(type, (e: MessageEvent) => {
      let data: CLIOutputEvent["data"];
      if (type === "json") {
        try {
          data = JSON.parse(e.data);
        } catch {
          data = e.data;
        }
      } else if (type === "exit") {
        data = Number(e.data) || 0;
      } else {
        data = e.data;
      }
      onEvent({ type, data, timestamp: Date.now() / 1000 });
    });
  }

  if (onError) {
    es.onerror = onError;
  }

  return es;
}

// ---------- Projects ----------

export async function listProjects(): Promise<Project[]> {
  return apiFetch<Project[]>("/api/projects/");
}

export async function getProject(id: string): Promise<Project> {
  return apiFetch<Project>(`/api/projects/${id}`);
}

export async function createProject(data: {
  project_slug: string;
  name?: string;
  description?: string;
  linear_binding_mode?: "none" | "attach" | "create";
  linear_project_id?: string;
  linear_project_name?: string;
  linear_project_description?: string;
  linear_team_id?: string;
  github_repo_full_name?: string;
  github_repo_id?: number;
  github_default_branch?: string;
}): Promise<Project> {
  return apiFetch<Project>("/api/projects/", {
    method: "POST",
    body: JSON.stringify(data),
  });
}

export async function updateProject(
  id: string,
  data: Partial<Project> & {
    linear_binding_mode?: "none" | "attach" | "create";
    linear_project_name?: string;
    linear_project_description?: string;
  }
): Promise<Project> {
  return apiFetch<Project>(`/api/projects/${id}`, {
    method: "PATCH",
    body: JSON.stringify(data),
  });
}

export async function listProjectMembers(projectId: string): Promise<ProjectMember[]> {
  return apiFetch<ProjectMember[]>(`/api/projects/${projectId}/members`);
}

export async function listProjectMemberCandidates(
  projectId: string,
  query = ""
): Promise<ProjectMemberCandidate[]> {
  const qs = query ? `?q=${encodeURIComponent(query)}` : "";
  return apiFetch<ProjectMemberCandidate[]>(
    `/api/projects/${projectId}/member-candidates${qs}`
  );
}

export async function addProjectMember(
  projectId: string,
  data: { user_id?: string; email?: string; role: ProjectRole }
): Promise<ProjectMember> {
  return apiFetch<ProjectMember>(`/api/projects/${projectId}/members`, {
    method: "POST",
    body: JSON.stringify(data),
  });
}

export async function removeProjectMember(projectId: string, userId: string): Promise<void> {
  const res = await fetch(`${API_BASE}${proxyPath(`/api/projects/${projectId}/members/${userId}`)}`, {
    method: "DELETE",
    headers: { "Content-Type": "application/json" },
  });
  if (!res.ok) {
    const body = await res.text().catch(() => "");
    throw new Error(body || `API error ${res.status}`);
  }
}

// ---------- Project Integrations & Scoped Queries ----------

export async function listIntegrations(
  projectId: string
): Promise<ProjectIntegration[]> {
  return apiFetch<ProjectIntegration[]>(
    `/api/projects/${projectId}/integrations`
  );
}

export async function addIntegration(
  projectId: string,
  data:
    | { type: "linear"; linear_project_id: string; linear_team_id: string }
    | {
        type: "github";
        repo_full_name: string;
        repo_id: number;
        default_branch?: string;
      }
    | {
        type: "notion";
        workspace_id: string;
        workspace_name?: string;
        notion_token: string;
      }
): Promise<ProjectIntegration> {
  return apiFetch<ProjectIntegration>(
    `/api/projects/${projectId}/integrations`,
    {
      method: "POST",
      body: JSON.stringify(data),
    }
  );
}

export async function updateIntegration(
  projectId: string,
  integrationId: string,
  data: Record<string, unknown>
): Promise<ProjectIntegration> {
  return apiFetch<ProjectIntegration>(
    `/api/projects/${projectId}/integrations/${integrationId}`,
    {
      method: "PATCH",
      body: JSON.stringify(data),
    }
  );
}

export async function deleteIntegration(
  projectId: string,
  integrationId: string
): Promise<void> {
  const res = await fetch(
    `${API_BASE}${proxyPath(`/api/projects/${projectId}/integrations/${integrationId}`)}`,
    { method: "DELETE", headers: { "Content-Type": "application/json" } }
  );
  if (!res.ok) {
    const errBody = await res.text().catch(() => "");
    throw new Error(errBody || `API error ${res.status}`);
  }
}

export async function listProjectSessions(
  projectId: string,
  params?: { page?: number; per_page?: number; status?: string }
): Promise<CLISessionResponse[]> {
  const searchParams = new URLSearchParams();
  if (params?.page) searchParams.set("page", String(params.page));
  if (params?.per_page) searchParams.set("per_page", String(params.per_page));
  if (params?.status) searchParams.set("status", params.status);
  const qs = searchParams.toString();
  const res = await apiFetch<{ items: CLISessionResponse[]; total: number }>(
    `/api/projects/${projectId}/sessions${qs ? `?${qs}` : ""}`
  );
  return res.items;
}

export async function listProjectTasks(
  projectId: string,
  params?: { page?: number; per_page?: number; status?: string }
): Promise<TaskResponse[]> {
  const searchParams = new URLSearchParams();
  if (params?.page) searchParams.set("page", String(params.page));
  if (params?.per_page) searchParams.set("per_page", String(params.per_page));
  if (params?.status) searchParams.set("status", params.status);
  const qs = searchParams.toString();
  const res = await apiFetch<{ items: TaskResponse[]; total: number }>(
    `/api/projects/${projectId}/tasks${qs ? `?${qs}` : ""}`
  );
  return res.items;
}

export async function listGitHubRepos(opts?: {
  installationId?: number;
  page?: number;
  perPage?: number;
}): Promise<GitHubRepo[]> {
  const params = new URLSearchParams();
  if (opts?.installationId !== undefined) {
    params.set("installation_id", String(opts.installationId));
  }
  if (opts?.page !== undefined) params.set("page", String(opts.page));
  if (opts?.perPage !== undefined) params.set("per_page", String(opts.perPage));
  const qs = params.toString();
  return apiFetch<GitHubRepo[]>(
    `/api/github-app/repos${qs ? `?${qs}` : ""}`
  );
}

// ---------- Linear ----------

export async function getLinearOAuthStatus(): Promise<LinearOAuthStatus> {
  return apiFetch<LinearOAuthStatus>("/api/linear/oauth/status");
}

export async function getLinearOAuthUrl(
  returnTo?: string
): Promise<{ authorize_url: string }> {
  const qs = returnTo ? `?return_to=${encodeURIComponent(returnTo)}` : "";
  return apiFetch<{ authorize_url: string }>(`/api/linear/oauth/authorize${qs}`);
}

export async function disconnectLinear(): Promise<void> {
  const res = await fetch(
    `${API_BASE}${proxyPath("/api/linear/oauth/disconnect")}`,
    { method: "DELETE", headers: { "Content-Type": "application/json" } }
  );
  if (!res.ok) {
    const errBody = await res.text().catch(() => "");
    throw new Error(errBody || `API error ${res.status}`);
  }
}

export async function getLinearAdminConfig(): Promise<LinearAdminConfig> {
  return apiFetch<LinearAdminConfig>("/api/linear/admin/config");
}

export async function saveLinearAdminConfig(data: {
  client_id: string;
  client_secret: string;
  redirect_uri?: string;
  webhook_secret?: string;
}): Promise<LinearAdminConfig> {
  return apiFetch<LinearAdminConfig>("/api/linear/admin/config", {
    method: "PUT",
    body: JSON.stringify(data),
  });
}

export async function getLinearTeams(): Promise<LinearTeam[]> {
  return apiFetch<LinearTeam[]>("/api/linear/teams");
}

export async function getLinearProjects(
  teamId?: string
): Promise<LinearProject[]> {
  const qs = teamId ? `?team_id=${encodeURIComponent(teamId)}` : "";
  return apiFetch<LinearProject[]>(`/api/linear/projects${qs}`);
}

export async function getLinearProject(
  linearProjectId: string
): Promise<LinearProject> {
  return apiFetch<LinearProject>(`/api/linear/projects/${linearProjectId}`);
}

export async function getLinearUsers(teamId?: string): Promise<LinearUser[]> {
  const qs = teamId ? `?team_id=${encodeURIComponent(teamId)}` : "";
  return apiFetch<LinearUser[]>(`/api/linear/users${qs}`);
}

export async function getLinearLabels(teamId: string): Promise<LinearLabel[]> {
  return apiFetch<LinearLabel[]>(`/api/linear/labels/${teamId}`);
}

export async function getLinearWorkflowStates(
  teamId: string
): Promise<LinearWorkflowState[]> {
  return apiFetch<LinearWorkflowState[]>(
    `/api/linear/workflow-states/${teamId}`
  );
}

export async function getLinearBoard(
  projectId: string
): Promise<LinearBoardResponse> {
  return apiFetch<LinearBoardResponse>(
    `/api/linear/projects/${projectId}/board`
  );
}

export async function listLinearIssues(
  projectId: string,
  stateId?: string
): Promise<LinearIssue[]> {
  const qs = stateId ? `?state_id=${encodeURIComponent(stateId)}` : "";
  return apiFetch<LinearIssue[]>(
    `/api/linear/projects/${projectId}/issues${qs}`
  );
}

export async function getLinearIssue(issueId: string): Promise<LinearIssue> {
  return apiFetch<LinearIssue>(`/api/linear/issues/${issueId}`);
}

export async function createLinearIssue(data: {
  title: string;
  description?: string;
  team_id: string;
  state_id?: string;
  assignee_id?: string;
  priority?: number;
  project_id?: string;
  label_ids?: string[];
}): Promise<LinearIssue> {
  return apiFetch<LinearIssue>("/api/linear/issues", {
    method: "POST",
    body: JSON.stringify(data),
  });
}

export async function updateLinearIssue(
  issueId: string,
  data: Partial<LinearIssue>
): Promise<LinearIssue> {
  return apiFetch<LinearIssue>(`/api/linear/issues/${issueId}`, {
    method: "PATCH",
    body: JSON.stringify(data),
  });
}

export async function moveLinearIssue(
  issueId: string,
  data: { state_id: string; sort_order?: number }
): Promise<LinearIssue> {
  return apiFetch<LinearIssue>(`/api/linear/issues/${issueId}/state`, {
    method: "PATCH",
    body: JSON.stringify(data),
  });
}

export async function syncLinearProject(
  projectId: string
): Promise<{ status: string }> {
  return apiFetch<{ status: string }>(`/api/linear/sync/${projectId}`, {
    method: "POST",
  });
}

// ---------- Slack ----------

export async function getSlackOAuthStatus(): Promise<SlackOAuthStatus> {
  return apiFetch<SlackOAuthStatus>("/api/slack/oauth/status");
}

export async function getSlackOAuthUrl(
  returnTo?: string
): Promise<{ authorize_url: string }> {
  const qs = returnTo ? `?return_to=${encodeURIComponent(returnTo)}` : "";
  return apiFetch<{ authorize_url: string }>(`/api/slack/oauth/authorize${qs}`);
}

export async function disconnectSlack(): Promise<void> {
  const res = await fetch(
    `${API_BASE}${proxyPath("/api/slack/oauth/disconnect")}`,
    { method: "DELETE", headers: { "Content-Type": "application/json" } }
  );
  if (!res.ok) {
    const errBody = await res.text().catch(() => "");
    throw new Error(errBody || `API error ${res.status}`);
  }
}

export async function getSlackAdminConfig(): Promise<SlackAdminConfig> {
  return apiFetch<SlackAdminConfig>("/api/slack/admin/config");
}

export async function saveSlackAdminConfig(data: {
  client_id: string;
  client_secret: string;
  signing_secret?: string;
  redirect_uri?: string;
  bot_scopes?: string;
  user_scopes?: string;
}): Promise<SlackAdminConfig> {
  return apiFetch<SlackAdminConfig>("/api/slack/admin/config", {
    method: "PUT",
    body: JSON.stringify(data),
  });
}

export async function getSlackChannels(): Promise<SlackChannel[]> {
  return apiFetch<SlackChannel[]>("/api/slack/channels");
}

// ---------- GitHub App ----------

export async function getGitHubAppAdminConfig(): Promise<GitHubAppAdminConfig> {
  return apiFetch<GitHubAppAdminConfig>("/api/github-app/admin/config");
}

export async function createGitHubAppManifest(body: {
  name: string;
  url: string;
  redirect_url: string;
  hook_url?: string;
}): Promise<{ manifest: Record<string, unknown>; state: string }> {
  return apiFetch<{ manifest: Record<string, unknown>; state: string }>(
    "/api/github-app/admin/manifest",
    {
      method: "POST",
      body: JSON.stringify(body),
    }
  );
}

export async function getGitHubAppInstallUrl(): Promise<{ install_url: string }> {
  return apiFetch<{ install_url: string }>("/api/github-app/install");
}

export async function listGitHubAppInstallations(): Promise<
  GitHubAppInstallation[]
> {
  return apiFetch<GitHubAppInstallation[]>("/api/github-app/installations");
}

export async function setPrimaryGitHubAppInstallation(
  installationId: number
): Promise<void> {
  await apiFetch<Record<string, unknown>>(
    `/api/github-app/installations/${installationId}/primary`,
    { method: "POST" }
  );
}

export async function unlinkGitHubAppInstallation(
  installationId: number
): Promise<void> {
  const res = await fetch(
    `${API_BASE}${proxyPath(`/api/github-app/installations/${installationId}`)}`,
    { method: "DELETE", headers: { "Content-Type": "application/json" } }
  );
  if (!res.ok) {
    const errBody = await res.text().catch(() => "");
    throw new Error(errBody || `API error ${res.status}`);
  }
}

export async function listGitHubAppRepos(
  installationId?: number
): Promise<GitHubRepo[]> {
  const qs = installationId ? `?installation_id=${installationId}` : "";
  return apiFetch<GitHubRepo[]>(`/api/github-app/repos${qs}`);
}

export async function getGitHubAppRepoContents(
  owner: string,
  repo: string,
  path: string,
  opts?: { installation_id?: number; ref?: string }
): Promise<GitHubContent[] | GitHubContent> {
  const qs = new URLSearchParams();
  if (opts?.installation_id) {
    qs.set("installation_id", String(opts.installation_id));
  }
  if (opts?.ref) {
    qs.set("ref", opts.ref);
  }
  const query = qs.toString() ? `?${qs}` : "";
  return apiFetch<GitHubContent[] | GitHubContent>(
    `/api/github-app/repos/${owner}/${repo}/contents/${path}${query}`
  );
}

// ---------- Devin ----------

export async function getDevinStatus(): Promise<DevinConnectionStatus> {
  return apiFetch<DevinConnectionStatus>("/api/devin/status");
}

export async function connectDevin(apiKey: string): Promise<{ status: string; devin_org_id: string; devin_principal_name: string }> {
  return apiFetch<{ status: string; devin_org_id: string; devin_principal_name: string }>("/api/devin/connect", {
    method: "POST",
    body: JSON.stringify({ api_key: apiKey }),
  });
}

export async function disconnectDevin(): Promise<void> {
  await apiFetch<Record<string, never>>("/api/devin/disconnect", {
    method: "DELETE",
  });
}
