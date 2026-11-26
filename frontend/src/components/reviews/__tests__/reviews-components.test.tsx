/**
 * Reviews screens: Overview verdict + issues, the inline finding card, and the
 * filter bar's typeahead and chips, and the generated PR narrative (panels,
 * Tour, diagram). react-dom into happy-dom, like the review panel test;
 * Streamdown is stubbed to plain text.
 */
import React, { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import type { ReviewNarrative, ReviewPanelFinding, ReviewPanelResponse } from "@/lib/api/reviews";
import exampleNarrative from "@/lib/reviews/__fixtures__/narrative-example.json";
import type { FilterToken, InboxState } from "@/lib/reviews/filters";
import { deriveVerdict, verdictInputFromPanel } from "@/lib/reviews/verdict";

import { FilterBar, draftText } from "../filter-bar";
import { InlineFindingCard, namedCommit } from "../finding-report";
import { OverviewTab } from "../overview-tab";
import { CodeTab, commentIdFromUrl, diffFindings } from "../code-tab";
import { queueEntries } from "../review-queue";
import { DiagramPanel } from "../narrative-panels";
import { NarrativeBoundary } from "../narrative-boundary";
import { TourTab } from "../tour-tab";
import { visibleTabs } from "../review-pr-view";

vi.mock("streamdown", () => ({
  Streamdown: ({ children }: { children: React.ReactNode }) => <div data-md>{children}</div>,
}));
vi.mock("@streamdown/code", () => ({ code: {} }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock("next/dynamic", () => ({ default: () => () => null }));
vi.mock("@/components/pr-companion/stack/pr-stack-context", () => ({
  PRStackProvider: ({ children }: { children: React.ReactNode }) => <>{children}</>,
}));
vi.mock("next/navigation", () => ({
  useParams: () => ({}),
  usePathname: () => "/",
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));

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
    const title = report.querySelector("h3 .truncate");
    expect(title?.className).toContain("min-w-0");
    expect(title?.textContent).toBe("Mail fetches have no cap");
    expect(q("review-code-excerpt")?.textContent).toContain("255def fetch(self, uid):");
    const quote = report.querySelector("pre.break-all");
    expect(quote?.className).toContain("whitespace-pre-wrap");
    expect(quote?.className).not.toContain("overflow-x-auto");
    expect(report.textContent).toContain("grep-absent pattern=BODY.PEEK");
    expect(report.querySelector("li.break-all")).not.toBeNull();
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

function narrative(over: Partial<ReviewNarrative> = {}): ReviewNarrative {
  const base = JSON.parse(JSON.stringify(exampleNarrative)) as ReviewNarrative;
  // The example's head is the run's head unless a test says otherwise.
  return { ...base, head_sha: "a".repeat(40), ...over };
}

describe("PR narrative", () => {
  const render = (p: ReviewPanelResponse, onScopeChange = vi.fn()) => {
    const verdict = deriveVerdict(verdictInputFromPanel(p));
    act(() =>
      root.render(
        <OverviewTab
          panel={p}
          verdict={verdict}
          pr={{ repo: "o/r", number: 7 }}
          selectedId={null}
          onSelect={vi.fn()}
          onViewInDiff={vi.fn()}
          onScopeChange={onScopeChange}
        />
      )
    );
    return onScopeChange;
  };

  it("renders risk, behavior changes and the diagram from the example, between the verdict and the issues", () => {
    const onScope = render(panel([finding()], { narrative: narrative(), narrative_status: "ready" }));
    const byline = q("review-narrative-byline")?.textContent ?? "";
    expect(byline).toContain("Generated summary");
    expect(byline).toContain("claude-sonnet-5-5");
    expect(byline).toContain("a".repeat(12));
    expect(q("review-narrative-older-head")).toBeNull();
    expect(q("review-narrative-partial")).toBeNull();

    const risk = q("review-narrative-risk")!;
    expect(risk.textContent).toContain("High risk");
    expect(risk.querySelectorAll("li")).toHaveLength(2);

    const bc1 = q("review-change-bc-1")!;
    expect(bc1.textContent).toContain("Reviews of repositories with a large history no longer fail");
    expect(bc1.textContent).toContain("Before");
    expect(bc1.textContent).toContain("A repository whose full git history");
    expect(bc1.textContent).toContain("After");
    expect(bc1.querySelector('[data-test-file="true"]')?.textContent).toContain("tests/runner/test_mirror_trim.py");
    expect(q("review-change-bc-2")?.querySelector('[data-test-file="true"]')).toBeNull();

    act(() => (q("review-change-scope-bc-3") as HTMLButtonElement).click());
    expect(onScope).toHaveBeenCalledWith("bc-3");

    expect(q("review-narrative-diagram")).not.toBeNull();
    // Order on the page: verdict, narrative, issues.
    const html = container.innerHTML;
    expect(html.indexOf("review-merge-status-card")).toBeLessThan(html.indexOf("review-narrative-risk"));
    expect(html.indexOf("review-narrative-risk")).toBeLessThan(html.indexOf("review-issues-heading"));
  });

  it.each([
    ["pending", "review-narrative-pending", "Summary in progress"],
    ["failed", "review-narrative-unavailable", "Summary unavailable"],
    ["unavailable", "review-narrative-unavailable", "Summary unavailable"],
  ] as const)("shows the %s state without blocking the verdict and findings", (status, id, text) => {
    render(panel([finding()], { narrative: null, narrative_status: status }));
    expect(q(id)?.textContent).toBe(text);
    expect(q("review-narrative-risk")).toBeNull();
    expect(q("review-merge-status-card")).not.toBeNull();
    expect(q("review-issue-f1")).not.toBeNull();
  });

  it("reads an older backend without the fields as unavailable", () => {
    render(panel([finding()]));
    expect(q("review-narrative-unavailable")?.textContent).toBe("Summary unavailable");
  });

  it("keeps a narrative for an older head visible, labelled with its head", () => {
    render(
      panel([], {
        narrative: narrative({ head_sha: "60124c3451b207db41634d2ef3773f3bbe8ab2e1" }),
        narrative_status: "pending",
      })
    );
    expect(q("review-narrative-older-head")?.textContent).toContain("For an older head 60124c3451b2");
    expect(q("review-narrative-refreshing")).not.toBeNull();
    expect(q("review-narrative-risk")).not.toBeNull();
  });

  it("notes a partial or capped summary", () => {
    const n = narrative({ status: "partial" });
    n.input = { ...n.input, truncated: true, files_in_input: 4, files_total: 10 };
    render(panel([], { narrative: n, narrative_status: "ready" }));
    expect(q("review-narrative-partial")?.textContent).toContain("the diff was capped (4 of 10 files");
  });

  it("renders hostile strings as literal text", () => {
    const hostile = 'Pwn <img src=x onerror=alert(1)> and [link](https://x) <a href="https://x">a</a>';
    const n = narrative();
    n.behavior_changes[0] = { ...n.behavior_changes[0], headline: hostile, previous: hostile, updated: hostile };
    n.risk = { level: "low", rationale: [hostile, hostile] };
    n.diagram = { nodes: [{ id: "x", label: hostile, kind: "ui", focus: true, chips: [hostile] }], edges: [] };
    n.tour[0] = { ...n.tour[0], claims: [hostile, hostile] };
    render(panel([], { narrative: n, narrative_status: "ready" }));
    expect(q("review-change-bc-1")?.querySelector('[data-testid="review-change-headline"]')?.textContent).toBe(hostile);
    const section = q("review-narrative")!;
    expect(section.querySelector("img")).toBeNull();
    expect(section.querySelector("a")).toBeNull();
    expect(section.textContent).toContain("[link](https://x)");

    act(() => root.render(<TourTab panel={panel([], { narrative: n, narrative_status: "ready" })} />));
    expect(q("review-tour-step-1")?.textContent).toContain(hostile);
    expect(container.querySelector("img, a")).toBeNull();
  });

  it("shows the Tour tab only when the narrative has a tour", () => {
    const tabs = (p: Partial<ReviewPanelResponse>) => visibleTabs(p).map((t) => t.value);
    expect(tabs({ narrative: narrative() })).toEqual(["overview", "code", "tour", "pr"]);
    expect(tabs({ narrative: narrative({ tour: [] }) })).toEqual(["overview", "code", "pr"]);
    expect(tabs({ narrative: null })).toEqual(["overview", "code", "pr"]);
    expect(tabs({})).toEqual(["overview", "code", "pr"]);
  });

  it("walks the tour in order with each step's change, claims and files", () => {
    const onScope = vi.fn();
    act(() =>
      root.render(
        <TourTab panel={panel([], { narrative: narrative(), narrative_status: "ready" })} onScopeChange={onScope} />
      )
    );
    const step1 = q("review-tour-step-1")!;
    expect(step1.textContent).toContain("Reviews of repositories with a large history no longer fail");
    expect(step1.textContent).toContain("The cut is counted in first-parent commits, never by date.");
    expect([...step1.querySelectorAll("ol[aria-label=Files] li")].map((li) => li.getAttribute("title"))).toEqual([
      "src/neura_review/runner/mirror_trim.py",
      "tests/runner/test_mirror_trim.py",
    ]);
    expect(q("review-tour-step-3")?.textContent).toContain("Every poll sends caps=shallow-mirror.");
    expect(q("review-narrative-byline")?.textContent).toContain("Generated summary");
    act(() => (q("review-tour-scope-2") as HTMLButtonElement).click());
    expect(onScope).toHaveBeenCalledWith("bc-2");
  });

  it("draws the diagram's groups, nodes, chips and labelled edges", () => {
    act(() => root.render(<DiagramPanel diagram={narrative().diagram!} />));
    for (const id of ["full-mirror", "trim", "launcher", "bundle"]) {
      expect(q(`review-diagram-node-${id}`)).not.toBeNull();
    }
    expect(q("review-diagram-group-neura")?.textContent).toContain("Neura review worker");
    expect(q("review-diagram-group-sandbox")).not.toBeNull();
    expect(q("review-diagram-node-trim")?.getAttribute("data-focus")).toBe("true");
    expect(q("review-diagram-node-trim")?.textContent).toContain("128 MiB budget");
    expect(q("review-diagram-edge-full-mirror-trim")).not.toBeNull();
    expect(q("review-diagram-edge-trim-launcher")).not.toBeNull();
    expect(q("review-diagram-edge-launcher-bundle")).not.toBeNull();
    const labels = [...container.querySelectorAll('[data-testid="review-diagram-edge-label"]')].map((e) => e.textContent);
    expect(labels).toEqual(["borrowed objects", "wire payload"]);
    const frame = q("review-diagram-frame") as HTMLElement;
    expect(frame.classList.contains("@container")).toBe(true);
    expect(frame.style.getPropertyValue("--diagram-w")).not.toBe("");
    expect(frame.style.getPropertyValue("--diagram-h")).not.toBe("");
    expect(q("review-diagram-canvas")?.getAttribute("style")).toContain(
      "scale(min(1, 100cqw / var(--diagram-w)))",
    );
  });

  it.each([
    ["a behavior change without files", (n: ReviewNarrative) => {
      n.behavior_changes = [{ ...n.behavior_changes[0], files: undefined as never }];
    }],
    ["a null tour step", (n: ReviewNarrative) => {
      n.tour = [null as never, ...n.tour];
    }],
    ["a non-string rationale", (n: ReviewNarrative) => {
      n.risk = { level: "high", rationale: [{ x: 1 } as never, 7 as never] };
    }],
    ["a malformed diagram node", (n: ReviewNarrative) => {
      n.diagram = { nodes: [{ id: "a", label: { x: 1 } as never, kind: "ui", focus: true, chips: [] }], edges: [] };
    }],
    ["null behavior changes", (n: ReviewNarrative) => {
      n.behavior_changes = null as never;
    }],
  ] as const)("keeps the verdict and findings with %s", (_name, mutate) => {
    const n = narrative();
    mutate(n);
    const p = panel([finding()], { narrative: n, narrative_status: "ready" });
    render(p);
    expect(q("review-merge-status-card")).not.toBeNull();
    expect(q("review-issue-f1")).not.toBeNull();
    expect(q("review-narrative")).not.toBeNull();
    expect(() => visibleTabs(p)).not.toThrow();
  });

  it("drops a malformed diagram but keeps the rest of the narrative", () => {
    const n = narrative();
    n.diagram = { nodes: [{ id: "a", label: "A", kind: "ui", focus: "yes" as never, chips: [] }], edges: [] };
    n.tour = [null as never, ...n.tour];
    render(panel([finding()], { narrative: n, narrative_status: "ready" }));
    expect(q("review-narrative-risk")).not.toBeNull();
    expect(q("review-narrative-diagram")).toBeNull();
    expect(visibleTabs({ narrative: n }).map((t) => t.value)).toContain("tour");
  });

  it("falls back to Summary unavailable when reading the narrative throws", () => {
    const spy = vi.spyOn(console, "error").mockImplementation(() => {});
    try {
      const hostile = {
        get head_sha(): string {
          throw new Error("boom");
        },
      };
      const p = panel([finding()], { narrative: hostile as never, narrative_status: "ready" });
      render(p);
      expect(q("review-narrative-unavailable")?.textContent).toBe("Summary unavailable");
      expect(q("review-merge-status-card")).not.toBeNull();
      expect(q("review-issue-f1")).not.toBeNull();
      expect(visibleTabs(p).map((t) => t.value)).toEqual(["overview", "code", "pr"]);

      const Boom = () => {
        throw new Error("render failed");
      };
      act(() =>
        root.render(
          <div>
            <p data-testid="outside">verdict</p>
            <NarrativeBoundary resetKey={1}>
              <Boom />
            </NarrativeBoundary>
          </div>
        )
      );
      expect(q("outside")?.textContent).toBe("verdict");
      expect(q("review-narrative-unavailable")).not.toBeNull();
    } finally {
      spy.mockRestore();
    }
  });

  it.each([
    ["pending", "Summary in progress"],
    ["failed", "Summary unavailable"],
    ["unavailable", "Summary unavailable"],
  ] as const)("shows the Tour tab's %s state", (status, text) => {
    act(() => root.render(<TourTab panel={panel([], { narrative: null, narrative_status: status })} />));
    expect(q("review-tour-empty")?.textContent).toBe(text);
    expect(q("review-tour")).toBeNull();
  });
});

describe("CodeTab scope", () => {
  const scope = { id: "bc-1", headline: "Large histories no longer fail", paths: ["a.py", "a_test.py"] };
  const renderCode = (over: Partial<React.ComponentProps<typeof CodeTab>> = {}) =>
    act(() =>
      root.render(
        <CodeTab owner="o" repo="r" prNumber={7} panel={panel([finding()])} focusFindingId={null} {...over} />
      )
    );

  it("shows the scoped change and clears it", () => {
    const onClear = vi.fn();
    renderCode({ scope, onClearScope: onClear });
    expect(q("review-code-scope")?.textContent).toContain("Large histories no longer fail");
    // The count waits for the loaded diff (stubbed out here).
    expect(q("review-code-scope-count")?.textContent).toBe("Files for");
    expect(q("review-code-scope-empty")).toBeNull();
    act(() => (q("review-code-scope-clear") as HTMLButtonElement).click());
    expect(onClear).toHaveBeenCalledTimes(1);
  });

  it("notes a scope cleared because the summary changed", () => {
    const onClear = vi.fn();
    renderCode({ scope: null, scopeCleared: true, onClearScope: onClear });
    expect(q("review-code-scope")).toBeNull();
    expect(q("review-code-scope-cleared")?.textContent).toContain("Summary updated; file scope cleared.");
    act(() => (q("review-code-scope-dismiss") as HTMLButtonElement).click());
    expect(onClear).toHaveBeenCalledTimes(1);
  });

  it("drops a scope that would hide the focused finding", () => {
    renderCode({ scope, focusFindingId: "f1" });
    expect(q("review-code-scope")).toBeNull();
    renderCode({ scope: { ...scope, paths: ["apps/api/imap/client.py"] }, focusFindingId: "f1" });
    expect(q("review-code-scope")).not.toBeNull();
  });
});
