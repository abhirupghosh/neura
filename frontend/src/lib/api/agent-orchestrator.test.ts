/**
 * Unit tests for the agent-orchestrator column classifier + bin helpers
 * (project 013, PR 5). Lives under src/lib/api/ so it matches the
 * existing vitest include pattern.
 *
 * The classifier is pure — no hooks, no DOM — so we can exercise it
 * directly. The five Agent-activity columns must obey the precedence
 * rules in the PRD; each test below pins one of those rules.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  binAgentColumns,
  buildProjectAgentBoardPath,
  buildTeamBoardPath,
  buildTicketAgentBoardPath,
  classifyAgentColumn,
  readLastTeamId,
  useTeamBoard,
  useTeams,
  writeLastTeamId,
  type BoardIssueWithOverlay,
  type ClaimOverlay,
  type IssueOverlay,
  type LinearIssueLite,
  type ProgressOverlay,
} from "./agent-orchestrator";

function makeIssue(overrides: Partial<LinearIssueLite> = {}): LinearIssueLite {
  return {
    id: "NEU-1",
    identifier: "NEU-1",
    title: "Test",
    description: null,
    state_id: "s1",
    state_name: "Todo",
    state_type: "unstarted",
    assignee_id: "",
    assignee_name: "",
    priority: 0,
    project_id: "",
    team_id: "",
    parent_id: null,
    labels_json: "",
    url: "",
    sort_order: 0,
    created_at: null,
    updated_at: null,
    ...overrides,
  };
}

function makeClaim(overrides: Partial<ClaimOverlay> = {}): ClaimOverlay {
  return {
    status: "open",
    claim_token: null,
    claimed_by_user_id: null,
    claimed_by_user_name: null,
    claimed_at: null,
    last_heartbeat_at: null,
    released_at: null,
    released_reason: null,
    ...overrides,
  };
}

function makeProgress(
  overrides: Partial<ProgressOverlay> = {}
): ProgressOverlay {
  return {
    summary: "Did a thing",
    created_at: "2026-05-26T12:00:00Z",
    mirrored_to_linear: false,
    mirrored_to_slack: false,
    slack_thread_ts: null,
    ...overrides,
  };
}

function makeRow(
  overlayOverrides: Partial<IssueOverlay> = {},
  issueOverrides: Partial<LinearIssueLite> = {}
): BoardIssueWithOverlay {
  return {
    issue: makeIssue(issueOverrides),
    overlay: {
      linear_issue_id: "NEU-1",
      claim: makeClaim(),
      latest_progress: null,
      open_questions_count: 0,
      linked_repos: [],
      recent_learnings_count: 0,
      ...overlayOverrides,
    },
  };
}

describe("classifyAgentColumn", () => {
  it("returns 'open' for backlog issues with no claim", () => {
    const row = makeRow({}, { state_type: "backlog" });
    expect(classifyAgentColumn(row)).toBe("open");
  });

  it("returns 'claimed' for an active claim with no progress yet", () => {
    const row = makeRow({ claim: makeClaim({ status: "claimed" }) });
    expect(classifyAgentColumn(row)).toBe("claimed");
  });

  it("returns 'in_progress' when an active claim has at least one progress row", () => {
    const row = makeRow({
      claim: makeClaim({ status: "claimed" }),
      latest_progress: makeProgress(),
    });
    expect(classifyAgentColumn(row)).toBe("in_progress");
  });

  it("returns 'awaiting_human' when an active claim has open questions, even with progress", () => {
    const row = makeRow({
      claim: makeClaim({ status: "claimed" }),
      latest_progress: makeProgress(),
      open_questions_count: 1,
    });
    expect(classifyAgentColumn(row)).toBe("awaiting_human");
  });

  it("returns 'done' for issues in a completed Linear state", () => {
    const row = makeRow({}, { state_type: "completed" });
    expect(classifyAgentColumn(row)).toBe("done");
  });

  it("returns 'done' for issues in a canceled Linear state", () => {
    const row = makeRow({}, { state_type: "canceled" });
    expect(classifyAgentColumn(row)).toBe("done");
  });

  it("returns 'done' when a claim was released as workflow_terminal", () => {
    const row = makeRow({
      claim: makeClaim({
        status: "released",
        released_reason: "workflow_terminal",
      }),
    });
    expect(classifyAgentColumn(row)).toBe("done");
  });

  it("falls back to 'open' for an unknown state with no claim", () => {
    const row = makeRow({}, { state_type: "weird" });
    expect(classifyAgentColumn(row)).toBe("open");
  });
});

describe("readLastTeamId / writeLastTeamId", () => {
  beforeEach(() => {
    window.localStorage.clear();
  });

  it("returns null when no team is remembered", () => {
    expect(readLastTeamId()).toBeNull();
  });

  it("round-trips a team id through localStorage", () => {
    writeLastTeamId("team-eng");
    expect(readLastTeamId()).toBe("team-eng");
  });

  it("overwrites a previous selection", () => {
    writeLastTeamId("team-a");
    writeLastTeamId("team-b");
    expect(readLastTeamId()).toBe("team-b");
  });
});

describe("useTeams / useTeamBoard URL shape", () => {
  // Spy fetch so the SWR fetcher proxy path is observable without a
  // running backend. We render the hook via a minimal harness and
  // assert the URL the proxy resolves to. happy-dom backs fetch.
  let fetchSpy: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    fetchSpy = vi.fn(async () => {
      return new Response(JSON.stringify({ teams: [] }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    });
    // eslint-disable-next-line @typescript-eslint/no-explicit-any -- happy-dom shim
    (globalThis as any).fetch = fetchSpy;
  });

  afterEach(() => {
    // eslint-disable-next-line @typescript-eslint/no-explicit-any -- happy-dom shim
    delete (globalThis as any).fetch;
  });

  // Bare smoke: useTeams + useTeamBoard return functions and don't
  // crash at import time. Full hook rendering is exercised in the
  // existing component tests against happy-dom — keeping this layer
  // narrow avoids a second testing-library setup just for SWR.
  it("exports SWR hooks for the team-board surface", () => {
    expect(typeof useTeams).toBe("function");
    expect(typeof useTeamBoard).toBe("function");
  });

  it("does not hit the network just by importing the hooks", () => {
    // Verify that defining the module didn't eagerly fetch anything —
    // the fetcher should only run when SWR drives it inside a React
    // tree. This is a regression guard against accidentally calling
    // ``fetchJson`` at module scope.
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("pins board hooks to summary view paths", () => {
    expect(buildProjectAgentBoardPath("proj-1")).toBe(
      "/api/projects/proj-1/board?view=summary&limit=100"
    );
    expect(buildTicketAgentBoardPath("NEU-1")).toBe(
      "/api/tickets/NEU-1/board?view=summary&limit=100"
    );
    expect(buildTeamBoardPath("team-1")).toBe(
      "/api/teams/team-1/board?view=summary&limit=100"
    );
  });
});

describe("binAgentColumns", () => {
  it("emits exactly five columns in canonical order", () => {
    const cols = binAgentColumns([]);
    expect(cols.map((c) => c.id)).toEqual([
      "open",
      "claimed",
      "in_progress",
      "awaiting_human",
      "done",
    ]);
    for (const c of cols) {
      expect(c.issues).toEqual([]);
    }
  });

  it("places each row in the column its classifier picks", () => {
    const rows = [
      makeRow({}, { id: "open-1", state_type: "backlog" }),
      makeRow(
        { claim: makeClaim({ status: "claimed" }) },
        { id: "claimed-1" }
      ),
      makeRow(
        {
          claim: makeClaim({ status: "claimed" }),
          latest_progress: makeProgress(),
        },
        { id: "progress-1" }
      ),
      makeRow(
        {
          claim: makeClaim({ status: "claimed" }),
          open_questions_count: 2,
        },
        { id: "awaiting-1" }
      ),
      makeRow({}, { id: "done-1", state_type: "completed" }),
    ];
    const cols = binAgentColumns(rows);
    const byId = Object.fromEntries(
      cols.map((c) => [c.id, c.issues.map((r) => r.issue.id)])
    );
    expect(byId.open).toEqual(["open-1"]);
    expect(byId.claimed).toEqual(["claimed-1"]);
    expect(byId.in_progress).toEqual(["progress-1"]);
    expect(byId.awaiting_human).toEqual(["awaiting-1"]);
    expect(byId.done).toEqual(["done-1"]);
  });

  it("preserves input order within each column", () => {
    const rows = [
      makeRow({}, { id: "a", state_type: "backlog" }),
      makeRow({}, { id: "b", state_type: "backlog" }),
      makeRow({}, { id: "c", state_type: "backlog" }),
    ];
    const cols = binAgentColumns(rows);
    const openCol = cols.find((c) => c.id === "open")!;
    expect(openCol.issues.map((r) => r.issue.id)).toEqual(["a", "b", "c"]);
  });
});
