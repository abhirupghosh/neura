import { describe, expect, it } from "vitest";

import { linkReason, reviewSessionHref } from "../pr-session-link";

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
