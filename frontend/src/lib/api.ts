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
  MemoryEntry,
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
  DocumentMeta,
  DocVisibility,
  FileMeta,
  FileScope,
  FileVisibility,
  ProjectMember,
  ProjectMemberCandidate,
  ProjectRole,
  GitHubRepo,
  LinearTeam,
  LinearProject,
  LinearUser,
  LinearLabel,
  LinearWorkflowState,
  LinearIssue,
  LinearIssueListResponse,
  LinearIssueSummaryListResponse,
  LinearBoardResponse,
  LinearBoardSummaryResponse,
  GitHubAppInstallation,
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
  Todo,
  TodoCreatePayload,
} from "./types";

// ---------- Tasks ----------
//
// The legacy global `listTasks`/`createTask` helpers were retired in PR 2
// of the tasks-linear-sync stack — the global `/api/tasks` endpoint they
// hit no longer exists. Tasks are now project-scoped; the per-project
// client helpers (`listProjectTasks`, `createProjectTask`, etc.) are
// added in PR 3 alongside the kanban UI.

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

/**
 * An ordered slice of an assistant message's body, in model-emission
 * order. The backend persists this array on assistant messages and the
 * SSE consumer rebuilds the identical shape live so the streaming view
 * matches the reloaded view.
 *
 *   - ``text``      — a run of markdown text accumulated from
 *     ``message.delta`` events.
 *   - ``tool_call`` — a MERGED tool invocation: ``arguments`` from the
 *     ``tool.start`` event and ``result`` / ``error`` from the matching
 *     ``tool.result`` event (matched by ``call_id``).
 *
 * The graph-grounding pseudo-tool (``call_id === "graph-grounding"``)
 * and structured-brief envelopes are EXCLUDED from this array — they
 * keep flowing through ``ConversationMessage.tool_calls`` for grounding
 * and brief extraction.
 */
export type ContentBlock =
  | { type: "text"; text: string }
  | {
      type: "tool_call";
      call_id: string;
      tool_name: string;
      arguments: Record<string, unknown>;
      result: unknown | null;
      error: { type: string; message: string } | null;
    };

