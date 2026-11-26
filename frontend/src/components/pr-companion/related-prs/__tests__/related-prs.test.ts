import { describe, it, expect } from "vitest";

import {
  isLinearIdentifier,
  mergeRelatedPRs,
  relatedPRKey,
  type LinearPRsResponse,
  type RelatedPR,
} from "@/lib/api/pr-diff";
import type { PrCompanionLinkedItem } from "@/lib/types";

import { extractLinearIdentifiers } from "../extract-linear-identifiers";

// --- fixtures --------------------------------------------------------------

function pr(overrides: Partial<RelatedPR> = {}): RelatedPR {
  return {
    pr_number: 1,
    repo_owner: "abhirupghosh",
    repo_name: "neura",
    title: "feat: x",
    state: "open",
    html_url: "https://github.com/abhirupghosh/neura/pull/1",
    author_login: "alice",
    updated_at: "2026-05-15T10:00:00Z",
    ...overrides,
  };
}

function resp(identifier: string, prs: RelatedPR[]): LinearPRsResponse {
  return { identifier, prs };
}

function linked(overrides: Partial<PrCompanionLinkedItem> = {}): PrCompanionLinkedItem {
  return {
    id: "lw-1",
    title: "NEURA-500",
    description: null,
    status: null,
    url: "https://linear.app/platform/issue/NEURA-500",
    sources: [
      {
        id: "src-1",
        source_system: "linear",
        excerpt: "",
      },
    ],
    ...overrides,
  };
}

// --- identifier validation -------------------------------------------------

describe("isLinearIdentifier", () => {
  it("accepts canonical TEAM-NUMBER shape", () => {
    expect(isLinearIdentifier("NEURA-500")).toBe(true);
    expect(isLinearIdentifier("ABC-1")).toBe(true);
    expect(isLinearIdentifier("AB-9999999")).toBe(true);
  });

  it("rejects malformed identifiers", () => {
    expect(isLinearIdentifier("neura-500")).toBe(false); // lowercase
    expect(isLinearIdentifier("A-1")).toBe(false); // single-char team key
    expect(isLinearIdentifier("NEURA-")).toBe(false); // missing number
    expect(isLinearIdentifier("SAI")).toBe(false); // no hyphen
    expect(isLinearIdentifier("NEURA-12345678")).toBe(false); // 8 digits
    expect(isLinearIdentifier("123-1")).toBe(false); // numeric team key
    expect(isLinearIdentifier("")).toBe(false);
  });
});

// --- merge + dedupe + exclude-self ----------------------------------------

describe("mergeRelatedPRs", () => {
  it("merges multiple responses and dedupes by repo/owner#number", () => {
    const responses = [
      resp("NEURA-500", [pr({ pr_number: 1 }), pr({ pr_number: 2 })]),
      resp("NEURA-501", [pr({ pr_number: 2 }), pr({ pr_number: 3 })]),
    ];
    const merged = mergeRelatedPRs(responses, "ignored#0");
    expect(merged.map((p) => p.pr_number)).toEqual([1, 2, 3]);
  });

  it("excludes the current PR by lowercased key", () => {
    const responses = [
      resp("NEURA-500", [
        pr({ pr_number: 106 }),
        pr({ pr_number: 107 }),
      ]),
    ];
    const merged = mergeRelatedPRs(responses, "abhirupghosh/neura#106");
    expect(merged.map((p) => p.pr_number)).toEqual([107]);
  });

  it("sorts by updated_at desc", () => {
    const responses = [
      resp("NEURA-500", [
        pr({ pr_number: 1, updated_at: "2026-05-10T00:00:00Z" }),
        pr({ pr_number: 2, updated_at: "2026-05-15T00:00:00Z" }),
        pr({ pr_number: 3, updated_at: "2026-05-12T00:00:00Z" }),
      ]),
    ];
    const merged = mergeRelatedPRs(responses, "x#0");
    expect(merged.map((p) => p.pr_number)).toEqual([2, 3, 1]);
  });

  it("returns empty when no responses", () => {
    expect(mergeRelatedPRs([], "x#0")).toEqual([]);
    expect(mergeRelatedPRs([undefined, undefined], "x#0")).toEqual([]);
    expect(mergeRelatedPRs([{} as LinearPRsResponse], "x#0")).toEqual([]);
  });

  it("normalizes case so owner-skew doesn't leak duplicates", () => {
    const responses = [
      resp("NEURA-500", [
        pr({ pr_number: 5, repo_owner: "abhirupghosh" }),
        pr({ pr_number: 5, repo_owner: "abhirupghosh" }),
      ]),
    ];
    const merged = mergeRelatedPRs(responses, "x#0");
    expect(merged).toHaveLength(1);
  });
});

describe("relatedPRKey", () => {
  it("produces a lowercased composite key", () => {
    expect(
      relatedPRKey({ repo_owner: "abhirupghosh", repo_name: "neura", pr_number: 106 }),
    ).toBe("abhirupghosh/neura#106");
  });
});

// --- linear identifier extraction -----------------------------------------

describe("extractLinearIdentifiers", () => {
  it("pulls a single NEURA-500 from a Linear linked-work item", () => {
    expect(extractLinearIdentifiers([linked()])).toEqual(["NEURA-500"]);
  });

  it("preserves order of first appearance and dedupes", () => {
    const items = [
      linked({ id: "a", title: "NEURA-500", url: "https://linear.app/x/NEURA-500" }),
      linked({ id: "b", title: "NEURA-501", url: "https://linear.app/x/NEURA-501" }),
      linked({ id: "c", title: "NEURA-500", url: "https://linear.app/x/NEURA-500" }),
    ];
    expect(extractLinearIdentifiers(items)).toEqual(["NEURA-500", "NEURA-501"]);
  });

  it("skips items whose source is not Linear", () => {
    const items = [
      linked({
        id: "x",
        title: "GH-100",
        url: "https://github.com/x/y/pull/100",
        sources: [{ id: "s", source_system: "github", excerpt: "" }],
      }),
    ];
    expect(extractLinearIdentifiers(items)).toEqual([]);
  });

  it("ignores malformed identifiers in Linear items", () => {
    const items = [
      linked({ title: "a-1", url: "https://linear.app/x/garbage", description: null }),
    ];
    expect(extractLinearIdentifiers(items)).toEqual([]);
  });

  it("extracts identifier from description when title/url lack one", () => {
    const items = [
      linked({
        title: "Linear ticket",
        url: "https://linear.app/x",
        description: "Tracks NEURA-742 implementation",
      }),
    ];
    expect(extractLinearIdentifiers(items)).toEqual(["NEURA-742"]);
  });
});
