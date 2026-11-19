import { describe, expect, it } from "vitest";

import type { ReviewInboxItem, ReviewPanelResponse } from "@/lib/api/reviews";
import {
  deriveVerdict,
  severityBreakdown,
  verdictInputFromInbox,
  verdictInputFromPanel,
  type VerdictInput,
} from "../verdict";

function input(over: Partial<VerdictInput> = {}): VerdictInput {
  return {
    runStatus: "completed",
    jobActive: false,
    score: 5,
    openCounts: { P0: 0, P1: 0, P2: 0, P3: 0 },
    openTotal: 0,
    blockingCount: 0,
    reviewCount: 1,
    ...over,
  };
}

describe("deriveVerdict", () => {
  it("blocks on an open blocking finding and explains it in one line", () => {
    const v = deriveVerdict(
      input({
        score: 3,
        openCounts: { P0: 0, P1: 6, P2: 1, P3: 0 },
        openTotal: 7,
        blockingCount: 6,
        reviewCount: 5,
      })
    );
    expect(v.kind).toBe("blocked");
    expect(v.label).toBe("Blocked");
    expect(v.short).toBe("Issues to fix");
    expect(v.reason).toBe("confidence 3/5 · 7 open issues (P1 ×6, P2 ×1) · reviewed 5 times");
  });

  it("blocks on a low score with no blocking finding", () => {
    const v = deriveVerdict(input({ score: 3, openTotal: 1, openCounts: { P0: 0, P1: 0, P2: 0, P3: 1 } }));
    expect(v.kind).toBe("blocked");
    expect(v.short).toBe("Low confidence");
  });

  it("is ready at a high score with only non-blocking findings", () => {
    const v = deriveVerdict(input({ score: 4, openTotal: 2, openCounts: { P0: 0, P1: 0, P2: 2, P3: 0 } }));
    expect(v.kind).toBe("ready");
    expect(v.label).toBe("Ready to merge");
  });

  it("is never Ready without a score, even with nothing open", () => {
    const v = deriveVerdict(input({ score: null, reviewCount: 2 }));
    expect(v).toMatchObject({
      kind: "blocked",
      short: "No confidence score",
      reason: "0 open issues · reviewed 2 times",
    });
  });

  it("is reviewing while a run is queued or a job is live, whatever the findings", () => {
    expect(deriveVerdict(input({ runStatus: "queued", blockingCount: 3, openTotal: 3 })).kind).toBe(
      "reviewing"
    );
    expect(deriveVerdict(input({ jobActive: true })).kind).toBe("reviewing");
  });

  it("is not reviewed when nothing ever finished", () => {
    const v = deriveVerdict(
      input({ runStatus: "cancelled", runStatusReason: "draft", reviewCount: 0, score: null })
    );
    expect(v).toMatchObject({ kind: "unreviewed", label: "Not reviewed", reason: "draft" });
  });

  it("keeps earlier findings standing when the latest run failed", () => {
    const v = deriveVerdict(
      input({ runStatus: "failed", reviewCount: 1, blockingCount: 1, openTotal: 1 })
    );
    expect(v.kind).toBe("blocked");
  });

  it("is not Ready when the latest run failed, even after earlier clean reviews", () => {
    const v = deriveVerdict(
      input({ runStatus: "failed", runStatusReason: "runner crashed", reviewCount: 2, score: 5 })
    );
    expect(v).toMatchObject({ kind: "unreviewed", label: "Review failed", short: "Review failed" });
    expect(v.reason).toBe("runner crashed · confidence 5/5 · 0 open issues · reviewed 2 times");
    expect(deriveVerdict(input({ runStatus: "cancelled", reviewCount: 1 })).kind).toBe("unreviewed");
  });

  it("is Stale when the PR head moved past the reviewed commit, whatever the findings", () => {
    const moved = { runHeadSha: "a".repeat(40), prHeadSha: "B".repeat(40) };
    const v = deriveVerdict(input({ ...moved, score: 5 }));
    expect(v).toMatchObject({ kind: "stale", label: "Stale", short: "Stale review" });
    expect(v.reason).toBe(
      "head moved past the reviewed aaaaaaa to BBBBBBB · confidence 5/5 · 0 open issues · reviewed 1 time"
    );
    expect(deriveVerdict(input({ ...moved, blockingCount: 2, openTotal: 2 })).kind).toBe("stale");
    // A review already running on the new head shows Reviewing instead.
    expect(deriveVerdict(input({ ...moved, jobActive: true })).kind).toBe("reviewing");
  });

  it("is Ready only on the current head (same SHA, any case, or head unknown)", () => {
    expect(deriveVerdict(input({ runHeadSha: "a".repeat(40), prHeadSha: "A".repeat(40) })).kind).toBe(
      "ready"
    );
    expect(deriveVerdict(input({ runHeadSha: "a".repeat(40), prHeadSha: null })).kind).toBe("ready");
  });

  it("notes a partial (degraded) review", () => {
    expect(deriveVerdict(input({ runStatus: "degraded" })).reason).toContain("partial review");
  });
});

describe("verdict inputs", () => {
  it("reads inbox counts", () => {
    const item = {
      run_status: "completed",
      run_status_reason: null,
      job_active: false,
      score: 2,
      open_counts: { P0: 1, P1: 0, P2: 0, P3: 0 },
      open_total: 1,
      blocking_count: 1,
      review_count: 3,
    } as unknown as ReviewInboxItem;
    expect(verdictInputFromInbox(item)).toMatchObject({ score: 2, blockingCount: 1, reviewCount: 3 });
  });

  it("counts unresolved panel findings and live review jobs", () => {
    const f = (id: string, severity: string, status: string, blocking: boolean) => ({
      id,
      severity,
      status,
      blocking,
    });
    const panel = {
      run: { status: "completed", status_reason: null, score: 4 },
      findings: [
        f("a", "P1", "open", true),
        f("b", "P2", "disputed", false),
        f("c", "P0", "fixed", true),
      ],
      jobs: [{ kind: "reply", status: "running" }],
      review_count: 2,
    } as unknown as ReviewPanelResponse;
    const inp = verdictInputFromPanel(panel);
    expect(inp).toMatchObject({ openTotal: 2, blockingCount: 1, jobActive: false, reviewCount: 2 });
    expect(inp.openCounts).toEqual({ P0: 0, P1: 1, P2: 1, P3: 0 });
    const live = { ...panel, jobs: [{ kind: "review", status: "pending" }] } as unknown as ReviewPanelResponse;
    expect(verdictInputFromPanel(live).jobActive).toBe(true);
  });

  it("formats the severity breakdown most severe first", () => {
    expect(severityBreakdown({ P0: 0, P1: 2, P2: 0, P3: 1 })).toBe("P1 ×2, P3 ×1");
  });
});
