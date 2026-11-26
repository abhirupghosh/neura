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
  /** The commit the list was read at; absent from older backends. */
  head_sha?: string | null;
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
  /**
   * Client-only flag (Phase 7b) — true while the optimistic insert is in
   * flight to GitHub. Never set by the backend. The renderer dims the
   * comment and disables follow-up actions until it clears.
   */
  pending?: boolean;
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
  /** Client-only optimistic flag (Phase 7b); see PRInlineComment.pending. */
  pending?: boolean;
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

// --- PR comment writes (Phase 7b) -------------------------------------------

/**
 * Discriminated request body for ``POST /api/prs/{o}/{r}/{n}/comments``.
 *
 * Mirrors the Pydantic models in
 * ``src/neura/server/api_admin_orchestration.py`` (Phase 7a commit
 * ``0e15c49``). The discriminator key is ``kind``; pass each variant's
 * required fields and nothing else — the server validates strictly.
 *
 * For ``inline`` requests, never include ``commit_id``; the backend
 * resolves it from the PR head SHA at write time. ``start_line`` and
 * ``start_side`` are either both null (single-line) or both set
 * (multi-line range); mixing the two causes a 422 from Pydantic.
 */
export type CreateInlineComment = {
  kind: "inline";
  body: string;
  path: string;
  line: number;
  side: "LEFT" | "RIGHT";
  start_line?: number | null;
  start_side?: "LEFT" | "RIGHT" | null;
};

export type CreateReplyComment = {
  kind: "reply";
  body: string;
  in_reply_to: number;
};

export type CreateConversationCommentRequest = {
  kind: "conversation";
  body: string;
};

export type CreateCommentRequest =
  | CreateInlineComment
  | CreateReplyComment
  | CreateConversationCommentRequest;

/**
 * Failure modes the writer UI maps to distinct user-facing affordances.
 *
 * - ``validation``  → 400/422: Pydantic / GitHub field-level error, surface
 *                     the ``detail`` verbatim to the composer.
 * - ``not_found``   → 404: PR does not exist (or repo access denied).
 * - ``stale_sha``   → 409: PR head moved between read and write; UI should
 *                     refetch diff/files/comments and re-enable the form
 *                     without auto-retrying (line anchors may no longer
 *                     apply).
 * - ``upstream``    → 502 (or other 5xx) — GitHub unreachable / errored.
 * - ``network``     → ``fetch`` rejected before we ever got a status.
 */
export type PRCommentWriteReason =
  | "validation"
  | "not_found"
  | "stale_sha"
  | "upstream"
  | "network";

export class PRCommentWriteError extends Error {
  status: number;
  detail: string;
  reason: PRCommentWriteReason;

  constructor(status: number, detail: string, reason: PRCommentWriteReason) {
    super(detail);
    this.name = "PRCommentWriteError";
    this.status = status;
    this.detail = detail;
    this.reason = reason;
  }
}

function reasonForStatus(status: number): PRCommentWriteReason {
  if (status === 404) return "not_found";
  if (status === 409) return "stale_sha";
  if (status === 400 || status === 422) return "validation";
  if (status >= 500) return "upstream";
  // Other 4xx (401/403) — treat as upstream so the UI shows a generic retry;
  // the message is preserved in PRCommentWriteError.detail for debugging.
  return "upstream";
}

/**
 * Overload signatures so callers get the precise response shape per kind
 * without an extra type-narrow on their side.
 */
