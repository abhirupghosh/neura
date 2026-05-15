/**
 * Typed client helpers for the PR diff/files/comments/reviews/checks/stack
 * endpoints exposed by `api_admin_orchestration.py`.
 *
 * Routing: the Next.js proxy at `src/app/api/proxy/[...path]/route.ts`
 * recognizes `prs` as a backend proxy path (see `BACKEND_PROXY_PATHS`),
 * so a call to `/api/prs/...` from the browser resolves to
 * `/api/proxy/prs/...` on the FastAPI backend.
 */

export type PRFileStatus =
  | "added"
  | "modified"
  | "removed"
  | "renamed"
  | "copied"
  | "changed"
  | "unchanged";

export interface PRFile {
  filename: string;
  status: PRFileStatus;
  additions: number;
  deletions: number;
  changes: number;
  /** Unified-diff hunk text. Omitted by GitHub for binaries and very large files. */
  patch?: string;
  previous_filename?: string;
  blob_url?: string;
  raw_url?: string;
  sha?: string;
}

export interface PRFilesResponse {
  files: PRFile[];
  has_more: boolean;
}

export interface PRDiffResponse {
  diff: string;
  head_sha: string;
  base_sha: string;
}

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "";

function proxyPath(path: string): string {
  if (path.startsWith("/api/")) {
    return `/api/proxy/${path.slice(5)}`;
  }
  return path;
}

async function fetchJson<T>(path: string): Promise<T> {
  const res = await fetch(`${API_BASE}${proxyPath(path)}`, {
    headers: { "Content-Type": "application/json" },
  });
  if (!res.ok) {
    const body = await res.text().catch(() => "");
    throw new Error(body || `API error ${res.status}`);
  }
  return res.json() as Promise<T>;
}

function encodeSegment(value: string): string {
  return encodeURIComponent(value);
}

export async function fetchPRFiles(
  owner: string,
  repo: string,
  number: number
): Promise<PRFilesResponse> {
  return fetchJson<PRFilesResponse>(
    `/api/prs/${encodeSegment(owner)}/${encodeSegment(repo)}/${number}/files`
  );
}

export async function fetchPRDiff(
  owner: string,
  repo: string,
  number: number
): Promise<PRDiffResponse> {
  return fetchJson<PRDiffResponse>(
    `/api/prs/${encodeSegment(owner)}/${encodeSegment(repo)}/${number}/diff`
  );
}
