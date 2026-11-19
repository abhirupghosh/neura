/**
 * Typed client for "act on GitHub as yourself" (`api_github_user.py`,
 * backend prefix `/api/github-user`).
 *
 * Every write here is performed on GitHub as the signed-in user through the
 * Neura GitHub App's user access token, so approvals count as the user's real
 * reviews. The token never reaches the browser: the backend only returns the
 * connection status and GitHub ids/URLs.
 *
 * Dry run: when the backend runs with `OUTBOUND_DRY_RUN` (preview
 * environments), every PR action returns a simulated success with
 * `dry_run: true` and nothing reaches GitHub. Show that to the user.
 *
 * Errors: a non-2xx response throws {@link GitHubUserActionError} with the
 * backend's stable `code` (for example `github_not_connected`,
 * `github_reconnect_required`, `head_sha_mismatch`, `github_forbidden`).
 * Use {@link needsGitHubConnection} to decide when to show
 * `GitHubConnectBanner`.
 *
 * Routing: `/api/proxy/github-user/...` is forwarded by the Next.js proxy to
 * the backend's `/api/github-user/...`, signed as the session user.
 */

import useSWR from "swr";

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "";

export const GITHUB_USER_CONNECTION_SWR_KEY = "github-user-connection";
/** `postMessage` source used by the Settings popup when a connection completes. */
export const GITHUB_USER_MESSAGE_SOURCE = "neura-github-user";

export type GitHubUserConnectionState = "not_connected" | "active" | "reconnect_required";

export interface GitHubUserConnection {
  connected: boolean;
  state: GitHubUserConnectionState;
  github_login: string | null;
  github_user_id: number | null;
  /** Fixed reason code when `state` is `reconnect_required` (e.g. `refresh_rejected`). */
  reason: string | null;
  access_token_expires_at: string | null;
  refresh_token_expires_at: string | null;
  connected_at: string | null;
}

export interface GitHubUserDisconnectResult {
  disconnected: boolean;
  revoked_on_github: boolean;
}

export interface PullRequestRef {
  owner: string;
  repo: string;
  number: number;
}

export type MergeMethod = "merge" | "squash" | "rebase";

export interface MergeResult {
  merged: boolean;
  sha: string | null;
  message: string | null;
  /** True when the backend ran with OUTBOUND_DRY_RUN: nothing was sent to GitHub. */
  dry_run: boolean;
}

export interface ReviewResult {
  review_id: number | null;
  state: string | null;
  commit_id: string | null;
  html_url: string | null;
  /** True when the backend ran with OUTBOUND_DRY_RUN: nothing was sent to GitHub. */
  dry_run: boolean;
}

export interface CommentResult {
  comment_id: number | null;
  node_id: string | null;
  html_url: string | null;
  /** True when the backend ran with OUTBOUND_DRY_RUN: nothing was sent to GitHub. */
  dry_run: boolean;
}

export interface ThreadResult {
  thread_id: string;
  is_resolved: boolean;
  /** True when the backend ran with OUTBOUND_DRY_RUN: nothing was sent to GitHub. */
  dry_run: boolean;
}

export interface ReviewersResult {
  requested_reviewers: string[];
  requested_teams: string[];
  /** True when the backend ran with OUTBOUND_DRY_RUN: nothing was sent to GitHub. */
  dry_run: boolean;
}

export interface DraftResult {
  is_draft: boolean;
  /** True when the backend ran with OUTBOUND_DRY_RUN: nothing was sent to GitHub. */
  dry_run: boolean;
}

export interface PullStateResult {
  state: string;
  /** True when the backend ran with OUTBOUND_DRY_RUN: nothing was sent to GitHub. */
  dry_run: boolean;
}

/** Stable error codes the backend returns in `detail.code`. */
export type GitHubUserErrorCode =
  | "github_not_connected"
  | "github_reconnect_required"
  | "web_session_required"
  | "head_sha_mismatch"
  | "not_mergeable"
  | "already_merged"
  | "pr_not_open"
  | "thread_not_found"
  | "github_forbidden"
  | "github_not_found"
  | "github_validation"
  | "github_rate_limited"
  | "github_unavailable"
  | "app_not_configured"
  | (string & {});