export async function postPRComment(
  owner: string,
  repo: string,
  number: number,
  body: CreateInlineComment | CreateReplyComment
): Promise<PRInlineComment>;
export async function postPRComment(
  owner: string,
  repo: string,
  number: number,
  body: CreateConversationCommentRequest
): Promise<PRConversationComment>;
export async function postPRComment(
  owner: string,
  repo: string,
  number: number,
  body: CreateCommentRequest
): Promise<PRInlineComment | PRConversationComment>;
export async function postPRComment(
  owner: string,
  repo: string,
  number: number,
  body: CreateCommentRequest
): Promise<PRInlineComment | PRConversationComment> {
  const path = `/api/prs/${encodeSegment(owner)}/${encodeSegment(repo)}/${number}/comments`;
  let res: Response;
  try {
    res = await fetch(`${API_BASE}${proxyPath(path)}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
  } catch (err) {
    const message = err instanceof Error ? err.message : "Network request failed";
    throw new PRCommentWriteError(0, message, "network");
  }

  if (res.ok) {
    return (await res.json()) as PRInlineComment | PRConversationComment;
  }

  // Try to extract a FastAPI / Pydantic ``detail`` payload; fall back to text.
  let detail = "";
  try {
    const text = await res.text();
    if (text) {
      try {
        const parsed = JSON.parse(text) as { detail?: unknown };
        if (typeof parsed.detail === "string") {
          detail = parsed.detail;
        } else if (parsed.detail != null) {
          // Pydantic validation errors come back as a list of dicts; render
          // the first ``msg`` so the composer can show something concrete.
          if (Array.isArray(parsed.detail) && parsed.detail.length > 0) {
            const first = parsed.detail[0] as { msg?: string };
            if (typeof first?.msg === "string") detail = first.msg;
            else detail = JSON.stringify(parsed.detail);
          } else {
            detail = JSON.stringify(parsed.detail);
          }
        } else {
          detail = text;
        }
      } catch {
        detail = text;
      }
    }
  } catch {
    /* swallow; we'll fall through to the generic message below */
  }

  if (!detail) detail = `API error ${res.status}`;
  throw new PRCommentWriteError(res.status, detail, reasonForStatus(res.status));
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
  /**
   * Client-only (Phase 7b): true while the root optimistic insert is still
   * in flight. Reply boxes hide for pending threads — we don't have a real
   * GitHub id to reply to yet.
   */
  pending?: boolean;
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
      pending: root.pending === true,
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

// --- PR checks (Phase 8) -----------------------------------------------------

/**
 * GitHub Checks API run lifecycle states. ``queued``/``in_progress`` are
 * "live" — UI should poll. ``completed`` is terminal; inspect ``conclusion``
 * for verdict.
 */
export type CheckStatus = "queued" | "in_progress" | "completed";

/**
 * Verdict from GitHub once a check finishes. ``null`` while still running
 * (status != "completed"). ``neutral``/``skipped`` are non-blocking;
 * ``failure``/``timed_out``/``cancelled``/``action_required`` are blockers.
 */
export type CheckConclusion =
  | "success"
  | "failure"
  | "neutral"
  | "cancelled"
  | "timed_out"
  | "action_required"
  | "stale"
  | "skipped"
  | null;

/**
 * Single check-run as returned (flattened) by the Phase 1 backend endpoint
 * ``GET /api/prs/{owner}/{repo}/{number}/checks``. Shape mirrors GitHub's
 * `check-runs` REST schema — we only project the fields the UI needs:
 *
 * - ``status`` + ``conclusion`` drive the status pill / row icon
 * - ``started_at`` / ``completed_at`` are used for duration display
 * - ``html_url`` is the GitHub Actions run page; ``details_url`` is the
 *   check provider's deep link (often identical for actions, different
 *   for third-party check apps like Greptile)
 * - ``output.summary`` / ``output.text`` are the inline Markdown the
 *   check writer publishes (e.g. via GitHub Actions ``$GITHUB_STEP_SUMMARY``);
 *   ``output.annotations_count`` and ``output.annotations_url`` let us
 *   surface "N annotations" with a link-out without fetching them inline.
 *
 * ``app`` may be null in rare cases (e.g. legacy commit statuses surfaced as
 * checks); group key falls back through name → "unknown".
 */
export interface PRCheckRun {
  id: number;
  name: string;
  status: CheckStatus;
  conclusion: CheckConclusion;
  started_at: string | null;
  completed_at: string | null;
  html_url: string;
  details_url: string;
  head_sha: string;
  app: { name: string; slug: string } | null;
  output: {
    title: string | null;
    summary: string | null;
    text: string | null;
    annotations_count: number;
    annotations_url: string | null;
  } | null;
}

/**
 * Backend response envelope. ``head_sha`` is the resolved PR tip the
 * endpoint queried — included so the UI can show "checks for abc1234"
 * if the head moves between renders.
 */
export interface PRChecksResponse {
  check_runs: PRCheckRun[];
  head_sha?: string;
}

export async function fetchPRChecks(
  owner: string,
  repo: string,
  number: number
): Promise<PRChecksResponse> {
  return fetchJson<PRChecksResponse>(
    `/api/prs/${encodeSegment(owner)}/${encodeSegment(repo)}/${number}/checks`
  );
}

// --- Linear -> related PRs (NEURA-500 reverse-link wiring) ---------------------

/**
 * A PR projection returned by the reverse-link helper
 * `GET /api/proxy/linear/{identifier}/prs`. Each row is one PR entity that has
 * been linked back to a Linear ticket via the PR Companion write-back path
 * (see `neura.server.pr_companion_linear_writeback`).
 *
 * `state` is normalized server-side: `open` / `closed` / `merged`. The legacy
 * GitHub "closed-without-merge" case maps to `closed`.
 */
export type RelatedPR = {
  pr_number: number;
  repo_owner: string;
  repo_name: string;
  title: string;
  state: "open" | "closed" | "merged";
  html_url: string;
  author_login: string | null;
  updated_at: string;
};

/**
 * Envelope returned by `GET /api/proxy/linear/{identifier}/prs`.
 * `identifier` echoes the URL parameter so the response is self-describing
 * when merging multiple parallel fetches client-side.
 */
export type LinearPRsResponse = {
  identifier: string;
  prs: RelatedPR[];
};

/**
 * Linear identifier shape Linear API + UI guarantees:
 *   <TEAM_KEY>-<NUMBER>
 * where TEAM_KEY is 2-16 uppercase alphanumerics (must start with a letter)
 * and NUMBER is 1-7 digits. Validated client-side so we can short-circuit
 * obviously-malformed inputs (e.g. raw issue UUIDs, free-form notes that
 * happen to contain "-1") before paying the proxy round-trip.
 */
const LINEAR_IDENTIFIER_RE = /^[A-Z][A-Z0-9]{1,15}-\d{1,7}$/;

export function isLinearIdentifier(value: string): boolean {
  return LINEAR_IDENTIFIER_RE.test(value);
}

/**
 * Fetch every PR that has been linked to a given Linear ticket.
 *
 * Throws synchronously (before the fetch) if `identifier` does not match the
 * canonical `TEAM-123` shape — this keeps SWR caches free of obviously-bogus
 * keys when the upstream payload carries a malformed string.
 */
export async function fetchPRsForLinearIssue(
  identifier: string,
  options?: {
    state?: "open" | "closed" | "merged" | "all";
    limit?: number;
  }
): Promise<LinearPRsResponse> {
  if (!isLinearIdentifier(identifier)) {
    throw new Error(`Invalid Linear identifier: ${identifier}`);
  }
  const params = new URLSearchParams();
  if (options?.state) params.set("state", options.state);
  if (typeof options?.limit === "number") params.set("limit", String(options.limit));
  const qs = params.toString();
  const suffix = qs ? `?${qs}` : "";
  return fetchJson<LinearPRsResponse>(
    `/api/linear/${encodeSegment(identifier)}/prs${suffix}`
  );
}

/**
 * Stable per-PR key used to dedupe across multiple Linear-identifier fetches
 * (a PR may legitimately appear under two tickets if both are referenced in
 * its description). Lowercased so case-skew in repo-owner doesn't leak
 * duplicate rows.
 */
export function relatedPRKey(pr: Pick<RelatedPR, "repo_owner" | "repo_name" | "pr_number">): string {
  return `${pr.repo_owner.toLowerCase()}/${pr.repo_name.toLowerCase()}#${pr.pr_number}`;
}

/**
 * Pure helper: merge N `LinearPRsResponse` lists, dedupe by `relatedPRKey`,
 * exclude the current PR, and sort by `updated_at` desc. Extracted as a pure
 * function so the unit tests don't have to mock SWR.
 */
export function mergeRelatedPRs(
  responses: ReadonlyArray<LinearPRsResponse | undefined>,
  excludeKey: string
): RelatedPR[] {
  const seen = new Map<string, RelatedPR>();
  for (const response of responses) {
    if (!response || !Array.isArray(response.prs)) continue;
    for (const pr of response.prs) {
      const key = relatedPRKey(pr);
      if (key === excludeKey) continue;
      // First-write-wins: if the same PR appears under two tickets, the
      // earlier identifier's payload anchors the row. Both share the same
      // GitHub-sourced fields anyway, so this only matters if the backend
      // ever serves divergent rows (it doesn't today, by construction).
      if (!seen.has(key)) seen.set(key, pr);
    }
  }
  return Array.from(seen.values()).sort((a, b) =>
    b.updated_at.localeCompare(a.updated_at)
  );
}
