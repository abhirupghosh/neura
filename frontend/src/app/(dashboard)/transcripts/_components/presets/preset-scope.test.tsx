/**
 * Scope-emission tests for the two presets the scope model was
 * originally wired past: failure-mining and tool-skill-roadmap.
 *
 * Both used to send a bare `user_id` and let the server decide. Under
 * the new contract `user_id` is read *against* `scope`, which defaults
 * to `self` — so a bare foreign `user_id` is a 403 and the preset
 * renders only its error state, where before it rendered data. These
 * tests pin the emitted `BatchAggQuery.params.scope` for all three
 * cases (non-admin, admin, explicit user filter), mirroring
 * `team-productivity.test.tsx`.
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
import { FailureMiningPreset } from "./failure-mining";
import { ToolSkillRoadmapPreset } from "./tool-skill-roadmap";

const USER = "userAAAA-1";
const B1 = "2026-05-28T00:00:00Z";
const B2 = "2026-05-29T00:00:00Z";

function aggSlot(
  primitive: string,
  metrics: Record<string, number>,
  extra: Record<string, unknown> = {},
) {
  return {
    primitive,
    response: {
      rows: [
        { bucket: B1, dimensions: {}, metrics },
        { bucket: B2, dimensions: {}, metrics },
      ],
      bucket: "day" as const,
      from: B1,
      to: B2,
      total_buckets: 2,
      total_dimensions: 1,
      ...extra,
    },
    error: null,
  };
}

const failuresData = {
  responses: [
    aggSlot("failures", {
      tool_errors: 3,
      tool_denials: 1,
      hook_blocks: 0,
      hook_non_blocking_errors: 4,
      interruptions: 2,
    }),
  ],
} as unknown as BatchAggResponse;

const roadmapData = {
  responses: [
    aggSlot("tools", { tool_calls: 9 }),
    aggSlot("skills", { invocations: 2 }),
  ],
} as unknown as BatchAggResponse;

let container: HTMLDivElement;
let root: Root;

beforeEach(() => {
  mocks.canReadOrg = false;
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

async function mount(node: React.ReactElement): Promise<string> {
  await act(async () => {
    root.render(node);
  });
  return container.textContent ?? "";
}

/**
 * The self-scope marker beside a chart heading. Used to be the literal
 * string " (you)" glued onto the heading; it is now a `<ScopeChip />`
 * badge, so the assertions match on the rendered node instead.
 */
function scopeChips(): Element[] {
  return Array.from(container.querySelectorAll("h3 span")).filter(
    (el) => el.textContent === "You",
  );
}

describe("FailureMiningPreset scope", () => {
  const state: ComposerState = presetTemplates["failure-mining"];

  beforeEach(() => {
    mocks.batchData = failuresData;
  });

  it("omits scope and flags the heading 'You' without the admin role", async () => {
    await mount(<FailureMiningPreset state={state} />);
    expect(mocks.captured).toHaveLength(1);
    // `self` is the server default; see `scopeParam`.
    expect(mocks.captured[0].params.scope).toBeUndefined();
    expect(mocks.captured[0].params.user_id).toBeUndefined();
    expect(scopeChips()).toHaveLength(1);
  });

  it("asks for scope=org with the admin role", async () => {
    mocks.canReadOrg = true;
    await mount(<FailureMiningPreset state={state} />);
    expect(mocks.captured[0].params.scope).toBe("org");
    expect(scopeChips()).toHaveLength(0);
  });

  it("forwards a user filter as scope=user rather than a bare user_id", async () => {
    // A bare `user_id` under the default `scope=self` is a 403 for any
    // id but the caller's — which is how this preset stopped rendering.
    mocks.canReadOrg = true;
    await mount(
      <FailureMiningPreset state={{ ...state, filters: { user: USER } }} />,
    );
    expect(mocks.captured[0].params.scope).toBe("user");
    expect(mocks.captured[0].params.user_id).toBe(USER);
  });

  it("surfaces a truncated response instead of drawing a silent prefix", async () => {
    mocks.batchData = {
      responses: [
        aggSlot(
          "failures",
          {
            tool_errors: 1,
            tool_denials: 0,
            hook_blocks: 0,
            hook_non_blocking_errors: 0,
            interruptions: 0,
          },
          { truncated: true },
        ),
      ],
    } as unknown as BatchAggResponse;
    const text = await mount(<FailureMiningPreset state={state} />);
    expect(text).toContain("the oldest buckets were dropped");
  });
});

describe("ToolSkillRoadmapPreset scope", () => {
  const state: ComposerState = presetTemplates["tool-skill-roadmap"];

  beforeEach(() => {
    mocks.batchData = roadmapData;
  });

  it("omits scope on both slots without the admin role", async () => {
    await mount(<ToolSkillRoadmapPreset state={state} />);
    expect(mocks.captured).toHaveLength(2);
    for (const q of mocks.captured) {
      expect(q.params.scope).toBeUndefined();
      expect(q.params.user_id).toBeUndefined();
    }
    expect(scopeChips()).toHaveLength(1);
  });

  it("asks both slots for scope=org with the admin role", async () => {
    mocks.canReadOrg = true;
    await mount(<ToolSkillRoadmapPreset state={state} />);
    for (const q of mocks.captured) {
      expect(q.params.scope).toBe("org");
    }
    expect(scopeChips()).toHaveLength(0);
  });

  it("forwards a user filter as scope=user on both slots", async () => {
    mocks.canReadOrg = true;
    await mount(
      <ToolSkillRoadmapPreset state={{ ...state, filters: { user: USER } }} />,
    );
    for (const q of mocks.captured) {
      expect(q.params.scope).toBe("user");
      expect(q.params.user_id).toBe(USER);
    }
  });

  it("surfaces truncation from either slot", async () => {
    mocks.batchData = {
      responses: [
        aggSlot("tools", { tool_calls: 1 }),
        aggSlot("skills", { invocations: 1 }, { truncated: true }),
      ],
    } as unknown as BatchAggResponse;
    const text = await mount(<ToolSkillRoadmapPreset state={state} />);
    expect(text).toContain("the oldest buckets were dropped");
  });
});