export interface ConversationMessage {
  id: number;
  conversation_id: number;
  author_user_id?: string | null;
  role: "user" | "assistant" | "tool";
  content: string;
  // Ordered, interleaved body of an assistant message. Present on
  // assistant messages from the SSE stream (rebuilt live) and from the
  // persisted API. Null/absent on legacy messages — callers fall back
  // to rendering ``content`` through the markdown renderer.
  content_blocks?: ContentBlock[] | null;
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

// ---------- Multi-binding project create inputs (ADR 0026) ----------
//
// Send LISTS — every entry becomes its own binding, no "primary", full
// fan-out. The legacy single-value fields are still accepted as back-compat
// shims (folded in as one extra binding) but new UI should use the lists.

/** One GitHub repo binding in a create request. */
export interface GitHubBindingInput {
  repo_full_name: string;
  repo_id: number;
  default_branch?: string;
  label?: string;
}

/** One Linear binding in a create request. */
export interface LinearBindingInput {
  /** "attach" binds an existing project; "create" mints a new one on the team. */
  binding_mode?: "attach" | "create";
  linear_project_id?: string;
  linear_project_name?: string;
  linear_project_description?: string;
  linear_team_id?: string;
  label?: string;
}

/** One Notion workspace binding in a create request. */
export interface NotionBindingInput {
  workspace_id: string;
  workspace_name?: string;
  notion_token: string;
  label?: string;
}

/** One Slack channel binding in a create request. */
export interface SlackBindingInput {
  channel_id: string;
  channel_name?: string;
  label?: string;
}

export interface CreateProjectInput {
  project_slug: string;
  name?: string;
  description?: string;
  // Canonical list-based bindings (multi-binding).
  github_repos?: GitHubBindingInput[];
  linear_bindings?: LinearBindingInput[];
  notion_workspaces?: NotionBindingInput[];
  slack_channels?: SlackBindingInput[];
  workspace_root?: string;
  branch_name?: string;
  // Legacy single-binding shims (back-compat; prefer the lists above).
  linear_binding_mode?: "none" | "attach" | "create";
  linear_project_id?: string;
  linear_project_name?: string;
  linear_project_description?: string;
  linear_team_id?: string;
  github_repo_full_name?: string;
  github_repo_id?: number;
  github_default_branch?: string;
}

export async function createProject(data: CreateProjectInput): Promise<Project> {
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

/**
 * Add ONE integration binding to a project (multi-binding, ADR 0026).
 *
 * Adding a second binding of the same type is allowed — there is no
 * one-per-type rejection. `label` is an optional per-binding display name.
 */
export type AddIntegrationInput =
  | {
      type: "linear";
      linear_project_id: string;
      linear_team_id: string;
      label?: string;
    }
  | {
      type: "github";
      repo_full_name: string;
      repo_id: number;
      default_branch?: string;
      label?: string;
    }
  | {
      type: "notion";
      workspace_id: string;
      workspace_name?: string;
      notion_token: string;
      label?: string;
    }
  | {
      type: "slack";
      channel_id: string;
      channel_name?: string;
      label?: string;
    };

export async function addIntegration(
  projectId: string,
  data: AddIntegrationInput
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

// ---------- Notion workspace picker / sync ----------

/** One browseable page or database returned by the Notion picker. */
export interface NotionPickerItem {
  id: string;
  object: "page" | "database" | string;
  title: string;
  url?: string | null;
  last_edited_time?: string | null;
  selected: boolean;
}

export interface NotionPickerResponse {
  integration_id: string;
  workspace_id: string;
  query: string;
  results: NotionPickerItem[];
}

export interface NotionSyncStatus {
  integration_id: string;
  workspace_id: string;
  workspace_name: string;
  selected_page_ids: string[];
  total_events: number;
  processed_events: number;
  pending_events: number;
  failed_events: number;
  last_enqueued_at: string | null;
  last_processed_at: string | null;
}

export interface NotionResyncResult {
  integration_id: string;
  workspace_id: string;
  status: string;
  scope: "all" | "selected" | string;
  page_count: number;
}

/**
 * Browse/search the pages & databases a Notion workspace binding can see.
 * The server proxies the Notion search API with the binding's stored token
 * (which never reaches the browser). Items already selected are flagged.
 */
export async function searchNotionWorkspace(
  projectId: string,
  integrationId: string,
  opts: { q?: string; kind?: "page" | "database" } = {}
): Promise<NotionPickerResponse> {
  const params = new URLSearchParams();
  if (opts.q) params.set("q", opts.q);
  if (opts.kind) params.set("kind", opts.kind);
  const qs = params.toString() ? `?${params.toString()}` : "";
  return apiFetch<NotionPickerResponse>(
    `/api/projects/${projectId}/notion/${integrationId}/search${qs}`
  );
}

/** Fetch the ingest sync status (counts + last sync times) for a binding. */
export async function getNotionSyncStatus(
  projectId: string,
  integrationId: string
): Promise<NotionSyncStatus> {
  return apiFetch<NotionSyncStatus>(
    `/api/projects/${projectId}/notion/${integrationId}/sync-status`
  );
}

/** Trigger a manual resync of a Notion workspace binding. */
export async function resyncNotionWorkspace(
  projectId: string,
  integrationId: string
): Promise<NotionResyncResult> {
  return apiFetch<NotionResyncResult>(
    `/api/projects/${projectId}/notion/${integrationId}/resync`,
    { method: "POST" }
  );
}

export interface ProjectPageResponse<T> {
  items: T[];
  total: number;
  page: number;
  per_page: number;
  cursor?: string | null;
  next_cursor?: string | null;
}

export type ProjectSessionSummary = Pick<
  CLISessionResponse,
  "session_id" | "tool" | "name" | "status" | "branch" | "created_at"
>;

export interface ProjectTaskSummary {
  id: string;
  title: string;
  description: string | null;
  status: string;
  assignee: string | null;
  updated_at: string | null;
}

export async function listProjectSessions(
  projectId: string,
  params: {
    page?: number;
    per_page?: number;
    cursor?: string;
    status?: string;
    view: "summary";
  }
): Promise<ProjectPageResponse<ProjectSessionSummary>>;
export async function listProjectSessions(
  projectId: string,
  params?: {
    page?: number;
    per_page?: number;
    cursor?: string;
    status?: string;
    view?: undefined;
  }
): Promise<ProjectPageResponse<CLISessionResponse>>;
export async function listProjectSessions(
  projectId: string,
  params?: {
    page?: number;
    per_page?: number;
    cursor?: string;
    status?: string;
    view?: "summary";
  }
): Promise<ProjectPageResponse<CLISessionResponse | ProjectSessionSummary>> {
  const searchParams = new URLSearchParams();
  if (params?.page) searchParams.set("page", String(params.page));
  if (params?.per_page) searchParams.set("per_page", String(params.per_page));
  if (params?.cursor) searchParams.set("cursor", params.cursor);
  if (params?.status) searchParams.set("status", params.status);
  if (params?.view) searchParams.set("view", params.view);
  const qs = searchParams.toString();
  return apiFetch<ProjectPageResponse<CLISessionResponse | ProjectSessionSummary>>(
    `/api/projects/${projectId}/sessions${qs ? `?${qs}` : ""}`
  );
}

export async function listProjectTasks(
  projectId: string,
  params: {
    page?: number;
    per_page?: number;
    cursor?: string;
    status?: string;
    include_canceled?: boolean;
    view: "summary";
  }
): Promise<ProjectPageResponse<ProjectTaskSummary>>;
export async function listProjectTasks(
  projectId: string,
  params?: {
    page?: number;
    per_page?: number;
    cursor?: string;
    status?: string;
    include_canceled?: boolean;
    view?: undefined;
  }
): Promise<ProjectPageResponse<TaskResponse>>;
export async function listProjectTasks(
  projectId: string,
  params?: {
    page?: number;
    per_page?: number;
    cursor?: string;
    status?: string;
    include_canceled?: boolean;
    view?: "summary";
  }
): Promise<ProjectPageResponse<TaskResponse | ProjectTaskSummary>> {
  const searchParams = new URLSearchParams();
  if (params?.page) searchParams.set("page", String(params.page));
  if (params?.per_page) searchParams.set("per_page", String(params.per_page));
  if (params?.cursor) searchParams.set("cursor", params.cursor);
  if (params?.status) searchParams.set("status", params.status);
  if (params?.include_canceled !== undefined) {
    searchParams.set("include_canceled", String(params.include_canceled));
  }
  if (params?.view) searchParams.set("view", params.view);
  const qs = searchParams.toString();
  return apiFetch<ProjectPageResponse<TaskResponse | ProjectTaskSummary>>(
    `/api/projects/${projectId}/tasks${qs ? `?${qs}` : ""}`
  );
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

interface LinearSummaryViewOptions {
  view: "summary";
  perColumnLimit?: number;
}

export async function getLinearBoard(projectId: string): Promise<LinearBoardResponse>;
export async function getLinearBoard(
  projectId: string,
  options: LinearSummaryViewOptions
): Promise<LinearBoardSummaryResponse>;
export async function getLinearBoard(
  projectId: string,
  options?: LinearSummaryViewOptions
): Promise<LinearBoardResponse | LinearBoardSummaryResponse> {
  const params = new URLSearchParams();
  if (options?.view) params.set("view", options.view);
  if (options?.perColumnLimit) {
    params.set("per_column_limit", String(options.perColumnLimit));
  }
  const qs = params.toString() ? `?${params.toString()}` : "";
  return apiFetch<LinearBoardResponse | LinearBoardSummaryResponse>(
    `/api/linear/projects/${projectId}/board${qs}`
  );
}

interface ListLinearIssuesOptions {
  stateId?: string;
  limit?: number;
  cursor?: string | null;
  page?: number;
  q?: string;
  view?: "summary";
}

export async function listLinearIssues(
  projectId: string,
  stateId?: string
): Promise<LinearIssue[]>;
export async function listLinearIssues(
  projectId: string,
  options: ListLinearIssuesOptions & { view: "summary" }
): Promise<LinearIssueSummaryListResponse>;
export async function listLinearIssues(
  projectId: string,
  options: ListLinearIssuesOptions & { view?: undefined }
): Promise<LinearIssueListResponse>;
export async function listLinearIssues(
  projectId: string,
  stateOrOptions?: string | ListLinearIssuesOptions
): Promise<LinearIssue[] | LinearIssueListResponse | LinearIssueSummaryListResponse> {
  const params = new URLSearchParams();
  if (stateOrOptions === undefined || typeof stateOrOptions === "string") {
    if (typeof stateOrOptions === "string") {
      params.set("state_id", stateOrOptions);
    }
    const qs = params.toString();
    return apiFetch<LinearIssue[]>(
      `/api/linear/projects/${projectId}/issues${qs ? `?${qs}` : ""}`
    );
  }

  if (stateOrOptions?.stateId) params.set("state_id", stateOrOptions.stateId);
  if (stateOrOptions?.limit !== undefined) params.set("limit", String(stateOrOptions.limit));
  if (stateOrOptions?.cursor) params.set("cursor", stateOrOptions.cursor);
  if (stateOrOptions?.page !== undefined) params.set("page", String(stateOrOptions.page));
  if (stateOrOptions?.q) params.set("q", stateOrOptions.q);
  if (stateOrOptions?.view) params.set("view", stateOrOptions.view);
  const qs = params.toString();
  return apiFetch<LinearIssueListResponse | LinearIssueSummaryListResponse>(
    `/api/linear/projects/${projectId}/issues${qs ? `?${qs}` : ""}`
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

export async function getSlackChannels(): Promise<SlackChannel[]> {
  return apiFetch<SlackChannel[]>("/api/slack/channels");
}

// ---------- GitHub App ----------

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

// ---------- To-dos (project 016) ----------
// All routes are owner-scoped server-side; the caller identity is the
// proxy-forwarded user, so no owner id is sent from the browser.

export async function listTodos(opts?: {
  status?: string;
  includeTerminal?: boolean;
}): Promise<Todo[]> {
  const qs = new URLSearchParams();
  if (opts?.status) qs.set("status", opts.status);
  if (opts?.includeTerminal) qs.set("include_terminal", "true");
  const query = qs.toString() ? `?${qs}` : "";
  return apiFetch<Todo[]>(`/api/todos${query}`);
}

export async function createTodo(data: TodoCreatePayload): Promise<Todo> {
  return apiFetch<Todo>("/api/todos", {
    method: "POST",
    body: JSON.stringify(data),
  });
}

export async function completeTodo(todoId: string): Promise<Todo> {
  return apiFetch<Todo>(`/api/todos/${todoId}/complete`, { method: "POST" });
}

export async function snoozeTodo(
  todoId: string,
  deferUntil: string
): Promise<Todo> {
  return apiFetch<Todo>(`/api/todos/${todoId}/snooze`, {
    method: "POST",
    body: JSON.stringify({ defer_until: deferUntil }),
  });
}

export async function dismissTodo(todoId: string): Promise<Todo> {
  return apiFetch<Todo>(`/api/todos/${todoId}/dismiss`, { method: "POST" });
}

// ---------- Documents (hosted markdown / HTML) ----------

export async function listDocuments(args: {
  projectId: string;
}): Promise<DocumentMeta[]> {
  const qs = new URLSearchParams({ project_id: args.projectId });
  return apiFetch<DocumentMeta[]>(`/api/documents?${qs}`);
}

export async function uploadDocument(args: {
  projectId: string;
  file: File;
  name?: string;
  repoFullName?: string | null;
  visibility?: DocVisibility;
}): Promise<DocumentMeta> {
  const form = new FormData();
  form.append("project_id", args.projectId);
  form.append("file", args.file);
  form.append("visibility", args.visibility ?? "project");
  if (args.name) {
    form.append("name", args.name);
  }
  if (args.repoFullName) {
    form.append("repo_full_name", args.repoFullName);
  }
  // IMPORTANT: do NOT set Content-Type — the browser must set the multipart
  // boundary itself. Manually setting "multipart/form-data" without the
  // boundary breaks server-side parsing.
  const res = await fetch(`${API_BASE}${proxyPath("/api/documents")}`, {
    method: "POST",
    body: form,
  });
  if (!res.ok) {
    const errBody = await res.text().catch(() => "");
    throw new Error(errBody || `API error ${res.status}`);
  }
  return res.json() as Promise<DocumentMeta>;
}

export async function updateDocument(
  id: string,
  data: {
    name?: string;
    visibility?: DocVisibility;
    repoFullName?: string | null;
  }
): Promise<DocumentMeta> {
  const body: Record<string, unknown> = {};
  if (data.name !== undefined) body.name = data.name;
  if (data.visibility !== undefined) body.visibility = data.visibility;
  if (data.repoFullName !== undefined) body.repo_full_name = data.repoFullName;
  return apiFetch<DocumentMeta>(`/api/documents/${id}`, {
    method: "PATCH",
    body: JSON.stringify(body),
  });
}

export async function deleteDocument(id: string): Promise<void> {
  const res = await fetch(`${API_BASE}${proxyPath(`/api/documents/${id}`)}`, {
    method: "DELETE",
    headers: { "Content-Type": "application/json" },
  });
  if (!res.ok) {
    const errBody = await res.text().catch(() => "");
    throw new Error(errBody || `API error ${res.status}`);
  }
}

// Proxy URLs for rendered document content. These return a full sanitized
// HTML page from the backend; used as the `src` of an iframe or opened in a
// new tab. Routed through /api/proxy/* so the auth token is injected
// server-side and never reaches the browser.
export function documentContentProxyPath(id: string): string {
  return `${API_BASE}${proxyPath(`/api/documents/${id}/content`)}`;
}

export function documentContentByTokenProxyPath(token: string): string {
  return `${API_BASE}${proxyPath(
    `/api/documents/by-token/${token}/content`
  )}`;
}
