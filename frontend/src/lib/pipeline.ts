import type {
  AggregateAssessmentRecord,
  SourceNameRecord,
  EvidenceTarget,
  LedgerPage,
  ObservationPayload,
  ObservationRecord,
  PlaneEnvironment,
  PlaneSnapshot,
  ReleaseDetail,
  ReleaseRecord,
  ServiceBinding,
} from "./pipeline-types";

export const PLANE_PAGE_SIZE = 50;
export const PLANE_MAX_PAGES = 10;
export interface PlaneQuery {
  known_at?: string;
  as_of?: string;
  before?: number;
}
export interface EvidenceOptions {
  asOf: number;
  knownAt: number;
  now: number;
  freshnessSeconds: number;
  complete: boolean;
  assessments?: AggregateAssessmentRecord[];
}
export interface EvidenceState {
  state: "observed" | "unknown" | "stale" | "conflicting" | "insufficient";
  label: string;
  reason: string;
  records: ObservationRecord[];
}

const kinds = new Set([
  "provider_sync",
  "deployment",
  "ci",
  "runtime_version",
  "canary",
  "feature",
  "dependency",
  "approval",
  "shadow",
]);
const fullSHA = /^[a-f0-9]{40}$/;
const environments: PlaneEnvironment[] = ["preview", "preprod", "production"];
const isObject = (value: unknown): value is Record<string, unknown> =>
  !!value && typeof value === "object" && !Array.isArray(value);
