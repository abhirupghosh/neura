export type CapabilityStatus =
  | "ready"
  | "available"
  | "disabled"
  | "not_configured";

export type CapabilityScope = "organization" | "user" | "workspace";

export interface CapabilityResponse {
  key: string;
  label: string;
  scope: CapabilityScope;
  status: CapabilityStatus;
  signals: string[];
  detail: string;
}

export interface ManagedAutomationResponse {
  key: string;
  name: string;
  category: string;
  source_keys: string[];
  source_labels: string[];
  schedule: string;
  enabled: boolean;
  state: string;
  last_status: string | null;
  last_run_at: string | null;
  next_run_at: string | null;
  output_artifact_count: number;
  last_output_at: string | null;
}

export interface SourceCoverageResponse {
  key: string;
  label: string;
  scope: CapabilityScope;
  ingest_status: CapabilityStatus;
  knowledge_status: CapabilityStatus;
  managed_automation_count: number;
  managed_automation_names: string[];
  signals: string[];
  detail: string;
}

export interface DataSurfaceResponse {
  key: string;
  label: string;
  scope: CapabilityScope;
  records: string[];
  receives: string[];
  controls: string[];
  detail: string;
}

export interface KnowledgeStatusResponse {
  enabled: boolean;
  generated_at: string;
  flags: Record<string, boolean>;
  capabilities: CapabilityResponse[];
  managed_automations: ManagedAutomationResponse[];
  managed_automations_updated_at: string | null;
  source_coverage: SourceCoverageResponse[];
  data_surfaces: DataSurfaceResponse[];
}

export type SourceFreshnessStatus = "active" | "no_activity" | "unavailable";

export interface SourceHealthResponse extends SourceCoverageResponse {
  freshness_status: SourceFreshnessStatus;
  total_events: number;
  processed_events: number;
  open_events: number;
  failed_events: number;
  last_event_at: string | null;
  last_processed_at: string | null;
}

export type SourceRefreshReadinessStatus =
  | "configured"
  | "missing"
  | "ambiguous"
  | "needs_review"
  | "not_configured"
  | "unavailable";

export interface SourceRefreshReadinessResponse {
  key:
    | "github"
    | "linear"
    | "notion"
    | "slack"
    | "calendar"
    | "circleback"
    | "briefs"
    | "knowledge"
    | "operations";
  status: SourceRefreshReadinessStatus;
  configured_count: number;
  metadata_only_count: number;
  manual_request_count: number;
  needs_review_count: number;
  detail: string;
}

export interface KnowledgeSourcesResponse {
  generated_at: string;
  activity_window_days: number;
  sources: SourceHealthResponse[];
  source_refresh: SourceRefreshReadinessResponse[];
  unavailable: string[];
}

export type SourceRefreshStatus =
  | "queued"
  | "not_configured"
  | "not_found"
  | "not_authorized"
  | "ambiguous"
  | "unavailable";

export interface SourceRefreshResponse {
  status: SourceRefreshStatus;
  source_key:
    | "github"
    | "linear"
    | "notion"
    | "slack"
    | "calendar"
    | "circleback"
    | "briefs"
    | "knowledge"
    | "operations";
  enqueued: boolean | null;
}

export interface SourceRefreshAllResponse {
  results: SourceRefreshResponse[];
}

export type AutomationControlAction = "run";

export type AutomationControlStatus =
  | "queued"
  | "updated"
  | "not_configured"
  | "not_found"
  | "not_authorized"
  | "unavailable";

export interface AutomationControlResponse {
  status: AutomationControlStatus;
  action: AutomationControlAction;
  control_key: string | null;
  enqueued: boolean | null;
}

export interface ActivityItemResponse {
  key: string;
  kind:
    | "source_event"
    | "automation_run"
    | "control_event"
    | "managed_schedule"
    | "managed_output";
  label: string;
  scope: CapabilityScope;
  status: string;
  occurred_at: string | null;
  detail: string;
}

export interface KnowledgeActivityResponse {
  generated_at: string;
  items: ActivityItemResponse[];
  unavailable: string[];
}

export interface ConversationActivityItemResponse {
  key: string;
  kind: "chat" | "slack_thread";
  label: string;
  scope: CapabilityScope;
  status: "active" | "no_activity";
  message_count: number;
  last_activity_at: string | null;
  detail: string;
}

export interface KnowledgeConversationsResponse {
  generated_at: string;
  items: ConversationActivityItemResponse[];
  unavailable: string[];
}

export interface ReasoningActivityItemResponse {
  key: string;
  label: string;
  scope: CapabilityScope;
  status: "recorded" | "no_activity";
  total_tokens: number;
  reasoning_tokens: number;
  occurred_at: string | null;
  detail: string;
}

