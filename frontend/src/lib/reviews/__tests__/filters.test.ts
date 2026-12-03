import { describe, expect, it } from "vitest";

import { reviewInboxPath } from "@/lib/api/reviews";

import {
  addToken,
  filterSuggestions,
  formatToken,
  matchesText,
  paramsMatchNothing,
  parseFilterQuery,
  parseToken,
  searchText,
  splitQuery,
  tokenLabel,
  tokensToParams,
} from "../filters";

describe("parseFilterQuery", () => {
  it("splits tokens from free text", () => {
    const out = parseFilterQuery("author:dev imap poller severity:p1,P0 repo:abhirupghosh/Platform");
    expect(out.tokens).toEqual([
      { field: "author", op: ":", value: "dev" },
      { field: "severity", op: ":", value: "P1,P0" },
      { field: "repo", op: ":", value: "abhirupghosh/platform" },
    ]);
    expect(out.text).toBe("imap poller");
  });

  it("parses confidence comparisons and rejects bad values", () => {
    expect(parseToken("confidence>3")).toEqual({ field: "confidence", op: ">", value: "3" });
    expect(parseToken("confidence>=4")).toEqual({ field: "confidence", op: ">=", value: "4" });
    expect(parseToken("confidence:9")).toBeNull();
    expect(parseToken("confidence>x")).toBeNull();
    expect(parseToken("severity:P9")).toBeNull();
    expect(parseToken("state:merged")).toBeNull();
    expect(parseToken("repo:not-a-repo")).toBeNull();
    expect(parseToken("author>dev")).toBeNull();
    expect(parseToken("author:")).toBeNull();
    expect(parseToken("label:bug")).toBeNull();
  });

  it("keeps quoted values whole", () => {
    expect(splitQuery('author:"some one" fix')).toEqual(["author:some one", "fix"]);
    const token = parseToken("author:some one")!;
    expect(formatToken(token)).toBe('author:"some one"');
  });
});

describe("tokensToParams", () => {
  it("maps tokens to server params; state comes from the toggle", () => {
    const { tokens } = parseFilterQuery("author:dev repo:o/r severity:P1 confidence>3 state:closed");
    expect(tokensToParams(tokens, "open")).toEqual({
      state: "open",
      author: "dev",
      repo: "o/r",
      severities: ["P1"],
      minScore: 4,
    });
  });

  it("handles every confidence operator", () => {
    const p = (q: string) => tokensToParams(parseFilterQuery(q).tokens, "all");
    expect(p("confidence>=3")).toMatchObject({ minScore: 3 });
    expect(p("confidence<3")).toMatchObject({ maxScore: 2 });
    expect(p("confidence<=3")).toMatchObject({ maxScore: 3 });
    expect(p("confidence:3")).toMatchObject({ minScore: 3, maxScore: 3 });
    expect(paramsMatchNothing(p("confidence>5"))).toBe(true);
    expect(paramsMatchNothing(p("confidence<1"))).toBe(true);
    expect(paramsMatchNothing(p("confidence>3 confidence<3"))).toBe(true);
    expect(paramsMatchNothing(p("confidence>2"))).toBe(false);
  });
});

describe("addToken and labels", () => {
  it("replaces a field, but keeps a lower and an upper confidence bound", () => {
    let tokens = addToken([], parseToken("author:a")!);
    tokens = addToken(tokens, parseToken("author:b")!);
    expect(tokens.map(formatToken)).toEqual(["author:b"]);
    tokens = addToken(tokens, parseToken("confidence>2")!);
    tokens = addToken(tokens, parseToken("confidence<5")!);
    tokens = addToken(tokens, parseToken("confidence>=3")!);
    expect(tokens.map(formatToken)).toEqual(["author:b", "confidence<5", "confidence>=3"]);
    tokens = addToken(tokens, parseToken("confidence:4")!);
    expect(tokens.map(formatToken)).toEqual(["author:b", "confidence:4"]);
  });

  it("labels chips in words", () => {
    expect(tokenLabel(parseToken("author:dev")!)).toEqual({ field: "author", op: "is", value: "dev" });
    expect(tokenLabel(parseToken("severity:P0,P1")!)).toEqual({
      field: "severity",
      op: "in",
      value: "P0, P1",
    });
    expect(tokenLabel(parseToken("confidence>3")!).op).toBe(">");
  });
});

describe("filterSuggestions", () => {
  const known = { authors: ["dev", "lead", "dev"], repos: ["o/a", "o/b"] };
  it("offers field templates for an empty or partial field", () => {
    expect(filterSuggestions("", known).map((s) => s.insert)).toEqual([
      "author:",
      "repo:",
      "state:",
      "severity:",
      "confidence>",
    ]);
    expect(filterSuggestions("se", known).map((s) => s.insert)).toEqual(["severity:"]);
    expect(filterSuggestions("imap", known)).toEqual([]);
  });

  it("offers values once a field is typed", () => {
    expect(filterSuggestions("author:", known).map((s) => s.insert)).toEqual([
      "author:dev",
      "author:lead",
    ]);
    expect(filterSuggestions("repo:b", known).map((s) => s.insert)).toEqual(["repo:o/b"]);
    expect(filterSuggestions("state:", known).every((s) => s.complete)).toBe(true);
    expect(filterSuggestions("confidence>", known).map((s) => s.insert)).toContain("confidence>3");
  });
});

describe("reviewInboxPath", () => {
  it("sends several severities as one comma-separated value", () => {
    expect(reviewInboxPath({ state: "open", severities: ["P0", "P1"], minScore: 4 })).toBe(
      "/api/proxy/reviews/inbox?state=open&min_score=4&severity=P0%2CP1"
    );
    expect(reviewInboxPath()).toBe("/api/proxy/reviews/inbox");
  });
  it("sends free text as q, so the server searches every page", () => {
    expect(reviewInboxPath({ text: " imap poller ", limit: 50 })).toBe(
      "/api/proxy/reviews/inbox?q=imap+poller&limit=50"
    );
    expect(reviewInboxPath({ text: "   " })).toBe("/api/proxy/reviews/inbox");
  });
});

describe("searchText", () => {
  it("lowercases, dedupes and caps words and length like the server", () => {
    expect(searchText("  Fix fix  IMAP ")).toBe("fix imap");
    const many = Array.from({ length: 12 }, (_, i) => `w${i}`).join(" ");
    expect(searchText(many).split(" ")).toHaveLength(8);
    expect(searchText("x".repeat(400))).toHaveLength(300);
  });
});

describe("matchesText", () => {
  const item = { title: "feat(email): IMAP poller", repo: "o/r", pr_number: 2956, author: "dev" };
  it("matches every word across title, repo, number and author", () => {
    expect(matchesText(item, "imap dev")).toBe(true);
    expect(matchesText(item, "#2956")).toBe(true);
    expect(matchesText(item, "imap lead")).toBe(false);
    expect(matchesText(item, "  ")).toBe(true);
  });
});