function invalid(): never {
  throw new Error("Invalid ledger response. No evidence was accepted.");
}
function payloadShape(payload: Record<string, unknown>): void {
  const text = (key: string, nullable = false) => {
    const value = payload[key];
    if (nullable && value === null) return;
    if (typeof value !== "string" || value.length < 1 || value.length > 2048)
      invalid();
  };
  const choice = (key: string, values: string[]) => {
    if (!values.includes(String(payload[key]))) invalid();
  };
  const boolean = (key: string) => {
    if (payload[key] !== null && typeof payload[key] !== "boolean") invalid();
  };
  const optionalText = (...keys: string[]) => {
    for (const key of keys) if (payload[key] != null) text(key);
  };
  switch (payload.kind) {
    case "deployment":
      optionalText(
        "reported_repository",
        "reported_ref",
        "provider_created_at",
        "provider_updated_at",
        "provider_status_updated_at",
      );
      text("deployment_id");
      text("reported_commit_sha", true);
      text("url", true);
      choice("status", [
        "queued",
        "building",
        "deploying",
        "success",
        "failed",
        "removed",
        "unknown",
      ]);
      break;
    case "ci":
      text("workflow");
      text("run_id");
      text("reported_commit_sha", true);
      text("url", true);
      choice("status", ["queued", "in_progress", "completed", "unknown"]);
      choice("conclusion", [
        "success",
        "failure",
        "cancelled",
        "skipped",
        "neutral",
        "timed_out",
        "action_required",
        "stale",
        "unknown",
      ]);
      break;
    case "runtime_version":
      text("endpoint");
      text("observed_commit_sha", true);
      choice("readiness", ["ready", "not_ready", "unknown"]);
      break;
    case "canary":
      text("run_id");
      text("identity_reference");
      text("fixture_reference");
      for (const key of ["definition_version", "definition_digest"]) {
        if (payload[key] !== undefined && payload[key] !== null) text(key);
      }
      if (payload.runtime_versions !== undefined) {
        if (
          !Array.isArray(payload.runtime_versions) ||
          payload.runtime_versions.length > 100
        )
          invalid();
        const services = new Set();
        for (const version of payload.runtime_versions) {
          if (
            !isObject(version) ||
            typeof version.service !== "string" ||
            typeof version.repository !== "string" ||
            !fullSHA.test(String(version.observed_commit_sha)) ||
            version.request_correlation !== payload.run_id ||
            services.has(version.service)
          )
            invalid();
          services.add(version.service);
        }
      }
      choice("verdict", [
        "pass",
        "fail",
        "unknown",
        "insufficient",
        "conflicting",
      ]);
      if (
        !Array.isArray(payload.steps) ||
        payload.steps.length > 3 ||
        payload.steps.some(
          (step) =>
            !isObject(step) ||
            !["sign_in", "feed_tickets", "fixture_ticket"].includes(
              String(step.step),
            ) ||
            ![
              "pass",
              "fail",
              "unknown",
              "insufficient",
              "conflicting",
            ].includes(String(step.verdict)),
        )
      )
        invalid();
      break;
    case "feature":
      text("feature_key");
      boolean("enabled");
      boolean("expected_enabled");
      break;
    case "dependency":
      text("dependency_id");
      text("observed_version", true);
      choice("availability", ["available", "unavailable", "unknown"]);
      choice("version_source", ["runtime", "provider_reported", "unknown"]);
      break;
    case "approval":
      text("gate_id");
      for (const key of [
        "tenant_id",
        "tenant_name",
        "runtime_cohort",
        "runtime_cohort_name",
        "observed_commit_sha",
      ]) {
        if (payload[key] !== undefined && payload[key] !== null) text(key);
      }
      text("run_id", true);
      boolean("configured");
      boolean("effective");
      boolean("used");
      break;
    case "shadow":
      text("policy_id");
      for (const key of [
        "policy_version",
        "policy_digest",
        "policy_registration_id",
        "assessment_id",
        "input_digest",
        "evaluated_at",
        "known_at",
      ]) {
        if (payload[key] !== undefined && payload[key] !== null) text(key);
      }
      choice("verdict", [
        "pass",
        "fail",
        "unknown",
        "insufficient",
        "conflicting",
      ]);
      if (
        !Array.isArray(payload.rules) ||
        payload.rules.length > 100 ||
        payload.rules.some(
          (rule) =>
            !isObject(rule) ||
            typeof rule.rule_id !== "string" ||
            typeof rule.reason_code !== "string" ||
            !Array.isArray(rule.evidence_ids) ||
            rule.evidence_ids.length > 100 ||
            rule.evidence_ids.some((id) => typeof id !== "string"),
        )
      )
        invalid();
      break;
    case "provider_sync":
      choice("provider", ["github", "railway"]);
      choice("outcome", [
        "complete",
        "partial",
        "unavailable",
        "unauthorized",
        "rate_limited",
      ]);
      break;
    default:
      invalid();
  }
}
function pageShape(value: unknown): asserts value is LedgerPage<unknown> {
  if (
    !isObject(value) ||
    !Array.isArray(value.items) ||
    value.items.length > PLANE_PAGE_SIZE ||
    (value.next_before !== null &&
      (!Number.isSafeInteger(value.next_before) ||
        Number(value.next_before) <= 0))
  )
    invalid();
}
function releaseShape(
  value: unknown,
  project: string,
): asserts value is ReleaseRecord {
  if (
    !isObject(value) ||
    value.project_id !== project ||
    typeof value.id !== "string" ||
    typeof value.name !== "string" ||
    !isObject(value.manifest) ||
    !Array.isArray(value.manifest.repositories) ||
    !Array.isArray(value.manifest.services) ||
    value.manifest.repositories.length > 50 ||
    value.manifest.services.length > 100
  )
    invalid();
  for (const commit of value.manifest.repositories)
    if (
      !isObject(commit) ||
      typeof commit.repository !== "string" ||
      !fullSHA.test(String(commit.commit_sha))
    )
      invalid();
  for (const target of value.manifest.services)
    if (
      !isObject(target) ||
      typeof target.service !== "string" ||
      !environments.includes(target.environment as PlaneEnvironment) ||
      !fullSHA.test(String(target.commit_sha)) ||
      !value.manifest.repositories.some(
        (c) =>
          isObject(c) &&
          c.repository === target.repository &&
          c.commit_sha === target.commit_sha,
      )
    )
      invalid();
}
function observationShape(
  value: unknown,
  project: string,
  releaseId?: string,
): asserts value is ObservationRecord {
  if (
    !isObject(value) ||
    value.project_id !== project ||
    typeof value.id !== "string" ||
    !isObject(value.receipt) ||
    !isObject(value.producer) ||
    !isObject(value.receipt.payload) ||
    !kinds.has(String(value.receipt.payload.kind)) ||
    (releaseId && value.receipt.release_id !== releaseId)
  )
    invalid();
  const payload = value.receipt.payload;
  payloadShape(payload);
  if (
    (payload.kind === "canary" && !Array.isArray(payload.steps)) ||
    (payload.kind === "shadow" &&
      (!Array.isArray(payload.rules) ||
        payload.rules.some(
          (rule) => !isObject(rule) || !Array.isArray(rule.evidence_ids),
        )))
  )
    invalid();
  if (
    [value.receipt.observed_at, value.ingested_at, value.expires_at].some(
      (time) => typeof time !== "string" || !Number.isFinite(Date.parse(time)),
    )
  )
    invalid();
  if (
    value.receipt.target !== null &&
    (!isObject(value.receipt.target) ||
      !fullSHA.test(String(value.receipt.target.commit_sha)))
  )
    invalid();
}

