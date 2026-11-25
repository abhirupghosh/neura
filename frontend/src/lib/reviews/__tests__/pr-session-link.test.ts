import { describe, expect, it } from "vitest";

import {
  agentSessionLabel,
  isAgentLedSession,
  linkReason,
  partitionPrSessions,
  reviewSessionHref,
  sessionsStartOpen,
} from "../pr-session-link";

const ROLE = "<multi_agent_role>You are `/root`, the primary agent in a team of agents";

describe("review session links", () => {
  it("opens a family root on the transcript page and an agent run on its own", () => {
    expect(reviewSessionHref({ session_id: "s 1", kind: "human_root", parent_external_id: null })).toBe(
      "/transcripts/s%201",
    );
    expect(
      reviewSessionHref({ session_id: "child", kind: "spawned_subagent", parent_external_id: null }),
    ).toBe("/transcripts/agents/child");
  });

  it("names why the session is on the pull request", () => {
    expect(linkReason({ source: "url", confidence: "high", evidence: "gh_pr_create" })).toBe(
      "Opened the pull request",
    );
    expect(linkReason({ source: "branch", confidence: "medium", evidence: "head_branch=feat" })).toBe(
      "Worked on the branch",
    );
    expect(linkReason({ source: "sha", confidence: "high", evidence: "" })).toBe("Committed on it");
    expect(
      linkReason({ source: "branch", confidence: "low", evidence: "head_branch=x;ambiguous" }),
    ).toBe("Same branch name");
    expect(linkReason({ source: "url", confidence: "medium", evidence: "tool_output" })).toBe(
      "Touched the pull request",
    );
  });
});

describe("agent-led sessions", () => {
  const human = {
    digest_title: "Connections Cleanup",
    first_prompt_preview: "clean up the nav",
    kind: "human_root",
    orphan_reason: null,
  };

  it("keeps a person's session even when the preview mentions an agent", () => {
    expect(isAgentLedSession(human)).toBe(false);
    expect(
      isAgentLedSession({
        ...human,
        digest_title: null,
        first_prompt_preview: "You are a Python expert. Fix the migration.",
      }),
    ).toBe(false);
  });

  it("treats an automated root, a spawned kind, and a role brief as agent-led", () => {
    expect(isAgentLedSession({ ...human, orphan_reason: "automated" })).toBe(true);
    expect(isAgentLedSession({ ...human, orphan_reason: "parent_not_captured" })).toBe(true);
    expect(isAgentLedSession({ ...human, digest_title: null, kind: "spawned_subagent" })).toBe(true);
    expect(
      isAgentLedSession({ ...human, digest_title: null, first_prompt_preview: ROLE }),
    ).toBe(true);
    expect(isAgentLedSession({ ...human, digest_title: "Fix the mapping", first_prompt_preview: ROLE })).toBe(
      false,
    );
  });

  it("names an agent run from its digest, or from the tool when the brief is harness text", () => {
    expect(agentSessionLabel({ digest_title: "Fix the mapping", tool: "codex" })).toBe("Fix the mapping");
    expect(agentSessionLabel({ digest_title: ROLE, tool: "codex" })).toBe("Codex agent");
    expect(agentSessionLabel({ digest_title: null, tool: "codex" })).toBe("Codex agent");
    expect(agentSessionLabel({ digest_title: null, tool: null })).toBe("Agent run");
  });

  it("splits the list and collapses it once more than three people-led sessions are linked", () => {
    const { human: people, agents } = partitionPrSessions([
      human,
      { ...human, orphan_reason: "automated", first_prompt_preview: ROLE },
    ]);
    expect(people).toHaveLength(1);
    expect(agents).toHaveLength(1);
    expect(sessionsStartOpen(3)).toBe(true);
    expect(sessionsStartOpen(4)).toBe(false);
    expect(sessionsStartOpen(4, "#sessions")).toBe(true);
  });
});
