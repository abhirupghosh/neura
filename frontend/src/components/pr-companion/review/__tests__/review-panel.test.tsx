/**
 * neura-review panel: pure helpers plus a react-dom render into happy-dom
 * (the repo does not ship @testing-library/react).
 */
import React, { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import type { ReviewPanelResponse } from "@/lib/api/reviews";
import { fetchReviewPanel, reviewPanelPath } from "@/lib/api/reviews";

import {
  countOpen,
  formatUsage,
  BACKFILL_REFRESH_MS,
  hasActiveWork,
  lineRange,
  LIVE_REFRESH_MS,
  MAX_BACKFILL_POLLS,
  panelRefreshMs,
  statusTone,
} from "../review-format";
import { ReviewPanelView } from "../review-panel";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const FIX = "b".repeat(40);

const PANEL: ReviewPanelResponse = {
  repo: "abhirupghosh/neura-review-e2e",
  pr_number: 7,
  run: {
    id: "run-1",
    status: "completed",
    status_reason: null,
    head_sha: "a".repeat(40),
    base_sha: "c".repeat(40),
    score: 4,
    runner: "claude",
    model: "opus",
    mode: "full",
    trigger: "opened",
    summary_md: "Two findings.",
    findings_count: 2,
    files_total: 3,
    files_reviewed: 3,
    usage: { tokens_in: 1200, tokens_out: 300, turns: 9 },
    created_at: "2026-10-31T10:00:00Z",
    posted_at: null,
  },
  findings: [
    {
      id: "f1",
      fingerprint: "0123456789abcdef",
      severity: "P1",
      category: "logic",
      title: "Null deref in parse",
      status: "open",
      status_source: "review_run",
      status_reason: null,
      blocking: true,
      path: "pkg/core.py",
      start_line: 10,
      end_line: 12,
      github_comment_url: "https://github.com/x/y/pull/7#discussion_r555",
      resolved_by_bot_sha: null,
      disputed_by_human: false,
      explanation_md: "<img src=x onerror=alert(1)> **because**",
      explanation_is_fallback: false,
      events: [
        { seq: 0, event: "created", actor: null, payload: {}, created_at: "2026-10-31T10:00:00Z" },
        { seq: 1, event: "explanation", actor: "neura[bot]", payload: {}, created_at: null },
      ],
    },
    {
      id: "f2",
      fingerprint: "fedcba9876543210",
      severity: "P2",
      category: null,
      title: "Off by one",
      status: "fixed",
      status_source: "verifier_recheck",
      status_reason: null,
      blocking: false,
      path: "pkg/util.py",
      start_line: 3,
      end_line: 3,
      github_comment_url: null,
      resolved_by_bot_sha: FIX,
      disputed_by_human: false,
      explanation_md: "Body text",
      explanation_is_fallback: true,
      events: [{ seq: 0, event: "fixed", actor: null, payload: { fixed_sha: FIX }, created_at: null }],
    },
  ],
  jobs: [
    { id: "j1", kind: "review", status: "succeeded", reason: null, head_sha: "a".repeat(40), created_at: "2026-10-31T10:00:00Z", updated_at: null },
  ],
};

describe("review-format", () => {
  it("counts open and disputed findings as open", () => {
    expect(countOpen(PANEL.findings)).toBe(1);
  });
  it("detects active work from jobs or the run", () => {
    expect(hasActiveWork(PANEL.jobs, "completed")).toBe(false);
    expect(hasActiveWork([{ ...PANEL.jobs[0], status: "running" }], "completed")).toBe(true);
    expect(hasActiveWork([], "queued")).toBe(true);
  });
  it("polls live while work runs and briefly while PR metadata is backfilled", () => {
    const polls = { current: 0 };
    expect(panelRefreshMs(undefined, polls)).toBe(0);
    expect(panelRefreshMs({ ...PANEL, jobs: [{ ...PANEL.jobs[0], status: "running" }] }, polls)).toBe(
      LIVE_REFRESH_MS
    );
    const pending = { ...PANEL, pr: null };
    for (let i = 0; i < MAX_BACKFILL_POLLS; i++) {
      expect(panelRefreshMs(pending, polls)).toBe(BACKFILL_REFRESH_MS);
    }
    // An unfetchable PR stops polling after a few tries.
    expect(panelRefreshMs(pending, polls)).toBe(0);
    const pr = {
      title: "t",
      body: null,
      author: null,
      head_branch: null,
      base_branch: null,
      state: "open" as const,
      draft: false,
      additions: null,
      deletions: null,
      url: null,
      updated_at: null,
    };
    expect(panelRefreshMs({ ...PANEL, pr }, polls)).toBe(0);
    expect(polls.current).toBe(0);
    // Nothing reviewed yet: nothing to backfill.
    expect(panelRefreshMs({ ...PANEL, run: null, findings: [], pr: null }, polls)).toBe(0);
  });
  it("formats usage and ranges", () => {
    expect(formatUsage({ tokens_in: 1200, tokens_out: 300, turns: 9 })).toBe(
      "1,200 in / 300 out tokens, 9 turns"
    );
    expect(formatUsage(null)).toBeNull();
    expect(lineRange(3, 3)).toBe("L3");
    expect(lineRange(3, 5)).toBe("L3-L5");
  });
  it("tones statuses", () => {
    expect(statusTone("open")).toBe("error");
    expect(statusTone("fixed")).toBe("success");
    expect(statusTone("disputed")).toBe("warning");
  });
});

describe("fetchReviewPanel", () => {
  afterEach(() => vi.unstubAllGlobals());
  it("calls the proxy path with encoded segments", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify(PANEL), { status: 200 })
    );
    vi.stubGlobal("fetch", fetchMock);
    const out = await fetchReviewPanel("abhirupghosh", "a.b", 7);
    expect(out.run?.score).toBe(4);
    expect(fetchMock.mock.calls[0][0]).toBe("/api/proxy/reviews/panel/abhirupghosh/a.b/7");
    expect(reviewPanelPath("a b", "c", 1)).toBe("/api/proxy/reviews/panel/a%20b/c/1");
  });
  it("throws on a non-2xx", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("nope", { status: 403 })));
    await expect(fetchReviewPanel("o", "r", 1)).rejects.toThrow("nope");
  });
});

