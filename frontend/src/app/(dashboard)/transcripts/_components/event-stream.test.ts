import { describe, expect, it } from "vitest";

import type { TelemetryEvent } from "@/lib/api/telemetry";

import {
  compressEventStream,
  eventDisplayType,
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
      item.kind === "group" ? item.events.map((e) => e.id) : [item.event.id],
    );
    expect(ids).toEqual(["a", "b", "c", "d", "e", "f"]);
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
