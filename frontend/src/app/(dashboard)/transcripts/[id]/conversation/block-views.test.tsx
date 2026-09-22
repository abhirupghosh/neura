/**
 * Coverage for the prose/thinking block views, the prompt card and the
 * inline markers:
 *
 *   - assistant text is markdown (Streamdown runs, unmocked);
 *   - prompt text is NOT — a transcript shows what was actually sent;
 *   - thinking is collapsed until asked for, and thinking with nothing
 *     behind it (redacted, or text the provider omitted) has no disclosure;
 *   - a marker says what happened, in the words the BUILDER chose.
 *
 * The marker fixtures come from `buildConversation` rather than by hand.
 * Hand-written markers were how `InlineMarker` came to read `block.text` /
 * `block.marker` — fields the builder does not emit — and render the literal
 * word "event" over every compaction, interruption and blocked hook while
 * this suite stayed green.
 */

import React, { act } from "react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import type { TelemetryEvent } from "@/lib/api/telemetry";

import { MARKDOWN_CLASS, TextBlockView, ThinkingBlockView } from "./block-views";
import { PromptCard } from "./prompt-card";
import { InlineMarker } from "./markers";
import { buildConversation } from "./model";
import type {
  ConversationMarkerBlock,
  ConversationTextBlock,
  ConversationThinkingBlock,
  ConversationTurn,
} from "./model";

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

