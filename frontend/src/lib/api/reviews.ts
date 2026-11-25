/**
 * Typed client for the neura-review read API (`api_reviews_panel.py`):
 * the per-PR panel (`GET /api/reviews/panel/{owner}/{repo}/{pr}`) and the
 * cross-PR inbox (`GET /api/reviews/inbox`).
 *
 * Routing: `/api/proxy/reviews/...` is forwarded by the Next.js proxy to the
 * backend's `/api/reviews/...` (the default `/api` prefix), signed as the
 * session user. The route is read-only.
 */

export type ReviewFindingStatus =
  | "open"
  | "fixed"
  | "dismissed"
  | "disputed"
  | "defended"
  | "withdrawn"
  | "deferred"
  | "resolved_unchanged"
  | "stale"
  | "superseded";

export interface ReviewPanelRun {
  id: string;
  status: string;
  status_reason: string | null;
  head_sha: string;
  base_sha: string | null;
  score: number | null;
  runner: string | null;
  model: string | null;
  mode: string | null;
  trigger: string | null;
  summary_md: string;
  findings_count: number;
  files_total: number;
  files_reviewed: number;
  usage: Record<string, unknown> | null;
  created_at: string | null;
  posted_at: string | null;
}

export interface ReviewPanelEvent {
  seq: number;
  event: string;
  actor: string | null;
  payload: Record<string, unknown>;
  created_at: string | null;
}

/** One reply on a finding's GitHub thread, oldest first. */
export interface ReviewPanelReply {
  id: string;
  kind: string;
  author: string;
  author_is_bot: boolean;
  author_is_pr_author: boolean;
  body: string;
  /** PR head when the reply arrived. */
  head_sha: string | null;
  github_comment_id: number | null;
  created_at: string | null;
}

/** One piece of evidence (finding.schema.json `$defs.evidence`). */
export interface ReviewEvidence {
  kind: string;
  repo?: string | null;
  path?: string | null;
  start_line?: number | null;
  end_line?: number | null;
  sha?: string | null;
  package?: string | null;
  version?: string | null;
  same_violation?: boolean | null;
  quote?: string | null;
  note?: string | null;
}

/** A deterministic check a verifier can run (finding.schema.json `$defs.claim`). */
export interface ReviewClaim {
  kind: string;
  args: { name: string; value: string }[];
}

export interface ReviewPanelFinding {
  id: string;
  fingerprint: string;
  severity: string;
  category: string | null;
  title: string;
  status: ReviewFindingStatus | string;
  status_source: string | null;
  status_reason: string | null;
  blocking: boolean;
  path: string;
  start_line: number;
  end_line: number | null;
  github_comment_url: string | null;
  resolved_by_bot_sha: string | null;
  /** The head the finding's path and lines belong to (its last run). */
  anchor_head_sha?: string | null;
  disputed_by_human: boolean;
  explanation_md: string;
  explanation_is_fallback: boolean;
  events: ReviewPanelEvent[];
  // Full report. Optional: older backends omit them.
  side?: "LEFT" | "RIGHT" | null;
  body?: string;
  existing_code?: string;
  evidence?: ReviewEvidence[];
  fix_prompt?: string;
  suggestion?: string | null;
  confidence?: number | null;
  claims_to_check?: ReviewClaim[];
  taxonomy_class?: string | null;
  verification?: string | null;
  replies?: ReviewPanelReply[];
}

export interface ReviewPanelJob {
  id: string | null;
  kind: string;
  status: string;
  reason: string | null;
  head_sha: string | null;
  created_at: string | null;
  updated_at: string | null;
}

/** PR metadata from Neura's GitHub cache; null when the cache never saw the PR. */
export interface ReviewPanelPullRequest {
  title: string;
  body: string | null;
  author: string | null;
  head_branch: string | null;
  base_branch: string | null;
  state: "open" | "closed" | "merged" | null;
  draft: boolean;
  additions: number | null;
  deletions: number | null;
  url: string | null;
  updated_at: string | null;
  /** The PR's current head per Neura's GitHub cache; null when unknown. */
  head_sha?: string | null;
}

