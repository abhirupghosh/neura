/**
 * Pure text helpers for a session row's first line.
 *
 * Kept out of `session-row.tsx` so they can be unit-tested without a DOM and
 * reused by any surface that needs the same title/repo vocabulary.
 */

import type { TelemetrySessionListRow } from "@/lib/api/telemetry";

/**
 * A relayed harness frame: a leading `[…]` block such as
 * `[Workflow harness — user request]`.
 *
 * Two guards, both learned the hard way by matching *any* leading bracket:
 *
 *  - The block has to name a relay. `[P0] Fix login` and `[WIP] …` are
 *    ordinary prompt text, and stripping them both mangled the title and
 *    hung a false "harness" chip on the row.
 *  - A `](` immediately after is Markdown link syntax, not a frame:
 *    `[README](https://…) explains this` lost its link label.
 *
 * Still bounded at 120 chars — a prompt that genuinely opens with a long
 * bracketed sentence is prose, not a frame.
 */
const HARNESS_FRAME =
  /^\s*\[(?=[^\]]{0,120}\])(?=[^\]]*\b(?:harness|relay|relayed|forwarded|orchestrat\w*|workflow|subagent|system-reminder)\b)[^\]]{1,120}\](?!\()\s*/i;

/** Observed relays carry at most two stacked frames; stop after that. */
const MAX_FRAMES = 2;

export interface SessionTitle {
  /** The prompt with its harness frame(s) removed. */
  title: string;
  /** True when at least one frame was stripped. */
  harness: boolean;
}

/**
 * Strip the harness relay prefix off a first-prompt preview so the reader
 * sees the request, not the envelope it arrived in.
 *
 * A preview that is *only* frames (nothing left after stripping) keeps its
 * original text — an empty row title is worse than a noisy one — but still
 * reports `harness: true` so the caller can flag it.
 */
export function stripHarnessPrefix(preview: string | null | undefined): SessionTitle {
  const original = preview ?? "";
  let title = original;
  let harness = false;
  for (let i = 0; i < MAX_FRAMES; i += 1) {
    const stripped = title.replace(HARNESS_FRAME, "");
    if (stripped === title) break;
    title = stripped;
    harness = true;
  }
  if (!harness) return { title: original, harness: false };
  if (!title.trim()) return { title: original, harness: true };
  return { title, harness: true };
}

export interface SessionDisplayTitle extends SessionTitle {
  /** True when the title is the family digest's, not the first prompt. */
  fromDigest: boolean;
  /** The (harness-stripped) first prompt, for a tooltip under a digest title. */
  prompt: string;
}

/**
 * The title a session row shows: the family digest's title when the session
 * is a digested family root, else its first prompt without the harness frame.
 * A digest title is written for exactly this purpose ("what did this family
 * do"); the prompt is kept alongside for the tooltip, since it is what the
 * person actually typed.
 */
export function sessionDisplayTitle(
  row: Pick<TelemetrySessionListRow, "digest_title" | "first_prompt_preview">,
): SessionDisplayTitle {
  const stripped = stripHarnessPrefix(row.first_prompt_preview);
  const digest = row.digest_title?.trim();
  if (digest) {
    return { title: digest, harness: false, fromDigest: true, prompt: stripped.title };
  }
  return { ...stripped, fromDigest: false, prompt: stripped.title };
}

type RepoLabelRow = Pick<
  TelemetrySessionListRow,
  "repo_matched" | "repo_full_name" | "repo_owner" | "repo_name" | "branch" | "cwd"
>;

/**
 * Human label for a session's code context.
 *
 * Precedence: canonical `repo_full_name` (only when the backend actually
 * matched it) → cwd-derived `owner/name` → the derived `repo_name` alone →
 * the cwd's basename → nothing. A raw absolute path is never returned: it
 * is machine-local noise that means nothing to anyone else reading the
 * list, and it swamps the row.
 *
 * The bare-`repo_name` rung is not a nicety. Ingest fills `repo_owner`
 * only when the payload carried a git remote, so it is NULL for most
 * catch-up batches, while `repo_name` is derived from the cwd for
 * essentially every session. Without this rung those rows fell through to
 * the basename — which for a worktree checkout is the *branch* directory,
 * so the row named a branch as if it were the repository, dropped the repo
 * entirely, and dropped the `#branch` suffix too, all with both values
 * sitting in the same payload.
 */
export function sessionRepoLabel(row: RepoLabelRow): string {
  const branchSuffix = row.branch ? `#${row.branch}` : "";
  if (row.repo_matched && row.repo_full_name) {
    return `${row.repo_full_name}${branchSuffix}`;
  }
  if (row.repo_owner && row.repo_name) {
    return `${row.repo_owner}/${row.repo_name}${branchSuffix}`;
  }
  if (row.repo_name) {
    return `${row.repo_name}${branchSuffix}`;
  }
  if (row.cwd) {
    const basename = row.cwd.split("/").filter(Boolean).pop();
    if (basename) return `Not linked · ${basename}`;
  }
  return "No repo context";
}