function queryString(query: PlaneQuery, paged: boolean): string {
  const params = new URLSearchParams();
  if (paged) params.set("limit", String(PLANE_PAGE_SIZE));
  for (const key of ["known_at", "as_of"] as const) {
    const value = query[key];
    if (value) {
      if (
        !Number.isFinite(Date.parse(value)) ||
        !/(Z|[+-]\d{2}:\d{2})$/.test(value)
      )
        throw new Error("Choose a valid observation time.");
      params.set(key, value);
    }
  }
  if (query.before !== undefined) {
    if (!Number.isSafeInteger(query.before) || query.before <= 0)
      throw new Error("Invalid history cursor.");
    params.set("before", String(query.before));
  }
  return `?${params}`;
}

async function readLedger(
  project: string,
  path: string,
  query: PlaneQuery,
  paged = false,
): Promise<unknown> {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 15000);
  try {
    const suffix = queryString(query, paged);
    const response = await fetch(
      `/api/proxy/projects/${encodeURIComponent(project)}/deployment-plane${path}${path.includes("?") ? `&${suffix.slice(1)}` : suffix}`,
      {
        method: "GET",
        credentials: "same-origin",
        cache: "no-store",
        signal: controller.signal,
        headers: { Accept: "application/json" },
      },
    );
    if (!response.ok) {
      if (response.status === 401)
        throw new Error("Sign in again to read this project's evidence.");
      if (response.status === 403 || response.status === 404)
        throw new Error(
          "This project's evidence is unavailable or access is denied.",
        );
      if (response.status === 429)
        throw new Error("Too many evidence requests. Retry shortly.");
      throw new Error(
        "The evidence ledger could not be reached. Retry to load verified records.",
      );
    }
    const reader = response.body?.getReader();
    if (!reader) invalid();
    const chunks: Uint8Array[] = [];
    let size = 0;
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      size += value.byteLength;
      if (size > 4 * 1024 * 1024) {
        await reader.cancel();
        invalid();
      }
      chunks.push(value);
    }
    const bytes = new Uint8Array(size);
    let offset = 0;
    for (const chunk of chunks) {
      bytes.set(chunk, offset);
      offset += chunk.length;
    }
    try {
      return JSON.parse(new TextDecoder().decode(bytes));
    } catch {
      return invalid();
    }
  } catch (error) {
    if (controller.signal.aborted || error instanceof TypeError)
      throw new Error(
        "The evidence request timed out or the connection failed. Retry to load records.",
      );
    throw error;
  } finally {
    clearTimeout(timeout);
  }
}

export async function getPlaneSnapshot(
  project: string,
  query: PlaneQuery,
): Promise<PlaneSnapshot> {
  const data = await readLedger(project, "/snapshot", query);
  if (
    !isObject(data) ||
    data.schema_version !== 1 ||
    !isObject(data.config) ||
    data.config.project_id !== project ||
    !isObject(data.config.config)
  )
    invalid();
  const config = data.config.config;
  if (
    !Array.isArray(config.services) ||
    !Array.isArray(config.dependencies) ||
    !isObject(config.canary) ||
    typeof config.freshness_seconds !== "number" ||
    config.freshness_seconds < 60 ||
    config.freshness_seconds > 86400
  )
    invalid();
  if (
    config.services.length > 100 ||
    config.dependencies.length > 100 ||
    config.services.some(
      (binding) =>
        !isObject(binding) ||
        typeof binding.service !== "string" ||
        typeof binding.repository !== "string" ||
        !environments.includes(binding.environment as PlaneEnvironment),
    ) ||
    config.dependencies.some(
      (dep) => !isObject(dep) || typeof dep.dependency_id !== "string",
    )
  )
    invalid();
  pageShape(data.releases);
  pageShape(data.observations);
  data.releases.items.forEach((item) => releaseShape(item, project));
  data.observations.items.forEach((item) => observationShape(item, project));
  return data as unknown as PlaneSnapshot;
}