export class GitHubUserActionError extends Error {
  readonly status: number;
  readonly code: GitHubUserErrorCode;
  /** Extra fields, e.g. `expected_head_sha` / `actual_head_sha` on a head mismatch. */
  readonly detail: Record<string, unknown>;

  constructor(status: number, code: string, message: string, detail: Record<string, unknown>) {
    super(message);
    this.name = "GitHubUserActionError";
    this.status = status;
    this.code = code;
    this.detail = detail;
  }
}

/** True when the fix is to (re)connect GitHub: show `GitHubConnectBanner`. */
export function needsGitHubConnection(err: unknown): boolean {
  return (
    err instanceof GitHubUserActionError &&
    (err.code === "github_not_connected" || err.code === "github_reconnect_required")
  );
}

async function toError(res: Response): Promise<GitHubUserActionError> {
  const text = await res.text().catch(() => "");
  let detail: unknown = null;
  try {
    detail = (JSON.parse(text) as { detail?: unknown }).detail;
  } catch {
    detail = null;
  }
  if (detail && typeof detail === "object" && !Array.isArray(detail)) {
    const record = detail as Record<string, unknown>;
    const code = typeof record.code === "string" ? record.code : `http_${res.status}`;
    const message =
      typeof record.message === "string" ? record.message : `GitHub action failed (${res.status})`;
    return new GitHubUserActionError(res.status, code, message, record);
  }
  if (typeof detail === "string") {
    return new GitHubUserActionError(res.status, `http_${res.status}`, detail, {});
  }
  if (Array.isArray(detail)) {
    return new GitHubUserActionError(res.status, "invalid_request", "Invalid request", {
      errors: detail,
    });
  }
  return new GitHubUserActionError(
    res.status,
    `http_${res.status}`,
    text || `API error ${res.status}`,
    {},
  );
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(`${API_BASE}/api/proxy/github-user${path}`, {
    ...init,
    headers: { "Content-Type": "application/json", ...(init.headers as Record<string, string>) },
  });
  if (!res.ok) throw await toError(res);
  return res.json() as Promise<T>;
}

