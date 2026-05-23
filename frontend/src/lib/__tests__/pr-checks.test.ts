import { describe, it, expect } from "vitest";

import {
  computeOverallStatus,
  formatCheckDuration,
  groupChecksByApp,
} from "../pr-checks";
import type { PRCheckRun } from "../api/pr-diff";

function makeRun(overrides: Partial<PRCheckRun> = {}): PRCheckRun {
  return {
    id: 1,
    name: "lint",
    status: "completed",
    conclusion: "success",
    started_at: "2026-05-14T04:24:29Z",
    completed_at: "2026-05-14T04:25:29Z",
    html_url: "https://github.com/o/r/actions/runs/1",
    details_url: "https://github.com/o/r/actions/runs/1",
    head_sha: "abc",
    app: { name: "GitHub Actions", slug: "github-actions" },
    output: {
      title: null,
      summary: null,
      text: null,
      annotations_count: 0,
      annotations_url: null,
    },
    ...overrides,
  };
}

describe("computeOverallStatus", () => {
  it("returns no_checks for an empty list", () => {
    expect(computeOverallStatus([])).toBe("no_checks");
  });

  it("returns passing when all checks succeeded", () => {
    expect(
      computeOverallStatus([
        makeRun({ id: 1 }),
        makeRun({ id: 2 }),
        makeRun({ id: 3 }),
      ])
    ).toBe("passing");
  });

  it("returns failing when any check failed", () => {
    expect(
      computeOverallStatus([
        makeRun({ id: 1 }),
        makeRun({ id: 2, conclusion: "failure" }),
        makeRun({ id: 3 }),
      ])
    ).toBe("failing");
  });

  it("treats timed_out / cancelled / action_required as failing", () => {
    expect(
      computeOverallStatus([makeRun({ conclusion: "timed_out" })])
    ).toBe("failing");
    expect(
      computeOverallStatus([makeRun({ conclusion: "cancelled" })])
    ).toBe("failing");
    expect(
      computeOverallStatus([makeRun({ conclusion: "action_required" })])
    ).toBe("failing");
  });

  it("returns pending when any check is still running, even if another already failed", () => {
    // Pending takes precedence over failure so the user sees that work
    // is still in flight before judging the overall verdict.
    expect(
      computeOverallStatus([
        makeRun({ id: 1, status: "in_progress", conclusion: null }),
        makeRun({ id: 2 }),
      ])
    ).toBe("pending");
    expect(
      computeOverallStatus([
        makeRun({ id: 1, status: "queued", conclusion: null }),
        makeRun({ id: 2, conclusion: "failure" }),
      ])
    ).toBe("pending");
  });

  it("returns neutral when every check finished with neutral/skipped/null", () => {
    expect(
      computeOverallStatus([
        makeRun({ id: 1, conclusion: "neutral" }),
        makeRun({ id: 2, conclusion: "skipped" }),
        makeRun({ id: 3, conclusion: null }),
      ])
    ).toBe("neutral");
  });

  it("returns passing when mix of neutral + success completes", () => {
    expect(
      computeOverallStatus([
        makeRun({ id: 1, conclusion: "neutral" }),
        makeRun({ id: 2, conclusion: "success" }),
      ])
    ).toBe("passing");
  });
});

describe("groupChecksByApp", () => {
  it("groups three runs across two apps and reports correct counts", () => {
    const runs = [
      makeRun({
        id: 1,
        name: "lint",
        app: { name: "GitHub Actions", slug: "github-actions" },
        conclusion: "success",
      }),
      makeRun({
        id: 2,
        name: "test",
        app: { name: "GitHub Actions", slug: "github-actions" },
        conclusion: "failure",
      }),
      makeRun({
        id: 3,
        name: "greptile",
        app: { name: "Greptile", slug: "greptile" },
        conclusion: "success",
      }),
    ];
    const groups = groupChecksByApp(runs);

    // Failing GitHub Actions group should sort before the passing Greptile group.
    expect(groups).toHaveLength(2);
    expect(groups[0].appSlug).toBe("github-actions");
    expect(groups[0].summary.total).toBe(2);
    expect(groups[0].summary.success).toBe(1);
    expect(groups[0].summary.failure).toBe(1);
    expect(groups[0].worstConclusion).toBe("failure");

    expect(groups[1].appSlug).toBe("greptile");
    expect(groups[1].summary.total).toBe(1);
    expect(groups[1].summary.success).toBe(1);
    expect(groups[1].worstConclusion).toBe("success");
  });

  it("falls back through app.name then 'unknown' when app metadata is missing", () => {
    const runs = [
      makeRun({ id: 1, app: null }),
      makeRun({ id: 2, app: { name: "Bare app", slug: "" } }),
    ];
    const groups = groupChecksByApp(runs);
    expect(groups.map((g) => g.appSlug).sort()).toEqual(["Bare app", "unknown"]);
  });

  it("counts in_progress runs into summary.pending without inflating success", () => {
    const runs = [
      makeRun({ id: 1, status: "in_progress", conclusion: null }),
      makeRun({ id: 2, conclusion: "success" }),
    ];
    const [group] = groupChecksByApp(runs);
    expect(group.summary.pending).toBe(1);
    expect(group.summary.success).toBe(1);
    expect(group.summary.total).toBe(2);
  });

  it("orders groups by worst conclusion: failing > pending > passing", () => {
    const runs = [
      makeRun({
        id: 1,
        app: { name: "App C", slug: "c" },
        conclusion: "success",
      }),
      makeRun({
        id: 2,
        app: { name: "App B", slug: "b" },
        status: "in_progress",
        conclusion: null,
      }),
      makeRun({
        id: 3,
        app: { name: "App A", slug: "a" },
        conclusion: "failure",
      }),
    ];
    const order = groupChecksByApp(runs).map((g) => g.appSlug);
    expect(order).toEqual(["a", "b", "c"]);
  });
});

describe("formatCheckDuration", () => {
  it("returns null when either timestamp is missing", () => {
    expect(formatCheckDuration(null, "2026-05-14T04:25:29Z")).toBeNull();
    expect(formatCheckDuration("2026-05-14T04:24:29Z", null)).toBeNull();
    expect(formatCheckDuration(null, null)).toBeNull();
  });

  it("returns null when timestamps are unparseable or negative", () => {
    expect(formatCheckDuration("not-a-date", "2026-05-14T04:25:29Z")).toBeNull();
    expect(
      formatCheckDuration("2026-05-14T04:25:29Z", "2026-05-14T04:24:29Z")
    ).toBeNull();
  });

  it('formats sub-minute durations as "Ns"', () => {
    expect(
      formatCheckDuration("2026-05-14T04:24:29Z", "2026-05-14T04:25:16Z")
    ).toBe("47s");
  });

  it('formats sub-hour durations as "Nm Ms"', () => {
    expect(
      formatCheckDuration("2026-05-14T04:24:29Z", "2026-05-14T04:27:16Z")
    ).toBe("2m 47s");
  });

  it('drops the seconds when the remainder is zero', () => {
    expect(
      formatCheckDuration("2026-05-14T04:24:00Z", "2026-05-14T04:27:00Z")
    ).toBe("3m");
  });

  it('formats hour-plus durations as "Nh Mm"', () => {
    expect(
      formatCheckDuration("2026-05-14T04:00:00Z", "2026-05-14T05:05:30Z")
    ).toBe("1h 5m");
  });
});
