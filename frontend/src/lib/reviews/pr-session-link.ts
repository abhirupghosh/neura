/**
 * How a review row names the coding session that worked on a pull request.
 * The words match the link the telemetry derivation stored: opening the PR,
 * working on its branch, or committing on it. A URL only pasted in a prompt
 * never reaches this list.
 */

export interface PrSessionLink {
  session_id: string;
  digest_title?: string | null;
  first_prompt_preview?: string | null;
  kind?: string | null;
  parent_external_id?: string | null;
  source: string;
  confidence: string;
  evidence?: string | null;
}

const CHILD_KINDS = new Set(["spawned_subagent", "workflow_run", "workflow_agent"]);

/** Transcript URL for the family root. An orphan agent run opens on its own page. */
export function reviewSessionHref(
  session: Pick<PrSessionLink, "session_id" | "kind" | "parent_external_id">,
): string {
  const id = encodeURIComponent(session.session_id);
  const child = Boolean(session.parent_external_id) || CHILD_KINDS.has(session.kind ?? "");
  return child ? `/transcripts/agents/${id}` : `/transcripts/${id}`;
}

/** One short reason, from the stored source and evidence code. */
export function linkReason(
  session: Pick<PrSessionLink, "source" | "confidence" | "evidence">,
): string {
  const evidence = session.evidence ?? "";
  if (evidence.includes("ambiguous")) return "Same branch name";
  if (
    evidence.startsWith("gh_pr_create") ||
    evidence === "mcp_create_pull_request" ||
    evidence === "gh_pr_create_existing" ||
    evidence === "git_push_existing_pr"
  ) {
    return "Opened the pull request";
  }
  if (session.source === "sha") return "Committed on it";
  if (session.source === "branch") return "Worked on the branch";
  if (evidence === "prompt" || session.confidence === "low") return "Mentioned in the prompt";
  return "Touched the pull request";
}