// --- PR narrative (narrative-1, LIVE-CONTRACT A7.1) -------------------------
// Every model-written string below is untrusted text from PR content: render
// it as plain text only (no markdown, no HTML, no auto-linking).

export type NarrativeRiskLevel = "high" | "medium" | "low";

export type NarrativeNodeKind =
  | "group"
  | "component"
  | "service"
  | "api"
  | "job"
  | "store"
  | "queue"
  | "config"
  | "ui"
  | "external";

export interface NarrativeBehaviorChange {
  /** `bc-1`, `bc-2`, ... unique in the document. */
  id: string;
  headline: string;
  previous: string;
  updated: string;
  risk: NarrativeRiskLevel;
  files: string[];
  test_files?: string[] | null;
}

export interface NarrativeTourStep {
  behavior_change_id: string;
  claims: string[];
  /** The step's files in reading order. */
  files: string[];
}

export interface NarrativeDiagramNode {
  id: string;
  label: string;
  kind: NarrativeNodeKind | string;
  focus: boolean;
  chips: string[];
  /** The group this node sits in; null or absent at top level. */
  parent?: string | null;
}

export interface NarrativeDiagramEdge {
  from: string;
  to: string;
  label?: string | null;
}

export interface NarrativeDiagram {
  nodes: NarrativeDiagramNode[];
  edges: NarrativeDiagramEdge[];
}

export interface ReviewNarrative {
  schema_version: "narrative-1" | string;
  run_id: string;
  pr?: { repo: string; number: number };
  head_sha: string;
  base_sha?: string;
  generator: { agent: string; model: string; effort: string; prompt_version: string };
  /** partial: the input was truncated or validation dropped items. */
  status: "completed" | "partial";
  input: {
    files_total: number;
    files_in_input: number;
    changed_lines_total: number;
    changed_lines_in_input: number;
    truncated: boolean;
    finding_fingerprints: string[];
  };
  validation_notes?: string[] | null;
  behavior_changes: NarrativeBehaviorChange[];
  risk: { level: NarrativeRiskLevel; rationale: string[] };
  tour: NarrativeTourStep[];
  diagram?: NarrativeDiagram | null;
}

export type NarrativeStatus = "ready" | "pending" | "failed" | "unavailable";

export interface ReviewPanelResponse {
  repo: string;
  pr_number: number;
  run: ReviewPanelRun | null;
  findings: ReviewPanelFinding[];
  jobs: ReviewPanelJob[];
  pr?: ReviewPanelPullRequest | null;
  /** Completed or degraded reviews of this PR. */
  review_count?: number;
  /** The latest narrative (A7.1) or null. Optional: older backends omit it. */
  narrative?: ReviewNarrative | null;
  /** Optional: older backends omit it; read missing as "unavailable". */
  narrative_status?: NarrativeStatus | null;
}

export type ReviewSeverity = "P0" | "P1" | "P2" | "P3";

export interface ReviewInboxItem {
  repo: string;
  pr_number: number;
  title: string | null;
  author: string | null;
  head_branch: string | null;
  base_branch: string | null;
  state: "open" | "closed" | "merged" | null;
  draft: boolean;
  additions: number | null;
  deletions: number | null;
  url: string | null;
  run_id: string;
  run_status: string;
  run_status_reason: string | null;
  head_sha: string;
  score: number | null;
  review_count: number;
  open_counts: Record<ReviewSeverity, number>;
  open_total: number;
  blocking_count: number;
  job_active: boolean;
  updated_at: string | null;
  /** The PR's current head per Neura's GitHub cache; null when unknown. */
  pr_head_sha?: string | null;
}

