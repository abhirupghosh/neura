/**
 * Reviews inbox: free text reaches the server (so other pages are searched),
 * and a selection a filter hid stays dropped when the filter is cleared.
 * The data hooks and the router are stubbed.
 */
import React, { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import type { ReviewInboxItem, ReviewInboxParams, ReviewPrSessionGroup } from "@/lib/api/reviews";

const inbox = vi.hoisted(() => ({ params: [] as ReviewInboxParams[] }));
const prSessions = vi.hoisted(() => ({
  data: { available: true, items: [] as ReviewPrSessionGroup[] },
  error: undefined as Error | undefined,
  isLoading: false,
}));

function item(n: number, title: string): ReviewInboxItem {
  return {
    repo: "o/r",
    pr_number: n,
    title,
    author: "dev",
    head_branch: null,
    base_branch: null,
    state: "open",
    draft: false,
    additions: 1,
    deletions: 0,
    url: null,
    run_id: `run-${n}`,
    run_status: "completed",
    run_status_reason: null,
    head_sha: "a".repeat(40),
    score: 5,
    review_count: 1,
    open_counts: { P0: 0, P1: 0, P2: 0, P3: 0 },
    open_total: 0,
    blocking_count: 0,
    job_active: false,
    updated_at: null,
    pr_head_sha: "a".repeat(40),
  };
}

const ITEMS = [item(1, "alpha change"), item(2, "beta change")];
// One object, like SWR's cached data, so memoized rows stay stable across renders.
const DATA = { items: ITEMS, total: ITEMS.length, limit: 50, offset: 0 };

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn(), replace: vi.fn() }) }));
vi.mock("../use-review-data", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../use-review-data")>();
  return {
    ...actual,
    useInboxQuery: () => ({
      tokens: [],
      state: "open",
      carry: "",
      setFilters: vi.fn(),
      setState: vi.fn(),
    }),
    useReviewInbox: (params: ReviewInboxParams) => {
      inbox.params.push(params);
      return {
        data: DATA,
        error: undefined,
        isLoading: false,
      };
    },
    useReviewPrSessions: () => prSessions,
  };
});

import { ReviewsInbox } from "../reviews-inbox";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let container: HTMLDivElement;
let root: Root;
beforeEach(() => {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"], shouldAdvanceTime: true });
  inbox.params = [];
  prSessions.data = { available: true, items: [] };
  prSessions.error = undefined;
  prSessions.isLoading = false;
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
});
afterEach(() => {
  act(() => root.unmount());
  container.remove();
  vi.useRealTimers();
});

async function type(text: string) {
  const input = container.querySelector("input[type='text'], input:not([type])") as HTMLInputElement;
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!;
  await act(async () => {
    setter.call(input, text);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
  await act(async () => {
    await vi.advanceTimersByTimeAsync(300);
  });
}

const selectedCount = () =>
  container.querySelector('[data-testid="review-selected-count"]')?.textContent;

describe("ReviewsInbox", () => {
  it("sends the typed text to the server, debounced, so other pages are searched", async () => {
    await act(async () => root.render(<ReviewsInbox />));
    const headers = [...container.querySelectorAll("th")].map((th) => th.textContent?.trim());
    expect(headers).not.toContain("Sessions");
    await type("beta");
    expect(inbox.params.at(-1)?.text).toBe("beta");
    expect(inbox.params.at(-1)?.offset).toBe(0);
    await type("");
    expect(inbox.params.at(-1)?.text).toBeUndefined();
  });

  it("drops a selection the filter hid instead of bringing it back", async () => {
    await act(async () => root.render(<ReviewsInbox />));
    const box = container.querySelector('input[aria-label="Select #1"]') as HTMLInputElement;
    await act(async () => box.click());
    expect(selectedCount()).toBe("1 selected");
    await type("beta");
    expect(selectedCount()).toBeUndefined();
    await type("");
    expect(selectedCount()).toBeUndefined();
  });

  it("links a pull request to the coding session that worked on it", async () => {
    prSessions.data = {
      available: true,
      items: [
        {
          repo: "o/r",
          pr_number: 1,
          session_count: 2,
          sessions: [
            {
              session_id: "sess-1",
              user_id: "u",
              owner_name: "Ada",
              digest_title: "Refresh the connections UI",
              first_prompt_preview: "ignored when a digest exists",
              tool: "claude",
              kind: "human_root",
              parent_external_id: null,
              started_at: null,
              last_event_at: null,
              source: "url",
              confidence: "high",
              evidence: "gh_pr_create",
              linked_session_count: 4,
            },
          ],
        },
      ],
    };
    await act(async () => root.render(<ReviewsInbox />));
    const headers = [...container.querySelectorAll("th")].map((th) => th.textContent?.trim());
    expect(headers).toContain("Sessions");
    const link = container.querySelector('[data-testid="review-session-link"]') as HTMLAnchorElement;
    expect(link.getAttribute("href")).toBe("/transcripts/sess-1");
    expect(link.textContent).toBe("Refresh the connections UI");
    expect(container.textContent).toContain("2 sessions");
    expect(container.querySelector('a[href="/reviews/o/r/1#sessions"]')).not.toBeNull();
  });

  it("names the person's session when a more recent row is an agent run", async () => {
    const role = "<multi_agent_role>You are `/root`, the primary agent";
    prSessions.data = {
      available: true,
      items: [
        {
          repo: "o/r",
          pr_number: 1,
          session_count: 2,
          sessions: [
            {
              session_id: "agent-1",
              user_id: "u",
              owner_name: "Ada",
              digest_title: null,
              first_prompt_preview: role,
              tool: "codex",
              kind: "human_root",
              parent_external_id: null,
              orphan_reason: "automated",
              started_at: null,
              last_event_at: null,
              source: "url",
              confidence: "medium",
              evidence: "tool_output",
              linked_session_count: 1,
            },
            {
              session_id: "sess-1",
              user_id: "u",
              owner_name: "Ada",
              digest_title: "Refresh the connections UI",
              first_prompt_preview: "clean up nav",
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
            },
          ],
        },
      ],
    };
    await act(async () => root.render(<ReviewsInbox />));
    const link = container.querySelector('[data-testid="review-session-link"]') as HTMLAnchorElement;
    expect(link.getAttribute("href")).toBe("/transcripts/sess-1");
    expect(link.textContent).toBe("Refresh the connections UI");
    expect(container.textContent).not.toContain("multi_agent_role");
  });
});
