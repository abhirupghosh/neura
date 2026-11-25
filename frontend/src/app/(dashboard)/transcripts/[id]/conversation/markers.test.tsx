/**
 * Coverage for the marker disclosures.
 *
 * The defect these lock down: every non-compaction, non-blocking marker used
 * to render as a bare muted word — `System`, `System`, `Hook ran` — while the
 * payload the builder had already parsed into `block.detail` sat unreachable,
 * and an unmatched tool result showed the words "Tool result (unmatched)"
 * instead of the output the reader came for.
 *
 * Fixtures come from `buildConversation`, never hand-written: a hand-built
 * marker is how the view once came to read fields the builder does not emit
 * while this kind of suite stayed green.
 */

import React, { act } from "react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import type { TelemetryEvent } from "@/lib/api/telemetry";

import { InlineMarker } from "./markers";
import { buildConversation, flattenConversation } from "./model";
import type { ConversationMarkerBlock } from "./model";

let container: HTMLDivElement;
let root: Root;

beforeEach(() => {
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

async function mount(element: React.ReactElement): Promise<void> {
  await act(async () => {
    root.render(element);
  });
}

async function click(element: Element): Promise<void> {
  await act(async () => {
    element.dispatchEvent(new MouseEvent("click", { bubbles: true }));
  });
}

function ev(seq: number, type: string, payload: Record<string, unknown>): TelemetryEvent {
  return {
    id: `e${seq}`,
    session_id: "s1",
    seq,
    type,
    payload,
    occurred_at: "2026-06-02T12:00:00Z",
    ingested_at: "2026-06-02T12:00:01Z",
  } as TelemetryEvent;
}

/** Every marker the reader would see, in row order, plus its row count. */
function markerRows(events: TelemetryEvent[]): ConversationMarkerBlock[] {
  const model = buildConversation(events, { tool: "claude", groupRewinds: true });
  const { rows } = flattenConversation(model, { showPlumbing: true });
  const markers: ConversationMarkerBlock[] = [];
  for (const row of rows) {
    if (row.kind === "block" && row.block.kind === "marker") markers.push(row.block);
    if (row.kind === "wall") {
      for (const entry of row.wall.entries) {
        if (entry.block.kind === "marker") markers.push(entry.block);
      }
    }
  }
  return markers;
}

describe("InlineMarker — disclosures", () => {
  it("groups a run of system markers into one labelled disclosure", async () => {
    const blocks = markerRows([
      ev(1, "system_message", { text: "first note" }),
      ev(2, "system_message", { text: "second note" }),
    ]);
    expect(blocks).toHaveLength(1);

    await mount(<InlineMarker block={blocks[0]} />);
    const button = container.querySelector("button[aria-expanded]")!;
    expect(button).not.toBeNull();
    expect(button.textContent).toMatch(/System \(2\)/);
    // Collapsed by default: plumbing a reader did not ask to read.
    expect(button.getAttribute("aria-expanded")).toBe("false");
    expect(container.textContent).not.toContain("first note");
  });

  it("reveals the detail the builder parsed when the disclosure opens", async () => {
    const [block] = markerRows([ev(1, "system_message", { text: "compact boundary reached" })]);
    await mount(<InlineMarker block={block} />);

    const button = container.querySelector("button[aria-expanded]")!;
    await click(button);
    expect(button.getAttribute("aria-expanded")).toBe("true");
    const body = container.querySelector(`#${CSS.escape(button.getAttribute("aria-controls")!)}`)!;
    expect(body.textContent).toContain("compact boundary reached");
  });

  it("offers no disclosure when there is no detail behind it", async () => {
    // An event carrying NOTHING. A disclosure that opens onto nothing is
    // worse than a quiet line.
    const [block] = markerRows([ev(1, "response_item", {})]);
    expect(block.detail).toBeNull();

    await mount(<InlineMarker block={block} />);
    expect(container.querySelector("button")).toBeNull();
    expect(container.textContent).toContain("System");
  });

  it("expands a plumbing run to one labelled row per event, never a type name", async () => {
    /*
     * `System (2)` used to expand to the two words `session_meta` /
     * `turn_context` — the reader paid a click and learned what the label
     * already said. Each row now names the payload on the left and reads it
     * out on the right, with the seq that cites it.
     */
    const [block] = markerRows([
      ev(1, "session_meta", { model: "claude-opus-4-7", cwd: "/home/dev/code/neura" }),
      ev(2, "token_usage", { input_tokens: 12400, output_tokens: 1100 }),
    ]);
    await mount(<InlineMarker block={block} />);

    const button = container.querySelector("button[aria-expanded]")!;
    await click(button);
    const body = container.querySelector(`#${CSS.escape(button.getAttribute("aria-controls")!)}`)!;

    const rows = Array.from(body.querySelectorAll("dt")).map((dt) => dt.textContent);
    expect(rows).toEqual(["session_meta", "token_usage"]);
    expect(body.textContent).toContain("model claude-opus-4-7");
    expect(body.textContent).toContain("cwd …/code/neura");
    expect(body.textContent).toContain("in 12.4k");
    expect(body.textContent).toContain("out 1.1k");
    // The body is never merely the event type over again.
    expect(body.textContent).not.toBe("session_meta");
  });

  it("renders an explicit count only when the row stands for several markers", async () => {
    const [block] = markerRows([ev(1, "system_message", { text: "note" })]);
    await mount(<InlineMarker block={block} count={3} />);
    expect(container.querySelector("button")!.textContent).toMatch(/System \(3\)/);
  });

  it("shows an orphaned tool result's output instead of naming it", async () => {
    const [block] = markerRows([
      ev(1, "user_message", {
        _summary: true,
        blocks: [{ type: "tool_result", tool_use_id: "issued-before-the-window", text: "42 passed" }],
      }),
    ]);
    expect(block.variant).toBe("orphan_result");
    expect(block.plumbing).toBe(false);

    await mount(<InlineMarker block={block} />);
    const marker = container.querySelector("[data-testid=conversation-marker]")!;
    expect(marker.getAttribute("data-variant")).toBe("orphan_result");
    // The old bare label is gone from the tree entirely.
    expect(container.textContent).not.toContain("Tool result (unmatched)");

    const button = container.querySelector("button[aria-expanded]")!;
    await click(button);
    expect(container.textContent).toContain("42 passed");
  });

  it("labels a task notification for what it is, with the raw envelope behind it", async () => {
    const envelope = [
      "<task-notification>",
      "<task-id>bmioxojh2</task-id>",
      "<output-file>/tmp/claude-1000/x/tasks/bmioxojh2.output</output-file>",
      "<status>completed</status>",
      '<summary>Background command "Watch for the Create SR run" completed (exit code 0)</summary>',
      "</task-notification>",
    ].join("\n");
    const [block] = markerRows([
      {
        ...ev(1, "user_message", { _summary: true, blocks: [{ type: "text", text: envelope }] }),
        speaker: "task_notification",
      },
    ]);
    expect(block.variant).toBe("task_notification");

    await mount(<InlineMarker block={block} />);
    const marker = container.querySelector("[data-testid=conversation-marker]")!;
    expect(marker.getAttribute("data-variant")).toBe("task_notification");
    const button = container.querySelector("button[aria-expanded]")!;
    expect(button.textContent).toContain("Task notification");
    expect(button.textContent).toContain(
      'Background command "Watch for the Create SR run" completed (exit code 0)',
    );
    expect(
      container.querySelector("[data-testid=conversation-task-notification-status]")!.textContent,
    ).toBe("completed");
    // Not a prompt: no "You" caption, no prompt card.
    expect(container.querySelector("[data-testid=conversation-prompt-card]")).toBeNull();
    // The raw envelope only once opened.
    expect(container.textContent).not.toContain("<output-file>");
    expect(button.getAttribute("aria-expanded")).toBe("false");

    await click(button);
    expect(button.getAttribute("aria-expanded")).toBe("true");
    expect(container.querySelector("pre")!.textContent).toBe(envelope);
    expect(
      container.querySelector("[data-testid=conversation-task-notification-truncated]"),
    ).toBeNull();
  });

  it("says when the summary payload clipped a task notification", async () => {
    const [block] = markerRows([
      {
        ...ev(1, "user_message", {
          _summary: true,
          blocks: [
            {
              type: "text",
              text: "<task-notification>\n<status>failed</status>\n<summ",
              truncated: true,
            },
          ],
        }),
        speaker: "task_notification",
      },
    ]);
    await mount(<InlineMarker block={block} />);
    await click(container.querySelector("button[aria-expanded]")!);
    expect(
      container.querySelector("[data-testid=conversation-task-notification-truncated]"),
    ).not.toBeNull();
  });
});