function ev(
  seq: number,
  type: string,
  payload: Record<string, unknown>,
): TelemetryEvent {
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

/** The first marker the builder emits for `events`. */
function markerFrom(events: TelemetryEvent[]): ConversationMarkerBlock {
  const model = buildConversation(events, { tool: "claude", groupRewinds: true });
  for (const turn of model.turns) {
    for (const block of turn.blocks) {
      if (block.kind === "marker") return block;
    }
  }
  throw new Error("builder produced no marker");
}

function textBlock(
  text: string,
  overrides: Partial<ConversationTextBlock> = {},
): ConversationTextBlock {
  return {
    kind: "text",
    id: "blk-e1-0",
    seq: 1,
    text,
    truncated: false,
    event: ev(1, "assistant_message", {}),
    occurredAt: "2026-05-30T12:00:04.000Z",
    ...overrides,
  };
}

function thinkingBlock(
  overrides: Partial<ConversationThinkingBlock> = {},
): ConversationThinkingBlock {
  return {
    kind: "thinking",
    id: "blk-e2-0",
    seq: 2,
    text: "weighing the two migrations",
    redacted: false,
    truncated: false,
    event: ev(2, "assistant_message", {}),
    durationMs: null,
    ...overrides,
  };
}

function turn(text: string, injected = false): ConversationTurn {
  const event = ev(0, "user_message", {});
  return {
    id: "turn-e0",
    startSeq: 0,
    endSeq: 0,
    startedAt: null,
    endedAt: null,
    sidechain: false,
    prompt: {
      event,
      seq: 0,
      text,
      speaker: injected ? "injected" : "human",
      injected,
      occurredAt: event.occurred_at,
    },
    blocks: [],
  };
}

function emptyTurn(): ConversationTurn {
  return {
    id: "turn-e1",
    startSeq: 1,
    endSeq: 1,
    startedAt: null,
    endedAt: null,
    sidechain: false,
    prompt: null,
    blocks: [],
  };
}

describe("TextBlockView", () => {
  it("renders assistant text as markdown", async () => {
    await mount(<TextBlockView block={textBlock("a **bold** claim")} />);
    expect(container.querySelector('[data-streamdown="strong"]')?.textContent).toBe("bold");
  });

  it("holds model headings below the page's own title size", async () => {
    /*
     * WRITTEN AS DESCENDANT SELECTORS, and that is the whole test. The
     * obvious `prose-h2:text-[15px]` compiles to a `:where()` target with
     * zero specificity, and Streamdown emits `<h2 class="… text-2xl">` — an
     * element class at (0,1,0), which wins. The round-1 fix was there and
     * the headings still rendered at 24px.
     *
     * `[&_h2]:…` compiles to `.<class> h2`, (0,1,1), which outranks it
     * without `!important`. Asserted on the class string because jsdom
     * runs no Tailwind; the computed 15px is pinned in the Playwright spec,
     * which has a real cascade.
     */
    expect(MARKDOWN_CLASS).toContain("[&_h2]:text-[15px]");
    expect(MARKDOWN_CLASS).toContain("[&_h1]:text-base");
    expect(MARKDOWN_CLASS).toContain("[&_h3]:text-sm");
    // The dead round-1 utilities are gone rather than left to confuse.
    expect(MARKDOWN_CLASS).not.toContain("prose-h2:");
    expect(MARKDOWN_CLASS).not.toContain("prose-h1:");

    await mount(<TextBlockView block={textBlock("## Findings\n\nthe migration is safe")} />);
    const heading = container.querySelector("h2")!;
    expect(heading.textContent).toContain("Findings");
    // The override has to reach THIS element: it is a descendant of the
    // Streamdown root that carries the class.
    expect(heading.closest("[class*='[&_h2]:text-[15px]']")).not.toBeNull();
  });

  it("offers copy on a code fence but no download", async () => {
    await mount(<TextBlockView block={textBlock("```py\nprint(1)\n```")} />);
    const controls = Array.from(container.querySelectorAll("button, a[download]"));
    const names = controls.map(
      (node) =>
        node.getAttribute("aria-label") ?? node.getAttribute("title") ?? node.textContent ?? "",
    );
    expect(names.some((name) => /copy/i.test(name))).toBe(true);
    expect(names.some((name) => /download/i.test(name))).toBe(false);
  });

  it("exposes the sequence number as quiet hover/focus metadata", async () => {
    await mount(<TextBlockView block={textBlock("a claim")} />);
    const rowMeta = container.querySelector("[data-testid=conversation-row-meta]")!;
    // Seq AND time, the same line a tool card shows. The time was never
    // missing from the model, only from the props — a reader comparing prose
    // against the call under it should not have to change surfaces for it.
    expect(rowMeta.textContent).toMatch(/^#1 · \d{2}:\d{2}:\d{2}$/);
    // Quiet until the row is hovered or something inside it takes focus.
    expect(rowMeta.className).toContain("opacity-0");
    expect(rowMeta.className).toContain("group-hover:opacity-100");
    expect(rowMeta.className).toContain("group-focus-within:opacity-100");
  });

  it("keeps the sequence number in the accessibility tree, not just on hover", async () => {
    /*
     * `hidden` is `display:none`, which removes the seq from the a11y tree —
     * and a plain prose row has nothing focusable in it, so
     * `group-focus-within` could never fire either. That left the one handle
     * for citing a row (the same number `?seq=` and the Events view use)
     * available to a mouse and to nothing else.
     */
    await mount(<TextBlockView block={textBlock("a claim")} />);
    const rowMeta = container.querySelector("[data-testid=conversation-row-meta]")!;
    expect(rowMeta.className).not.toContain("hidden");
    expect(rowMeta.className).not.toContain("group-hover:inline");
  });
});

describe("PromptCard", () => {
  it("renders prompt text literally, never as markdown", async () => {
    await mount(<PromptCard turn={turn("a **bold** claim")} />);
    expect(container.textContent).toContain("**bold**");
    expect(container.querySelector("strong")).toBeNull();
    expect(container.querySelector('[data-streamdown="strong"]')).toBeNull();
  });

  it("renders nothing when the turn has no prompt", async () => {
    await mount(<PromptCard turn={emptyTurn()} />);
    expect(container.textContent).toBe("");
  });

  it("labels and clamps a harness-injected prompt until it is expanded", async () => {
    await mount(<PromptCard turn={turn("system reminder text", true)} />);
    expect(container.textContent).toContain("injected by the harness");

    const body = container.querySelector("p[id]");
    expect(body?.className).toContain("line-clamp-3");

    const disclosure = Array.from(container.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Show full"),
    );
    expect(disclosure).toBeDefined();
    await act(async () => {
      disclosure!.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    expect(container.querySelector("p[id]")?.className).not.toContain("line-clamp-3");
  });
});

describe("ThinkingBlockView", () => {
  it("is collapsed until clicked", async () => {
    await mount(<ThinkingBlockView block={thinkingBlock({ durationMs: 4200 })} />);

    const button = container.querySelector("button")!;
    expect(button.getAttribute("aria-expanded")).toBe("false");
    expect(container.textContent).toContain("Thought for 4s");
    expect(container.textContent).not.toContain("weighing the two migrations");

    await act(async () => {
      button.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });

    expect(button.getAttribute("aria-expanded")).toBe("true");
    expect(container.textContent).toContain("weighing the two migrations");
  });

  it("says `Thinking` — never `NaN` — when the event carried no duration", async () => {
    // `durationMs` is null on nearly every real thinking block: neither a
    // Claude `thinking` block nor a Codex `reasoning` item carries one.
    await mount(<ThinkingBlockView block={thinkingBlock()} />);
    expect(container.textContent).toContain("Thinking");
    expect(container.textContent).not.toContain("NaN");
  });

  it("toggles exactly once per Enter or Space keypress", async () => {
    await mount(<ThinkingBlockView block={thinkingBlock()} />);
    const button = container.querySelector("button")!;

    await act(async () => {
      button.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    });
    expect(button.getAttribute("aria-expanded")).toBe("true");

    await act(async () => {
      button.dispatchEvent(new KeyboardEvent("keydown", { key: " ", bubbles: true }));
    });
    expect(button.getAttribute("aria-expanded")).toBe("false");
  });

  it("offers no disclosure for redacted thinking", async () => {
    await mount(<ThinkingBlockView block={thinkingBlock({ redacted: true, text: null })} />);
    expect(container.querySelector("button")).toBeNull();
    expect(container.textContent).toContain("Thinking (redacted)");
  });

  it("offers no disclosure when the thinking text is missing", async () => {
    await mount(<ThinkingBlockView block={thinkingBlock({ text: null })} />);
    expect(container.querySelector("button")).toBeNull();
  });
});

describe("InlineMarker", () => {
  it("renders a compaction as a labelled rule", async () => {
    const block = markerFrom([ev(7, "system", { type: "compact_boundary" })]);
    expect(block.variant).toBe("compaction");

    await mount(<InlineMarker block={block} />);
    expect(container.textContent?.toLowerCase()).toContain("context compacted");
  });

  it("keeps a blocked hook to one line and its full text in the title", async () => {
    const block = markerFrom([
      ev(8, "hook_event", {
        type: "system",
        attachment: {
          type: "hook_blocking_error",
          stderr: "ruff check failed\n  src/x.py:1:1 E501",
        },
      }),
    ]);
    expect(block.variant).toBe("hook_blocked");
    // A blocked hook changed what happened: the reader sees it without
    // opting into plumbing.
    expect(block.plumbing).toBe(false);

    await mount(<InlineMarker block={block} />);
    // The bar IS the summary row of a disclosure now: it was the one marker
    // with no way to reach the raw hook payload.
    const button = container.querySelector("button[aria-expanded]")!;
    expect(button.textContent).not.toContain("\n");
    expect(button.textContent?.toLowerCase()).toContain("hook blocked");
    await act(async () => {
      button.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    const body = container.querySelector(`#${CSS.escape(button.getAttribute("aria-controls")!)}`)!;
    expect(body.textContent).toContain("E501");
  });

  it("names an interruption rather than reading `event`", async () => {
    const block = markerFrom([ev(9, "interruption", { text: "stopped by the user" })]);
    await mount(<InlineMarker block={block} />);
    expect(container.textContent).toContain("Interrupted");
    expect(container.textContent).not.toBe("event");
  });
});
