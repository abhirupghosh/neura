/**
 * Typed client for the neura-review panel read API
 * (`GET /api/reviews/panel/{owner}/{repo}/{pr}`, `api_reviews_panel.py`).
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
  disputed_by_human: boolean;
  explanation_md: string;
  explanation_is_fallback: boolean;
  events: ReviewPanelEvent[];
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

export interface ReviewPanelResponse {
  repo: string;
  pr_number: number;
  run: ReviewPanelRun | null;
  findings: ReviewPanelFinding[];
  jobs: ReviewPanelJob[];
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
