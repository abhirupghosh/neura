/**
 * Pure helpers for the stacked-PR sidebar (Phase 9 of NEURA-500).
 *
 * The backend `GET /api/prs/{owner}/{repo}/{number}/stack` endpoint
 * (Phase 3, commit `085f290`) returns every PR in the dependency chain
 * — parents (rooted at the default branch) up through the current PR,
 * and any children that branch off of it. Entries arrive ordered
 * `position: 0` (root) → tip; the current PR is marked with
 * `is_current: true`.
 *
 * These helpers stay framework-agnostic so they can be unit-tested in
 * the same harness as `pr-checks.ts` and `pr-conversation.ts` without
 * importing React / Next.
 */

import type { PRFile } from "@/lib/api/pr-diff";

/**
 * Single PR in the stack response. Mirrors the backend Pydantic model;
 * keep in sync with `api_admin_orchestration._stack_entry_view`.
 */
export interface PRStackEntry {
  number: number;
  title: string;
  state: "open" | "merged" | "closed";
  head_ref: string;
  base_ref: string;
  author: { login: string };
  html_url: string;
  is_current: boolean;
  position: number;
}

export interface PRStackResponse {
  default_branch: string;
  entries: PRStackEntry[];
  truncated_parents: boolean;
  truncated_children: boolean;
}

/**
 * Locate the active PR inside a stack response. Returns `-1` if the
 * caller hasn't been marked current (defensive — the backend always sets
 * exactly one `is_current` entry for a valid stack).
 */
export function findCurrentIndex(stack: PRStackResponse | undefined): number {
  if (!stack || stack.entries.length === 0) return -1;
  return stack.entries.findIndex((e) => e.is_current);
}

/**
 * Compute the set of filenames that originated in an ancestor PR of the
 * current PR. Used to render a "from #N" pill on the file tree + each
 * diff file header so reviewers can tell at a glance which files in the
 * tip PR's diff were already introduced upstack.
 *
 * Approach (v1, filename-level):
 *
 *   For every parent PR (entries at positions < currentIndex), if a
 *   filename appears in that parent's file list AND in the current PR's
 *   file list, attribute it to the *lowest* ancestor (the PR that first
 *   introduced the file). This matches Graphite's badge semantics: you
 *   see the PR you'd need to land first to ship the change.
 *
 * Hunk-level attribution (a file changed in #81 AND further changed in
 * #82 should split the badge per-hunk) is intentionally out of scope —
 * would require diffing each parent's hunks against the current PR's
 * hunks, and the UI cost of partial badges is high.
 *
 * @param stack          Full stack response.
 * @param filesByPR      Map of PR number → file list. The current PR's
 *                       entry is required; parents are optional. Missing
 *                       parents are treated as having no files (graceful
 *                       degrade while parent fetches are in flight).
 * @returns Map<filename, originating PR number>. Empty for lone PRs.
 */
export function computeOriginatingPRFiles(
  stack: PRStackResponse | undefined,
  filesByPR: Map<number, PRFile[]>,
): Map<string, number> {
  const result = new Map<string, number>();
  if (!stack || stack.entries.length <= 1) return result;
  const currentIndex = findCurrentIndex(stack);
  if (currentIndex < 0) return result;

  const currentEntry = stack.entries[currentIndex];
  const currentFiles = filesByPR.get(currentEntry.number);
  if (!currentFiles || currentFiles.length === 0) return result;
  const currentFilenames = new Set(currentFiles.map((f) => f.filename));

  // Walk parents from oldest (position 0) up to but not including the
  // current PR. First parent to touch a filename wins — that's the PR
  // that originated the change.
  for (let i = 0; i < currentIndex; i++) {
    const parent = stack.entries[i];
    const parentFiles = filesByPR.get(parent.number);
    if (!parentFiles) continue;
    for (const file of parentFiles) {
      if (!currentFilenames.has(file.filename)) continue;
      if (result.has(file.filename)) continue;
      result.set(file.filename, parent.number);
    }
  }

  return result;
}

/**
 * Build a URL path for navigating to a sibling PR in the stack. Kept
 * here so the nav bar, sidebar, and any future jump affordance all
 * agree on the route shape.
 */
export function pathForStackEntry(
  owner: string,
  repo: string,
  entry: Pick<PRStackEntry, "number">,
): string {
  return `/pr/r/${encodeURIComponent(owner)}/${encodeURIComponent(repo)}/${entry.number}`;
}

/**
 * Typed client for `GET /api/prs/{o}/{r}/{n}/stack`. Mirrors the
 * `fetchPR*` helpers in `lib/api/pr-diff.ts` — same proxy convention,
 * same error contract.
 */
export async function fetchPRStack(
  owner: string,
  repo: string,
  number: number,
): Promise<PRStackResponse> {
  const API_BASE = process.env.NEXT_PUBLIC_API_URL || "";
  const path = `/api/prs/${encodeURIComponent(owner)}/${encodeURIComponent(repo)}/${number}/stack`;
  const proxied = path.startsWith("/api/") ? `/api/proxy/${path.slice(5)}` : path;
  const res = await fetch(`${API_BASE}${proxied}`, {
    headers: { "Content-Type": "application/json" },
  });
  if (!res.ok) {
    const body = await res.text().catch(() => "");
    throw new Error(body || `API error ${res.status}`);
  }
  return (await res.json()) as PRStackResponse;
}