export async function getPlaneAssessments(
  project: string,
  release: ReleaseRecord,
  query: PlaneQuery,
): Promise<LedgerPage<AggregateAssessmentRecord>> {
  const data = await readLedger(
    project,
    `/assessments?release_id=${encodeURIComponent(release.id)}`,
    query,
    true,
  );
  pageShape(data);
  for (const row of data.items) {
    if (
      !isObject(row) ||
      typeof row.id !== "string" ||
      row.project_id !== project ||
      row.release_id !== release.id ||
      typeof row.registration_id !== "string" ||
      !Number.isFinite(Date.parse(String(row.ingested_at)))
    )
      invalid();
    const result = row.assessment;
    if (
      !isObject(result) ||
      result.posture !== "advisory" ||
      result.release_id !== release.id ||
      result.project_id !== project ||
      result.manifest_hash !== release.manifest_hash ||
      !["would_allow", "would_block", "insufficient_evidence"].includes(
        String(result.decision),
      ) ||
      !isObject(result.policy) ||
      typeof result.policy.policy_id !== "string" ||
      typeof result.policy.version !== "string" ||
      !/^[a-f0-9]{64}$/.test(String(result.policy.digest)) ||
      typeof result.policy.source_reference !== "string" ||
      !/^[a-f0-9]{64}$/.test(String(result.input_digest)) ||
      !Array.isArray(result.input_evidence_ids) ||
      result.input_evidence_ids.length > 10000 ||
      result.input_evidence_ids.some((id) => typeof id !== "string") ||
      !Number.isFinite(Date.parse(String(result.evaluated_at))) ||
      !Number.isFinite(Date.parse(String(result.known_at))) ||
      !Array.isArray(result.services) ||
      result.services.length > 100 ||
      result.services.some(
        (service) =>
          !isObject(service) ||
          !isObject(service.target) ||
          !["would_allow", "would_block", "insufficient_evidence"].includes(
            String(service.decision),
          ) ||
          !release.manifest.services.some((target) =>
            sameTarget(target, service.target as unknown as EvidenceTarget),
          ),
      )
    )
      invalid();
    if (
      query.known_at &&
      (Date.parse(String(row.ingested_at)) > Date.parse(query.known_at) ||
        Date.parse(String(result.known_at)) > Date.parse(query.known_at))
    )
      invalid();
    if (
      query.as_of &&
      Date.parse(String(result.evaluated_at)) > Date.parse(query.as_of)
    )
      invalid();
    if (
      Date.parse(String(result.known_at)) >
      Date.parse(String(result.evaluated_at))
    )
      invalid();
  }
  if (
    query.before !== undefined &&
    data.next_before !== null &&
    data.next_before >= query.before
  )
    invalid();
  return data as unknown as LedgerPage<AggregateAssessmentRecord>;
}

export async function getPlaneSourceNames(
  project: string,
  query: PlaneQuery,
): Promise<LedgerPage<SourceNameRecord>> {
  const data = await readLedger(project, "/registrations", query, true);
  pageShape(data);
  for (const row of data.items) {
    if (
      !isObject(row) ||
      typeof row.id !== "string" ||
      row.project_id !== project ||
      !isObject(row.registration) ||
      typeof row.registration.kind !== "string" ||
      typeof row.registration.name !== "string" ||
      !isObject(row.registration.definition)
    )
      invalid();
    if (
      row.registration.kind === "source" &&
      (typeof row.registration.definition.source_id !== "string" ||
        typeof row.registration.definition.producer_id !== "string")
    )
      invalid();
  }
  if (
    query.before !== undefined &&
    data.next_before !== null &&
    data.next_before >= query.before
  )
    invalid();
  return data as unknown as LedgerPage<SourceNameRecord>;
}
export async function getPlaneReleases(
  project: string,
  query: PlaneQuery,
): Promise<LedgerPage<ReleaseRecord>> {
  const data = await readLedger(project, "/releases", query, true);
  pageShape(data);
  data.items.forEach((item) => releaseShape(item, project));
  if (
    query.before !== undefined &&
    data.next_before !== null &&
    data.next_before >= query.before
  )
    invalid();
  return data as LedgerPage<ReleaseRecord>;
}
export async function getPlaneRelease(
  project: string,
  releaseId: string,
  query: PlaneQuery,
): Promise<ReleaseDetail> {
  const data = await readLedger(
    project,
    `/releases/${encodeURIComponent(releaseId)}`,
    query,
  );
  if (!isObject(data)) invalid();
  releaseShape(data.release, project);
  if (data.release.id !== releaseId) invalid();
  pageShape(data.observations);
  data.observations.items.forEach((item) =>
    observationShape(item, project, releaseId),
  );
  return data as unknown as ReleaseDetail;
}
export async function getPlaneHistory(
  project: string,
  releaseId: string | null,
  query: PlaneQuery,
): Promise<LedgerPage<ObservationRecord>> {
  const path = releaseId
    ? `/releases/${encodeURIComponent(releaseId)}/history`
    : "/observations";
  const data = await readLedger(project, path, query, true);
  pageShape(data);
  data.items.forEach((item) =>
    observationShape(item, project, releaseId ?? undefined),
  );
  if (
    query.before !== undefined &&
    data.next_before !== null &&
    data.next_before >= query.before
  )
    invalid();
  return data as LedgerPage<ObservationRecord>;
}

