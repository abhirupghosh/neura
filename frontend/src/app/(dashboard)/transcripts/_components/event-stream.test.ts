import { describe, expect, it } from "vitest";

import type { TelemetryEvent } from "@/lib/api/telemetry";

import {
  compressEventStream,
  eventDisplayType,
  forkGroupLabel,
  isPlumbingEvent,
  isSentinelDate,
  looksLikeSystemPrompt,
  plumbingGroupLabel,
} from "./event-stream";

function event(
  partial: Partial<TelemetryEvent> & Pick<TelemetryEvent, "id" | "type">,
): TelemetryEvent {
  return {
    session_id: "session-1",
    seq: 0,
    payload: {},
    payload_mode: "summary",
    occurred_at: "2026-06-02T12:00:00Z",
    ingested_at: "2026-06-02T12:00:01Z",
    ...partial,
  };
}

describe("eventDisplayType", () => {
  it("unwraps grok raw_event subtypes so tool results stay mineable", () => {
    expect(
      eventDisplayType(
        event({ id: "r1", type: "raw_event", payload: { type: "tool_result" } }),
      ),
    ).toBe("tool_result");
    expect(
      eventDisplayType(
        event({ id: "r2", type: "raw_event", payload: { type: "reasoning" } }),
      ),
    ).toBe("reasoning");
  });
});

describe("isPlumbingEvent", () => {
  it("treats reasoning, tokens, and system prompts as plumbing", () => {
    expect(isPlumbingEvent(event({ id: "1", type: "reasoning" }))).toBe(true);
    expect(isPlumbingEvent(event({ id: "2", type: "token_usage" }))).toBe(true);
    expect(isPlumbingEvent(event({ id: "3", type: "system_message" }))).toBe(true);
    expect(
      isPlumbingEvent(
        event({ id: "4", type: "raw_event", payload: { type: "reasoning" } }),
      ),
    ).toBe(true);
  });

  it("keeps user, assistant, tools, and grok tool results visible", () => {
    expect(isPlumbingEvent(event({ id: "1", type: "user_message" }))).toBe(false);
    expect(isPlumbingEvent(event({ id: "2", type: "assistant_message" }))).toBe(false);
    expect(isPlumbingEvent(event({ id: "3", type: "tool_call" }))).toBe(false);
    expect(
      isPlumbingEvent(
        event({ id: "4", type: "raw_event", payload: { type: "tool_result" } }),
      ),
    ).toBe(false);
  });
});

describe("compressEventStream", () => {
  const mixed: TelemetryEvent[] = [
    event({ id: "a", type: "session_meta" }),
    event({ id: "b", type: "reasoning" }),
    event({
      id: "c",
      type: "user_message",
      payload: { _summary: true, text: "route the site" },
    }),
    event({ id: "d", type: "token_usage" }),
    event({ id: "e", type: "token_usage" }),
    event({ id: "f", type: "tool_call", payload: { _summary: true, name: "Bash" } }),
  ];

  it("hides plumbing behind grouped placeholders by default", () => {
    const items = compressEventStream(mixed);
    expect(items).toHaveLength(4);
    expect(items[0]).toMatchObject({ kind: "group" });
    expect(items[0].kind === "group" && items[0].events.map((e) => e.id)).toEqual([
      "a",
      "b",
    ]);
    expect(items[1]).toMatchObject({ kind: "event", event: { id: "c" } });
    expect(items[2].kind === "group" && items[2].events.map((e) => e.id)).toEqual([
      "d",
      "e",
    ]);
    expect(items[3]).toMatchObject({ kind: "event", event: { id: "f" } });
  });

  it("still groups consecutive plumbing when the toggle is on", () => {
    const items = compressEventStream(mixed, { showPlumbing: true });
    expect(items.map((item) => item.kind)).toEqual([
      "group",
      "group",
      "event",
      "group",
      "event",
    ]);
    expect(items[0].kind === "group" && Object.keys(items[0].counts)).toEqual([
      "session_meta",
    ]);
    expect(items[1].kind === "group" && items[1].counts).toEqual({ reasoning: 1 });
  });

  it("groups consecutive tool results so repeats do not dominate the stream", () => {
    const items = compressEventStream([
      event({ id: "u", type: "user_message" }),
      event({ id: "r1", type: "tool_result" }),
      event({
        id: "r2",
        type: "raw_event",
        payload: { type: "tool_result" },
      }),
      event({ id: "r3", type: "tool_result" }),
      event({ id: "a", type: "assistant_message" }),
    ]);
    expect(items.map((item) => item.kind)).toEqual(["event", "group", "event"]);
    expect(items[1].kind === "group" && items[1].events.map((e) => e.id)).toEqual([
      "r1",
      "r2",
      "r3",
    ]);
  });

  it("does not drop events from grouped items", () => {
    const items = compressEventStream(mixed);
    const ids = items.flatMap((item) =>
      item.kind === "event" ? [item.event.id] : item.events.map((e) => e.id),
    );
    expect(ids).toEqual(["a", "b", "c", "d", "e", "f"]);
  });
});

