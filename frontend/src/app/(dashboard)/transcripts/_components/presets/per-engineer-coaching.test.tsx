/**
 * Per-engineer coaching scope-honesty tests.
 *
 * The preset used to claim org-wide context it never had: the backend
 * scoped every row to the caller, so the "Org P50" ghost was a flat
 * zero and the you-vs-org tool mix compared a response against
 * itself. The claims are now gated on the server-side capability
 * probe (`useCanReadOrg`), so these tests drive that boolean and
 * assert what the preset is willing to say in each case.
 *
 * Mounting follows `_components/composer.test.tsx` (createRoot + act
 * under happy-dom). Interactions aren't driven — the assertions are
 * on rendered copy and on the batch query the preset builds.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import { presetTemplates, type ComposerState } from "@/lib/composer";
import type {
  BatchAggQuery,
  BatchAggResponse,
  SessionsRow,
} from "@/lib/api/telemetry-agg";
import { GHOST_COLOR } from "@/components/charts/chart-shared";

// Controllable stand-ins for the two hooks the preset consumes.
// `captured` records the query list so the slot-shape assertions can
// inspect what would have gone over the wire.
const mocks = vi.hoisted(() => ({
  canReadOrg: false,
  ownUserId: undefined as string | undefined,
  batchData: undefined as BatchAggResponse | undefined,
  captured: [] as BatchAggQuery[],
}));

vi.mock("@/lib/api/telemetry-agg", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@/lib/api/telemetry-agg")>();
  return {
    ...actual,
    useCanReadOrg: () => mocks.canReadOrg,
    useOwnUserId: () => mocks.ownUserId,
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

// Imported after the mock factory (hoisted by vitest) so the preset
// binds to the stubbed hooks.
import { PerEngineerCoachingPreset, computeP50Ghost } from "./per-engineer-coaching";

const FOCUS_USER = "userAAAA-1";
const OTHER_USER = "userBBBB-2";
const B1 = "2026-05-28T00:00:00Z";
const B2 = "2026-05-29T00:00:00Z";

function sessionsSlot(
  rows: Array<{ bucket: string; user: string; sessions: number }>,
  truncated = false,
) {
  return {
    primitive: "sessions" as const,
    response: {
      rows: rows.map((r) => ({
        bucket: r.bucket,
        dimensions: { user_id: r.user },
        metrics: { sessions: r.sessions, distinct_users: 1 },
      })),
      bucket: "day",
      from: B1,
      to: B2,
      total_buckets: 2,
      total_dimensions: rows.length,
      truncated,
    },
    error: null,
  };
}

function toolsSlot(calls: Record<string, number>, truncated = false) {
  return {
    primitive: "tools" as const,
    response: {
      rows: Object.entries(calls).map(([tool, n]) => ({
        bucket: B1,
        dimensions: { tool_name_canonical: tool },
        metrics: { tool_calls: n, tool_errors: 0 },
      })),
      bucket: "day",
      from: B1,
      to: B2,
      total_buckets: 1,
      total_dimensions: Object.keys(calls).length,
      truncated,
    },
    error: null,
  };
}

const state: ComposerState = {
  ...presetTemplates["per-engineer-coaching"],
  filters: { user: FOCUS_USER },
};

let container: HTMLDivElement;
let root: Root;

beforeEach(() => {
  mocks.canReadOrg = false;
  mocks.ownUserId = undefined;
  mocks.batchData = undefined;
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
    root.render(<PerEngineerCoachingPreset state={state} />);
  });
  return container.textContent ?? "";
}

describe("PerEngineerCoachingPreset without org read access", () => {
  beforeEach(() => {
    mocks.canReadOrg = false;
    // Two slots only — the org-tools slot is not requested at all,
    // so the response has no third entry either.
    mocks.batchData = {
      responses: [
        // A non-admin's `scope=self` response carries exactly one user.
        sessionsSlot([
          { bucket: B1, user: FOCUS_USER, sessions: 10 },
          { bucket: B2, user: FOCUS_USER, sessions: 6 },
        ]),
        toolsSlot({ Bash: 8, Edit: 2 }),
      ],
    };
  });

  it("draws no org P50 ghost", async () => {
    const text = await mount();
    expect(text).not.toContain("Org P50");
    expect(text).not.toContain("org P50 dashed");
  });

  it("renders only a 'you' column in the tool mix", async () => {
    const text = await mount();
    expect(text).toContain("you 80%");
    // No org percentage cell and therefore no diff cell either.
    expect(text).not.toMatch(/org \d+%/);
    expect(text).not.toMatch(/\d+pp/);
    expect(text).toContain("Your tool mix");
  });

  it("renders no Suggestions section", async () => {
    // An always-"at P50" list is the false claim being removed.
    const text = await mount();
    expect(text).not.toContain("Suggestions");
  });

  it("leaves the 'showing your sessions' statement to the page", async () => {
    // The statement is still pinned — see `analytics/page.test.tsx`,
    // which asserts it renders exactly once above whichever preset is
    // active, so all four inherit it. This preset used to print its
    // own copy: two of them on screen here, none on the other three.
    const text = await mount();
    expect(text).not.toContain("Showing your sessions.");
  });

  it("builds a two-slot batch that omits scope for the org-shaped slot", async () => {
    // `self` is the server default, so it is left off the wire — see
    // `scopeParam`. An omitted scope and an explicit `scope: "self"`
    // mean the same thing to a current backend, and only the omission
    // also means the same thing to the one it is replacing.
    await mount();
    expect(mocks.captured).toHaveLength(2);
    expect(mocks.captured[0].primitive).toBe("sessions");
    expect(mocks.captured[0].params.scope).toBeUndefined();
    expect(mocks.captured[0].params.group_by).toBe("user");
  });

  it("forwards the focused user verbatim rather than silently self-scoping", async () => {
    // A non-admin only ever reaches this component with a filter it may
    // read — the page drops a foreign `?user_id=` before any preset
    // sees it, and says so. Forwarding is therefore safe, and if that
    // invariant ever breaks we want the server's 403 in the error slot
    // rather than the caller's own tools under someone else's heading.
    await mount();
    expect(mocks.captured[1].primitive).toBe("tools");
    expect(mocks.captured[1].params.scope).toBe("user");
    expect(mocks.captured[1].params.user_id).toBe(FOCUS_USER);
  });

  it("sends no scope on the tools slot when no user is focused", async () => {
    await act(async () => {
      root.render(
        <PerEngineerCoachingPreset state={{ ...state, filters: {} }} />,
      );
    });
    expect(mocks.captured[1].params.scope).toBeUndefined();
    expect(mocks.captured[1].params.user_id).toBeUndefined();
  });
});

describe("PerEngineerCoachingPreset with org read access", () => {
  beforeEach(() => {
    mocks.canReadOrg = true;
    mocks.batchData = {
      responses: [
        // `scope=org` returns rows for every user — the population the
        // P50 ghost needs.
        sessionsSlot([
          { bucket: B1, user: FOCUS_USER, sessions: 10 },
          { bucket: B1, user: OTHER_USER, sessions: 4 },
          { bucket: B2, user: FOCUS_USER, sessions: 6 },
          { bucket: B2, user: OTHER_USER, sessions: 2 },
        ]),
        toolsSlot({ Bash: 8, Edit: 2 }),
        toolsSlot({ Bash: 5, Edit: 5 }),
      ],
    };
  });

  it("renders the org P50 ghost with the real median", async () => {
    const text = await mount();
    expect(text).toContain("Org P50");
    expect(text).toContain("org P50 dashed");
    // Focused user is excluded from the ghost, leaving one sample per
    // bucket: 4 and 2. The legend prints the series total.
    expect(text).toMatch(/Org P50 \(P50\)\s*6/);
  });

  it("compares the focused user's tool mix against the org's", async () => {
    const text = await mount();
    expect(text).toContain("you 80%");
    expect(text).toContain("org 50%");
    expect(text).toContain("+30pp");
  });

  it("builds a three-slot batch with the org slots scoped", async () => {
    await mount();
    expect(mocks.captured).toHaveLength(3);
    expect(mocks.captured[0].params.scope).toBe("org");
    // `scope=org` forbids a user_id predicate.
    expect(mocks.captured[0].params.user_id).toBeUndefined();
    expect(mocks.captured[1].params.scope).toBe("user");
    expect(mocks.captured[1].params.user_id).toBe(FOCUS_USER);
    expect(mocks.captured[2].primitive).toBe("tools");
    expect(mocks.captured[2].params.scope).toBe("org");
  });

  it("keeps the Suggestions section when the comparison is real", async () => {
    const text = await mount();
    expect(text).toContain("Suggestions");
  });

  it("surfaces truncation on a tools slot, not just the sessions one", async () => {
    // THE REGRESSION THIS TEST EXISTS TO CATCH. The tool-mix
    // percentages divide the own-tools slot by the org-tools slot, so
    // a cap on either side makes "you X% / org Y%" a comparison
    // between two differently-clipped populations — and the
    // P50-relative suggestions inherit the error. Watching only the
    // sessions slot left both cases silent.
    mocks.batchData = {
      responses: [
        sessionsSlot([
          { bucket: B1, user: FOCUS_USER, sessions: 10 },
          { bucket: B1, user: OTHER_USER, sessions: 4 },
        ]),
        toolsSlot({ Bash: 8, Edit: 2 }),
        toolsSlot({ Bash: 5, Edit: 5 }, true),
      ],
    };
    const text = await mount();
    expect(text).toContain("Too many rows for one response");
  });

  it("surfaces truncation on the caller's own tools slot too", async () => {
    mocks.batchData = {
      responses: [
        sessionsSlot([
          { bucket: B1, user: FOCUS_USER, sessions: 10 },
          { bucket: B1, user: OTHER_USER, sessions: 4 },
        ]),
        toolsSlot({ Bash: 8, Edit: 2 }, true),
        toolsSlot({ Bash: 5, Edit: 5 }),
      ],
    };
    const text = await mount();
    expect(text).toContain("Too many rows for one response");
  });

  it("stays quiet when no slot was capped", async () => {
    const text = await mount();
    expect(text).not.toContain("Too many rows for one response");
  });
});

describe("PerEngineerCoachingPreset with the role but no peers", () => {
  // THE REGRESSION THIS BLOCK EXISTS TO CATCH. `canReadOrg` is a
  // permission, not a population. An admin whose repo filter narrows
  // the window to a single engineer holds the role and has nobody to
  // compare against — and the preset drew a flat-zero dashed line
  // labelled "org P50" over it, plus a suggestions list reading
  // "…is at P50" for every tool. Exactly the claim this whole
  // workstream removes, made by the code that was supposed to remove
  // it.
  beforeEach(() => {
    mocks.canReadOrg = true;
    mocks.batchData = {
      responses: [
        // `scope=org` succeeded — it just came back with one user in it.
        sessionsSlot([
          { bucket: B1, user: FOCUS_USER, sessions: 10 },
          { bucket: B2, user: FOCUS_USER, sessions: 6 },
        ]),
        toolsSlot({ Bash: 8, Edit: 2 }),
        toolsSlot({ Bash: 5, Edit: 5 }),
      ],
    };
  });

  it("draws no ghost line", async () => {
    const text = await mount();
    expect(text).not.toContain("Org P50");
  });

  it("does not label the chart as carrying an org P50", async () => {
    const text = await mount();
    expect(text).not.toContain("org P50 dashed");
  });

  it("drops the P50-relative suggestions", async () => {
    const text = await mount();
    expect(text).not.toContain("Suggestions");
    expect(text).not.toContain("is at P50");
  });

  it("still asks the server for scope=org", async () => {
    // The gate is on what came back, not on what was asked for —
    // the request is right, the population just isn't there.
    await mount();
    expect(mocks.captured[0].params.scope).toBe("org");
  });
});

describe("PerEngineerCoachingPreset user labelling", () => {
  // THE REGRESSION THIS BLOCK EXISTS TO CATCH. The heading and every
  // series label printed `userId.slice(0, 8)` + an ellipsis: a bare id
  // hash, in a screen whose whole job is to tell one engineer apart
  // from another. Telemetry has no display names, so the fix is a
  // *labelled* short id — and the caller's own rows say "You".
  beforeEach(() => {
    mocks.canReadOrg = true;
    mocks.batchData = {
      responses: [
        sessionsSlot([
          { bucket: B1, user: FOCUS_USER, sessions: 10 },
          { bucket: B1, user: OTHER_USER, sessions: 4 },
          { bucket: B2, user: FOCUS_USER, sessions: 6 },
          { bucket: B2, user: OTHER_USER, sessions: 2 },
        ]),
        toolsSlot({ Bash: 8, Edit: 2 }),
        toolsSlot({ Bash: 5, Edit: 5 }),
      ],
    };
  });

  it("heads the chart with 'You' when the focused user is the caller", async () => {
    mocks.ownUserId = FOCUS_USER;
    const text = await mount();
    expect(text).toContain("You, sessions per day");
    expect(text).not.toContain(FOCUS_USER);
  });

  it("labels a focused teammate rather than printing their id", async () => {
    mocks.ownUserId = OTHER_USER;
    const text = await mount();
    expect(text).toContain(`Teammate ${FOCUS_USER.slice(0, 8)}…`);
    expect(text).not.toContain(FOCUS_USER);
  });

  it("labels every unfocused series too", async () => {
    // The multi-user view is where a bare hash was least readable:
    // three legend entries, all of them opaque.
    mocks.ownUserId = OTHER_USER;
    await act(async () => {
      root.render(
        <PerEngineerCoachingPreset state={{ ...state, filters: {} }} />,
      );
    });
    const text = container.textContent ?? "";
    expect(text).toContain("You");
    expect(text).toContain(`Teammate ${FOCUS_USER.slice(0, 8)}…`);
    expect(text).not.toContain(FOCUS_USER);
    expect(text).not.toContain(OTHER_USER);
  });

  it("falls back to 'Teammate' while the own-id probe is unresolved", async () => {
    mocks.ownUserId = undefined;
    const text = await mount();
    expect(text).toContain(`Teammate ${FOCUS_USER.slice(0, 8)}…`);
  });
});

// ---------------------------------------------------------------------------
// computeP50Ghost — pure-function tests (nothing below mounts anything).
// ---------------------------------------------------------------------------

/** One sessions row; `user` omitted leaves `dimensions.user_id` unset. */
function ghostRow(bucket: string, user: string | undefined, sessions: number): SessionsRow {
  return {
    bucket,
    dimensions: user === undefined ? {} : { user_id: user },
    metrics: { sessions, distinct_users: 1 },
  };
}