function post<T>(path: string, body?: unknown): Promise<T> {
  return request<T>(path, {
    method: "POST",
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

/** `/prs/{owner}/{repo}/{number}` with each segment encoded. */
export function pullRequestPath(ref: PullRequestRef): string {
  return `/prs/${encodeURIComponent(ref.owner)}/${encodeURIComponent(ref.repo)}/${ref.number}`;
}

// ---------- Connection ----------

export function getGitHubUserConnection(): Promise<GitHubUserConnection> {
  return request<GitHubUserConnection>("/connection");
}

export function useGitHubUserConnection() {
  return useSWR<GitHubUserConnection>(GITHUB_USER_CONNECTION_SWR_KEY, getGitHubUserConnection);
}

export function startGitHubUserConnect(): Promise<{ launch_url: string }> {
  return post<{ launch_url: string }>("/connect");
}

export function completeGitHubUserConnect(token: string): Promise<GitHubUserConnection> {
  return post<GitHubUserConnection>("/connect/complete", { token });
}

export function disconnectGitHubUser(): Promise<GitHubUserDisconnectResult> {
  return request<GitHubUserDisconnectResult>("/connection", { method: "DELETE" });
}

/**
 * Open the GitHub authorization popup. The window is opened synchronously
 * (inside the click handler, so popup blockers allow it) and navigated once
 * the backend returns the launch URL. GitHub lands the popup on
 * `/settings#github_user_pending=...`, which completes the connection and
 * posts {@link GITHUB_USER_MESSAGE_SOURCE} back to this window.
 */
export async function openGitHubConnectPopup(): Promise<void> {
  const width = 600;
  const height = 720;
  const left = Math.max(0, window.screenX + (window.outerWidth - width) / 2);
  const top = Math.max(0, window.screenY + (window.outerHeight - height) / 2);
  const popup = window.open(
    "about:blank",
    "neura-github-user",
    `popup=yes,width=${width},height=${height},left=${left},top=${top}`,
  );
  try {
    const { launch_url } = await startGitHubUserConnect();
    if (popup) {
      popup.location.href = launch_url;
    } else {
      window.location.href = launch_url;
    }
  } catch (err) {
    popup?.close();
    throw err;
  }
}

/** Accept completion messages only from this origin and with our source tag. */
export function isGitHubUserConnectedMessage(event: MessageEvent): boolean {
  if (event.origin !== window.location.origin) return false;
  const data = event.data as { source?: unknown } | null;
  return !!data && data.source === GITHUB_USER_MESSAGE_SOURCE;
}

// ---------- PR actions (performed as the user) ----------

export function mergePullRequest(
  ref: PullRequestRef,
  body: {
    merge_method: MergeMethod;
    /** The head SHA the user reviewed; the merge is refused (409) if the head moved. */
    expected_head_sha: string;
    commit_title?: string;
    commit_message?: string;
  },
): Promise<MergeResult> {
  return post<MergeResult>(`${pullRequestPath(ref)}/merge`, body);
}

export function approvePullRequest(
  ref: PullRequestRef,
  body: { body?: string; expected_head_sha?: string } = {},
): Promise<ReviewResult> {
  return post<ReviewResult>(`${pullRequestPath(ref)}/approve`, body);
}

export function requestChanges(
  ref: PullRequestRef,
  body: { body: string; expected_head_sha?: string },
): Promise<ReviewResult> {
  return post<ReviewResult>(`${pullRequestPath(ref)}/request-changes`, body);
}

export function commentOnPullRequest(ref: PullRequestRef, body: string): Promise<CommentResult> {
  return post<CommentResult>(`${pullRequestPath(ref)}/comments`, { body });
}

/** `threadId` is the GraphQL review-thread node id (`thread_id` on inline comments). */
export function replyToReviewThread(
  ref: PullRequestRef,
  threadId: string,
  body: string,
): Promise<CommentResult> {
  return post<CommentResult>(
    `${pullRequestPath(ref)}/threads/${encodeURIComponent(threadId)}/replies`,
    { body },
  );
}

export function resolveReviewThread(ref: PullRequestRef, threadId: string): Promise<ThreadResult> {
  return post<ThreadResult>(
    `${pullRequestPath(ref)}/threads/${encodeURIComponent(threadId)}/resolve`,
  );
}

export function unresolveReviewThread(
  ref: PullRequestRef,
  threadId: string,
): Promise<ThreadResult> {
  return post<ThreadResult>(
    `${pullRequestPath(ref)}/threads/${encodeURIComponent(threadId)}/unresolve`,
  );
}

export function requestReviewers(
  ref: PullRequestRef,
  body: { reviewers?: string[]; team_reviewers?: string[] },
): Promise<ReviewersResult> {
  return post<ReviewersResult>(`${pullRequestPath(ref)}/reviewers`, {
    reviewers: body.reviewers ?? [],
    team_reviewers: body.team_reviewers ?? [],
  });
}

export function convertToDraft(ref: PullRequestRef): Promise<DraftResult> {
  return post<DraftResult>(`${pullRequestPath(ref)}/draft`);
}

export function markReadyForReview(ref: PullRequestRef): Promise<DraftResult> {
  return post<DraftResult>(`${pullRequestPath(ref)}/ready-for-review`);
}

export function closePullRequest(ref: PullRequestRef): Promise<PullStateResult> {
  return post<PullStateResult>(`${pullRequestPath(ref)}/close`);
}

export function reopenPullRequest(ref: PullRequestRef): Promise<PullStateResult> {
  return post<PullStateResult>(`${pullRequestPath(ref)}/reopen`);
}