describe("compressEventStream rewound branches", () => {
  const abandoned = (id: string, seq: number, forkId: string): TelemetryEvent =>
    event({
      id,
      seq,
      type: "assistant_message",
      branch: "abandoned",
      fork_id: forkId,
      payload: { _summary: true, text: `abandoned ${id}` },
    });
  const active = (id: string, seq: number): TelemetryEvent =>
    event({
      id,
      seq,
      type: "user_message",
      branch: "active",
      payload: { _summary: true, text: `active ${id}` },
    });

  it("collapses a consecutive abandoned run into one fork item in stream position", () => {
    const items = compressEventStream([
      active("u1", 1),
      abandoned("f1", 2, "fork-a"),
      abandoned("f2", 3, "fork-a"),
      active("u2", 4),
    ]);

    expect(items.map((item) => item.kind)).toEqual(["event", "fork", "event"]);
    const fork = items[1];
    expect(fork.kind === "fork" && fork.forkId).toBe("fork-a");
    expect(fork.kind === "fork" && fork.events.map((e) => e.id)).toEqual(["f1", "f2"]);
    expect(fork.kind === "fork" && fork.counts).toEqual({ assistant_message: 2 });
    expect(fork.kind === "fork" && forkGroupLabel(fork.events, fork.counts)).toBe(
      "Rewound branch · 2 events · #2–#3",
    );
  });

  it("splits adjacent runs that carry different fork ids", () => {
    const items = compressEventStream([
      abandoned("a1", 1, "fork-a"),
      abandoned("b1", 2, "fork-b"),
    ]);

    expect(items.map((item) => item.kind)).toEqual(["fork", "fork"]);
    expect(items[0].kind === "fork" && items[0].forkId).toBe("fork-a");
    expect(items[1].kind === "fork" && items[1].forkId).toBe("fork-b");
    expect(items[0].kind === "fork" && items[1].kind === "fork" && items[0].id).not.toBe(
      items[1].kind === "fork" && items[1].id,
    );
  });

  it("keeps active ordering when one fork id is interleaved with live work", () => {
    const items = compressEventStream([
      abandoned("a1", 1, "fork-a"),
      active("u1", 2),
      abandoned("a2", 3, "fork-a"),
      active("u2", 4),
    ]);

    expect(items.map((item) => item.kind)).toEqual(["fork", "event", "fork", "event"]);
    // Non-consecutive runs of one fork id stay separate items with the same label.
    expect(items[0].kind === "fork" && items[0].forkId).toBe("fork-a");
    expect(items[2].kind === "fork" && items[2].forkId).toBe("fork-a");
    const ids = items.flatMap((item) =>
      item.kind === "event" ? [item.event.id] : item.events.map((e) => e.id),
    );
    expect(ids).toEqual(["a1", "u1", "a2", "u2"]);
  });

  it("flushes a pending plumbing run before the fork so order survives", () => {
    const items = compressEventStream([
      event({ id: "p1", seq: 1, type: "token_usage" }),
      abandoned("a1", 2, "fork-a"),
      active("u1", 3),
    ]);

    expect(items.map((item) => item.kind)).toEqual(["group", "fork", "event"]);
  });

  it("produces byte-identical output when no event carries a branch field", () => {
    const plain = [
      event({ id: "a", seq: 1, type: "session_meta" }),
      event({ id: "b", seq: 2, type: "user_message" }),
      event({ id: "c", seq: 3, type: "tool_result" }),
      event({ id: "d", seq: 4, type: "tool_result" }),
    ];
    expect(compressEventStream(plain)).toEqual(
      compressEventStream(plain, { groupForks: false }),
    );
    expect(compressEventStream(plain).some((item) => item.kind === "fork")).toBe(false);
  });

  it("keeps abandoned events inline when fork grouping is off (degraded walk)", () => {
    const items = compressEventStream(
      [active("u1", 1), abandoned("a1", 2, "fork-a"), abandoned("a2", 3, "fork-a")],
      { groupForks: false },
    );

    expect(items.map((item) => item.kind)).toEqual(["event", "event", "event"]);
  });
});

describe("forkGroupLabel", () => {
  it("names the branch, its size, and its seq range", () => {
    expect(
      forkGroupLabel(
        [
          event({ id: "x", seq: 5, type: "assistant_message" }),
          event({ id: "y", seq: 40, type: "tool_call" }),
        ],
        { assistant_message: 20, tool_call: 16 },
      ),
    ).toBe("Rewound branch · 36 events · #5–#40");
  });

  it("singularizes a one-event branch", () => {
    expect(
      forkGroupLabel([event({ id: "x", seq: 9, type: "tool_call" })], { tool_call: 1 }),
    ).toBe("Rewound branch · 1 event · #9–#9");
  });
});

describe("plumbingGroupLabel", () => {
  it("summarizes counts for a hidden run", () => {
    expect(
      plumbingGroupLabel({ reasoning: 59, token_usage: 33 }, { hidden: true }),
    ).toBe("92 hidden · 59 reasoning · 33 token usage");
  });
});

describe("looksLikeSystemPrompt", () => {
  it("detects agent system instructions", () => {
    expect(looksLikeSystemPrompt("You are `/root`, the primary agent")).toBe(true);
    expect(
      looksLikeSystemPrompt("<multi_agent_mode>Proactive multi-agent"),
    ).toBe(true);
    expect(looksLikeSystemPrompt("Route LLMs to an agent-readable site")).toBe(
      false,
    );
  });
});

describe("isSentinelDate", () => {
  it("treats unix-epoch timestamps as missing", () => {
    expect(isSentinelDate("1970-01-01T00:00:00Z")).toBe(true);
    expect(isSentinelDate("2026-08-08T20:07:07Z")).toBe(false);
  });
});
