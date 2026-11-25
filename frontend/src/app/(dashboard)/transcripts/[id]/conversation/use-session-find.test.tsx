import { createElement, useState } from "react";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  useTelemetrySessionEventSearch,
  type SessionEventSearchHit,
  type SessionEventSearchResponse,
  type TelemetryTextSpeaker,
  type UseTelemetrySessionEventSearchOptions,
} from "@/lib/api/telemetry";

import { FIND_PAGE_CAP, useSessionFindHits, type SessionFindHits } from "./use-session-find";

vi.mock("@/lib/api/telemetry", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api/telemetry")>(
    "@/lib/api/telemetry",
  );
  return { ...actual, useTelemetrySessionEventSearch: vi.fn() };
});

const useTelemetrySessionEventSearchMock = vi.mocked(useTelemetrySessionEventSearch);

function hit(seq: number): SessionEventSearchHit {
  return {
    event_id: `event-${seq}`,
    seq,
    type: "assistant_message",
    occurred_at: "2026-06-02T12:00:00Z",
    snippet: `hit ${seq}`,
    snippet_offset: 0,
  };
}

function page(seq: number, next: number | null): SessionEventSearchResponse {
  return { hits: [hit(seq)], next_after_seq: next, scan: "complete" };
}

function renderFind(initial: { query: string; speakers?: TelemetryTextSpeaker[] }) {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root: Root = createRoot(container);
  let captured: SessionFindHits | undefined;
  function remember(state: SessionFindHits) {
    captured = state;
  }
  function Probe({
    query,
    speakers,
  }: {
    query: string;
    speakers?: TelemetryTextSpeaker[];
  }) {
    remember(useSessionFindHits("session-1", query, speakers));
    return null;
  }
  function Harness() {
    const [query, setQuery] = useState(initial.query);
    const [speakers, setSpeakers] = useState(initial.speakers);
    return createElement(
      "div",
      null,
      createElement("button", { onClick: () => setQuery("other") }, "query"),
      createElement(
        "button",
        { onClick: () => setSpeakers(["human"]) },
        "you",
      ),
      createElement(Probe, { query, speakers }),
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
    click(label: string) {
      const button = Array.from(container.querySelectorAll("button")).find(
        (node) => node.textContent === label,
      );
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

describe("useSessionFindHits", () => {
  let harness: ReturnType<typeof renderFind> | null = null;

  beforeEach(() => {
    useTelemetrySessionEventSearchMock.mockReset();
  });

  afterEach(() => {
    harness?.unmount();
    harness = null;
  });

  function answer(data: SessionEventSearchResponse | undefined) {
    useTelemetrySessionEventSearchMock.mockReturnValue({
      data,
      error: undefined,
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
    } as ReturnType<typeof useTelemetrySessionEventSearch>);
  }

  it("ignores a query shorter than two characters", () => {
    answer(page(4, null));
    harness = renderFind({ query: "a" });
    expect(harness.current.hits).toEqual([]);
  });

  it("omits speakers for All and sends human only for You", () => {
    answer(page(4, null));
    harness = renderFind({ query: "needle" });
    const lastOpts = () =>
      useTelemetrySessionEventSearchMock.mock.calls.at(-1)?.[2] as
        | UseTelemetrySessionEventSearchOptions
        | undefined;
    expect(lastOpts()).toEqual({ limit: 50 });
    expect(harness.current.hits.map((item) => item.seq)).toEqual([4]);

    harness.click("you");
    expect(lastOpts()?.speakers).toEqual(["human"]);
    expect(lastOpts()?.speakers).not.toContain("parent_agent");
  });

  it("pages until the cursor is null and stops at the page cap", () => {
    useTelemetrySessionEventSearchMock.mockImplementation(
      (_sessionId, _query, opts: UseTelemetrySessionEventSearchOptions = {}) => {
        const index = opts.afterSeq ?? 0;
        return {
          data: {
            hits: [hit(index + 1)],
            next_after_seq: index + 1,
            scan: index === 0 ? "timed_out" : "complete",
          },
          error: undefined,
          isLoading: false,
          isValidating: false,
          mutate: vi.fn(),
        } as ReturnType<typeof useTelemetrySessionEventSearch>;
      },
    );

    harness = renderFind({ query: "needle" });
    const cursors = new Set(
      useTelemetrySessionEventSearchMock.mock.calls.map((call) => call[2]?.afterSeq ?? 0),
    );
    expect(cursors.size).toBe(FIND_PAGE_CAP);
    expect(cursors.has(FIND_PAGE_CAP)).toBe(false);
    expect(harness.current.hits).toHaveLength(FIND_PAGE_CAP);
    expect(harness.current.timedOut).toBe(true);
  });

  it("drops the previous query's hits when the query changes", () => {
    useTelemetrySessionEventSearchMock.mockImplementation((_sessionId, query) => ({
      data: page(query === "needle" ? 4 : 9, null),
      error: undefined,
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
    }) as ReturnType<typeof useTelemetrySessionEventSearch>);

    harness = renderFind({ query: "needle" });
    expect(harness.current.hits.map((item) => item.seq)).toEqual([4]);
    harness.click("query");
    expect(harness.current.hits.map((item) => item.seq)).toEqual([9]);
  });
});
