// API client for the project-scoped GitHub PR + Issues cache.
//
// Every call goes through the Next.js server-side proxy at /api/proxy/*
// which injects the API_AUTH_TOKEN header. The browser never sees the secret.
//
// Backend contract:
//   GET  /api/projects/{project_id}/prs?state=...&limit=...&cursor=...
//   GET  /api/projects/{project_id}/prs/{pr_number}?repo=...
//   GET  /api/projects/{project_id}/prs/{pr_number}/comments?repo&kind&limit&cursor
//   GET  /api/projects/{project_id}/issues?state=...&limit=...&cursor=...&q=...
//   GET  /api/projects/{project_id}/issues/{issue_number}?repo=...
//   GET  /api/projects/{project_id}/issues/{issue_number}/comments?...
//   POST /api/github/sync/{project_id}   — PRs + plain Issues backfill
//
// Org-wide repos dashboard:
//   GET  /api/repos                       — RepoSummary[] aggregated across linked projects
//   GET  /api/repos/prs?state&repo&author&limit&cursor — firehose PR list

import type {
  GitHubIssue,
  GitHubIssueCommentsResponse,
  GitHubIssueListResponse,
  GitHubIssueState,
  GitHubIssueSummaryListResponse,
  GitHubPR,
  GitHubPRCommentKind,
  GitHubPRCommentsResponse,
  GitHubPRListResponse,
  GitHubPRSummaryListResponse,
  GitHubPRState,
  RepoSummary,
  RepoListResponse,
  RepoHub,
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

// ---------- Project-scoped plain Issues (Linear replacement Phase B) ----------

export interface ListIssuesOptions {
  state?: GitHubIssueState | "all";
  cursor?: string;
  limit?: number;
  repo?: string;
  q?: string;
  view?: "full" | "summary";
}

export function listIssues(
  projectId: string,
  opts: ListIssuesOptions & { view: "summary" }
): Promise<GitHubIssueSummaryListResponse>;
export function listIssues(
  projectId: string,
  opts?: ListIssuesOptions
): Promise<GitHubIssueListResponse>;
export async function listIssues(
  projectId: string,
  opts: ListIssuesOptions = {}
): Promise<GitHubIssueListResponse | GitHubIssueSummaryListResponse> {
  const params = new URLSearchParams();
  if (opts.state) params.set("state", opts.state);
  if (opts.cursor) params.set("cursor", opts.cursor);
  if (opts.limit) params.set("limit", String(opts.limit));
  if (opts.repo) params.set("repo", opts.repo);
  if (opts.q) params.set("q", opts.q);
  if (opts.view) params.set("view", opts.view);
  const qs = params.toString();
  return ghFetch<GitHubIssueListResponse | GitHubIssueSummaryListResponse>(
    `/api/projects/${encodeURIComponent(projectId)}/issues${qs ? `?${qs}` : ""}`
  );
}

export interface GetIssueOptions {
  repo?: string;
}

export async function getIssue(
  projectId: string,
  issueNumber: number,
  opts: GetIssueOptions = {}
): Promise<GitHubIssue> {
  const params = new URLSearchParams();
  if (opts.repo) params.set("repo", opts.repo);
  const qs = params.toString();
  return ghFetch<GitHubIssue>(
    `/api/projects/${encodeURIComponent(projectId)}/issues/${issueNumber}${
      qs ? `?${qs}` : ""
    }`
  );
}

export interface GetIssueCommentsOptions {
  repo?: string;
  cursor?: string;
  limit?: number;
}

export async function getIssueComments(
  projectId: string,
  issueNumber: number,
  opts: GetIssueCommentsOptions = {}
): Promise<GitHubIssueCommentsResponse> {
  const params = new URLSearchParams();
  if (opts.repo) params.set("repo", opts.repo);
  if (opts.cursor) params.set("cursor", opts.cursor);
  if (opts.limit) params.set("limit", String(opts.limit));
  const qs = params.toString();
  return ghFetch<GitHubIssueCommentsResponse>(
    `/api/projects/${encodeURIComponent(projectId)}/issues/${issueNumber}/comments${
      qs ? `?${qs}` : ""
    }`
  );
}

// ---------- Org-wide repos dashboard ----------

/** A missing or non-list payload is an empty repo set, not a crash. */
export function reposFromList(body: { repos?: RepoSummary[] | null } | null | undefined): RepoSummary[] {
  return Array.isArray(body?.repos) ? body.repos : [];
}

export async function listRepos(): Promise<RepoSummary[]> {
  const res = await ghFetch<RepoListResponse>(`/api/repos`);
  return reposFromList(res);
}

export async function getRepoHub(owner: string, name: string): Promise<RepoHub> {
  const data = await ghFetch<RepoHub>(
    `/api/repos/${encodeURIComponent(owner)}/${encodeURIComponent(name)}/hub`,
  );
  // A 200 with a missing `repo` used to crash the hub page (`hub.repo.html_url`).
  if (!data || typeof data !== "object") {
    return { repo: null, gitnexus: null };
  }
  return {
    repo: data.repo && typeof data.repo === "object" ? data.repo : null,
    gitnexus: data.gitnexus && typeof data.gitnexus === "object" ? data.gitnexus : null,
  };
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
