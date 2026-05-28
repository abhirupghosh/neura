/**
 * Coverage for the pure content_blocks reducer that rebuilds an
 * assistant message's ordered, interleaved body from the SSE stream.
 *
 * The reducer is the single source of truth shared by the live SSE
 * consumer (ChatWorkspace) and is mirrored by the backend persistence,
 * so these assertions pin the contract:
 *
 *   - text → tool → text interleaving in emission order
 *   - tool.start + tool.result merge by call_id
 *   - empty/whitespace text blocks dropped
 *   - graph-grounding pseudo-tool excluded
 */

import { describe, expect, it } from "vitest";
import { buildContentBlocks, GRAPH_GROUNDING_CALL_ID } from "../content-blocks";
import type { ConversationSSEEvent } from "@/lib/api";

const MID = "42";

describe("buildContentBlocks", () => {
  it("interleaves delta, tool.start, tool.result, delta in emission order", () => {
    const events: ConversationSSEEvent[] = [
      { type: "message.delta", message_id: MID, delta: "Let me check. " },
      {
        type: "tool.start",
        call_id: "c1",
        tool_name: "github.list_pulls",
        arguments: { repo: "abhirupghosh/neura" },
      },
      {
        type: "tool.result",
        call_id: "c1",
        result: { count: 3 },
        error: null,
      },
      { type: "message.delta", message_id: MID, delta: "Found 3 PRs." },
    ];

    expect(buildContentBlocks(events)).toEqual([
      { type: "text", text: "Let me check. " },
      {
        type: "tool_call",
        call_id: "c1",
        tool_name: "github.list_pulls",
        arguments: { repo: "abhirupghosh/neura" },
        result: { count: 3 },
        error: null,
      },
      { type: "text", text: "Found 3 PRs." },
    ]);
  });

  it("accumulates consecutive deltas into a single text block", () => {
    const events: ConversationSSEEvent[] = [
      { type: "message.delta", message_id: MID, delta: "Hello" },
      { type: "message.delta", message_id: MID, delta: ", " },
      { type: "message.delta", message_id: MID, delta: "world" },
    ];
    expect(buildContentBlocks(events)).toEqual([
      { type: "text", text: "Hello, world" },
    ]);
  });

  it("excludes the graph-grounding pseudo-tool from content_blocks", () => {
    const events: ConversationSSEEvent[] = [
      { type: "message.delta", message_id: MID, delta: "Answer." },
      {
        type: "tool.start",
        call_id: GRAPH_GROUNDING_CALL_ID,
        tool_name: "graph.ground",
        arguments: {},
      },
      {
        type: "tool.result",
        call_id: GRAPH_GROUNDING_CALL_ID,
        result: { type: "graph.grounding" },
        error: null,
      },
    ];
    expect(buildContentBlocks(events)).toEqual([
      { type: "text", text: "Answer." },
    ]);
  });

  it("drops empty / whitespace-only text blocks", () => {
    const events: ConversationSSEEvent[] = [
      { type: "message.delta", message_id: MID, delta: "   " },
      {
        type: "tool.start",
        call_id: "c1",
        tool_name: "search",
        arguments: { q: "x" },
      },
      { type: "tool.result", call_id: "c1", result: "ok", error: null },
      { type: "message.delta", message_id: MID, delta: "\n  \t" },
    ];
    expect(buildContentBlocks(events)).toEqual([
      {
        type: "tool_call",
        call_id: "c1",
        tool_name: "search",
        arguments: { q: "x" },
        result: "ok",
        error: null,
      },
    ]);
  });

  it("merges tool.result error into the matching open tool_call block", () => {
    const events: ConversationSSEEvent[] = [
      {
        type: "tool.start",
        call_id: "c9",
        tool_name: "deploy",
        arguments: { env: "prod" },
      },
      {
        type: "tool.result",
        call_id: "c9",
        result: null,
        error: { type: "timeout", message: "took too long" },
      },
    ];
    expect(buildContentBlocks(events)).toEqual([
      {
        type: "tool_call",
        call_id: "c9",
        tool_name: "deploy",
        arguments: { env: "prod" },
        result: null,
        error: { type: "timeout", message: "took too long" },
      },
    ]);
  });

  it("opens a new text block when text follows a tool call", () => {
    const events: ConversationSSEEvent[] = [
      { type: "message.delta", message_id: MID, delta: "before" },
      { type: "tool.start", call_id: "a", tool_name: "t", arguments: {} },
      { type: "tool.result", call_id: "a", result: 1, error: null },
      { type: "message.delta", message_id: MID, delta: "after" },
    ];
    const blocks = buildContentBlocks(events);
    expect(blocks.map((b) => b.type)).toEqual(["text", "tool_call", "text"]);
    expect(blocks[0]).toEqual({ type: "text", text: "before" });
    expect(blocks[2]).toEqual({ type: "text", text: "after" });
  });
});
