/**
 * Unit tests for the session row's title/repo text helpers.
 *
 * These are the two places a row can leak noise at the reader: the harness
 * envelope wrapped around a relayed prompt, and a machine-local absolute
 * path standing in for a repo name.
 */

import { describe, expect, it } from "vitest";

import { sessionRepoLabel, stripHarnessPrefix } from "../session-title";

describe("stripHarnessPrefix", () => {
  it("strips a single harness frame", () => {
    const { title, harness } = stripHarnessPrefix(
      "[Workflow harness — user request] can you parallelize more?",
    );
    expect(title).toBe("can you parallelize more?");
    expect(harness).toBe(true);
  });

  it("strips two stacked frames", () => {
    const { title, harness } = stripHarnessPrefix(
      "[Workflow harness — user request] [relay] fix the failing test",
    );
    expect(title).toBe("fix the failing test");
    expect(harness).toBe(true);
  });

  it("stops after two frames", () => {
    // A third bracket is left in place: beyond two the brackets are more
    // likely to be the prompt's own content than another envelope.
    const { title } = stripHarnessPrefix("[a] [b] [c] body");
    expect(title).toBe("[c] body");
  });

  it("leaves an unframed prompt untouched", () => {
    const { title, harness } = stripHarnessPrefix("Refactor the session repo");
    expect(title).toBe("Refactor the session repo");
    expect(harness).toBe(false);
  });

  it("keeps the original text when the prompt is only a frame", () => {
    // An empty row title is worse than a noisy one.
    const { title, harness } = stripHarnessPrefix("[Workflow harness]   ");
    expect(title).toBe("[Workflow harness]   ");
    expect(harness).toBe(true);
  });

  it("leaves a bracketed run longer than 120 chars alone", () => {
    const long = `[${"x".repeat(130)}] body`;
    const { title, harness } = stripHarnessPrefix(long);
    expect(title).toBe(long);
    expect(harness).toBe(false);
  });

  it("returns an empty title for null/undefined previews", () => {
    expect(stripHarnessPrefix(null)).toEqual({ title: "", harness: false });
    expect(stripHarnessPrefix(undefined)).toEqual({ title: "", harness: false });
  });
});

describe("sessionRepoLabel", () => {
  const base = {
    repo_matched: false,
    repo_full_name: null,
    repo_owner: null,
    repo_name: null,
    branch: null,
    cwd: null,
  };

  it("prefers the canonical full name when matched", () => {
    expect(
      sessionRepoLabel({
        ...base,
        repo_matched: true,
        repo_full_name: "abhirupghosh/neura",
        repo_owner: "legacy-owner",
        repo_name: "legacy-name",
      }),
    ).toBe("abhirupghosh/neura");
  });

  it("appends the branch to the canonical name", () => {
    expect(
      sessionRepoLabel({
        ...base,
        repo_matched: true,
        repo_full_name: "abhirupghosh/neura",
        branch: "feat/transcripts-ia",
      }),
    ).toBe("abhirupghosh/neura#feat/transcripts-ia");
  });

  it("ignores an unmatched full name and falls to the cwd-derived pair", () => {
    expect(
      sessionRepoLabel({
        ...base,
        repo_full_name: "abhirupghosh/neura",
        repo_owner: "acme",
        repo_name: "widget",
        branch: "main",
      }),
    ).toBe("acme/widget#main");
  });

  it("names the derived repo when only the owner is missing", () => {
    // Ingest fills `repo_owner` only from a git remote, so this is the
    // shape most catch-up batches arrive in. Falling through to the cwd
    // basename here named the *worktree branch directory* as if it were
    // the repository, and dropped the branch suffix with it.
    expect(
      sessionRepoLabel({
        ...base,
        repo_name: "neura",
        branch: "feat/transcripts-ia",
        cwd: "/home/dev/code/neura/.worktrees/feat-transcripts-ia",
      }),
    ).toBe("neura#feat/transcripts-ia");
  });

  it("renders a row that carries no repo_matched key at all", () => {
    // Built without the canonical-match keys rather than with them false:
    // that is the shape a `view=summary` payload had before the backend
    // started enriching it, and the label must not claim "Not linked".
    expect(
      sessionRepoLabel({
        repo_owner: null,
        repo_name: "agent-skills",
        branch: null,
        cwd: "/home/dev/code/agent-skills",
      } as Parameters<typeof sessionRepoLabel>[0]),
    ).toBe("agent-skills");
  });

  it("degrades a bare cwd to its basename, never the absolute path", () => {
    const label = sessionRepoLabel({ ...base, cwd: "/home/dev/scratch" });
    expect(label).toBe("Not linked · scratch");
    expect(label).not.toContain("/home/dev");
  });

  it("tolerates a trailing slash on the cwd", () => {
    expect(sessionRepoLabel({ ...base, cwd: "/home/dev/scratch/" })).toBe(
      "Not linked · scratch",
    );
  });

  it("does not append a branch to the basename fallback", () => {
    expect(sessionRepoLabel({ ...base, cwd: "/home/dev/scratch", branch: "main" })).toBe(
      "Not linked · scratch",
    );
  });

  it("falls back when every repo source is null", () => {
    expect(sessionRepoLabel(base)).toBe("No repo context");
    // Filesystem root has no basename to show.
    expect(sessionRepoLabel({ ...base, cwd: "/" })).toBe("No repo context");
  });
});