export interface KnowledgeReasoningResponse {
  generated_at: string;
  items: ReasoningActivityItemResponse[];
  unavailable: string[];
}

export interface BriefActivityItemResponse {
  key: string;
  kind: "meeting_delivery" | "automation_run";
  label: string;
  scope: CapabilityScope;
  status: string;
  occurred_at: string | null;
  detail: string;
}

export interface KnowledgeBriefsResponse {
  generated_at: string;
  items: BriefActivityItemResponse[];
  unavailable: string[];
}

export interface KnowledgeStoreBucketResponse {
  key: string;
  label: string;
  kind: "entity_type" | "source";
  scope: CapabilityScope;
  total_entities: number;
  dirty_entities: number;
  latest_entity_at: string | null;
}

export interface KnowledgeStoreResponse {
  generated_at: string;
  total_entities: number;
  total_relationships: number;
  total_facts: number;
  dirty_entities: number;
  latest_entity_at: string | null;
  entity_types: KnowledgeStoreBucketResponse[];
  sources: KnowledgeStoreBucketResponse[];
  unavailable: string[];
}

export type ScheduleOwnershipStatus =
  | "matched"
  | "visible_only"
  | "neura_only"
  | "ambiguous";

export type ScheduleAuthorityStatus =
  | "neura_controlled"
  | "observed_only"
  | "adoption_candidate"
  | "needs_review";

export type ScheduleControlStatus =
  | "controllable"
  | "visible_only"
  | "not_enabled"
  | "not_configured"
  | "unavailable"
  | "ambiguous";

export type ScheduleNextReview =
  | "none"
  | "adoption_candidates"
  | "ambiguous_matches"
  | "configure_schedule_controls"
  | "metadata_unavailable"
  | "controls_disabled";

export interface ScheduleOwnershipItemResponse {
  key: string;
  name: string;
  scope: CapabilityScope;
  source_keys: string[];
  source_labels: string[];
  schedule: string;
  enabled: boolean;
  ownership_status: ScheduleOwnershipStatus;
  authority_status: ScheduleAuthorityStatus;
  control_status: ScheduleControlStatus;
  control_key: string | null;
  automation_match_count: number;
  detail: string;
}

export interface ScheduleReconciliationSummaryResponse {
  total: number;
  neura_controlled: number;
  adoption_candidates: number;
  needs_review: number;
  observed_only: number;
  controllable: number;
  not_controllable: number;
  next_review: ScheduleNextReview;
}

export interface KnowledgeScheduleReconciliationResponse {
  enabled: boolean;
  generated_at: string;
  status: "ready" | "disabled" | "not_configured" | "unavailable";
  summary?: ScheduleReconciliationSummaryResponse;
  items: ScheduleOwnershipItemResponse[];
  unavailable: string[];
}

export interface KnowledgeReviewQueueResponse {
  generated_at: string;
  status: "ready" | "not_configured" | "unavailable";
  open_count: number;
  suggested_count: number;
  active_count: number;
  snoozed_count: number;
  other_count: number;
  overdue_count: number;
  due_soon_count: number;
  latest_item_at: string | null;
  unavailable: string[];
}

export interface MemoryCitationResponse {
  title: string;
  source: string;
  scope: CapabilityScope;
  url: string | null;
}

export interface MemoryQueryResponse {
  status: "ready" | "partial" | "unavailable";
  answer: string;
  scope: CapabilityScope;
  citations: MemoryCitationResponse[];
  confidence: number | null;
  latency_ms: number | null;
}

export type MemoryCredentialPolicyStatus = "ready" | "needs_setup" | "needs_review";
export type MemoryCredentialPolicyNextReview =
  | "none"
  | "credential_setup"
  | "audit_review"
  | "data_residency_review"
  | "policy_review";

export interface MemoryCredentialPolicyRequirementResponse {
  key:
    | "credential_provisioning"
    | "timeout_posture"
    | "audit_trail"
    | "data_residency";
  label: string;
  status: MemoryCredentialPolicyStatus;
  detail: string;
}

export interface MemoryCredentialPolicySummaryResponse {
  total: number;
  ready: number;
  needs_setup: number;
  needs_review: number;
  next_review: MemoryCredentialPolicyNextReview;
}

export interface MemoryCredentialStatusResponse {
  configured: boolean;
  revoked: boolean;
  token_url_configured: boolean;
  scope_configured: boolean;
  client_id_suffix: string | null;
  updated_at: string | null;
  revoked_at: string | null;
  policy_requirements?: MemoryCredentialPolicyRequirementResponse[];
  policy_summary?: MemoryCredentialPolicySummaryResponse | null;
}

