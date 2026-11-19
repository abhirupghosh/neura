/**
 * PrDiffView review-mode wiring: the file stepper, the file filter, hiding a
 * finding's own GitHub thread, tree badges (most severe finding wins),
 * Reviewed marks keyed by head, and the unchanged PR Companion default.
 * Fetches and the per-file renderer are stubbed.
 */
import React, { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";
import { SWRConfig } from "swr";

import type { DiffReviewOptions } from "../pr-diff-view";
import { PrDiffView } from "../pr-diff-view";

const FILES = [
  { filename: "a/one.py", status: "modified", additions: 1, deletions: 0, changes: 1, patch: "@@ -1 +1 @@\n+x" },
  { filename: "b/two.py", status: "modified", additions: 1, deletions: 0, changes: 1, patch: "@@ -1 +1 @@\n+y" },
];
const THREADS = [
  { rootId: 555, path: "a/one.py", resolved: false, outdated: false },
  { rootId: 777, path: "a/one.py", resolved: false, outdated: false },
];

const files = vi.hoisted(() => ({
  head: "head1" as string | null,
  calls: 0,
  hasMore: false,
  empty: false,
}));
vi.mock("@/lib/api/pr-diff", () => ({
  fetchPRFiles: vi.fn(async () => {
    files.calls += 1;
    return { files: files.empty ? [] : FILES, has_more: files.hasMore, head_sha: files.head };
  }),
  fetchPRComments: vi.fn(async () => ({ inline: THREADS })),
  groupCommentsIntoThreads: (inline: unknown[]) => inline,
}));
vi.mock("../use-media-query", () => ({ useMediaQuery: () => false }));
vi.mock("../../stack/pr-stack-nav-bar", () => ({ PRStackNavBar: () => null }));
vi.mock("../../stack/use-originating-pr-files", () => ({ useOriginatingPRFiles: () => new Map() }));
vi.mock("../pr-diff-file", () => ({
  PrDiffFile: (props: {
    fileId: string;
    file: { filename: string };
    threads?: { rootId: number }[];
    findings?: { id: string; stale?: boolean }[];
    reviewed?: boolean;
    anchorFindings?: boolean;
    onReviewedChange?: (f: string, next: boolean) => void;
    ref?: React.Ref<HTMLElement>;
  }) => (
    <section
      ref={props.ref}
      id={props.fileId}
      data-testid={`file-${props.file.filename}`}
      data-threads={(props.threads ?? []).map((t) => t.rootId).join(",")}
      data-findings={(props.findings ?? []).map((f) => f.id).join(",")}
      data-stale={(props.findings ?? []).filter((f) => f.stale).map((f) => f.id).join(",")}
      data-reviewed={props.reviewed ? "yes" : "no"}
      data-anchor={String(props.anchorFindings)}
    >
      {props.onReviewedChange ? (
        <button type="button" onClick={() => props.onReviewedChange!(props.file.filename, true)}>
          mark
        </button>
      ) : null}
    </section>
  ),
}));

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let container: HTMLDivElement;
let root: Root;
beforeEach(() => {
  window.localStorage.clear();
  files.head = "head1";
  files.calls = 0;
  files.hasMore = false;
  files.empty = false;
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
});
afterEach(() => {
  act(() => root.unmount());
  container.remove();
});
const q = (sel: string) => container.querySelector(sel) as HTMLElement | null;

async function render(review?: DiffReviewOptions) {
  await act(async () => {
    root.render(
      <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
        <PrDiffView owner="o" repo="r" prNumber={7} review={review} />
      </SWRConfig>
    );
  });
  await act(async () => {
    await new Promise((r) => setTimeout(r, 0));
  });
}

function review(over: Partial<DiffReviewOptions> = {}): DiffReviewOptions {
  return {
    findings: [
      { id: "f1", path: "a/one.py", side: "RIGHT", line: 1, severity: "P2" },
      { id: "f2", path: "a/one.py", side: "RIGHT", line: 1, severity: "P0" },
    ],
    renderFinding: (id) => <span>{id}</span>,
    hiddenThreadRootIds: new Set([555]),
    reviewedKey: "neura.reviews.reviewed-files.v1:o/r#7@head1",
    ...over,
  };
}

describe("PrDiffView review mode", () => {
  it("keeps the PR Companion default: every thread, no stepper, no filter, no findings", async () => {
    await render();
    expect(q('[data-testid="file-a/one.py"]')?.dataset.threads).toBe("555,777");
    expect(q('[data-testid="pr-diff-file-stepper"]')).toBeNull();
    expect(q('[data-testid="pr-diff-file-filter"]')).toBeNull();
    expect(q('[data-testid="file-a/one.py"]')?.dataset.findings).toBe("");
  });

  it("wires findings, hides the finding's own thread and badges the worst severity", async () => {
    await render(review());
    const one = q('[data-testid="file-a/one.py"]')!;
    expect(one.dataset.threads).toBe("777");
    expect(one.dataset.findings).toBe("f1,f2");
    expect(one.dataset.anchor).toBe("true");
    expect(q('[data-testid="pr-file-tree-findings-file-0"]')?.textContent).toBe("P0×2");
    expect(q('[data-testid="pr-diff-file-stepper"]')?.textContent).toContain("File 1 of 2");
    const prev = container.querySelector('button[aria-label="Previous file"]') as HTMLButtonElement;
    expect(prev.disabled).toBe(true);
  });

  it("filters files out of the tree, the body and the stepper", async () => {
    await render(review());
    const input = q('[data-testid="pr-diff-file-filter"]') as HTMLInputElement;
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!;
    act(() => {
      setter.call(input, "two");
      input.dispatchEvent(new Event("input", { bubbles: true }));
    });
    expect(q('[data-testid="file-a/one.py"]')).toBeNull();
    expect(q('[data-testid="file-b/two.py"]')).not.toBeNull();
    expect(q('[data-testid="pr-diff-file-stepper"]')?.textContent).toContain("of 1");
  });

  it("stores Reviewed marks under the given key and starts clean on a new head", async () => {
    await render(review());
    act(() => (container.querySelector('[data-testid="file-a/one.py"] button') as HTMLButtonElement).click());
    expect(q('[data-testid="file-a/one.py"]')?.dataset.reviewed).toBe("yes");
    expect(window.localStorage.getItem("neura.reviews.reviewed-files.v1:o/r#7@head1")).toBe(
      JSON.stringify(["a/one.py"])
    );
    await render(review({ reviewedKey: "neura.reviews.reviewed-files.v1:o/r#7@head2" }));
    expect(q('[data-testid="file-a/one.py"]')?.dataset.reviewed).toBe("no");
  });

  it("passes the stale flag through so findings are not placed on lines", async () => {
    await render(review({ anchorFindings: false }));
    expect(q('[data-testid="file-a/one.py"]')?.dataset.anchor).toBe("false");
  });

  it("lists a finding whose lines belong to another commit than the loaded diff", async () => {
    await render(
      review({
        findings: [
          { id: "f1", path: "a/one.py", side: "RIGHT", line: 1, severity: "P2", anchorSha: "head1" },
          { id: "f2", path: "a/one.py", side: "RIGHT", line: 1, severity: "P0", anchorSha: "head0" },
          { id: "f3", path: "a/one.py", side: "RIGHT", line: 1, severity: "P3" },
        ],
      })
    );
    expect(q('[data-testid="file-a/one.py"]')?.dataset.stale).toBe("f2");
  });

  it("keys Reviewed marks by the head the loaded diff shows", async () => {
    const keys: (string | null)[] = [];
    await render(
      review({
        reviewedKey: (head) => {
          keys.push(head);
          return `k:${head}`;
        },
      })
    );
    expect(keys.at(-1)).toBe("head1");
  });

  it("re-reads a lagging file list with back-off, then says the diff is behind", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"], shouldAdvanceTime: true });
    try {
      await render(review({ expectedHeadSha: "head2" }));
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0);
      });
      expect(files.calls).toBe(2);
      expect(q('[data-testid="pr-diff-behind-head"]')).toBeNull();
      await act(async () => {
        await vi.advanceTimersByTimeAsync(3_000);
      });
      expect(files.calls).toBe(3);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(10_000);
      });
      expect(files.calls).toBe(4);
      expect(q('[data-testid="pr-diff-behind-head"]')?.textContent).toContain("head2");
      // It gives up: no further reads.
      await act(async () => {
        await vi.advanceTimersByTimeAsync(60_000);
      });
      expect(files.calls).toBe(4);
    } finally {
      vi.useRealTimers();
    }
  });

  it("stops re-reading once GitHub serves the known head", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"], shouldAdvanceTime: true });
    try {
      await render(review({ expectedHeadSha: "head2" }));
      // The immediate re-read still got the old head; GitHub then catches up.
      expect(files.calls).toBe(2);
      files.head = "head2";
      await act(async () => {
        await vi.advanceTimersByTimeAsync(3_000);
      });
      expect(files.calls).toBe(3);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(60_000);
      });
      expect(files.calls).toBe(3);
      expect(q('[data-testid="pr-diff-behind-head"]')).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it("lists findings on files the diff does not show, naming the page cap", async () => {
    files.hasMore = true;
    await render(
      review({
        findings: [
          { id: "f1", path: "a/one.py", side: "RIGHT", line: 1, severity: "P2" },
          { id: "gone", path: "renamed/old.py", side: "RIGHT", line: 3, severity: "P1" },
        ],
      })
    );
    const missing = q('[data-testid="pr-diff-missing-findings"]')!;
    expect(missing.textContent).toContain("1 finding is on a file this diff does not show");
    expect(missing.textContent).toContain("first page of files");
    expect(missing.textContent).toContain("gone");
    expect(q('[data-testid="file-a/one.py"]')?.dataset.findings).toBe("f1");
  });

  it("still lists retained findings when a push reverted every change", async () => {
    files.empty = true;
    await render(
      review({ findings: [{ id: "kept", path: "a/one.py", side: "RIGHT", line: 1, severity: "P1" }] })
    );
    expect(container.textContent).toContain("No changed files in this PR.");
    const missing = q('[data-testid="pr-diff-missing-findings"]')!;
    expect(missing.textContent).toContain("kept");
    expect(missing.textContent).not.toContain("first page of files");
  });

  it("re-reads a file list without a head SHA once the expected head moves", async () => {
    // Only removed files: GitHub gives no head SHA, so a lag cannot be detected.
    files.head = null;
    await render(review({ expectedHeadSha: "head1" }));
    expect(files.calls).toBe(1);
    await render(review({ expectedHeadSha: "head1" }));
    expect(files.calls).toBe(1);
    await render(review({ expectedHeadSha: "head2" }));
    expect(files.calls).toBe(2);
    expect(q('[data-testid="pr-diff-behind-head"]')).toBeNull();
    await render(review({ expectedHeadSha: "head2" }));
    expect(files.calls).toBe(2);
  });

  it("observes file nodes that mount after a filter is cleared", async () => {
    const observed: Element[] = [];
    const original = globalThis.IntersectionObserver;
    class FakeObserver {
      observe(node: Element) {
        observed.push(node);
      }
      unobserve() {}
      disconnect() {}
    }
    globalThis.IntersectionObserver = FakeObserver as unknown as typeof IntersectionObserver;
    try {
      await render(review());
      const input = q('[data-testid="pr-diff-file-filter"]') as HTMLInputElement;
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!;
      const type = (value: string) =>
        act(() => {
          setter.call(input, value);
          input.dispatchEvent(new Event("input", { bubbles: true }));
        });
      type("two");
      type("");
      const one = q('[data-testid="file-a/one.py"]')!;
      expect(observed).toContain(one);
      // A re-render without remounting does not observe the same node again.
      const before = observed.length;
      type("");
      act(() => (container.querySelector('[data-testid="file-b/two.py"] button') as HTMLButtonElement).click());
      expect(observed.length).toBe(before);
    } finally {
      globalThis.IntersectionObserver = original;
    }
  });

  it("scopes the files to scopePaths, together with the filter box, and reports the present count", async () => {
    const counts: number[] = [];
    await render(review({ scopePaths: ["b/two.py", "gone/three.py"], onScopeCount: (n) => counts.push(n) }));
    expect(q('[data-testid="file-a/one.py"]')).toBeNull();
    expect(q('[data-testid="file-b/two.py"]')).not.toBeNull();
    expect(q('[data-testid="pr-diff-file-stepper"]')?.textContent).toContain("of 1");
    expect(counts.at(-1)).toBe(1);

    const input = q('[data-testid="pr-diff-file-filter"]') as HTMLInputElement;
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!;
    act(() => {
      setter.call(input, "one");
      input.dispatchEvent(new Event("input", { bubbles: true }));
    });
    // The filter narrows inside the scope; it never brings back a file outside it.
    expect(q('[data-testid="file-a/one.py"]')).toBeNull();
    expect(q('[data-testid="file-b/two.py"]')).toBeNull();
  });

  it("reports zero when no scoped file is in the diff", async () => {
    const counts: number[] = [];
    await render(review({ scopePaths: ["gone/three.py"], onScopeCount: (n) => counts.push(n) }));
    expect(counts.at(-1)).toBe(0);
    expect(q('[data-testid="file-a/one.py"]')).toBeNull();
  });

  it("shows every file when scopePaths is null", async () => {
    const counts: number[] = [];
    await render(review({ scopePaths: null, onScopeCount: (n) => counts.push(n) }));
    expect(q('[data-testid="file-a/one.py"]')).not.toBeNull();
    expect(q('[data-testid="file-b/two.py"]')).not.toBeNull();
    expect(q('[data-testid="pr-diff-file-stepper"]')?.textContent).toContain("File 1 of 2");
    expect(counts).toEqual([]);
  });
});
