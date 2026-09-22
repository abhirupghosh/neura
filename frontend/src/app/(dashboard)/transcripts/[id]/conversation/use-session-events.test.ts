import { createElement } from "react";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  useTelemetryEvents,
  useTelemetrySessionBranches,
  type EventListResponse,
  type TelemetryEvent,
  type TelemetrySessionBranchMap,
} from "@/lib/api/telemetry";

import { useSessionEvents, type SessionEventsState } from "./use-session-events";

vi.mock("@/lib/api/telemetry", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api/telemetry")>(
    "@/lib/api/telemetry",
  );
  return {
    ...actual,
    useTelemetryEvents: vi.fn(),
    useTelemetrySessionBranches: vi.fn(),
  };
});

const useTelemetryEventsMock = vi.mocked(useTelemetryEvents);
const useTelemetrySessionBranchesMock = vi.mocked(useTelemetrySessionBranches);

const event = (
  seq: number,
  branch: "active" | "abandoned" = "active",
  forkId: string | null = null,
): TelemetryEvent =>
  ({
    id: `event-${seq}`,
    session_id: "session-1",
    seq,
    type: "assistant_message",
    payload: { _summary: true },
    payload_mode: "summary",
    occurred_at: "2026-06-02T12:00:00Z",
    ingested_at: "2026-06-02T12:00:01Z",
    branch,
    fork_id: forkId,
  }) as unknown as TelemetryEvent;

function mockPage(page: Partial<EventListResponse> & { events: TelemetryEvent[] }) {
  useTelemetryEventsMock.mockReturnValue({
    data: { next_after_seq: null, ...page },
    error: undefined,
    isLoading: false,
    isValidating: false,
    mutate: vi.fn(),
  } as unknown as ReturnType<typeof useTelemetryEvents>);
}

function mockBranchMap(data: TelemetrySessionBranchMap | undefined) {
  useTelemetrySessionBranchesMock.mockReturnValue({
    data,
    error: undefined,
    isLoading: false,
    isValidating: false,
    mutate: vi.fn(),
  } as unknown as ReturnType<typeof useTelemetrySessionBranches>);
}

/**
 * Minimal `renderHook`: this repo's frontend tests drive `createRoot`
 * directly rather than pulling in @testing-library/react.
 */
function renderSessionEvents(): { current: SessionEventsState; unmount: () => void } {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root: Root = createRoot(container);
  // The capture goes through a plain function rather than an assignment in
  // the component body: `react-hooks/immutability` rejects writing to a
  // captured binding from render, and this probe exists precisely to do that.
  let captured: SessionEventsState | undefined;
  function remember(state: SessionEventsState) {
    captured = state;
  }
  function Probe() {
    remember(useSessionEvents("session-1", { live: false }));
    return null;
  }
  act(() => {
    root.render(createElement(Probe));
  });
  return {
    get current() {
      if (!captured) throw new Error("probe did not render");
      return captured;
    },
    unmount: () => {
      act(() => root.unmount());
      container.remove();
    },
  };
}

describe("useSessionEvents branch re-stamp", () => {
  let harness: { current: SessionEventsState; unmount: () => void } | null = null;

  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => {
    harness?.unmount();
    harness = null;
  });

  it("leaves page stamps alone when the map is not authoritative", () => {
    // The degrade path is a 200 carrying `branching:"unavailable"` and an empty
    // `abandoned` list — byte-identical to a healthy walk over a session with
    // nothing abandoned. Applying it would CLEAR the correct stamp on #2.
    mockPage({
      events: [event(1), event(2, "abandoned", "fork-a")],
      branch_version: "v1",
      branch_classified_at: 100,
    });
    mockBranchMap({
      branching: "unavailable",
      abandoned: [],
      truncated: false,
      branch_version: "v1",
      branch_classified_at: 100,
    } as unknown as TelemetrySessionBranchMap);

    harness = renderSessionEvents();

    expect(harness.current.events.map((e) => e.branch)).toEqual(["active", "abandoned"]);
    expect(harness.current.events[1].fork_id).toBe("fork-a");
    // Not authoritative, so nothing downstream should key off a version.
    expect(harness.current.appliedBranchVersion).toBe("");
    expect(harness.current.branching).toBe(undefined);
  });

  it("clears stale abandoned stamps when an authoritative map is complete", () => {
    // The rewind was undone: the map is newer than the page and says #2 is back
    // on the active branch. Sparse-but-complete, so absence means active.
    mockPage({
      events: [event(1), event(2, "abandoned", "fork-a"), event(3)],
      branch_version: "v1",
      branch_classified_at: 100,
    });
    mockBranchMap({
      branching: "computed",
      abandoned: [{ seq: 3, fork_id: "fork-b" }],
      truncated: false,
      branch_version: "v2",
      branch_classified_at: 200,
    } as unknown as TelemetrySessionBranchMap);

    harness = renderSessionEvents();

    expect(harness.current.events.map((e) => e.branch)).toEqual([
      "active",
      "active",
      "abandoned",
    ]);
    expect(harness.current.events[1].fork_id).toBe(null);
    expect(harness.current.events[2].fork_id).toBe("fork-b");
    expect(harness.current.appliedBranchVersion).toBe("v2");
    expect(harness.current.branching).toBe("computed");
  });

  it("applies positive marks only when the map is truncated", () => {
    // Clipped map: absence means nothing, so #2's server stamp survives even
    // though the map does not mention it.
    mockPage({
      events: [event(1), event(2, "abandoned", "fork-a"), event(3)],
      branch_version: "v1",
      branch_classified_at: 100,
    });
    mockBranchMap({
      branching: "computed",
      abandoned: [{ seq: 3, fork_id: "fork-b" }],
      truncated: true,
      branch_version: "v2",
      branch_classified_at: 200,
    } as unknown as TelemetrySessionBranchMap);

    harness = renderSessionEvents();

    expect(harness.current.events.map((e) => e.branch)).toEqual([
      "active",
      "abandoned",
      "abandoned",
    ]);
    expect(harness.current.events[1].fork_id).toBe("fork-a");
    expect(harness.current.events[2].fork_id).toBe("fork-b");
  });

  it("reports the page's branching and watermark when no map is authoritative", () => {
    mockPage({
      events: [event(1)],
      next_after_seq: 42,
      branching: "degraded",
      branch_version: "v1",
      branch_classified_at: 100,
    });
    mockBranchMap(undefined);

    harness = renderSessionEvents();

    expect(harness.current.branching).toBe("degraded");
    expect(harness.current.nextAfterSeq).toBe(42);
    expect([...harness.current.loadedSeqs]).toEqual([1]);
    expect(harness.current.windowAnchor).toBe(null);
  });

  it("anchors a window ~50 events before a jump target and clears it on reset", () => {
    mockPage({ events: [event(1)] });
    mockBranchMap(undefined);

    harness = renderSessionEvents();
    act(() => harness!.current.jumpTo(4200));
    expect(harness.current.windowAnchor).toBe(4200);
    expect(useTelemetryEventsMock).toHaveBeenLastCalledWith(
      "session-1",
      expect.objectContaining({ afterSeq: 4149 }),
    );

    act(() => harness!.current.reset());
    expect(harness.current.windowAnchor).toBe(null);
    expect(useTelemetryEventsMock).toHaveBeenLastCalledWith(
      "session-1",
      expect.objectContaining({ afterSeq: undefined }),
    );
  });
});
