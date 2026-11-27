/**
 * The prompt card's meta line, which is where hydration used to break: a
 * relative label plus `toLocaleString` disagreed between server and client on
 * every single load. These tests hold the fixed shape — an absolute
 * `HH:MM:SS`, no date text, no "ago" — and the quieter injected variant.
 *
 * Prompt *body* behaviour (literal text, the injected clamp and its
 * disclosure) is covered in `block-views.test.tsx`; this file does not repeat
 * it.
 */

import React, { act } from "react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { createRoot, hydrateRoot, type Root } from "react-dom/client";
import { renderToString } from "react-dom/server";

import type { TelemetryEvent } from "@/lib/api/telemetry";

import { PromptCard } from "./prompt-card";
import type { ConversationTurn } from "./model";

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

function turn(
  occurredAt: string,
  { injected = false, seq = 0 }: { injected?: boolean; seq?: number } = {},
): ConversationTurn {
  const event = {
    id: `e${seq}`,
    session_id: "s1",
    seq,
    type: "user_message",
    payload: {},
    occurred_at: occurredAt,
    ingested_at: occurredAt,
  } as TelemetryEvent;
  return {
    id: `turn-e${seq}`,
    startSeq: seq,
    endSeq: seq,
    startedAt: null,
    endedAt: null,
    sidechain: false,
    prompt: {
      event,
      seq,
      text: "ship the migration",
      speaker: injected ? "injected" : "human",
      injected,
      occurredAt,
    },
    blocks: [],
  };
}

function meta(): HTMLElement {
  return container.querySelector("[data-testid=conversation-prompt-card] > div")!;
}

describe("PromptCard meta", () => {
  it("renders an absolute HH:MM:SS with the full date in the title", async () => {
    await mount(<PromptCard turn={turn("2026-06-02T17:30:03Z")} />);
    const time = container.querySelector("time")!;
    expect(time.textContent).toMatch(/^\d{2}:\d{2}:\d{2}$/);
    expect(time.getAttribute("datetime")).toBe("2026-06-02T17:30:03.000Z");
    expect(time.getAttribute("title")).toContain("2026");
    expect(meta().textContent).toContain("#0");
  });

  it("distinguishes two prompts taken at different instants", async () => {
    await mount(<PromptCard turn={turn("2026-06-02T17:30:03Z")} />);
    const first = container.querySelector("time")!.textContent;
    await mount(<PromptCard turn={turn("2026-06-02T18:04:11Z", { seq: 4 })} />);
    expect(container.querySelector("time")!.textContent).not.toBe(first);
  });

  it("labels a human prompt `You`", async () => {
    await mount(<PromptCard turn={turn("2026-06-02T17:30:03Z")} />);
    expect(meta().textContent).toContain("You");
  });

  it("hydrates the server markup without a mismatch", async () => {
    const html = renderToString(<PromptCard turn={turn("2026-06-02T17:30:03Z")} />);
    const host = document.createElement("div");
    host.innerHTML = html;
    document.body.appendChild(host);

    const recovered: unknown[] = [];
    let hydrated: Root;
    await act(async () => {
      hydrated = hydrateRoot(host, <PromptCard turn={turn("2026-06-02T17:30:03Z")} />, {
        onRecoverableError: (error) => recovered.push(error),
      });
    });
    // The local-time swap is deliberate and marked; nothing else may differ.
    expect(recovered).toHaveLength(0);

    await act(async () => {
      hydrated!.unmount();
    });
    host.remove();
  });

  it("server-renders no locale date and no relative label", () => {
    const html = renderToString(<PromptCard turn={turn("2026-06-02T17:30:03Z")} />);
    expect(html).toMatch(/\d{2}:\d{2}:\d{2}/);
    expect(html).not.toContain("/2026");
    expect(html).not.toContain("ago");
    expect(html).not.toContain("just now");
  });
});

describe("PromptCard injected variant", () => {
  it("drops the accent bar and keeps a badge that is visible on a dark surface", async () => {
    await mount(<PromptCard turn={turn("2026-06-02T17:30:03Z", { injected: true })} />);
    const card = container.querySelector("[data-testid=conversation-prompt-card]")!;
    expect(card.className).toContain("border-transparent");
    expect(card.className).not.toContain("border-primary");

    const badge = Array.from(container.querySelectorAll("span, div")).find((node) =>
      node.textContent?.trim() === "injected by the harness",
    )!;
    expect(badge.className).toContain("bg-muted/40");
    // `You` belongs to a prompt somebody actually typed.
    expect(meta().textContent).not.toContain("You");
  });

  it("keeps the accent bar on a human prompt", async () => {
    await mount(<PromptCard turn={turn("2026-06-02T17:30:03Z")} />);
    const card = container.querySelector("[data-testid=conversation-prompt-card]")!;
    expect(card.className).toContain("border-primary/60");
  });
});
