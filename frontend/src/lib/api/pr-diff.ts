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

// --- PR comments (Phase 5) ---------------------------------------------------

/**
 * GitHub reaction summary attached to an inline review comment.
 * All counts are non-negative integers; `total_count` is GitHub's own sum.
 */
export type PRReactions = {
  "+1": number;
  "-1": number;
  laugh: number;
  hooray: number;
  confused: number;
  heart: number;
  rocket: number;
  eyes: number;
  total_count: number;
};

/**
 * Single inline review comment as projected by the Phase 1 + Phase 2 backend.
 *
 * Fields beyond GitHub's REST schema (`resolved`, `outdated`, `collapsed`,
 * `minimized`, `minimized_reason`, `thread_id`) are layered on from a
 * GraphQL `reviewThreads` round-trip in `api_admin_orchestration.py` —
 * see Phase 2 commit `cb79379` for the cross-reference logic.
 *
 * `line` is null for outdated comments; use `original_line` as the anchor.
 */
export interface PRInlineComment {
  id: number;
  node_id: string;
  review_id: number | null;
  thread_id: string | null;
  in_reply_to_id: number | null;
  path: string;
  line: number | null;
  original_line: number | null;
  side: "LEFT" | "RIGHT";
  start_line: number | null;
  start_side: "LEFT" | "RIGHT" | null;
  diff_hunk: string;
  commit_id: string;
  original_commit_id: string;
  subject_type: "line" | "file";
  body: string;
  author: { login: string; type: string; id: number; avatar_url?: string };
  created_at: string;
  updated_at: string;
  reactions: PRReactions;
  html_url: string;
  resolved: boolean | null;
  resolved_by: { login: string } | null;
  outdated: boolean | null;
  collapsed: boolean | null;
  minimized: boolean | null;
  minimized_reason: string | null;
}

/**
 * Conversation (issue-level) comment shape. Phase 6 renders these in the
 * timeline panel; Phase 5 only types it so the response payload parses
 * cleanly. Keep this loose until Phase 6 nails down the renderer needs.
 */
export interface PRConversationComment {
  id: number;
  node_id: string;
  body: string;
  author: { login: string; type: string; id: number; avatar_url?: string };
  created_at: string;
  updated_at: string;
  reactions: PRReactions;
  html_url: string;
  minimized: boolean | null;
  minimized_reason: string | null;
}

export interface PRCommentsResponse {
  inline: PRInlineComment[];
  conversation: PRConversationComment[];
  pagination: {
    has_more_inline: boolean;
    has_more_conversation: boolean;
  };
}

export async function fetchPRComments(
  owner: string,
  repo: string,
  number: number
): Promise<PRCommentsResponse> {
  return fetchJson<PRCommentsResponse>(
    `/api/prs/${encodeSegment(owner)}/${encodeSegment(repo)}/${number}/comments`
  );
}

// --- Thread grouping ---------------------------------------------------------

/**
 * Grouped representation of a GitHub review thread: a root inline comment
 * plus any replies. The backend returns a flat list; we reconstruct threads
 * client-side so the renderer can collapse / anchor them as a unit.
 */
export interface PRCommentThread {
  /** Database id of the root comment (stable, equal to GraphQL `databaseId`). */
  rootId: number;
  /** GraphQL thread node id; same for every comment in the group. */
  threadId: string | null;
  path: string;
  /** Current diff line (null when outdated). */
  line: number | null;
  /** Anchor line at original review time. Always present on valid threads. */
  originalLine: number | null;
  /** Side of the diff this thread anchors to. */
  side: "LEFT" | "RIGHT";
  resolved: boolean;
  resolvedBy: { login: string } | null;
  outdated: boolean;
  /** GraphQL hint that the thread starts collapsed (e.g. resolved threads). */
  collapsed: boolean;
  /** Ordered ascending by `created_at`; index 0 is the root. */
  comments: PRInlineComment[];
}

/**
 * Group a flat list of inline comments into root+replies threads.
 *
 * Algorithm:
 * 1. Bucket by `thread_id` when present (GraphQL guarantees uniqueness per
 *    review thread). When the GraphQL state didn't merge for a comment
 *    (e.g. older PR re-fetch races), fall back to following the
 *    `in_reply_to_id` chain to find a parent that does have a thread_id,
 *    otherwise treat the comment as its own thread.
 * 2. Sort each bucket by `created_at` ascending — earliest wins as root.
 * 3. Thread-level flags come from the root comment (Phase 2 mirrors the
 *    GraphQL thread state onto every comment in the bucket, but trust the
 *    root to keep the contract identical to the GraphQL source).
 */
