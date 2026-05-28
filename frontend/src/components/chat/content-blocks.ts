import type { ContentBlock, ConversationSSEEvent } from "@/lib/api";

/**
 * Pure reducer that rebuilds an assistant message's ordered
 * ``content_blocks`` array from the SSE event stream, live, in
 * model-emission order. The backend mirrors this exact logic when it
 * persists ``content_blocks``, so the streaming view and the reloaded
 * (refetched) view are byte-identical.
 *
 * Build rules (kept in lockstep with the backend):
 *
 *   1. ``message.delta`` text accumulates into the current OPEN text
 *      block; the first tool event closes that text block.
 *   2. A ``tool.start`` + matching ``tool.result`` (by ``call_id``)
 *      MERGE into one ``tool_call`` block — ``arguments`` from start,
 *      ``result`` / ``error`` from result.
 *   3. Text emitted after a tool opens a NEW text block.
 *   4. Empty / whitespace-only text blocks are dropped.
 *   5. The graph-grounding pseudo-tool (``call_id === "graph-grounding"``)
 *      and structured-brief envelopes are EXCLUDED — those keep flowing
 *      through ``message.tool_calls`` for grounding / brief extraction.
 *
 * The reducer is intentionally tolerant: a ``tool.result`` with no
 * preceding ``tool.start`` still produces a ``tool_call`` block (with
 * empty ``arguments``), and a trailing open text block is finalized by
 * {@link finalizeContentBlocks}.
 */

export const GRAPH_GROUNDING_CALL_ID = "graph-grounding";

type ToolStartEvent = Extract<ConversationSSEEvent, { type: "tool.start" }>;
type ToolResultEvent = Extract<ConversationSSEEvent, { type: "tool.result" }>;
type DeltaEvent = Extract<ConversationSSEEvent, { type: "message.delta" }>;

type ToolCallBlock = Extract<ContentBlock, { type: "tool_call" }>;

/**
 * Returns ``true`` when an event should be skipped when building
 * ``content_blocks`` (still surfaced via ``message.tool_calls``).
 */
function isExcludedCallId(callId: string | undefined): boolean {
  return callId === GRAPH_GROUNDING_CALL_ID;
}

function normalizeError(
  value: ToolResultEvent["error"]
): ToolCallBlock["error"] {
  if (!value || typeof value !== "object") return null;
  const record = value as Record<string, unknown>;
  const type = typeof record.type === "string" ? record.type : "tool_error";
  const message = typeof record.message === "string" ? record.message : "";
  return { type, message };
}

/**
 * Apply a single SSE event to the running ``content_blocks`` array,
 * returning a NEW array (immutable update) so React state setters can
 * use it directly. Events that don't affect ``content_blocks``
 * (``message.created``, ``done``, ``error``, excluded tools) return the
 * input array unchanged.
 */
export function applyContentBlockEvent(
  blocks: ContentBlock[],
  event: ConversationSSEEvent
): ContentBlock[] {
  if (event.type === "message.delta") {
    return appendDelta(blocks, event);
  }
  if (event.type === "tool.start") {
    if (isExcludedCallId(event.call_id)) return blocks;
    return openToolCall(blocks, event);
  }
  if (event.type === "tool.result") {
    if (isExcludedCallId(event.call_id)) return blocks;
    return resolveToolCall(blocks, event);
  }
  return blocks;
}

function appendDelta(blocks: ContentBlock[], event: DeltaEvent): ContentBlock[] {
  const last = blocks[blocks.length - 1];
  if (last && last.type === "text") {
    const next = blocks.slice(0, -1);
    next.push({ type: "text", text: `${last.text}${event.delta}` });
    return next;
  }
  return [...blocks, { type: "text", text: event.delta }];
}

function openToolCall(blocks: ContentBlock[], event: ToolStartEvent): ContentBlock[] {
  return [
    ...blocks,
    {
      type: "tool_call",
      call_id: event.call_id,
      tool_name: event.tool_name,
      arguments: event.arguments ?? {},
      result: null,
      error: null,
    },
  ];
}

function resolveToolCall(blocks: ContentBlock[], event: ToolResultEvent): ContentBlock[] {
  // Find the most recent unresolved tool_call block with this call_id
  // and merge the result/error into it.
  for (let i = blocks.length - 1; i >= 0; i -= 1) {
    const block = blocks[i];
    if (
      block.type === "tool_call" &&
      block.call_id === event.call_id &&
      block.result === null &&
      block.error === null
    ) {
      const next = blocks.slice();
      next[i] = {
        ...block,
        result: event.result ?? null,
        error: normalizeError(event.error),
      };
      return next;
    }
  }
  // No matching open start (out-of-order or missing start) — create a
  // standalone resolved tool_call block.
  return [
    ...blocks,
    {
      type: "tool_call",
      call_id: event.call_id,
      tool_name: "tool",
      arguments: {},
      result: event.result ?? null,
      error: normalizeError(event.error),
    },
  ];
}

/**
 * Build the full ``content_blocks`` array from an ordered list of SSE
 * events. Convenience wrapper over {@link applyContentBlockEvent} +
 * {@link finalizeContentBlocks}, used in tests and any batch context.
 */
export function buildContentBlocks(events: ConversationSSEEvent[]): ContentBlock[] {
  let blocks: ContentBlock[] = [];
  for (const event of events) {
    blocks = applyContentBlockEvent(blocks, event);
  }
  return finalizeContentBlocks(blocks);
}

/**
 * Drop empty / whitespace-only text blocks (rule 4). Tool_call blocks
 * are always kept. Returns a new array.
 */
export function finalizeContentBlocks(blocks: ContentBlock[]): ContentBlock[] {
  return blocks.filter(
    (block) => block.type !== "text" || block.text.trim().length > 0
  );
}
