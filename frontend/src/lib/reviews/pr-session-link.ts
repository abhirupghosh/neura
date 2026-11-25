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
  tool?: string | null;
  kind?: string | null;
  parent_external_id?: string | null;
  /** Set when an agent or a program started this root, or its launcher was never captured. */
  orphan_reason?: "parent_not_captured" | "automated" | null;
  source: string;
  confidence: string;
  evidence?: string | null;
}

const CHILD_KINDS = new Set(["spawned_subagent", "workflow_run", "workflow_agent"]);

/** A long Sessions list starts closed. A short one, or a #sessions link, starts open. */
export const SESSIONS_COLLAPSE_AFTER = 3;

const LEADING_HARNESS_TAG = /^<\w+_(?:mode|role)>/i;
/** Vendor harness openers. A person's "You are a Python expert…" is not one of these. */
const VENDOR_SYSTEM = /^(?:you are\s+(?:grok|claude|codex|chatgpt|`?\/root`?)\b|<\|)/i;

/**
 * True when the text is a harness role brief, not something a person typed.
 * A leading `<…_role>` or `<…_mode>` tag counts even when the words after it
 * would otherwise look like a prompt.
 */
export function looksLikeHarnessBrief(text: string | null | undefined): boolean {
  if (!text) return false;
  const trimmed = text.trim();
  if (!trimmed) return false;
  return LEADING_HARNESS_TAG.test(trimmed) || VENDOR_SYSTEM.test(trimmed);
}

type AgentSignal = Pick<
  PrSessionLink,
  "digest_title" | "first_prompt_preview" | "kind" | "orphan_reason"
>;

/** A family root an agent or a program started, rather than a person. */
export function isAgentLedSession(session: AgentSignal): boolean {
  if (session.orphan_reason === "parent_not_captured" || session.orphan_reason === "automated") {
    return true;
  }
  if (CHILD_KINDS.has(session.kind ?? "")) return true;
  const digest = session.digest_title?.trim();
  if (digest && !looksLikeHarnessBrief(digest)) return false;
  return looksLikeHarnessBrief(session.first_prompt_preview) || looksLikeHarnessBrief(digest);
}

/** Title for an agent-led row. A real digest is kept. A role brief is not. */
export function agentSessionLabel(
  session: Pick<PrSessionLink, "digest_title" | "tool">,
): string {
  const digest = session.digest_title?.trim();
  if (digest && !looksLikeHarnessBrief(digest)) return digest;
  const tool = session.tool?.trim();
  if (!tool) return "Agent run";
  return `${tool.charAt(0).toUpperCase()}${tool.slice(1)} agent`;
}

export function sessionsStartOpen(humanCount: number, hash = ""): boolean {
  return hash === "#sessions" || humanCount <= SESSIONS_COLLAPSE_AFTER;
}

export function partitionPrSessions<T extends AgentSignal>(
  sessions: readonly T[],
): { human: T[]; agents: T[] } {
  const human: T[] = [];
  const agents: T[] = [];
  for (const session of sessions) {
    (isAgentLedSession(session) ? agents : human).push(session);
  }
  return { human, agents };
}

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
