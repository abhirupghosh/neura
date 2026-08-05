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
  session_id: string;
  title: string;
  created_at: string;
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

export interface OrgBrainEntity {
  id: string;
  tenant_id: string;
  entity_type: string;
  slug: string;
  display_name: string;
  aliases: string[];
  properties: Record<string, unknown>;
  compiled_truth_dirty: boolean;
  last_refresh_at: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export type PrCompanionReadinessStatus =
  | "ready"
  | "approved_with_comments"
  | "awaiting_approval"
  | "not_ready"
  | "blocked";

export interface PrCompanionSource {
  id: string;
  source_system: string;
  source_label?: string | null;
  metadata?: string | null;
  timestamp?: string | null;
  excerpt: string;
  source_url?: string | null;
  confidence?: number | null;
  status?: "default" | "low-confidence" | "contradicted";
}

export interface PrCompanionClaim {
  id: string;
  text: string;
  sources: PrCompanionSource[];
}

export interface PrCompanionReadiness {
  status: PrCompanionReadinessStatus;
  title: string;
  blockers: string[];
  approvals: number;
  changes_requested: number;
  merge_conflicts: boolean;
  greptile_score: number | null;
  browser_test_status: string | null;
}

export interface PrCompanionTimelineEvent {
  id: string;
  occurred_at: string | null;
  title: string;
  description: string | null;
  source: PrCompanionSource | null;
}

export interface PrCompanionLinkedItem {
  id: string;
  title: string;
  description: string | null;
  status: string | null;
  url: string | null;
  sources: PrCompanionSource[];
}

export interface PrCompanionTestMedia {
  id: string;
  title: string;
  status: string | null;
  caption: string | null;
  media_url: string | null;
  content_type?: string | null;
  media_kind?: "image" | "video" | null;
  greptile_score: number | null;
  sources: PrCompanionSource[];
}

export interface PrCompanionDiscussion {
  id: string;
  title: string;
  location: string | null;
  occurred_at: string | null;
  url: string | null;
  sources: PrCompanionSource[];
}

export interface PrCompanionAddendum {
  id: string;
  text: string;
  reason: string | null;
  sources: PrCompanionSource[];
}

export interface PrCompanion {
  number: number;
  title: string;
  repository: string | null;
  author: string | null;
  state: string;
  base_branch: string | null;
  head_branch: string | null;
  opened_at: string | null;
  updated_at: string | null;
  commit_count: number | null;
  github_url: string | null;
  readiness: PrCompanionReadiness | null;
  evidence_timeline: PrCompanionTimelineEvent[];
  linked_work: PrCompanionLinkedItem[];
  artifacts: PrCompanionLinkedItem[];
  test_media: PrCompanionTestMedia[];
  discussed_in: PrCompanionDiscussion[];
  compiled_summary: PrCompanionClaim[];
  per_asker_addenda: PrCompanionAddendum[];
}

export type AdminPurgeMode = "crypto_shred" | "tombstone" | "both";

export type AdminPurgeLegalBasis =
  | "gdpr_erasure_request"
  | "user_privacy_request"
  | "security_incident"
  | "internal_test"
  | "other";

export interface AdminPurgeTargetUser {
  id: string;
  email: string;
  name: string;
  role: string;
  is_active: boolean;
}

export interface AdminPurgeImpact {
  entity_count: number;
  edge_count: number;
  audit_count: number;
  projection_count: number;
  embedding_count: number;
  redaction_count: number;
}

export interface AdminPurgePreviewResponse {
  target_user: AdminPurgeTargetUser;
  mode: AdminPurgeMode;
  impact: AdminPurgeImpact;
  safe_to_preview: boolean;
}

export interface AdminPurgeExecuteResponse {
  redaction_id: string;
  redaction_ref: string;
  target_user: AdminPurgeTargetUser;
  mode: AdminPurgeMode;
  impact: AdminPurgeImpact;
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

// Browser testing
export interface BrowserTest {
  id: string;
  name: string;
  description: string;
  target_url: string;
  instructions: string;
  assertions: string[];
  credential_id: string | null;
  timeout_seconds: number;
  viewport_width: number;
  viewport_height: number;
  tags: string[];
  created_by: string;
  created_at: string;
  updated_at: string;
}

export interface BrowserTestRun {
  id: string;
  test_id: string;
  status: "pending" | "running" | "passed" | "failed" | "errored" | "cancelled";
  trigger: "manual" | "webhook" | "api";
  trigger_source: string;
  video_path: string;
  screenshots: string[];
  report: BrowserTestReport;
  error_message: string;
  duration_ms: number | null;
  session_id: string;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
}

export interface BrowserTestReport {
  target_url?: string;
  started_at?: string;
  completed_at?: string;
  result?: "passed" | "failed";
  steps?: { index: number; instruction: string; status: string }[];
  assertions?: AssertionResult[];
}

export interface AssertionResult {
  assertion: string;
  passed: boolean;
}

export interface BrowserTestCredential {
  id: string;
  name: string;
  domain: string;
  created_by: string;
  created_at: string;
}

// ---------- Meeting Intelligence ----------

export interface MeetingAttendee {
  id: string;
  name: string;
  role?: string;
}

export interface MeetingDecision {
  id: string;
  title: string;
  status?: string;
}

export interface MeetingSourceLink {
  label: string;
  url?: string;
  source_system?: string;
}

export interface MeetingLinearIssue {
  id: string;
  identifier: string;
  title: string;
  url?: string;
  labels?: string[];
  state?: string;
}

export interface MeetingActionItem {
  id: string;
  title: string;
  assignee?: string;
  due?: string;
  status: "draft" | "approved" | "discarded";
  source?: string;
  linear_issue?: MeetingLinearIssue | null;
}

export interface MeetingPayload {
  id: string;
  title: string;
  starts_at?: string;
  duration_minutes?: number;
  location?: string;
  attendees?: MeetingAttendee[];
  minutes?: string;
  decisions?: MeetingDecision[];
  action_items?: MeetingActionItem[];
  source_links?: MeetingSourceLink[];
  preferences?: { briefs_enabled?: boolean };
}

export interface MeetingActionMutationResponse {
  meeting_id: string;
  action_item: MeetingActionItem;
}

export interface MeetingBriefPreferenceMutationResponse {
  meeting_id: string;
  preferences: { briefs_enabled?: boolean };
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

// CLI Session types (NEURA-361, NEURA-363)
export type CLISessionTool = "claude" | "codex";
export type CLISessionStatus =
  | "initializing"
  | "running"
  | "waiting"
  | "completed"
  | "error"
  | "stopped";

export interface CLISessionResponse {
  session_id: string;
  tool: CLISessionTool;
  name: string;
  status: CLISessionStatus;
  branch: string;
  base_branch: string;
  base_commit: string;
  worktree_path: string;
  agent_session_id: string | null;
  exit_code: number | null;
  total_cost_usd: number | null;
  duration_ms: number | null;
  created_at: number; // Unix timestamp — render with new Date(created_at * 1000)
}

export interface CLISessionListResponse {
  sessions: CLISessionResponse[];
  count: number;
}

// CLI SSE output event (maps to backend OutputEvent)
export interface CLIOutputEvent {
  type: "json" | "stdout" | "stderr" | "exit";
  data: Record<string, unknown> | string | number;
  timestamp: number;
}

// ---------- Project Integrations ----------
//
// MULTI-BINDING CONTRACT (ADR 0026) — read this before building settings UI.
//
// A project binds to N integrations of EACH type with full fan-out and NO
// "primary" binding:
//   • N GitHub repos        (integration_type "github")
//   • N Linear projects/teams (integration_type "linear")
//   • N Notion workspaces    (integration_type "notion")
//   • N Slack channels       (integration_type "slack")
//
// Each binding is one `ProjectIntegration` row, independently addressable by
// `id` for PATCH/DELETE. `Project.integrations` is the canonical flat list;
// `Project.integrations_by_type` is a convenience grouping (same objects,
// bucketed by type, in created_at order). There is no per-type cap and no
// "cannot delete the last one" rule — a project may have zero bindings of a
// type. The legacy top-level `Project.linear_project_id` / `linear_team_id`
// fields are DEPRECATED mirrors of the FIRST linear binding; do not write new
// UI against them — read `integrations` / `integrations_by_type`.
//
// To create a project with bindings, send LISTS (see CreateProjectInput in
// api.ts): github_repos, linear_bindings, notion_workspaces, slack_channels.
// To add one binding later, POST AddIntegrationInput. Every binding may carry
// an optional human `label` (falls back to the natural identifier when empty).

export type IntegrationType = "linear" | "github" | "notion" | "slack";

export interface IntegrationConfig {
  type: IntegrationType;
}

export interface LinearIntegrationConfig extends IntegrationConfig {
  type: "linear";
  linear_project_id: string;
  linear_team_id: string;
}

export interface GitHubIntegrationConfig extends IntegrationConfig {
  type: "github";
  repo_full_name: string;
  repo_id: number;
  default_branch: string;
}

export interface NotionIntegrationConfig extends IntegrationConfig {
  type: "notion";
  workspace_id: string;
  workspace_name: string;
  /** Never returned by the API; only sent on create / token rotation. */
  notion_token?: string;
  /**
   * Pages/databases the user selected via the picker. Empty means ingest
   * everything the token can see. Written back via PATCH /integrations/{id}.
   */
  page_ids?: string[];
}

export interface SlackIntegrationConfig extends IntegrationConfig {
  type: "slack";
  channel_id: string;
  channel_name: string;
}

export type AnyIntegrationConfig =
  | LinearIntegrationConfig
  | GitHubIntegrationConfig
  | NotionIntegrationConfig
  | SlackIntegrationConfig;

export interface ProjectIntegration {
  id: string;
  /** Owning project id (present on every binding row). */
  project_id: string;
  integration_type: IntegrationType | string;
  /** Optional per-binding display name; falls back to the config identifier. */
  label: string | null;
  config: AnyIntegrationConfig;
  created_at: string | null;
  updated_at: string | null;
}

export interface Project {
  project_id: string;
  project_slug: string;
  name: string;
  description: string;
  /** @deprecated mirror of the first linear binding — read `integrations`. */
  linear_project_id: string;
  /** @deprecated mirror of the first linear binding — read `integrations`. */
  linear_team_id: string;
  workspace_root: string;
  branch_name: string;
  /** Canonical flat list of every binding, any type. */
  integrations: ProjectIntegration[];
  /** Same bindings grouped by type (created_at order). Convenience for the UI. */
  integrations_by_type: Partial<Record<IntegrationType, ProjectIntegration[]>>;
  created_at: string | null;
  updated_at: string | null;
}

export type ProjectRole = "owner" | "editor" | "viewer";

export interface ProjectMember {
  project_id: string;
  user_id: string;
  role: ProjectRole;
  added_by: string | null;
  added_at: string | null;
  email: string;
  name: string;
}

export interface ProjectMemberCandidate {
  id: string;
  email: string;
  name: string;
  role: string;
}

export type ArtifactScope = "user" | "project";
export type ArtifactKind = "file" | "prompt";

export type FileVisibility = "public" | "private";
export type FileScope = "user" | "project";

export interface FileMeta {
  id: number;
  scope: FileScope;
  owner_user_id: string;
  project_id: string | null;
  name: string;
  storage_key: string;
  content_type: string;
  size_bytes: number;
  checksum_sha256: string | null;
  visibility: FileVisibility;
  public_url: string | null;
  download_url: string | null;
  metadata: Record<string, unknown> | null;
  created_at: string;
  updated_at: string;
}

export type DocVisibility = "project" | "public";
export type DocType = "markdown" | "html";

export interface DocumentMeta {
  id: string;
  project_id: string;
  owner_user_id: string;
  repo_full_name: string | null;
  name: string;
  doc_type: DocType;
  visibility: DocVisibility;
  share_token: string;
  content_type: string;
  size_bytes: number;
  created_at: string;
  updated_at: string;
  share_url: string | null;
}

export interface Artifact {
  id: number;
  scope: ArtifactScope;
  owner_user_id: string;
  project_id: string | null;
  kind: ArtifactKind;
  name: string;
  content: string;
  metadata: Record<string, unknown> | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface GitHubRepo {
  id: number;
  full_name: string;
  name: string;
  description: string | null;
  default_branch: string;
  private: boolean;
  html_url: string;
}

// ---------- Linear Integration ----------

export interface LinearTeam {
  id: string;
  name: string;
  key: string;
}

export interface LinearProject {
  id: string;
  name: string;
  description: string | null;
  state: string;
  url: string;
  team_ids: string[];
  team_names: string[];
}

export interface LinearUser {
  id: string;
  name: string;
  email: string;
  display_name: string;
  avatar_url: string | null;
  active: boolean;
  team_ids: string[];
}

export interface LinearLabel {
  id: string;
  name: string;
  color: string;
}

export interface LinearWorkflowState {
  id: string;
  name: string;
  type: string;
  position: number;
  color: string;
}

export interface LinearIssue {
  id: string;
  identifier: string;
  title: string;
  description: string | null;
  state_id: string;
  state_name: string;
  state_type: string;
  assignee_id: string;
  assignee_name: string;
  priority: number;
  project_id: string;
  team_id: string;
  labels_json: string;
  url: string;
  sort_order: number;
  created_at: string | null;
  updated_at: string | null;
}

export type LinearIssueSummary = Omit<LinearIssue, "description">;

export interface LinearIssueListResponse {
  items: LinearIssue[];
  total: number;
  limit: number;
  page: number | null;
  cursor: string | null;
  next_cursor: string | null;
}

export interface LinearIssueSummaryListResponse {
  items: LinearIssueSummary[];
  total: number;
  limit: number;
  page: number | null;
  cursor: string | null;
  next_cursor: string | null;
}

export interface LinearBoardColumn {
  state: LinearWorkflowState;
  issues: LinearIssue[];
  total?: number;
  limit?: number;
  next_cursor?: string | null;
}

export interface LinearBoardSummaryColumn {
  state: LinearWorkflowState;
  issues: LinearIssueSummary[];
  total?: number;
  limit?: number;
  next_cursor?: string | null;
}

export interface LinearBoardResponse {
  columns: LinearBoardColumn[];
  syncing: boolean;
}

export interface LinearBoardSummaryResponse {
  columns: LinearBoardSummaryColumn[];
  syncing: boolean;
}

// ---------- GitHub PRs (project-scoped, cached locally) ----------

export type GitHubPRState = "open" | "closed" | "merged";

export interface GitHubPR {
  id: string;
  project_id: string;
  repo_full_name: string;
  pr_number: number;
  title: string;
  body: string | null;
  state: GitHubPRState;
  draft: boolean;
  author_login: string;
  author_avatar_url: string | null;
  base_branch: string;
  head_branch: string;
  additions: number;
  deletions: number;
  changed_files: number;
  comment_count: number;
  review_comment_count: number;
  review_count: number;
  labels_json: string;
  url: string;
  created_at_remote: string | null;
  updated_at_remote: string | null;
  merged_at_remote: string | null;
  closed_at_remote: string | null;
}

export type GitHubPRSummary = Omit<GitHubPR, "body" | "labels_json">;

export interface GitHubPRListResponse {
  prs: GitHubPR[];
  next_cursor: string | null;
}

export interface GitHubPRSummaryListResponse {
  prs: GitHubPRSummary[];
  next_cursor: string | null;
}

export type GitHubPRCommentKind = "issue_comment" | "review_comment" | "review";
export type GitHubReviewState =
  | "approved"
  | "changes_requested"
  | "commented"
  | "dismissed";

export interface GitHubPRComment {
  id: string;
  github_comment_id: number;
  kind: GitHubPRCommentKind;
  author_login: string;
  author_avatar_url: string | null;
  body: string;
  path: string | null;
  diff_hunk: string | null;
  url: string;
  created_at_remote: string | null;
}

export interface GitHubPRReview {
  id: string;
  github_comment_id: number;
  kind: "review";
  author_login: string;
  author_avatar_url: string | null;
  body: string | null;
  state: GitHubReviewState;
  url: string;
  created_at_remote: string | null;
}

export interface GitHubPRCommentsResponse {
  issue_comments: GitHubPRComment[];
  review_comments: GitHubPRComment[];
  reviews: GitHubPRReview[];
  next_cursor?: string | null;
}

// ---------- GitHub Issues (project-scoped, cached locally; Linear replacement) ----------

export type GitHubIssueState = "open" | "closed";

export interface GitHubIssue {
  id: string;
  project_id: string;
  repo_full_name: string;
  issue_number: number;
  github_id: number | null;
  node_id: string | null;
  title: string;
  body: string | null;
  state: GitHubIssueState;
  state_reason: string | null;
  locked: boolean;
  author_login: string;
  author_avatar_url: string | null;
  assignees_json: string;
  labels_json: string;
  milestone_json: string | null;
  issue_type: string | null;
  parent_github_id: number | null;
  parent_issue_number: number | null;
  comments_count: number;
  url: string;
  created_at_remote: string | null;
  updated_at_remote: string | null;
  closed_at_remote: string | null;
  synced_at: string | null;
  created_at: string | null;
  updated_at: string | null;
}

/** Compact row from ``view=summary`` — body omitted for list paint. */
export type GitHubIssueSummary = Omit<
  GitHubIssue,
  "body" | "assignees_json" | "milestone_json" | "synced_at" | "created_at" | "updated_at" | "created_at_remote" | "closed_at_remote" | "github_id" | "node_id" | "parent_github_id" | "locked"
> & {
  github_id?: number | null;
  locked?: boolean;
};

export interface GitHubIssueListResponse {
  issues: GitHubIssue[];
  next_cursor: string | null;
}

export interface GitHubIssueSummaryListResponse {
  issues: GitHubIssueSummary[];
  next_cursor: string | null;
}

export interface GitHubIssueComment {
  id: string;
  issue_id: string;
  github_comment_id: number;
  author_login: string;
  author_avatar_url: string | null;
  body: string;
  url: string;
  created_at_remote: string | null;
  updated_at_remote: string | null;
}

export interface GitHubIssueCommentsResponse {
  comments: GitHubIssueComment[];
  next_cursor: string | null;
}

// ---------- Org-wide repos dashboard ----------

export interface RepoSummary {
  repo_full_name: string;
  open_pr_count: number;
  closed_pr_count: number;
  merged_pr_count: number;
  total_pr_count: number;
  last_activity_at: string | null;
  linked_project_ids: string[];
}

export interface RepoListResponse {
  repos: RepoSummary[];
}

export interface GitHubAppInstallation {
  id: string;
  user_id: string;
  installation_id: number;
  account_login: string;
  account_type: string;
  account_id: number;
  repository_selection: string;
  is_primary: boolean;
  suspended_at: string | null;
  created_at: string;
}

export interface GitHubContent {
  type: "file" | "dir" | "symlink" | "submodule";
  name: string;
  path: string;
  sha: string;
  size: number;
  url: string;
  html_url: string | null;
  git_url: string | null;
  download_url: string | null;
  content?: string | null;
  encoding?: string | null;
}

export interface SlackChannel {
  id: string;
  name: string;
  is_private: boolean;
  num_members: number;
}

// ---------------------------------------------------------------------------
// To-do layer (project 016) — mirrors src/neura/server/api_todos.py response
// models. The web list reads the owner's open commitments (with due dates +
// source backlinks) and drives the create / complete / snooze / set-due /
// dismiss mutations. All requests are owner-scoped server-side.
// ---------------------------------------------------------------------------

export type TodoStatus =
  | "suggested"
  | "active"
  | "snoozed"
  | "done"
  | "dismissed";

/** One provenance row — the deep-link backlink the list renders as a pill. */
export interface TodoSource {
  id: string;
  source_type: string;
  /** Deep link back to the origin (e.g. a Slack permalink), nullable. */
  source_ref: string | null;
  raw_excerpt: string | null;
  captured_via: string | null;
  captured_at: string;
}

export interface Todo {
  id: string;
  title: string;
  notes: string | null;
  status: TodoStatus;
  due_at: string | null;
  due_is_inferred: boolean;
  defer_until: string | null;
  /** Read-time fold over priority factors; null when the item has none. */
  priority_score: number | null;
  confidence: number | null;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
  sources: TodoSource[];
}

export interface TodoCreatePayload {
  title: string;
  notes?: string | null;
  due_at?: string | null;
}