export class KnowledgeApiError extends Error {
  status: number;
  detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = "KnowledgeApiError";
    this.status = status;
    this.detail = detail;
  }
}

async function knowledgeFetch<T>(
  path: string,
  options: RequestInit = {},
): Promise<T> {
  const response = await fetch(`/api/proxy/knowledge${path}`, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      ...(options.headers as Record<string, string> | undefined),
    },
  });
  if (!response.ok) {
    throw new KnowledgeApiError(response.status, await responseErrorDetail(response));
  }
  return response.json() as Promise<T>;
}

async function responseErrorDetail(response: Response): Promise<string> {
  const fallback = `Knowledge API error ${response.status}`;
  const contentType = response.headers.get("content-type") ?? "";
  if (contentType.includes("application/json")) {
    const body = (await response.json().catch(() => null)) as
      | { detail?: unknown }
      | null;
    if (typeof body?.detail === "string" && body.detail.trim()) {
      return body.detail;
    }
  }
  const text = await response.text().catch(() => "");
  return text.trim() || fallback;
}

export function readKnowledgeStatus(): Promise<KnowledgeStatusResponse> {
  return knowledgeFetch<KnowledgeStatusResponse>("/status");
}

export function readKnowledgeSources(): Promise<KnowledgeSourcesResponse> {
  return knowledgeFetch<KnowledgeSourcesResponse>("/sources");
}

export function readKnowledgeStore(): Promise<KnowledgeStoreResponse> {
  return knowledgeFetch<KnowledgeStoreResponse>("/store");
}

export function refreshKnowledgeSource(
  sourceKey: SourceRefreshResponse["source_key"],
): Promise<SourceRefreshResponse> {
  return knowledgeFetch<SourceRefreshResponse>(`/sources/${sourceKey}/refresh`, {
    method: "POST",
  });
}

export function refreshAllKnowledgeSources(): Promise<SourceRefreshAllResponse> {
  return knowledgeFetch<SourceRefreshAllResponse>("/sources/refresh", {
    method: "POST",
  });
}

export function controlKnowledgeSchedule(
  controlKey: string,
  action: AutomationControlAction,
): Promise<AutomationControlResponse> {
  return knowledgeFetch<AutomationControlResponse>(
    `/schedules/${encodeURIComponent(controlKey)}/control`,
    {
      method: "POST",
      body: JSON.stringify({ action }),
    },
  );
}

export function readKnowledgeActivity(
  limit = 10,
): Promise<KnowledgeActivityResponse> {
  return knowledgeFetch<KnowledgeActivityResponse>(
    `/activity?${new URLSearchParams({ limit: String(limit) })}`,
  );
}

export function readKnowledgeConversations(
  limit = 10,
): Promise<KnowledgeConversationsResponse> {
  return knowledgeFetch<KnowledgeConversationsResponse>(
    `/conversations?${new URLSearchParams({ limit: String(limit) })}`,
  );
}

export function readKnowledgeReasoning(
  limit = 10,
): Promise<KnowledgeReasoningResponse> {
  return knowledgeFetch<KnowledgeReasoningResponse>(
    `/reasoning?${new URLSearchParams({ limit: String(limit) })}`,
  );
}

export function readKnowledgeBriefs(limit = 10): Promise<KnowledgeBriefsResponse> {
  return knowledgeFetch<KnowledgeBriefsResponse>(
    `/briefs?${new URLSearchParams({ limit: String(limit) })}`,
  );
}

export function readKnowledgeSchedules(): Promise<KnowledgeScheduleReconciliationResponse> {
  return knowledgeFetch<KnowledgeScheduleReconciliationResponse>("/schedules");
}

export function readKnowledgeReview(): Promise<KnowledgeReviewQueueResponse> {
  return knowledgeFetch<KnowledgeReviewQueueResponse>("/review");
}

export function queryKnowledgeMemory(data: {
  question: string;
  scope: CapabilityScope;
  limit?: number;
}): Promise<MemoryQueryResponse> {
  return knowledgeFetch<MemoryQueryResponse>("/memory/query", {
    method: "POST",
    body: JSON.stringify({
      question: data.question,
      scope: data.scope,
      limit: data.limit ?? 5,
    }),
  });
}

export function readKnowledgeMemoryCredentials(): Promise<MemoryCredentialStatusResponse> {
  return knowledgeFetch<MemoryCredentialStatusResponse>("/memory/credentials");
}

export function revokeKnowledgeMemoryCredentials(): Promise<MemoryCredentialStatusResponse> {
  return knowledgeFetch<MemoryCredentialStatusResponse>("/memory/credentials", {
    method: "DELETE",
  });
}

export function isKnowledgeDisabled(error: unknown): boolean {
  return error instanceof KnowledgeApiError && error.status === 503;
}
