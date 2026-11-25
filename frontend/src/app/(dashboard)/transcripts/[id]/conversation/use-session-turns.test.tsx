import { createElement, useState } from "react";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  useTelemetrySessionTurns,
  type TelemetrySessionTurn,
  type TelemetrySessionTurnsResponse,
  type UseTelemetrySessionTurnsOptions,
} from "@/lib/api/telemetry";

import { TURN_PAGE_CAP } from "./turn-rail-logic";
import { useHumanSessionTurns, type HumanSessionTurns } from "./use-session-turns";

vi.mock("@/lib/api/telemetry", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api/telemetry")>(
    "@/lib/api/telemetry",
  );
  return { ...actual, useTelemetrySessionTurns: vi.fn() };
});

const useTelemetrySessionTurnsMock = vi.mocked(useTelemetrySessionTurns);

function turn(
  seq: number,
  text: string,
  speaker: TelemetrySessionTurn["speaker"] = "human",
): TelemetrySessionTurn {
  return {
    seq,
    occurred_at: "2026-06-02T12:00:00Z",
    speaker,
    text,
    assistant_text: null,
  };
}

function page(turns: TelemetrySessionTurn[], next: number | null): TelemetrySessionTurnsResponse {
  return { turns, next_after_seq: next };
}

function renderTurns(initialSession = "session-a", live = false) {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root: Root = createRoot(container);
  let captured: HumanSessionTurns | undefined;
  function remember(state: HumanSessionTurns) {
    captured = state;
  }
  function Probe({ sessionId }: { sessionId: string }) {
    remember(useHumanSessionTurns(sessionId, live));
    return null;
  }
  function Harness() {
    const [sessionId, setSessionId] = useState(initialSession);
    return createElement(
      "div",
      null,
      createElement("button", { onClick: () => setSessionId("session-b") }, "switch"),
      createElement(Probe, { sessionId }),
    );
  }
  act(() => {
    root.render(createElement(Harness));
  });
  return {
    get current() {
      if (!captured) throw new Error("probe did not render");
      return captured;
    },
    switchSession() {
      const button = container.querySelector("button");
      act(() => {
        button?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
      });
    },
    unmount() {
      act(() => root.unmount());
      container.remove();
    },
  };
}

describe("useHumanSessionTurns", () => {
  let harness: ReturnType<typeof renderTurns> | null = null;

  beforeEach(() => {
    useTelemetrySessionTurnsMock.mockReset();
  });

  afterEach(() => {
    harness?.unmount();
    harness = null;
  });

  it("pages until next_after_seq is null and drops parent_agent", () => {
    const responses = new Map<string, TelemetrySessionTurnsResponse>([
      ["", page([turn(1, "first"), turn(2, "brief", "parent_agent")], 10)],
      ["10", page([turn(11, "second")], null)],
    ]);
    useTelemetrySessionTurnsMock.mockImplementation((_sessionId, opts) => ({
      data: responses.get(String(opts?.afterSeq ?? "")),
      error: undefined,
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
    }) as ReturnType<typeof useTelemetrySessionTurns>);

    harness = renderTurns();
    expect(harness.current.turns.map((item) => item.text)).toEqual(["first", "second"]);
    const cursors = useTelemetrySessionTurnsMock.mock.calls.map(
      (call) => call[1]?.afterSeq ?? null,
    );
    expect(cursors).toContain(null);
    expect(cursors).toContain(10);
    expect(cursors).not.toContain(11);
  });

  it("stops after the page cap", () => {
    useTelemetrySessionTurnsMock.mockImplementation(
      (_sessionId, opts: UseTelemetrySessionTurnsOptions = {}) => {
        const index = opts.afterSeq ?? 0;
        return {
          data: page([turn(index + 1, `turn ${index}`)], index + 1),
          error: undefined,
          isLoading: false,
          isValidating: false,
          mutate: vi.fn(),
        } as ReturnType<typeof useTelemetrySessionTurns>;
      },
    );

    harness = renderTurns();
    const cursors = new Set(
      useTelemetrySessionTurnsMock.mock.calls.map((call) => call[1]?.afterSeq ?? 0),
    );
    expect(cursors.size).toBe(TURN_PAGE_CAP);
    expect(cursors.has(TURN_PAGE_CAP)).toBe(false);
    expect(harness.current.turns).toHaveLength(TURN_PAGE_CAP);
  });

  it("asks the current page to refresh while the session is live", () => {
    useTelemetrySessionTurnsMock.mockImplementation(() => ({
      data: page([turn(1, "alpha")], null),
      error: undefined,
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
    }) as ReturnType<typeof useTelemetrySessionTurns>);

    harness = renderTurns("session-a", true);
    expect(useTelemetrySessionTurnsMock).toHaveBeenCalledWith(
      "session-a",
      expect.objectContaining({ live: true }),
    );
  });

  it("drops the previous session's pages when the session changes", () => {
    useTelemetrySessionTurnsMock.mockImplementation((sessionId) => ({
      data:
        sessionId === "session-a"
          ? page([turn(1, "alpha")], null)
          : page([turn(2, "beta"), turn(3, "brief", "parent_agent")], null),
      error: undefined,
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
    }) as ReturnType<typeof useTelemetrySessionTurns>);

    harness = renderTurns("session-a");
    expect(harness.current.turns.map((item) => item.text)).toEqual(["alpha"]);
    harness.switchSession();
    expect(harness.current.turns.map((item) => item.text)).toEqual(["beta"]);
  });
});