describe("computeP50Ghost output contract", () => {
  it("always returns the ghost series envelope", () => {
    const ghost = computeP50Ghost([ghostRow(B1, OTHER_USER, 3)], FOCUS_USER, [B1])!;
    expect(ghost.key).toBe("p50-ghost");
    expect(ghost.label).toBe("Org P50");
    expect(ghost.ghost).toBe(true);
    expect(ghost.color).toBe(GHOST_COLOR);
  });

  it("aligns values to xLabels when rows carry buckets xLabels does not", () => {
    const rows = [
      ghostRow(B1, OTHER_USER, 3),
      ghostRow("2026-06-30T00:00:00Z", OTHER_USER, 99),
    ];
    const ghost = computeP50Ghost(rows, undefined, [B1, B2])!;
    expect(ghost.values).toHaveLength(2);
    // The stray bucket contributes nothing; B2 has no samples at all.
    expect(ghost.values).toEqual([3, 0]);
  });

  it("aligns values to xLabels when xLabels carry buckets rows do not", () => {
    const xLabels = [B1, B2, "2026-05-30T00:00:00Z"];
    const ghost = computeP50Ghost([ghostRow(B2, OTHER_USER, 4)], undefined, xLabels)!;
    expect(ghost.values).toHaveLength(xLabels.length);
    expect(ghost.values).toEqual([0, 4, 0]);
  });

  it("returns an empty value list for empty xLabels", () => {
    expect(computeP50Ghost([ghostRow(B1, OTHER_USER, 3)], undefined, [])!.values).toEqual(
      [],
    );
  });
});

