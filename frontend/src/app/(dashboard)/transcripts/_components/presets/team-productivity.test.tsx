/**
 * Team-productivity scope-honesty tests.
 *
 * The preset's copy asserted team scope ("across the team", "per
 * user-day") on rows the backend had already narrowed to the caller.
 * The wording and the requested `scope` are both now driven by the
 * server-side capability probe, so these tests pin both halves: what
 * it says, and what it asks for.
 *
 * Mounting follows `_components/composer.test.tsx` (createRoot + act
 * under happy-dom).
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import { presetTemplates, type ComposerState } from "@/lib/composer";
import type { BatchAggQuery, BatchAggResponse } from "@/lib/api/telemetry-agg";

const mocks = vi.hoisted(() => ({
  canReadOrg: false,
  batchData: undefined as BatchAggResponse | undefined,
  captured: [] as BatchAggQuery[],
}));

vi.mock("@/lib/api/telemetry-agg", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@/lib/api/telemetry-agg")>();
  return {
    ...actual,
    useCanReadOrg: () => mocks.canReadOrg,
    useTelemetryAggBatch: (queries: BatchAggQuery[]) => {
      mocks.captured = queries;
      return {
        data: mocks.batchData,
        error: undefined,
        isLoading: false,
        isValidating: false,
        mutate: async () => undefined,
      };
    },
  };
});

// Imported after the mock factory (hoisted by vitest).
import { TeamProductivityPreset } from "./team-productivity";

const USER = "userAAAA-1";
const B1 = "2026-05-28T00:00:00Z";
const B2 = "2026-05-29T00:00:00Z";

const batchData: BatchAggResponse = {
  responses: [
    {
      primitive: "sessions",
      response: {
        rows: [
          { bucket: B1, dimensions: {}, metrics: { sessions: 3, distinct_users: 1 } },
          { bucket: B2, dimensions: {}, metrics: { sessions: 5, distinct_users: 1 } },
        ],
        bucket: "day",
        from: B1,
        to: B2,
        total_buckets: 2,
        total_dimensions: 1,
      },
      error: null,
    },
    {
      primitive: "tokens",
      response: {
        rows: [
          {
            bucket: B1,
            dimensions: {},
            metrics: {
              input_tokens: 100,
              output_tokens: 50,
              cache_read_tokens: 10,
              cache_create_tokens: 5,
            },
          },
        ],
        bucket: "day",
        from: B1,
        to: B2,
        total_buckets: 1,
        total_dimensions: 1,
      },
      error: null,
    },
    {
      primitive: "parallelism",
      response: {
        rows: [
          {
            user_id: USER,
            day: "2026-05-28",
            peak_concurrent_sessions: 3,
            total_overlap_minutes: 42,
            longest_overlap_minutes: 20,
            sessions_with_overlap: 2,
            sessions_total: 4,
            computed_at: B2,
          },
        ],
      },
      error: null,
    },
  ],
};

const state: ComposerState = presetTemplates["team-productivity"];

let container: HTMLDivElement;
let root: Root;

beforeEach(() => {
  mocks.canReadOrg = false;
  mocks.batchData = batchData;
  mocks.captured = [];
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
});

afterEach(async () => {
  await act(async () => {
    root.unmount();
  });
  container.remove();
});

async function mount(): Promise<string> {
  await act(async () => {
    root.render(<TeamProductivityPreset state={state} />);
  });
  return container.textContent ?? "";
}

describe("TeamProductivityPreset without org read access", () => {
  beforeEach(() => {
    mocks.canReadOrg = false;
  });

  it("says 'you' / 'your' in every section header", async () => {
    const text = await mount();
    expect(text).toContain("Active sessions per day (you)");
    expect(text).toContain("Your peak concurrent sessions per day");
    expect(text).toContain("Input / output / cache split for your sessions");
    // The team claims are gone, not merely softened.
    expect(text).not.toContain("across the team");
    expect(text).not.toContain("per user-day");
  });

  it("sends no scope at all on a self-scoped sub-query", async () => {
    // `self` is the server default, so `scopeParam` leaves it off the
    // wire: a non-admin's batch is byte-identical to the pre-scope
    // contract, which is what keeps the page working against a
    // backend that has not rolled out yet.
    await mount();
    expect(mocks.captured).toHaveLength(3);
    for (const q of mocks.captured) {
      expect(q.params.scope).toBeUndefined();
      expect(q.params.user_id).toBeUndefined();
    }
  });
});

describe("TeamProductivityPreset with org read access", () => {
  beforeEach(() => {
    mocks.canReadOrg = true;
  });

  it("keeps the team wording", async () => {
    const text = await mount();
    expect(text).toContain("Peak concurrent sessions per user-day");
    expect(text).toContain("Input / output / cache split across the team");
    expect(text).not.toContain("(you)");
  });

  it("asks every sub-query for scope=org", async () => {
    await mount();
    expect(mocks.captured).toHaveLength(3);
    for (const q of mocks.captured) {
      expect(q.params.scope).toBe("org");
    }
  });
});

describe("TeamProductivityPreset with a user filter", () => {
  it("forwards the filtered user with scope=user rather than dropping it", async () => {
    // Dropping the predicate would render the caller's own rows under
    // someone else's filter chip; the server decides instead (403 for
    // a non-admin, rendered by the per-slot error UI).
    mocks.canReadOrg = false;
    await act(async () => {
      root.render(
        <TeamProductivityPreset
          state={{ ...state, filters: { user: USER } }}
        />,
      );
    });
    expect(mocks.captured).toHaveLength(3);
    for (const q of mocks.captured) {
      expect(q.params.scope).toBe("user");
      expect(q.params.user_id).toBe(USER);
    }
  });

  it("drops the team wording for an admin who filtered to one engineer", async () => {
    // THE REGRESSION THIS TEST EXISTS TO CATCH. The copy branched on
    // `canReadOrg` — a permission — so an admin with `?user_id=<one
    // engineer>` sent `scope=user` and still read "across the team"
    // over one person's consumption. The wording now follows the
    // scope actually requested.
    mocks.canReadOrg = true;
    await act(async () => {
      root.render(
        <TeamProductivityPreset
          state={{ ...state, filters: { user: USER } }}
        />,
      );
    });
    const text = container.textContent ?? "";
    expect(text).not.toContain("across the team");
    expect(text).not.toContain("Peak concurrent sessions per user-day");
    expect(text).toContain("Input / output / cache split for your sessions");
  });
});

describe("TeamProductivityPreset parallelism panel honesty", () => {
  function withParallelism(patch: Record<string, unknown>): BatchAggResponse {
    return {
      responses: [
        batchData.responses[0],
        batchData.responses[1],
        {
          ...batchData.responses[2],
          response: { ...(batchData.responses[2].response as Record<string, unknown>), ...patch },
        },
      ],
    } as BatchAggResponse;
  }

  it("surfaces a capped parallelism read", async () => {
    // `/parallelism` shipped the row cap without a flag, so the "top
    // parallel days" ranking silently covered only the tail of the
    // window — a dropped day could hold the actual peak.
    mocks.batchData = withParallelism({ truncated: true });
    const text = await mount();
    expect(text).toContain("the oldest days were dropped");
  });

  it("stays quiet on a complete parallelism read", async () => {
    mocks.batchData = withParallelism({ truncated: false });
    const text = await mount();
    expect(text).not.toContain("the oldest days were dropped");
  });

  it("says the repo filter does not reach this panel", async () => {
    // `telemetry_fact_parallelism` is keyed (user_id, day) and has no
    // repo column, so the filter cannot narrow it. The sessions and
    // tokens panels *do* narrow — leaving this one unlabelled is a
    // mixed-scope screen under a single "repo = …" chip.
    await act(async () => {
      root.render(
        <TeamProductivityPreset
          state={{ ...state, filters: { repo: "neura" } }}
        />,
      );
    });
    const text = container.textContent ?? "";
    expect(text).toContain("does not apply to this panel");
    expect(text).toContain("neura");
  });

  it("says nothing about repos when no repo filter is set", async () => {
    const text = await mount();
    expect(text).not.toContain("does not apply to this panel");
  });
});
