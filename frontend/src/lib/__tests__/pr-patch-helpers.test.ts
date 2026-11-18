import { describe, expect, it } from "vitest";

import {
  extractPatchLeftLineNumbers,
  extractPatchRightLineNumbers,
  isThreadAnchoredInPatch,
  stripEmptyFencedCodeBlocks,
} from "@/lib/pr-patch-helpers";

describe("extractPatchRightLineNumbers", () => {
  it("returns empty set for null/empty patch", () => {
    expect(extractPatchRightLineNumbers(null).size).toBe(0);
    expect(extractPatchRightLineNumbers(undefined).size).toBe(0);
    expect(extractPatchRightLineNumbers("").size).toBe(0);
  });

  it("collects new-file line numbers across context and additions", () => {
    const patch = [
      "@@ -1,3 +1,4 @@",
      " context-1",
      " context-2",
      "+added-3",
      " context-4",
    ].join("\n");
    const lines = extractPatchRightLineNumbers(patch);
    expect([...lines].sort((a, b) => a - b)).toEqual([1, 2, 3, 4]);
  });

  it("does not advance right cursor on pure deletions", () => {
    const patch = [
      "@@ -10,4 +20,3 @@",
      " ctx",
      "-removed",
      "+added",
      " ctx2",
    ].join("\n");
    const lines = extractPatchRightLineNumbers(patch);
    expect([...lines].sort((a, b) => a - b)).toEqual([20, 21, 22]);
  });

  it("handles multiple hunks", () => {
    const patch = [
      "@@ -1,1 +1,1 @@",
      " a",
      "@@ -100,2 +200,2 @@",
      " b",
      " c",
    ].join("\n");
    const lines = extractPatchRightLineNumbers(patch);
    expect([...lines].sort((a, b) => a - b)).toEqual([1, 200, 201]);
  });

  it("ignores diff header lines like --- / +++", () => {
    const patch = [
      "--- a/x",
      "+++ b/x",
      "@@ -1,1 +1,1 @@",
      "+only",
    ].join("\n");
    const lines = extractPatchRightLineNumbers(patch);
    expect([...lines]).toEqual([1]);
  });
});

describe("isThreadAnchoredInPatch", () => {
  const lines = new Set([10, 11, 12]);

  it("returns true when live line is in patch", () => {
    expect(isThreadAnchoredInPatch({ line: 11, originalLine: 99 }, lines)).toBe(true);
  });

  it("returns true when line null but originalLine in patch", () => {
    expect(isThreadAnchoredInPatch({ line: null, originalLine: 12 }, lines)).toBe(true);
  });

  it("returns false when originalLine fell out of the patch (outdated)", () => {
    expect(isThreadAnchoredInPatch({ line: null, originalLine: 686 }, lines)).toBe(false);
  });

  it("returns false when both anchors are null", () => {
    expect(isThreadAnchoredInPatch({ line: null, originalLine: null }, lines)).toBe(false);
  });
});

describe("stripEmptyFencedCodeBlocks", () => {
  it("removes empty ``` blocks", () => {
    const body = "before\n\n```suggestion\n\n```\n\nafter";
    const stripped = stripEmptyFencedCodeBlocks(body);
    expect(stripped).not.toContain("```");
    expect(stripped).toContain("before");
    expect(stripped).toContain("after");
  });

  it("removes empty ``` blocks with no language", () => {
    const body = "x\n```\n\n```\ny";
    const stripped = stripEmptyFencedCodeBlocks(body);
    expect(stripped).not.toContain("```");
    expect(stripped).toContain("x");
    expect(stripped).toContain("y");
  });

  it("preserves non-empty fenced blocks", () => {
    const body = "x\n```ts\nconst a = 1;\n```\ny";
    expect(stripEmptyFencedCodeBlocks(body)).toBe(body);
  });

  it("removes only the empty fence in mixed content", () => {
    const body = "a\n```suggestion\n\n```\nb\n```py\nprint(1)\n```\nc";
    const stripped = stripEmptyFencedCodeBlocks(body);
    expect(stripped).not.toContain("```suggestion");
    expect(stripped).toContain("print(1)");
  });

  it("handles ~~~ fences", () => {
    const body = "a\n~~~suggestion\n\n~~~\nb";
    expect(stripEmptyFencedCodeBlocks(body)).toBe("a\nb");
  });

  it("returns body unchanged when no fences", () => {
    expect(stripEmptyFencedCodeBlocks("hello")).toBe("hello");
  });

  it("returns falsy body unchanged", () => {
    expect(stripEmptyFencedCodeBlocks("")).toBe("");
  });
});

describe("extractPatchLeftLineNumbers", () => {
  it("returns empty set for null/empty patch", () => {
    expect(extractPatchLeftLineNumbers(null).size).toBe(0);
    expect(extractPatchLeftLineNumbers("").size).toBe(0);
  });

  it("collects old-file line numbers across context and deletions", () => {
    const patch = [
      "@@ -10,4 +10,3 @@",
      " keep-10",
      "-gone-11",
      "--- also-gone-12",
      "+added",
      "+++ added-too",
      " keep-13",
      "\\ No newline at end of file",
    ].join("\n");
    expect([...extractPatchLeftLineNumbers(patch)].sort((a, b) => a - b)).toEqual([10, 11, 12, 13]);
  });
});