export function providerEvidenceURL(
  value: string | null | undefined,
): string | null {
  if (!value || value.length > 2048 || /[\s\\]/.test(value)) return null;
  try {
    const url = new URL(value);
    if (
      url.protocol !== "https:" ||
      url.username ||
      url.password ||
      url.search ||
      url.hash ||
      url.port ||
      !["github.com", "railway.com", "railway.app"].includes(url.hostname)
    )
      return null;
    return url.href;
  } catch {
    return null;
  }
}
export function projectEnvironments(
  bindings: ServiceBinding[],
  releases: ReleaseRecord[],
): PlaneEnvironment[] {
  const present = new Set([
    ...bindings.map((b) => b.environment),
    ...releases.flatMap((r) => r.manifest.services.map((s) => s.environment)),
  ]);
  return environments.filter((env) => present.has(env));
}
export function sameTarget(
  a: EvidenceTarget | null,
  b: EvidenceTarget | null,
): boolean {
  return (
    !!a &&
    !!b &&
    fullSHA.test(a.commit_sha) &&
    fullSHA.test(b.commit_sha) &&
    a.repository === b.repository &&
    a.commit_sha === b.commit_sha &&
    a.environment === b.environment &&
    a.service === b.service
  );
}
function visible(row: ObservationRecord, options: EvidenceOptions): boolean {
  return (
    Date.parse(row.receipt.observed_at) <= options.asOf &&
    Date.parse(row.ingested_at) <= options.knownAt &&
    Date.parse(row.expires_at) > options.now
  );
}
export function exactEvidence(
  rows: ObservationRecord[],
  release: ReleaseRecord,
  target: EvidenceTarget,
  options: EvidenceOptions,
): ObservationRecord[] {
  if (!release.manifest.services.some((s) => sameTarget(s, target))) return [];
  return rows.filter(
    (row) =>
      row.project_id === release.project_id &&
      row.receipt.release_id === release.id &&
      sameTarget(row.receipt.target, target) &&
      visible(row, options),
  );
}
function authoritative(row: ObservationRecord): boolean {
  const kind = row.receipt.payload.kind;
  if (kind === "shadow") return row.producer.trust === "derived";
  if (["runtime_version", "canary", "feature"].includes(kind))
    return row.producer.trust === "runtime_probe";
  if (kind === "dependency" || kind === "approval")
    return ["provider_authenticated", "runtime_probe"].includes(
      row.producer.trust,
    );
  return row.producer.trust === "provider_authenticated";
}
export function payloadSummary(payload: ObservationPayload): string {
  switch (payload.kind) {
    case "deployment":
      return `Deployment ${payload.status} reported`;
    case "ci":
      return `CI ${payload.status === "completed" ? payload.conclusion : payload.status}`;
    case "runtime_version":
      if (runtimeHttpFailed(payload)) return "Runtime HTTP failure";
      return payload.observed_commit_sha
        ? `Runtime ${payload.readiness} · version observed`
        : `Runtime ${payload.readiness} · version unknown`;
    case "canary":
      return `Journey ${payload.verdict}`;
    case "feature":
      return `Feature ${booleanLabel(payload.enabled)}`;
    case "dependency":
      return `Dependency ${payload.availability}`;
    case "approval":
      return "Approval gate observation";
    case "shadow":
      return `Shadow ${payload.verdict}`;
    case "provider_sync":
      return `${payload.provider} collection ${payload.outcome}`;
  }
}
export function booleanLabel(value: boolean | null | undefined): string {
  return value === true ? "Yes" : value === false ? "No" : "Unknown";
}