export function groupCommentsIntoThreads(
  inline: PRInlineComment[]
): PRCommentThread[] {
  const byId = new Map<number, PRInlineComment>();
  for (const c of inline) byId.set(c.id, c);

  // Resolve each comment to a stable bucket key. Prefer `thread_id`; if
  // missing, walk `in_reply_to_id` up to a parent that has one; finally
  // synthesize a unique per-comment key.
  const keyFor = (c: PRInlineComment): string => {
    if (c.thread_id) return `t:${c.thread_id}`;
    let cursor: PRInlineComment | undefined = c;
    const seen = new Set<number>();
    while (cursor?.in_reply_to_id != null && !seen.has(cursor.id)) {
      seen.add(cursor.id);
      const parent = byId.get(cursor.in_reply_to_id);
      if (!parent) break;
      if (parent.thread_id) return `t:${parent.thread_id}`;
      cursor = parent;
    }
    // Walk replies forward too, in case the root we hold is missing a
    // thread_id but a later sibling has one (rare GraphQL flake).
    return `r:${c.id}`;
  };

  const buckets = new Map<string, PRInlineComment[]>();
  for (const c of inline) {
    const k = keyFor(c);
    const list = buckets.get(k);
    if (list) list.push(c);
    else buckets.set(k, [c]);
  }

  const threads: PRCommentThread[] = [];
  for (const bucket of buckets.values()) {
    bucket.sort((a, b) => a.created_at.localeCompare(b.created_at));
    const root = bucket[0];
    threads.push({
      rootId: root.id,
      threadId: root.thread_id,
      path: root.path,
      line: root.line,
      originalLine: root.original_line,
      side: root.side,
      resolved: root.resolved === true,
      resolvedBy: root.resolved_by,
      outdated: root.outdated === true,
      collapsed: root.collapsed === true || root.resolved === true,
      comments: bucket,
    });
  }

  // Stable order across renders: by path, then by anchor line.
  threads.sort((a, b) => {
    if (a.path !== b.path) return a.path.localeCompare(b.path);
    const al = a.line ?? a.originalLine ?? 0;
    const bl = b.line ?? b.originalLine ?? 0;
    return al - bl;
  });
  return threads;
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

// --- PR reviews (Phase 6) ----------------------------------------------------

/**
 * Review states surfaced by GitHub.
 *
 * - APPROVED          — explicit approve (green)
 * - CHANGES_REQUESTED — explicit request changes (red)
 * - COMMENTED         — submitted review without approve/changes verdict;
 *                       most bot review jobs (Greptile, code-quality) use this
 *                       state purely as a wrapper around inline findings
 * - DISMISSED         — review was dismissed by another maintainer
 * - PENDING           — draft, not yet submitted (rare in REST; included for parity)
 */
export type PRReviewState =
  | "APPROVED"
  | "CHANGES_REQUESTED"
  | "COMMENTED"
  | "DISMISSED"
  | "PENDING";

/**
 * Projected PR review submission. Backend contract is defined in
 * `api_admin_orchestration._review_view` — keep the field set in lockstep.
 *
 * `inline_comment_ids` is the list of inline review-comment ids this review
 * authored. We use it to compute per-review summary counters
 * (total / resolved / outdated) by intersecting with `PRCommentThread`s.
 */
export interface PRReview {
  id: number;
  node_id: string;
  author: { login: string; type: string; id: number; avatar_url?: string };
  state: PRReviewState;
  /** Markdown review body. Often empty when the review only carries inline findings. */
  body: string;
  commit_id: string;
  submitted_at: string;
  html_url: string;
  inline_comment_ids: number[];
}

export interface PRReviewsResponse {
  reviews: PRReview[];
}

export async function fetchPRReviews(
  owner: string,
  repo: string,
  number: number
): Promise<PRReviewsResponse> {
  return fetchJson<PRReviewsResponse>(
    `/api/prs/${encodeSegment(owner)}/${encodeSegment(repo)}/${number}/reviews`
  );
}