describe("computeP50Ghost median", () => {
  it("takes the middle sample for an odd count", () => {
    const rows = [
      ghostRow(B1, "a", 1),
      ghostRow(B1, "b", 5),
      ghostRow(B1, "c", 9),
    ];
    expect(computeP50Ghost(rows, undefined, [B1])!.values).toEqual([5]);
  });

  it("takes the mean of the two middle samples for an even count", () => {
    const rows = [
      ghostRow(B1, "a", 1),
      ghostRow(B1, "b", 3),
      ghostRow(B1, "c", 5),
      ghostRow(B1, "d", 9),
    ];
    expect(computeP50Ghost(rows, undefined, [B1])!.values).toEqual([4]);
  });

  it("sorts samples numerically before picking the median", () => {
    // Insertion order deliberately unsorted; a lexicographic sort would
    // put 10 before 9 and return 9.
    const rows = [
      ghostRow(B1, "a", 10),
      ghostRow(B1, "b", 2),
      ghostRow(B1, "c", 9),
    ];
    expect(computeP50Ghost(rows, undefined, [B1])!.values).toEqual([9]);
  });

  it("yields 0 for a bucket with no samples inside a populated series", () => {
    // A gap *within* a real peer population still reads 0. Narrower
    // than a flat-zero line and it needs the chart layer to carry
    // nulls to fix properly — pinned here so the followup has a
    // starting point rather than a surprise.
    const rows = [ghostRow(B1, OTHER_USER, 4)];
    expect(computeP50Ghost(rows, undefined, [B1, B2])!.values).toEqual([4, 0]);
  });

  it("returns null when there are no peer samples at all", () => {
    // No population, no median. The caller renders nothing rather
    // than a dashed line at zero labelled "Org P50".
    expect(computeP50Ghost([], undefined, [B1, B2])).toBeNull();
  });
});

