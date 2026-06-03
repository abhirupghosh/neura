// API client for the project-scoped GitHub PR cache.
//
// Mirrors `listLinearIssues` and friends in `src/lib/api.ts`: every call goes
// through the Next.js server-side proxy at /api/proxy/* which injects the
// API_AUTH_TOKEN header. The browser never sees the secret.
//
// Backend contract (frozen, phases 2-5 ship the implementation):
//   GET  /api/projects/{project_id}/prs?state=...&limit=...&cursor=...
//   GET  /api/projects/{project_id}/prs/{pr_number}?repo=...
//   GET  /api/projects/{project_id}/prs/{pr_number}/comments?repo&kind&limit&cursor
//   POST /api/github/sync/{project_id}
//
// Org-wide repos dashboard (NEURA-XXX, see backend agent in parallel):
//   GET  /api/repos                       — RepoSummary[] aggregated across linked projects
//   GET  /api/repos/prs?state&repo&author&limit&cursor — firehose PR list

import type {
  GitHubPR,
  GitHubPRCommentKind,
  GitHubPRCommentsResponse,
  GitHubPRListResponse,
  GitHubPRSummaryListResponse,
  GitHubPRState,
  RepoSummary,
  RepoListResponse,
} from "@/lib/types";

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "";

function proxyPath(path: string): string {
  if (path.startsWith("/api/")) {
    return `/api/proxy/${path.slice(5)}`;
  }
  return path;
}

async function ghFetch<T>(path: string, options: RequestInit = {}): Promise<T> {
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

export interface ListPRsOptions {
  state?: GitHubPRState | "all";
  cursor?: string;
  limit?: number;
  view?: "full" | "summary";
}

export function listPRs(
  projectId: string,
  opts: ListPRsOptions & { view: "summary" }
): Promise<GitHubPRSummaryListResponse>;
export function listPRs(
  projectId: string,
  opts?: ListPRsOptions
): Promise<GitHubPRListResponse>;
export async function listPRs(
  projectId: string,
  opts: ListPRsOptions = {}
): Promise<GitHubPRListResponse | GitHubPRSummaryListResponse> {
  const params = new URLSearchParams();
  if (opts.state) params.set("state", opts.state);
  if (opts.cursor) params.set("cursor", opts.cursor);
  if (opts.limit) params.set("limit", String(opts.limit));
  if (opts.view) params.set("view", opts.view);
  const qs = params.toString();
  return ghFetch<GitHubPRListResponse | GitHubPRSummaryListResponse>(
    `/api/projects/${encodeURIComponent(projectId)}/prs${qs ? `?${qs}` : ""}`
  );
}

export interface GetPROptions {
  repo?: string;
}

export async function getPR(
  projectId: string,
  prNumber: number,
  opts: GetPROptions = {}
): Promise<GitHubPR> {
  const params = new URLSearchParams();
  if (opts.repo) params.set("repo", opts.repo);
  const qs = params.toString();
  return ghFetch<GitHubPR>(
    `/api/projects/${encodeURIComponent(projectId)}/prs/${prNumber}${
      qs ? `?${qs}` : ""
    }`
  );
}

export interface GetPRCommentsOptions {
  repo?: string;
  kind?: GitHubPRCommentKind | "all";
  cursor?: string;
  limit?: number;
}

export async function getPRComments(
  projectId: string,
  prNumber: number,
  opts: GetPRCommentsOptions = {}
): Promise<GitHubPRCommentsResponse> {
  const params = new URLSearchParams();
  if (opts.repo) params.set("repo", opts.repo);
  if (opts.kind) params.set("kind", opts.kind);
  if (opts.cursor) params.set("cursor", opts.cursor);
  if (opts.limit) params.set("limit", String(opts.limit));
  const qs = params.toString();
  return ghFetch<GitHubPRCommentsResponse>(
    `/api/projects/${encodeURIComponent(projectId)}/prs/${prNumber}/comments${
      qs ? `?${qs}` : ""
    }`
  );
}

export async function syncRepo(
  projectId: string
): Promise<{ status: string }> {
  return ghFetch<{ status: string }>(
    `/api/github/sync/${encodeURIComponent(projectId)}`,
    { method: "POST" }
  );
}

// ---------- Org-wide repos dashboard ----------

export async function listRepos(): Promise<RepoSummary[]> {
  const res = await ghFetch<RepoListResponse>(`/api/repos`);
  return res.repos;
}

export interface ListAllPRsOptions {
  state?: GitHubPRState | "all";
  repo?: string;
  author?: string;
  cursor?: string;
  limit?: number;
  view?: "full" | "summary";
}

export function listAllPRs(
  opts: ListAllPRsOptions & { view: "summary" }
): Promise<GitHubPRSummaryListResponse>;
export function listAllPRs(
  opts?: ListAllPRsOptions
): Promise<GitHubPRListResponse>;
export async function listAllPRs(
  opts: ListAllPRsOptions = {}
): Promise<GitHubPRListResponse | GitHubPRSummaryListResponse> {
  const params = new URLSearchParams();
  if (opts.state) params.set("state", opts.state);
  if (opts.repo) params.set("repo", opts.repo);
  if (opts.author) params.set("author", opts.author);
  if (opts.cursor) params.set("cursor", opts.cursor);
  if (opts.limit) params.set("limit", String(opts.limit));
  if (opts.view) params.set("view", opts.view);
  const qs = params.toString();
  return ghFetch<GitHubPRListResponse | GitHubPRSummaryListResponse>(
    `/api/repos/prs${qs ? `?${qs}` : ""}`
  );
}