function runtimeHttpFailed(
  payload: Extract<ObservationPayload, { kind: "runtime_version" }>,
): boolean {
  return (
    payload.http_status != null &&
    (payload.http_status < 200 || payload.http_status >= 300)
  );
}

function runtimeEvidenceState(
  rows: ObservationRecord[],
  options: EvidenceOptions,
): EvidenceState {
  const candidates = rows
    .filter(
      (row) =>
        row.receipt.payload.kind === "runtime_version" && visible(row, options),
    )
    .sort(
      (a, b) =>
        Date.parse(b.receipt.observed_at) - Date.parse(a.receipt.observed_at) ||
        a.id.localeCompare(b.id),
    );
  const partitions = new Map<string, ObservationRecord[]>();
  for (const row of candidates) {
    const payload = row.receipt.payload;
    if (payload.kind !== "runtime_version") continue;
    const target = row.receipt.target;
    const key = JSON.stringify([
      row.project_id,
      row.receipt.release_id,
      target?.repository,
      target?.commit_sha,
      target?.service,
      target?.environment,
      row.receipt.source_id,
      row.producer.producer_id,
      payload.endpoint,
    ]);
    const latest = partitions.get(key);
    if (!latest) partitions.set(key, [row]);
    else if (
      Date.parse(row.receipt.observed_at) ===
      Date.parse(latest[0].receipt.observed_at)
    )
      latest.push(row);
  }
  const latest = [...partitions.values()].flat();
  const fresh = latest.filter(
    (row) =>
      options.asOf - Date.parse(row.receipt.observed_at) <=
      options.freshnessSeconds * 1000,
  );
  const active = fresh.filter(
    (row) => authoritative(row) && row.receipt.release_id && row.receipt.target,
  );
  const state = (
    value: EvidenceState["state"],
    reason: string,
  ): EvidenceState => ({
    state: value,
    label:
      value !== "observed"
        ? `${value} runtime evidence`
        : active.length
          ? payloadSummary(active[0].receipt.payload)
          : "Unknown",
    reason,
    records: active.length ? active : latest,
  });
  if (!latest.length)
    return state(
      "unknown",
      "No retained runtime observation for this exact release and service.",
    );
  if (!fresh.length)
    return state(
      "stale",
      "Historical fact only; outside the project's freshness window at the selected time.",
    );
  if (!active.length)
    return state(
      "insufficient",
      "Runtime evidence is untrusted or unbound to a candidate.",
    );
  const versions = new Set(
    active.flatMap((row) => {
      const payload = row.receipt.payload;
      return payload.kind === "runtime_version" && payload.observed_commit_sha
        ? [payload.observed_commit_sha]
        : [];
    }),
  );
  if (versions.size > 1)
    return state(
      "conflicting",
      "Fresh runtime endpoints disagree on the active full commit.",
    );
  for (const tied of partitions.values()) {
    const current = tied.filter((row) => active.includes(row));
    if (
      new Set(current.map((row) => JSON.stringify(row.receipt.payload))).size >
      1
    )
      return state(
        "conflicting",
        "Different runtime facts were observed at the same endpoint and time. No winner is inferred.",
      );
  }
  if (
    active.some(
      (row) =>
        row.receipt.payload.kind === "runtime_version" &&
        row.receipt.payload.observed_commit_sha &&
        row.receipt.payload.observed_commit_sha !==
          row.receipt.target?.commit_sha,
    )
  )
    return state(
      "conflicting",
      "Observed runtime commit differs from this release's exact commit.",
    );
  if (!options.complete)
    return state(
      "insufficient",
      "Only part of this ledger is loaded. Load older evidence before assessing completeness.",
    );
  if (
    active.some(
      (row) =>
        row.receipt.payload.kind === "runtime_version" &&
        runtimeHttpFailed(row.receipt.payload),
    )
  )
    return {
      ...state(
        "observed",
        "Explicit runtime HTTP failure; a ready body cannot establish readiness.",
      ),
      label: "Runtime HTTP failure",
    };
  if (
    active.some(
      (row) =>
        row.receipt.payload.kind === "runtime_version" &&
        row.receipt.payload.readiness === "not_ready",
    )
  )
    return {
      ...state("observed", "Runtime explicitly reports not ready."),
      label: "Runtime not ready",
    };
  if (
    active.some(
      (row) =>
        row.receipt.payload.kind === "runtime_version" &&
        !row.receipt.payload.observed_commit_sha,
    )
  )
    return state(
      "insufficient",
      "Readiness does not establish runtime version acceptance.",
    );
  if (
    active.some(
      (row) =>
        row.receipt.payload.kind === "runtime_version" &&
        row.receipt.payload.readiness === "unknown",
    )
  )
    return state("unknown", "The source reports an unknown runtime state.");
  return state(
    "observed",
    "Observed runtime facts only; no deployment or promotion is authorized.",
  );
}

