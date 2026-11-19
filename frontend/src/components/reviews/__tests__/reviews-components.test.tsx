/**
 * Reviews screens: Overview verdict + issues, the inline finding card, and the
 * filter bar's typeahead and chips. react-dom into happy-dom, like the review
 * panel test; Streamdown is stubbed to plain text.
 */
import React, { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import type { ReviewPanelFinding, ReviewPanelResponse } from "@/lib/api/reviews";
import type { FilterToken, InboxState } from "@/lib/reviews/filters";
import { deriveVerdict, verdictInputFromPanel } from "@/lib/reviews/verdict";

import { FilterBar, draftText } from "../filter-bar";
import { InlineFindingCard, namedCommit } from "../finding-report";
import { OverviewTab } from "../overview-tab";
import { commentIdFromUrl, diffFindings } from "../code-tab";
import { queueEntries } from "../review-queue";

vi.mock("streamdown", () => ({
  Streamdown: ({ children }: { children: React.ReactNode }) => <div data-md>{children}</div>,
}));
vi.mock("@streamdown/code", () => ({ code: {} }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock("next/dynamic", () => ({ default: () => () => null }));

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function finding(over: Partial<ReviewPanelFinding> = {}): ReviewPanelFinding {
  return {
    id: "f1",
    fingerprint: "0123456789abcdef",
    severity: "P1",
    category: "security",
    title: "Mail fetches have no cap",
    status: "open",
    status_source: "review_run",
    status_reason: null,
    blocking: true,
    path: "apps/api/imap/client.py",
    start_line: 255,
    end_line: 257,
    github_comment_url: "https://github.com/o/r/pull/7#discussion_r555",
    resolved_by_bot_sha: null,
    disputed_by_human: false,
    explanation_md: "fetch reads the whole body.",
    explanation_is_fallback: true,
    events: [],
    side: "RIGHT",
    body: "fetch reads the whole body.",
    existing_code: "def fetch(self, uid):\n    typ, data = self._conn.uid('FETCH')\n    return data",
    evidence: [{ kind: "code", path: "apps/api/imap/client.py", start_line: 240, quote: "RFC822.SIZE" }],
    fix_prompt: "Enforce the byte limit while reading.",
    suggestion: null,
    confidence: 75,
    claims_to_check: [{ kind: "grep-absent", args: [{ name: "pattern", value: "BODY.PEEK" }] }],
    taxonomy_class: "resource-leak",
    verification: "verified",
    replies: [
      {
        id: "i1",
        kind: "thread_reply",
        author: "dev",
        author_is_bot: false,
        author_is_pr_author: true,
        body: "Fixed in 5145072590. Regression test added.",
        head_sha: "c".repeat(40),
        github_comment_id: 901,
        created_at: "2026-11-01T00:00:00Z",
      },
    ],
    ...over,
  };
}

function panel(findings: ReviewPanelFinding[], over: Partial<ReviewPanelResponse> = {}): ReviewPanelResponse {
  return {
    repo: "o/r",
    pr_number: 7,
    run: {
      id: "run-1",
      status: "completed",
      status_reason: null,
      head_sha: "a".repeat(40),
      base_sha: null,
      score: 3,
      runner: "claude",
      model: null,
      mode: "full",
      trigger: null,
      summary_md: "",
      findings_count: findings.length,
      files_total: 1,
      files_reviewed: 1,
      usage: null,
      created_at: null,
      posted_at: null,
    },
    findings,
    jobs: [],
    review_count: 5,
    ...over,
  };
}

let container: HTMLDivElement;
let root: Root;
beforeEach(() => {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
});
afterEach(() => {
  act(() => root.unmount());
  container.remove();
});

const q = (id: string) => container.querySelector(`[data-testid="${id}"]`);

describe("OverviewTab", () => {
  const render = (p: ReviewPanelResponse, onViewInDiff = vi.fn()) => {
    const verdict = deriveVerdict(verdictInputFromPanel(p));
    act(() =>
      root.render(
        <OverviewTab
          panel={p}
          verdict={verdict}
          pr={{ repo: "o/r", number: 7 }}
          selectedId={null}
          onSelect={vi.fn()}
          onViewInDiff={onViewInDiff}
        />
      )
    );
    return onViewInDiff;
  };

  it("leads with a blocked verdict, one reason line and the issues", () => {
    const resolved = finding({ id: "f2", title: "Off by one", status: "fixed", severity: "P2", category: "logic" });
    const onViewInDiff = render(panel([finding(), resolved]));
    expect(q("review-merge-status-card")?.textContent).toContain("Merge status:Blocked");
    expect(q("review-verdict-headline")?.textContent).toBe("1 issue to fix");
    expect(q("review-verdict-reason")?.textContent).toContain(
      "confidence 3/5 · 1 open issue (P1 ×1) · reviewed 5 times"
    );
    expect(q("review-fix-all")?.textContent).toContain("Fix in agent(1)");

    // Expand: each open issue with its path chip, which jumps to the Code tab.
    act(() => (q("review-verdict-reason") as HTMLButtonElement).click());
    const list = q("review-open-issue-list")!;
    expect(list.textContent).toContain("apps/api/imap/client.py:255-257");
    act(() => (list.querySelector("button") as HTMLButtonElement).click());
    expect(onViewInDiff).toHaveBeenCalledWith(expect.objectContaining({ id: "f1" }));

    // Master/detail: the unresolved finding's full report and thread.
    expect(q("review-issues-tab-unresolved")?.textContent).toContain("Unresolved 1");
    expect(q("review-issues-tab-resolved")?.textContent).toContain("Resolved 1");
    const report = q("review-finding-report-f1")!;
    expect(report.textContent).toContain("Verified by re-check");
    expect(report.textContent).toContain("confidence 75%");
    expect(report.querySelector('[data-testid="review-security-shield"]')).not.toBeNull();
    expect(q("review-code-excerpt")?.textContent).toContain("255def fetch(self, uid):");
    expect(report.textContent).toContain("grep-absent pattern=BODY.PEEK");
    expect(q("review-reply-i1")?.textContent).toContain("fix 5145072");

    act(() => (q("review-issues-tab-resolved") as HTMLButtonElement).click());
    expect(q("review-finding-report-f2")?.textContent).toContain("Off by one");
  });

  it("shows Ready to merge when nothing blocks", () => {
    const p = panel([finding({ status: "fixed" })], { run: { ...panel([]).run!, score: 5 } });
    render(p);
    expect(q("review-merge-status-card")?.textContent).toContain("Ready to merge");
    expect(q("review-verdict-headline")?.textContent).toBe("Ready to merge · 5 reviews · 0 open issues");
    expect(q("review-fix-all")).toBeNull();
  });

  it("shows Stale when the PR moved past the reviewed head", () => {
    const p = panel([finding({ status: "fixed" })], {
      run: { ...panel([]).run!, score: 5 },
      pr: {
        title: "t",
        body: null,
        author: null,
        head_branch: null,
        base_branch: null,
        state: "open",
        draft: false,
        additions: null,
        deletions: null,
        url: null,
        updated_at: null,
        head_sha: "b".repeat(40),
      },
    });
    render(p);
    expect(q("review-merge-status-card")?.textContent).toContain("Stale");
    expect(q("review-verdict-headline")?.textContent).toBe("New commits since the last review");
  });

  it("shows Reviewing while a review job runs", () => {
    render(
      panel([], {
        jobs: [
          { id: "j", kind: "review", status: "running", reason: null, head_sha: null, created_at: null, updated_at: null },
        ],
      })
    );
    expect(q("review-merge-status-card")?.textContent).toContain("Reviewing");
  });
});

describe("InlineFindingCard", () => {
  it("is titled by severity and title and opens unresolved findings", () => {
    act(() => root.render(<InlineFindingCard finding={finding()} pr={{ repo: "o/r", number: 7 }} />));
    const card = q("review-inline-finding-f1") as HTMLDetailsElement;
    expect(card.id).toBe("review-finding-f1");
    expect(card.open).toBe(true);
    expect(card.querySelector("summary")?.textContent).toContain("P1Mail fetches have no cap");
  });

  it("collapses resolved findings", () => {
    act(() =>
      root.render(<InlineFindingCard finding={finding({ status: "fixed" })} pr={{ repo: "o/r", number: 7 }} />)
    );
    expect((q("review-inline-finding-f1") as HTMLDetailsElement).open).toBe(false);
  });
});

describe("FilterBar", () => {
  function Harness({ onState }: { onState: (s: InboxState) => void }) {
    const [tokens, setTokens] = React.useState<FilterToken[]>([]);
    const [draft, setDraft] = React.useState("");
    return (
      <FilterBar
        tokens={tokens}
        onTokensChange={(next, state) => {
          setTokens(next);
          if (state) onState(state);
        }}
        draft={draft}
        onDraftChange={setDraft}
        known={{ authors: ["dev"], repos: ["o/r"] }}
      />
    );
  }

  const type = (input: HTMLInputElement, value: string) => {
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!;
    act(() => {
      setter.call(input, value);
      input.dispatchEvent(new Event("input", { bubbles: true }));
    });
  };
  const key = (input: HTMLInputElement, k: string) =>
    act(() => {
      input.dispatchEvent(new KeyboardEvent("keydown", { key: k, bubbles: true }));
    });

  it("turns typed tokens into chips and routes state to the toggle", () => {
    const onState = vi.fn();
    act(() => root.render(<Harness onState={onState} />));
    const input = q("review-filter-input") as HTMLInputElement;
    act(() => input.focus());
    type(input, "author:dev imap state:closed");
    key(input, "Enter");
    const chips = container.querySelectorAll('[data-testid="review-filter-chip"]');
    expect(chips).toHaveLength(1);
    expect(chips[0].textContent).toContain("author is");
    // State and tokens arrive in one call, so one URL write carries both.
    expect(onState).toHaveBeenCalledTimes(1);
    expect(onState).toHaveBeenCalledWith("closed");
    expect(input.value).toBe("imap");

    // Backspace on an empty input removes the last chip.
    type(input, "");
    key(input, "Backspace");
    expect(container.querySelectorAll('[data-testid="review-filter-chip"]')).toHaveLength(0);
  });

  it("offers templates, then values, and completes a chip from the typeahead", () => {
    act(() => root.render(<Harness onState={vi.fn()} />));
    const input = q("review-filter-input") as HTMLInputElement;
    act(() => input.focus());
    type(input, "sev");
    expect(q("review-filter-suggestions")?.textContent).toContain("severity:");
    key(input, "Enter");
    expect(input.value).toBe("severity:");
    expect(q("review-filter-suggestions")?.textContent).toContain("severity:P0");
    key(input, "ArrowDown");
    key(input, "Enter");
    expect(container.querySelector('[data-testid="review-filter-chip"]')?.textContent).toContain("P1");
    expect(input.value).toBe("");
  });
});

describe("helpers", () => {
  it("reads the free text of a draft", () => {
    expect(draftText("imap author:de poller")).toBe("imap poller");
  });
  it("finds the commit a reply names", () => {
    expect(namedCommit("Fixed in 5145072590. Test added")).toBe("5145072590");
    expect(namedCommit("in commit `abc1234`")).toBe("abc1234");
    expect(namedCommit("Bumped 1234567 rows")).toBeNull();
  });
  it("adds a resolved finding to the diff only when View in diff asks for it", () => {
    const open = finding({ id: "o1" });
    const fixed = finding({ id: "r1", status: "fixed" });
    expect(diffFindings([open, fixed], null).map((f) => f.id)).toEqual(["o1"]);
    expect(diffFindings([open, fixed], "r1").map((f) => f.id)).toEqual(["o1", "r1"]);
    expect(diffFindings([open, fixed], "o1").map((f) => f.id)).toEqual(["o1"]);
    expect(diffFindings([open, fixed], "gone").map((f) => f.id)).toEqual(["o1"]);
  });
  it("reads the comment id from a finding URL", () => {
    expect(commentIdFromUrl("https://github.com/o/r/pull/7#discussion_r555")).toBe(555);
    expect(commentIdFromUrl(null)).toBeNull();
  });
  it("orders the queue by verdict group", () => {
    const item = (n: number, over: object) => ({
      repo: "o/r",
      pr_number: n,
      title: `PR ${n}`,
      author: "dev",
      run_status: "completed",
      run_status_reason: null,
      job_active: false,
      score: 5,
      open_counts: { P0: 0, P1: 0, P2: 0, P3: 0 },
      open_total: 0,
      blocking_count: 0,
      review_count: 1,
      ...over,
    });
    const entries = queueEntries(
      [
        item(1, {}),
        item(2, { job_active: true }),
        item(3, { blocking_count: 1, open_total: 1 }),
        item(4, { head_sha: "a".repeat(40), pr_head_sha: "b".repeat(40) }),
      ] as never,
      ""
    );
    expect(entries.map((e) => [e.item.pr_number, e.kind])).toEqual([
      [3, "blocked"],
      [1, "ready"],
      [2, "reviewing"],
      [4, "stale"],
    ]);
    expect(queueEntries([item(1, {}), item(9, { title: "other" })] as never, "other")).toHaveLength(1);
  });
});
