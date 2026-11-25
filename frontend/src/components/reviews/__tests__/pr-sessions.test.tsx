/**
 * The Sessions block on a pull request collapses when it is long, and agent
 * roots stay out of the people-led list.
 */
import React, { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import type { ReviewPrSession, ReviewPrSessionsResponse } from "@/lib/api/reviews";

const prSessions = vi.hoisted(() => ({
  data: undefined as ReviewPrSessionsResponse | undefined,
}));

vi.mock("../use-review-data", () => ({
  useReviewPrSessions: () => ({ data: prSessions.data, error: undefined, isLoading: false }),
}));

import { PrSessionsPanel } from "../pr-sessions";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const ROLE = "<multi_agent_role>You are `/root`, the primary agent in a team of agents";

function session(n: number, over: Partial<ReviewPrSession> = {}): ReviewPrSession {
  return {
    session_id: `sess-${n}`,
    user_id: "u",
    owner_name: "Ada Lovelace",
    digest_title: `Session ${n}`,
    first_prompt_preview: `do the thing ${n}`,
    tool: "claude",
    kind: "human_root",
    parent_external_id: null,
    orphan_reason: null,
    started_at: null,
    last_event_at: null,
    source: "url",
    confidence: "high",
    evidence: "gh_pr_create",
    linked_session_count: 1,
    ...over,
  };
}

function payload(sessions: ReviewPrSession[], sessionCount = sessions.length): ReviewPrSessionsResponse {
  return {
    available: true,
    items: [{ repo: "abhirupghosh/neura", pr_number: 7, session_count: sessionCount, sessions }],
  };
}

let container: HTMLDivElement;
let root: Root;

beforeEach(() => {
  window.location.hash = "";
  prSessions.data = undefined;
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
});

afterEach(() => {
  act(() => root.unmount());
  container.remove();
});

function trigger(testId: string): HTMLButtonElement {
  const button = container.querySelector(`[data-testid="${testId}"]`);
  if (!(button instanceof HTMLButtonElement)) throw new Error(`missing ${testId}`);
  return button;
}

describe("PrSessionsPanel", () => {
  it("starts closed once more than three people-led sessions are linked", async () => {
    prSessions.data = payload([1, 2, 3, 4].map((n) => session(n)));
    await act(async () => root.render(<PrSessionsPanel owner="abhirupghosh" repo="neura" prNumber={7} />));
    const sessions = trigger("review-sessions-trigger");
    expect(sessions.getAttribute("aria-expanded")).toBe("false");
    expect(sessions.textContent).toContain("4 sessions");
    await act(async () => sessions.click());
    expect(sessions.getAttribute("aria-expanded")).toBe("true");
    expect(container.textContent).toContain("Session 1");
    expect(container.textContent).toContain("Ada Lovelace");
  });

  it("starts open for a short list", async () => {
    prSessions.data = payload([session(1), session(2)]);
    await act(async () => root.render(<PrSessionsPanel owner="abhirupghosh" repo="neura" prNumber={7} />));
    expect(trigger("review-sessions-trigger").getAttribute("aria-expanded")).toBe("true");
    expect(container.textContent).toContain("Session 1");
  });

  it("opens a long list when the page is opened at #sessions", async () => {
    window.location.hash = "#sessions";
    prSessions.data = payload([1, 2, 3, 4].map((n) => session(n)));
    await act(async () => root.render(<PrSessionsPanel owner="abhirupghosh" repo="neura" prNumber={7} />));
    expect(trigger("review-sessions-trigger").getAttribute("aria-expanded")).toBe("true");
    expect(container.textContent).toContain("Session 4");
  });

  it("nests agent roots, and does not title them with the role brief or the owner's name", async () => {
    prSessions.data = payload([
      session(1, { digest_title: "Connections Cleanup" }),
      session(2, {
        session_id: "agent-1",
        owner_name: "Jordan Lee",
        digest_title: null,
        first_prompt_preview: ROLE,
        tool: "codex",
        orphan_reason: "automated",
        evidence: "tool_output",
        confidence: "medium",
      }),
    ]);
    await act(async () => root.render(<PrSessionsPanel owner="abhirupghosh" repo="neura" prNumber={7} />));
    expect(container.textContent).toContain("Connections Cleanup");
    expect(container.textContent).toContain("Ada Lovelace");
    expect(container.textContent).not.toContain("multi_agent_role");
    expect(container.textContent).not.toContain("Jordan Lee");
    const agents = trigger("review-agent-runs");
    expect(agents.getAttribute("aria-expanded")).toBe("false");
    expect(agents.textContent).toContain("Agent runs");
    await act(async () => agents.click());
    expect(agents.getAttribute("aria-expanded")).toBe("true");
    expect(container.textContent).toContain("Codex agent");
    expect(container.textContent).toContain("Agent run");
    expect(container.textContent).not.toContain("Jordan Lee");
    expect(container.textContent).not.toContain("multi_agent_role");
    const href = container.querySelector('a[href="/transcripts/agent-1"]');
    expect(href?.textContent).toBe("Codex agent");
  });
});