describe("computeP50Ghost excludeUserId", () => {
  it("drops the excluded user's samples", () => {
    const rows = [
      ghostRow(B1, FOCUS_USER, 100),
      ghostRow(B1, "b", 2),
      ghostRow(B1, "c", 4),
    ];
    // Without the exclusion the median of [2, 4, 100] would be 4; with
    // it the population is [2, 4] -> 3.
    expect(computeP50Ghost(rows, FOCUS_USER, [B1])!.values).toEqual([3]);
    expect(computeP50Ghost(rows, undefined, [B1])!.values).toEqual([4]);
  });

  it("includes everyone when excludeUserId is undefined", () => {
    const rows = [ghostRow(B1, FOCUS_USER, 7)];
    expect(computeP50Ghost(rows, undefined, [B1])!.values).toEqual([7]);
  });

  it("returns null for a single-user population excluding itself", () => {
    // THE REGRESSION THIS TEST EXISTS TO CATCH. Excluding the only
    // user in the response leaves an empty population. This used to
    // fall through to the no-samples branch in every bucket and hand
    // back a dashed line pinned at zero labelled "Org P50" — a claim
    // about the org made from a population of nobody — and the
    // `canReadOrg` gate in the component was the only thing standing
    // between that and the screen. It is not enough on its own: an
    // admin holds the permission and can still be looking at a window
    // containing one engineer. So the arithmetic refuses instead.
    const rows = [
      ghostRow(B1, FOCUS_USER, 10),
      ghostRow(B2, FOCUS_USER, 6),
    ];
    expect(computeP50Ghost(rows, FOCUS_USER, [B1, B2])).toBeNull();
  });
});

