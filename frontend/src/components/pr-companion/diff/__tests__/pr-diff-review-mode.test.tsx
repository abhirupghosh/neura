/**
 * Review mode of the shared diff viewer (Reviews Code tab): inline findings,
 * the out-of-hunk fallback, the Reviewed mark, and the file tree's filter,
 * badges and Reviewed icons. Also checks that the PR Companion's default
 * (no review props) is unchanged. `@pierre/diffs` is stubbed to render the
 * annotations it is given.
 */
import React, { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import type { PRFile } from "@/lib/api/pr-diff";

import { PrDiffFile } from "../pr-diff-file";
import { PrFileTree } from "../pr-file-tree";

vi.mock("@pierre/diffs/react", () => ({
  PatchDiff: ({
    lineAnnotations,
    renderAnnotation,
  }: {
    lineAnnotations: { side: string; lineNumber: number }[];
    renderAnnotation: (a: unknown) => React.ReactNode;
  }) => (
    <div data-testid="patch">
      {lineAnnotations.map((a, i) => (
        <div key={i} data-anchor={`${a.side}:${a.lineNumber}`}>
          {renderAnnotation(a)}
        </div>
      ))}
    </div>
  ),
}));
vi.mock("../../comments/pr-add-comment-button", () => ({ PrAddCommentButton: () => null }));
vi.mock("../../comments/pr-comment-thread", () => ({ PrCommentThread: () => null }));

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const FILE: PRFile = {
  filename: "pkg/core.py",
  status: "modified",
  additions: 1,
  deletions: 1,
  changes: 2,
  patch: ["@@ -10,3 +10,3 @@", " keep", "-old", "+new", " tail"].join("\n"),
};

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
const q = (sel: string) => container.querySelector(sel);

describe("PrDiffFile review mode", () => {
  const renderFinding = (id: string) => <span data-finding={id}>finding {id}</span>;

  it("anchors findings on their side and lists out-of-hunk ones below the diff", () => {
    act(() =>
      root.render(
        <PrDiffFile
          fileId="file-0"
          file={FILE}
          diffStyle="unified"
          themeType="dark"
          expanded
          findings={[
            { id: "r", side: "RIGHT", line: 11 },
            { id: "l", side: "LEFT", line: 11 },
            { id: "far", side: "RIGHT", line: 400 },
          ]}
          renderFinding={renderFinding}
        />
      )
    );
    expect(q('[data-anchor="additions:11"] [data-finding="r"]')).not.toBeNull();
    expect(q('[data-anchor="deletions:11"] [data-finding="l"]')).not.toBeNull();
    const fallback = q('[data-testid="pr-diff-unanchored-findings"]')!;
    expect(fallback.textContent).toContain("1 finding is on a line outside the changed hunks.");
    expect(fallback.querySelector('[data-finding="far"]')).not.toBeNull();
  });

  it("lists every finding under the file when they come from an older commit", () => {
    act(() =>
      root.render(
        <PrDiffFile
          fileId="file-0"
          file={FILE}
          diffStyle="unified"
          themeType="dark"
          expanded
          findings={[{ id: "r", side: "RIGHT", line: 11 }]}
          renderFinding={renderFinding}
          anchorFindings={false}
        />
      )
    );
    expect(q('[data-anchor="additions:11"]')).toBeNull();
    const fallback = q('[data-testid="pr-diff-unanchored-findings"]')!;
    expect(fallback.textContent).toContain("1 finding from the reviewed commit, not placed on this diff.");
    expect(fallback.querySelector('[data-finding="r"]')).not.toBeNull();
  });

  it("lists a finding from an older commit apart from out-of-hunk ones", () => {
    act(() =>
      root.render(
        <PrDiffFile
          fileId="file-0"
          file={FILE}
          diffStyle="unified"
          themeType="dark"
          expanded
          findings={[
            { id: "old", side: "RIGHT", line: 11, stale: true },
            { id: "r", side: "RIGHT", line: 11 },
            { id: "far", side: "RIGHT", line: 400 },
          ]}
          renderFinding={renderFinding}
        />
      )
    );
    expect(q('[data-anchor="additions:11"] [data-finding="r"]')).not.toBeNull();
    expect(q('[data-anchor="additions:11"] [data-finding="old"]')).toBeNull();
    const fallback = q('[data-testid="pr-diff-unanchored-findings"]')!;
    expect(fallback.textContent).toContain("1 finding from an older commit, not placed on this diff.");
    expect(fallback.textContent).toContain("1 finding is on a line outside the changed hunks.");
    expect(fallback.querySelector('[data-finding="old"]')).not.toBeNull();
  });

  it("collapses a file marked Reviewed and reopens it when unmarked", () => {
    const onReviewed = vi.fn();
    const render = (reviewed: boolean) =>
      act(() =>
        root.render(
          <PrDiffFile
            fileId="file-0"
            file={FILE}
            diffStyle="unified"
            themeType="dark"
            expanded
            reviewed={reviewed}
            onReviewedChange={onReviewed}
          />
        )
      );
    render(false);
    const body = () => q("#file-0-body") as HTMLElement;
    expect(body().hidden).toBe(false);
    act(() => (q('[data-testid="pr-diff-reviewed-file-0"]') as HTMLInputElement).click());
    expect(onReviewed).toHaveBeenCalledWith("pkg/core.py", true);
    render(true);
    expect(body().hidden).toBe(true);
    render(false);
    expect(body().hidden).toBe(false);
  });

  it("starts collapsed when the mark loads after mount", () => {
    act(() =>
      root.render(
        <PrDiffFile fileId="file-0" file={FILE} diffStyle="unified" themeType="dark" expanded reviewed onReviewedChange={vi.fn()} />
      )
    );
    expect((q("#file-0-body") as HTMLElement).hidden).toBe(true);
  });

  it("keeps the PR Companion default: no Reviewed control, no finding fallback", () => {
    act(() =>
      root.render(<PrDiffFile fileId="file-0" file={FILE} diffStyle="unified" themeType="dark" expanded />)
    );
    expect(q('[data-testid="pr-diff-reviewed-file-0"]')).toBeNull();
    expect(q('[data-testid="pr-diff-unanchored-findings"]')).toBeNull();
    expect((q("#file-0-body") as HTMLElement).hidden).toBe(false);
  });
});

describe("PrFileTree review mode", () => {
  const files: PRFile[] = [
    { ...FILE, filename: "docs/readme.md" },
    { ...FILE, filename: "pkg/core.py" },
  ];

  it("filters rows while keeping file ids, and shows badges and Reviewed marks", () => {
    act(() =>
      root.render(
        <PrFileTree
          files={files}
          onSelect={vi.fn()}
          visible={(f) => f.filename.includes("core")}
          findingBadges={new Map([["pkg/core.py", { count: 2, severity: "P1" }]])}
          reviewed={new Set(["pkg/core.py"])}
        />
      )
    );
    expect(q('[data-testid="pr-file-tree-row-file-0"]')).toBeNull();
    expect(q('[data-testid="pr-file-tree-row-file-1"]')).not.toBeNull();
    expect(q('[data-testid="pr-file-tree-findings-file-1"]')?.textContent).toBe("P1×2");
    expect(q('[data-testid="pr-file-tree-reviewed-file-1"]')).not.toBeNull();
  });

  it("says so when the filter matches nothing", () => {
    act(() => root.render(<PrFileTree files={files} onSelect={vi.fn()} visible={() => false} />));
    expect(container.textContent).toContain("No files match the filter.");
  });
});