export function evidenceState(
  rows: ObservationRecord[],
  kind: ObservationPayload["kind"],
  options: EvidenceOptions,
): EvidenceState {
  if (kind === "runtime_version") return runtimeEvidenceState(rows, options);
  const candidates = rows
    .filter((row) => row.receipt.payload.kind === kind && visible(row, options))
    .sort(
      (a, b) =>
        Date.parse(b.receipt.observed_at) - Date.parse(a.receipt.observed_at) ||
        a.id.localeCompare(b.id),
    );
  const row = candidates[0];
  if (!row)
    return {
      state: "unknown",
      label: "Unknown",
      reason: "No retained observation for this exact release and service.",
      records: [],
    };
  const payload = row.receipt.payload;
  const tied = candidates.filter(
    (r) =>
      Date.parse(r.receipt.observed_at) === Date.parse(row.receipt.observed_at),
  );
  const state = (
    value: EvidenceState["state"],
    reason: string,
  ): EvidenceState => ({
    state: value,
    label: payloadSummary(payload),
    reason,
    records: tied,
  });
  if (new Set(tied.map((r) => JSON.stringify(r.receipt.payload))).size > 1)
    return state(
      "conflicting",
      "Different facts were observed at the same time. No winner is inferred.",
    );
  if (
    (payload.kind === "shadow" || payload.kind === "canary") &&
    payload.verdict === "conflicting"
  )
    return state("conflicting", "The source reports conflicting evidence.");
  if (
    options.asOf - Date.parse(row.receipt.observed_at) >
    options.freshnessSeconds * 1000
  )
    return state(
      "stale",
      "Historical fact only; outside the project's freshness window at the selected time.",
    );
  if (!authoritative(row))
    return state(
      "insufficient",
      "Reported evidence is not authoritative for this signal.",
    );
  if (!options.complete)
    return state(
      "insufficient",
      "Only part of this ledger is loaded. Load older evidence before assessing completeness.",
    );
  if (!row.receipt.release_id || !row.receipt.target)
    return state(
      "insufficient",
      "Unbound operational receipt, not candidate evidence.",
    );
  if (
    (payload.kind === "deployment" || payload.kind === "ci") &&
    payload.reported_commit_sha !== row.receipt.target.commit_sha
  )
    return state(
      "insufficient",
      "Provider-reported commit is absent or does not match this exact release target.",
    );
  if (payload.kind === "shadow" && payload.verdict === "pass") {
    if (payload.assessment_id) {
      const parent = options.assessments?.find(
        (assessment) => assessment.id === payload.assessment_id,
      );
      if (
        !parent ||
        parent.project_id !== row.project_id ||
        parent.release_id !== row.receipt.release_id ||
        parent.registration_id !== payload.policy_registration_id ||
        parent.assessment.decision !== "would_allow" ||
        parent.assessment.input_digest !== payload.input_digest ||
        parent.assessment.policy.digest !== payload.policy_digest ||
        Date.parse(parent.assessment.evaluated_at) !==
          Date.parse(payload.evaluated_at!) ||
        Date.parse(parent.assessment.known_at) !==
          Date.parse(payload.known_at!) ||
        Date.parse(parent.ingested_at) > options.knownAt ||
        !parent.assessment.services.some(
          (service) =>
            sameTarget(service.target, row.receipt.target) &&
            service.decision === "would_allow",
        )
      )
        return state(
          "insufficient",
          "The aggregate assessment is missing or does not allow this target.",
        );
    }
    const valid =
      payload.rules.length > 0 &&
      payload.rules.every(
        (rule) =>
          rule.verdict === "pass" &&
          rule.evidence_ids.length > 0 &&
          rule.evidence_ids.every((id) =>
            rows.some(
              (ref) =>
                ref.id === id &&
                ref.project_id === row.project_id &&
                ref.receipt.release_id === row.receipt.release_id &&
                sameTarget(ref.receipt.target, row.receipt.target) &&
                authoritative(ref) &&
                visible(ref, options) &&
                Date.parse(ref.receipt.observed_at) <=
                  Date.parse(row.receipt.observed_at) &&
                options.asOf - Date.parse(ref.receipt.observed_at) <=
                  options.freshnessSeconds * 1000,
            ),
          ),
      );
    if (!valid)
      return state(
        "insufficient",
        "Shadow references are missing, stale, untrusted, or outside this exact target.",
      );
  }
  if (payload.kind === "canary" && payload.verdict === "pass") {
    const proof =
      payload.definition_version &&
      payload.definition_digest &&
      payload.runtime_versions?.some(
        (version) =>
          version.repository === row.receipt.target?.repository &&
          version.service === row.receipt.target?.service &&
          version.observed_commit_sha === row.receipt.target?.commit_sha &&
          version.request_correlation === payload.run_id,
      );
    if (!proof)
      return state(
        "insufficient",
        "Passing journey lacks immutable definition and authenticated same-run runtime proof for this target.",
      );
  }
  if (
    (payload.kind === "canary" || payload.kind === "shadow") &&
    ["unknown", "insufficient"].includes(payload.verdict)
  )
    return state(
      payload.verdict as "unknown" | "insufficient",
      "The source has not established a passing or failing assessment.",
    );
  if (
    (payload.kind === "deployment" && payload.status === "unknown") ||
    (payload.kind === "ci" &&
      (payload.status === "unknown" ||
        (payload.status === "completed" &&
          payload.conclusion === "unknown"))) ||
    (payload.kind === "feature" && payload.enabled === null) ||
    (payload.kind === "dependency" && payload.availability === "unknown")
  )
    return state("unknown", "The source reports an unknown state.");
  return state(
    "observed",
    kind === "deployment"
      ? "Provider receipt only; not readiness or runtime version acceptance."
      : kind === "canary"
        ? "Read-only journey result, not aggregate health or approval-gate usage."
        : "Observed fact only; no deployment or promotion is authorized.",
  );
}

