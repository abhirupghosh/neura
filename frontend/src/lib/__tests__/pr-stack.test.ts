import { describe, it, expect } from "vitest";

import {
  computeOriginatingPRFiles,
  findCurrentIndex,
  pathForStackEntry,
  type PRStackEntry,
  type PRStackResponse,
} from "../pr-stack";
import type { PRFile } from "../api/pr-diff";

function makeEntry(overrides: Partial<PRStackEntry> = {}): PRStackEntry {
  return {
    number: 1,
    title: "feat: example",
    state: "open",
    head_ref: "feat/example",
    base_ref: "main",
    author: { login: "abhirup" },
    html_url: "https://github.com/o/r/pull/1",
    is_current: false,
    position: 0,
    ...overrides,
  };
}

function makeFile(filename: string): PRFile {
  return {
    filename,
    status: "modified",
    additions: 1,
    deletions: 0,
    changes: 1,
  };
}

function makeStack(entries: PRStackEntry[]): PRStackResponse {
  return {
    default_branch: "main",
    entries,
    truncated_parents: false,
    truncated_children: false,
  };
}

describe("findCurrentIndex", () => {
  it("returns -1 for an empty / undefined stack", () => {
    expect(findCurrentIndex(undefined)).toBe(-1);
    expect(findCurrentIndex(makeStack([]))).toBe(-1);
  });

  it("returns the position of the entry flagged is_current", () => {
    const stack = makeStack([
      makeEntry({ number: 81, position: 0 }),
      makeEntry({ number: 82, position: 1, is_current: true }),
    ]);
    expect(findCurrentIndex(stack)).toBe(1);
  });
});

describe("pathForStackEntry", () => {
  it("encodes owner and repo so forward slashes never leak into the path", () => {
    expect(
      pathForStackEntry("My Org", "my-repo", { number: 42 })
    ).toBe("/pr/r/My%20Org/my-repo/42");
  });
});

describe("computeOriginatingPRFiles", () => {
  it("returns an empty map for a single-PR stack (no parents)", () => {
    const stack = makeStack([
      makeEntry({ number: 100, position: 0, is_current: true }),
    ]);
    const files = new Map<number, PRFile[]>([
      [100, [makeFile("a.ts"), makeFile("b.ts")]],
    ]);
    const result = computeOriginatingPRFiles(stack, files);
    expect(result.size).toBe(0);
  });

  it("attributes files to the lowest ancestor that touches them", () => {
    const stack = makeStack([
      makeEntry({ number: 81, position: 0 }),
      makeEntry({ number: 82, position: 1 }),
      makeEntry({ number: 83, position: 2, is_current: true }),
    ]);
    const files = new Map<number, PRFile[]>([
      // #81 introduces a.ts; #82 also touches a.ts (parent wins) and adds b.ts;
      // #83 (current) touches a.ts, b.ts, c.ts. c.ts is brand-new to the tip.
      [81, [makeFile("a.ts")]],
      [82, [makeFile("a.ts"), makeFile("b.ts")]],
      [83, [makeFile("a.ts"), makeFile("b.ts"), makeFile("c.ts")]],
    ]);
    const result = computeOriginatingPRFiles(stack, files);
    expect(result.get("a.ts")).toBe(81);
    expect(result.get("b.ts")).toBe(82);
    expect(result.has("c.ts")).toBe(false); // originates in the current PR
    expect(result.size).toBe(2);
  });

  it("skips attribution for files not present in the current PR", () => {
    // Parent touched x.ts but it never made it into the tip (e.g. reverted).
    const stack = makeStack([
      makeEntry({ number: 81, position: 0 }),
      makeEntry({ number: 82, position: 1, is_current: true }),
    ]);
    const files = new Map<number, PRFile[]>([
      [81, [makeFile("x.ts")]],
      [82, [makeFile("y.ts")]],
    ]);
    const result = computeOriginatingPRFiles(stack, files);
    expect(result.size).toBe(0);
  });

  it("gracefully degrades when a parent's file list is still loading", () => {
    // No entry in the map for #81; we should not crash and should attribute
    // only files we can prove came from a fetched parent.
    const stack = makeStack([
      makeEntry({ number: 81, position: 0 }),
      makeEntry({ number: 82, position: 1, is_current: true }),
    ]);
    const files = new Map<number, PRFile[]>([
      [82, [makeFile("a.ts")]],
    ]);
    const result = computeOriginatingPRFiles(stack, files);
    expect(result.size).toBe(0);
  });
});
