export type PlaneEnvironment = "preview" | "preprod" | "production";

export interface SourceNameRecord {
  id: string;
  project_id: string;
  registration: {
    kind: string;
    name: string;
    definition: { source_id?: string; producer_id?: string };
  };
}

export interface AggregateAssessmentRecord {
  id: string;
  project_id: string;
  release_id: string;
  registration_id: string;
  ingested_at: string;
  assessment: {
    posture: "advisory";
    release_id: string;
    project_id: string;
    manifest_hash: string;
    environment: PlaneEnvironment | null;
    evaluated_at: string;
    known_at: string;
    decision: "would_allow" | "would_block" | "insufficient_evidence";
    input_digest: string;
    input_evidence_ids: string[];
    policy: {
      policy_id: string;
      version: string;
      digest: string;
      source_reference: string;
    };
    services: { target: EvidenceTarget; decision: string }[];
  };
}
export type PlaneVerdict =
  "pass" | "fail" | "unknown" | "insufficient" | "conflicting";
export type PlaneTrust =
  "operator_reported" | "provider_authenticated" | "runtime_probe" | "derived";

export interface RepositoryCommit {
  repository: string;
  commit_sha: string;
}
export interface EvidenceTarget extends RepositoryCommit {
  service: string;
  environment: PlaneEnvironment;
}
export interface ReleaseManifest {
  schema_version: 1;
  repositories: RepositoryCommit[];
  services: EvidenceTarget[];
}
export interface ReleaseRecord {
  id: string;
  project_id: string;
  name: string;
  manifest_hash: string;
  manifest: ReleaseManifest;
  created_by: string;
  created_at: string;
}
export interface CanaryStep {
  step: "sign_in" | "feed_tickets" | "fixture_ticket";
  verdict: PlaneVerdict;
  duration_ms: number | null;
  error_code: string | null;
}
export interface RuleResult {
  rule_id: string;
  verdict: PlaneVerdict;
  reason_code: string;
  evidence_ids: string[];
}
export type ObservationPayload =
  | {
      kind: "provider_sync";
      provider: "github" | "railway";
      outcome:
        | "complete"
        | "partial"
        | "unavailable"
        | "unauthorized"
        | "rate_limited";
      records_seen: number;
      error_code: string | null;
    }
  | {
      kind: "deployment";
      provider: "railway";
      deployment_id: string;
      provider_project_id: string | null;
      provider_environment_id: string | null;
      provider_service_id: string | null;
      status:
        | "queued"
        | "building"
        | "deploying"
        | "success"
        | "failed"
        | "removed"
        | "unknown";
      reported_commit_sha: string | null;
      reported_repository?: string | null;
      reported_ref?: string | null;
      provider_created_at?: string | null;
      provider_updated_at?: string | null;
      provider_status_updated_at?: string | null;
      url: string | null;
    }
  | {
      kind: "ci";
      provider: "github";
      run_id: string;
      attempt: number;
      workflow: string;
      status: "queued" | "in_progress" | "completed" | "unknown";
      conclusion:
        | "success"
        | "failure"
        | "cancelled"
        | "skipped"
        | "neutral"
        | "timed_out"
        | "action_required"
        | "stale"
        | "unknown";
      reported_commit_sha: string | null;
      url: string | null;
    }
  | {
      kind: "runtime_version";
      endpoint: string;
      readiness: "ready" | "not_ready" | "unknown";
      observed_commit_sha: string | null;
      http_status: number | null;
      duration_ms: number | null;
    }
  | {
      kind: "canary";
      journey: "sign_in_feed_fixture_read";
      run_id: string;
      verdict: PlaneVerdict;
      definition_version?: string | null;
      definition_digest?: string | null;
      runtime_versions?: {
        repository: string;
        service: string;
        observed_commit_sha: string;
        request_correlation: string;
      }[];
      steps: CanaryStep[];
      fixture_reference: string;
      identity_reference: string;
      read_only: true;
    }
  | {
      kind: "feature";
      feature_key: string;
      enabled: boolean | null;
      expected_enabled: boolean | null;
    }
  | {
      kind: "dependency";
      dependency_id: string;
      availability: "available" | "unavailable" | "unknown";
      observed_version: string | null;
      version_source: "runtime" | "provider_reported" | "unknown";
      endpoint: string | null;
    }
  | {
      kind: "approval";
      gate_id: string;
      tenant_id?: string | null;
      tenant_name?: string | null;
      runtime_cohort?: string | null;
      runtime_cohort_name?: string | null;
      observed_commit_sha?: string | null;
      configured: boolean | null;
      effective: boolean | null;
      used: boolean | null;
      run_id: string | null;
    }
  | {
      kind: "shadow";
      policy_id: string;
      policy_version?: string | null;
      policy_digest?: string | null;
      policy_registration_id?: string | null;
      assessment_id?: string | null;
      input_digest?: string | null;
      evaluated_at?: string | null;
      known_at?: string | null;
      verdict: PlaneVerdict;
      rules: RuleResult[];
      shadow_only: true;
    };
export interface ObservationInput {
  schema_version: 1;
  release_id: string | null;
  target: EvidenceTarget | null;
  source_id: string;
  source_event_id: string;
  observed_at: string;
  payload: ObservationPayload;
}
export interface ObservationRecord {
  id: string;
  project_id: string;
  receipt: ObservationInput;
  producer: { producer_id: string; trust: PlaneTrust; actor_user_id: string };
  idempotency_key: string;
  content_hash: string;
  ingested_at: string;
  expires_at: string;
}
export interface ServiceBinding {
  service: string;
  environment: PlaneEnvironment;
  repository: string;
  railway_project_id: string | null;
  railway_environment_id: string | null;
  railway_service_id: string | null;
  readiness_url: string | null;
  version_url: string | null;
}
export interface DependencyRequirement {
  dependency_id: string;
  category: "database" | "saas" | "runtime" | "infrastructure";
  required: boolean;
  expected_version: string | null;
  endpoint: string | null;
}
export interface DeploymentPlaneConfig {
  schema_version: 1;
  collection_enabled: boolean;
  services: ServiceBinding[];
  dependencies: DependencyRequirement[];
  canary: {
    schedule_enabled: boolean;
    identity_reference: string | null;
    fixture_reference: string | null;
    cadence_seconds: number | null;
  };
  observation_retention_days: number;
  freshness_seconds: number;
  network_timeout_seconds: number;
}
export interface ConfigRecord {
  id: string | null;
  project_id: string;
  config: DeploymentPlaneConfig;
  created_by: string | null;
  ingested_at: string | null;
}
export interface LedgerPage<T> {
  items: T[];
  next_before: number | null;
}
export interface ReleaseDetail {
  release: ReleaseRecord;
  observations: LedgerPage<ObservationRecord>;
  posture: "advisory";
  readiness: "unknown";
}
export interface PlaneSnapshot {
  schema_version: 1;
  config: ConfigRecord;
  releases: LedgerPage<ReleaseRecord>;
  observations: LedgerPage<ObservationRecord>;
  posture: "advisory";
  readiness: "unknown";
  dependency_coverage: "unknown";
}
