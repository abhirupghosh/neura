import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import type { ClarityExampleItem } from "@/lib/api/productivity";

import { ClarityExample } from "../_components/insights/clarity-example";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let container: HTMLDivElement;
let root: Root;

beforeEach(() => {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
});

afterEach(() => {
  act(() => root.unmount());
  container.remove();
});

const TEXT = "Fix the heatmap in charts/heatmap.tsx. Run the vitest suite after.";

/** Shaped like the backend's /insights/examples clarity item (JSON-parsed). */
function backendItem(highlights: unknown): ClarityExampleItem {
  return JSON.parse(
    JSON.stringify({
      session_id: "sess-1",
      prompt_index: 0,
      ts: "2026-09-22T10:00:00Z",
      tool: "claude_code",
      repo: "neura",
      text: TEXT,
      spec_score: 0.6,
      criteria: { names_components: 0.9, says_how_to_verify: 0.8 },
      outcome: "satisfied",
      highlights,
      text_source: "events",
      text_truncated: false,
    }),
  );
}

function render(item: ClarityExampleItem) {
  act(() => root.render(<ClarityExample item={item} />));
}

const marks = () => Array.from(container.querySelectorAll("mark"));

describe("ClarityExample highlights", () => {
  it("marks the backend's [{start, end, criterion}] offset spans", () => {
    const verify = TEXT.indexOf("Run the");
    const file = TEXT.indexOf("charts/");
    render(
      backendItem([
        { start: verify, end: TEXT.length, criterion: "says_how_to_verify" },
        { start: file, end: file + "charts/heatmap.tsx".length, criterion: "names_components" },
      ]),
    );
    expect(marks().map((m) => m.textContent)).toEqual([
      "charts/heatmap.tsx",
      "Run the vitest suite after.",
    ]);
    expect(marks()[1].getAttribute("title")).toBe("Says how to verify");
    expect(container.querySelector("[data-testid=clarity-prompt]")?.textContent).toBe(TEXT);
  });

  it("falls back to plain text for the legacy dict shape or absent highlights", () => {
    render(backendItem({ says_how_to_verify: ["Run the vitest suite"] }));
    expect(marks()).toHaveLength(0);
    expect(container.querySelector("[data-testid=clarity-prompt]")?.textContent).toBe(TEXT);
    render(backendItem(null));
    expect(marks()).toHaveLength(0);
    render(backendItem([{ start: 5, end: 9999 }, { start: "a", end: 3 }]));
    expect(marks()).toHaveLength(0);
    expect(container.querySelector("[data-testid=clarity-prompt]")?.textContent).toBe(TEXT);
  });
});
