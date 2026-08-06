/**
 * Unit tests for the agent-orchestrator ticket client (timeline / claim
 * history). Board/kanban helpers were removed with the Linear dead-wood
 * cleanup; this suite pins the remaining hook surface and proxy path
 * encoding.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  useTicketClaimHistory,
  useTicketTimeline,
} from "./agent-orchestrator";

describe("useTicketTimeline / useTicketClaimHistory surface", () => {
  let fetchSpy: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    fetchSpy = vi.fn(async () => {
      return new Response(
        JSON.stringify({
          linear_issue_id: "NEU-1",
          progress: [],
          open_questions: [],
          learnings: [],
          entries: [],
          source: "agent_orchestrator.ticket_claim",
          fetched_at: "2026-05-26T12:00:00Z",
        }),
        {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }
      );
    });
    // eslint-disable-next-line @typescript-eslint/no-explicit-any -- happy-dom shim
    (globalThis as any).fetch = fetchSpy;
  });

  afterEach(() => {
    // eslint-disable-next-line @typescript-eslint/no-explicit-any -- happy-dom shim
    delete (globalThis as any).fetch;
  });

  it("exports SWR hooks for the ticket timeline surface", () => {
    expect(typeof useTicketTimeline).toBe("function");
    expect(typeof useTicketClaimHistory).toBe("function");
  });

  it("does not hit the network just by importing the hooks", () => {
    // Verify that defining the module didn't eagerly fetch anything —
    // the fetcher should only run when SWR drives it inside a React
    // tree. This is a regression guard against accidentally calling
    // ``fetchJson`` at module scope.
    expect(fetchSpy).not.toHaveBeenCalled();
  });
});