export function releaseRuntimeAssessment(
  release: ReleaseRecord | undefined,
  environment: PlaneEnvironment | undefined,
  rows: ObservationRecord[],
  options: EvidenceOptions,
): EvidenceState {
  const targets =
    release?.manifest.services.filter(
      (target) => target.environment === environment,
    ) ?? [];
  if (!release || !targets.length)
    return {
      state: "unknown",
      label: "Unknown",
      reason: "No manifest targets selected.",
      records: [],
    };
  const signals = targets.map((target) =>
    evidenceState(
      exactEvidence(rows, release, target, options),
      "runtime_version",
      options,
    ),
  );
  for (const state of [
    "conflicting",
    "stale",
    "insufficient",
    "unknown",
  ] as const) {
    const signal = signals.find((s) => s.state === state);
    if (signal)
      return {
        ...signal,
        label: state === "unknown" ? "Unknown" : `${state} runtime evidence`,
      };
  }
  const observations = signals.flatMap((signal) => signal.records);
  const notReady = observations.some(
    (row) =>
      row.receipt.payload.kind === "runtime_version" &&
      (row.receipt.payload.readiness === "not_ready" ||
        runtimeHttpFailed(row.receipt.payload)),
  );
  return {
    state: "observed",
    label: notReady
      ? "Not-ready runtime response observed"
      : "Ready responses · exact commits observed",
    reason: `Scoped to ${targets.length} manifest services in ${environment}. Not aggregate health, dependency coverage, or a promotion gate.`,
    records: observations,
  };
}