describe("computeP50Ghost sample keying", () => {
  it("overwrites rather than sums a repeated (bucket, user) pair", () => {
    // Current behaviour, pinned deliberately: the per-user map is keyed
    // by user id, so the last row wins. Summing would arguably be more
    // correct for a grouped response that splits a user across rows —
    // changing it should be a conscious decision, not a drive-by.
    const rows = [ghostRow(B1, "a", 3), ghostRow(B1, "a", 11)];
    expect(computeP50Ghost(rows, undefined, [B1])!.values).toEqual([11]);
  });

  it("collapses rows with no user_id into a single '_anon' sample", () => {
    const rows = [
      ghostRow(B1, undefined, 1),
      ghostRow(B1, undefined, 5),
      ghostRow(B1, "a", 9),
    ];
    // The two anonymous rows collapse to one sample (5, last write
    // wins), leaving the population [5, 9] -> 7.
    expect(computeP50Ghost(rows, undefined, [B1])!.values).toEqual([7]);
  });

  it("never excludes the '_anon' bucket via excludeUserId", () => {
    // The exclusion compares the raw dimension, not the fallback key,
    // so a literal `_anon` filter cannot remove unattributed rows.
    const rows = [ghostRow(B1, undefined, 8)];
    expect(computeP50Ghost(rows, "_anon", [B1])!.values).toEqual([8]);
  });
});