export interface ReviewInboxResponse {
  items: ReviewInboxItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface ReviewInboxParams {
  repo?: string;
  author?: string;
  state?: "open" | "closed" | "all";
  minScore?: number;
  maxScore?: number;
  severities?: ReviewSeverity[];
  /** Free text matched against title, repo, #number and author, before paging. */
  text?: string;
  limit?: number;
  offset?: number;
}

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "";

export function reviewPanelPath(owner: string, repo: string, prNumber: number): string {
  return `/api/proxy/reviews/panel/${encodeURIComponent(owner)}/${encodeURIComponent(
    repo
  )}/${prNumber}`;
}

export async function fetchReviewPanel(
  owner: string,
  repo: string,
  prNumber: number
): Promise<ReviewPanelResponse> {
  const res = await fetch(`${API_BASE}${reviewPanelPath(owner, repo, prNumber)}`, {
    headers: { "Content-Type": "application/json" },
  });
  if (!res.ok) {
    const body = await res.text().catch(() => "");
    throw new Error(body || `API error ${res.status}`);
  }
  return res.json() as Promise<ReviewPanelResponse>;
}

export function reviewInboxPath(params: ReviewInboxParams = {}): string {
  const q = new URLSearchParams();
  if (params.repo) q.set("repo", params.repo);
  if (params.author) q.set("author", params.author);
  if (params.state) q.set("state", params.state);
  if (params.minScore != null) q.set("min_score", String(params.minScore));
  if (params.maxScore != null) q.set("max_score", String(params.maxScore));
  // One comma-separated value: the dashboard proxy forwards a single value per key.
  if (params.severities?.length) q.set("severity", params.severities.join(","));
  if (params.text?.trim()) q.set("q", params.text.trim());
  if (params.limit != null) q.set("limit", String(params.limit));
  if (params.offset != null) q.set("offset", String(params.offset));
  const qs = q.toString();
  return `/api/proxy/reviews/inbox${qs ? `?${qs}` : ""}`;
}

/** One coding thread involved in a pull request. `session_id` is the family root. */
export interface ReviewPrSession {
  session_id: string;
  user_id: string | null;
  owner_name: string | null;
  digest_title: string | null;
  first_prompt_preview: string | null;
  tool: string | null;
  kind: string | null;
  parent_external_id: string | null;
  /** Set when an agent or a program started this root, or its launcher was never captured. */
  orphan_reason?: "parent_not_captured" | "automated" | null;
  started_at: string | null;
  last_event_at: string | null;
  source: string;
  confidence: string;
  evidence: string;
  /** Sessions in this family that touched the PR, including the root. */
  linked_session_count: number;
}

export interface ReviewPrSessionGroup {
  repo: string;
  pr_number: number;
  /** Family roots involved, including ones the response omitted. */
  session_count: number;
  sessions: ReviewPrSession[];
}

export interface ReviewPrSessionsResponse {
  /** False when session storage could not be read. Empty items then means "unknown". */
  available: boolean;
  items: ReviewPrSessionGroup[];
}

export function prSessionKey(repo: string, prNumber: number): string {
  return `${repo.toLowerCase()}#${prNumber}`;
}

export function reviewPrSessionsPath(
  prs: { repo: string; pr_number: number }[],
  perPr?: number,
): string {
  const q = new URLSearchParams();
  for (const pr of prs) q.append("pr", `${pr.repo}/${pr.pr_number}`);
  if (perPr != null) q.set("per_pr", String(perPr));
  const qs = q.toString();
  return `/api/proxy/reviews/pr-sessions${qs ? `?${qs}` : ""}`;
}

export async function fetchReviewPrSessions(
  prs: { repo: string; pr_number: number }[],
  perPr?: number,
): Promise<ReviewPrSessionsResponse> {
  const res = await fetch(`${API_BASE}${reviewPrSessionsPath(prs, perPr)}`, {
    headers: { "Content-Type": "application/json" },
  });
  if (!res.ok) {
    const body = await res.text().catch(() => "");
    throw new Error(body || `API error ${res.status}`);
  }
  return res.json() as Promise<ReviewPrSessionsResponse>;
}

export async function fetchReviewInbox(
  params: ReviewInboxParams = {}
): Promise<ReviewInboxResponse> {
  const res = await fetch(`${API_BASE}${reviewInboxPath(params)}`, {
    headers: { "Content-Type": "application/json" },
  });
  if (!res.ok) {
    const body = await res.text().catch(() => "");
    throw new Error(body || `API error ${res.status}`);
  }
  return res.json() as Promise<ReviewInboxResponse>;
}