describe("ReviewPanelView", () => {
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

  it("renders run, findings, explanation, events and jobs", () => {
    act(() => root.render(<ReviewPanelView data={PANEL} />));
    const text = container.textContent ?? "";
    expect(text).toContain("neura-review");
    expect(text).toContain("Score 4/5");
    expect(text).toContain("1 open of 2");
    expect(text).toContain("1,200 in / 300 out tokens");
    const f1 = container.querySelector('[data-testid="review-finding-0123456789abcdef"]')!;
    expect(f1.textContent).toContain("Null deref in parse");
    expect(f1.querySelector("a")?.getAttribute("href")).toBe(
      "https://github.com/x/y/pull/7#discussion_r555"
    );
    // explanation is plain text, never parsed as HTML
    const expl = f1.querySelector('[data-testid="review-finding-explanation"]')!;
    expect(expl.querySelector("img")).toBeNull();
    expect(expl.textContent).toContain("<img src=x onerror=alert(1)>");
    expect(f1.querySelector('[data-event="explanation"]')?.textContent).toContain("Explained");
    const f2 = container.querySelector('[data-testid="review-finding-fedcba9876543210"]')!;
    expect(f2.textContent).toContain("Fixed in bbbbbbb");
    expect(f2.textContent).toContain("status via verifier re-check");
    expect(f2.textContent).toContain("Finding detail");
    expect(container.querySelector('[data-testid="review-jobs"]')?.textContent).toContain("review");
  });

  it("renders nothing for a PR never reviewed", () => {
    act(() =>
      root.render(
        <ReviewPanelView data={{ repo: "o/r", pr_number: 1, run: null, findings: [], jobs: [] }} />
      )
    );
    expect(container.innerHTML).toBe("");
  });
});
