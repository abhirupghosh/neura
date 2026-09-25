import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import type { ReviewExampleItem } from "@/lib/api/productivity";

import { ReviewExample } from "../_components/insights/review-example";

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

function item(extra: Partial<ReviewExampleItem>): ReviewExampleItem {
  return {
    comment_id: "c1",
    pr: { repo: "abhirupghosh/neura", number: 12, title: "fix", url: "https://github.com/x" },
    body_preview: "This will throw when user is None",
    path: "src/a.py",
    reviewer_kind: "ai_reviewer",
    class: "defect",
    cause: "implementation_slip",
    preventable_p: 0.1,
    missing: "none",
    originating_prompt_preview: null,
    ...extra,
  } as ReviewExampleItem;
}

describe("ReviewExample", () => {
  it("shows the withheld-prompt note instead of claiming no session is linked", () => {
    act(() =>
      root.render(
        <ReviewExample item={item({ originating_prompt_note: "Originating prompt belongs to another person." })} />,
      ),
    );
    expect(container.textContent).toContain("Originating prompt belongs to another person.");
    expect(container.textContent).not.toContain("No session is linked");
  });

  it("falls back to the no-session message when nothing is linked", () => {
    act(() => root.render(<ReviewExample item={item({ cause: "not_linked" })} />));
    expect(container.textContent).toContain("No session is linked to this PR");
  });
});

describe("ReviewExample unattributed reason", () => {
  it("shows why no session was linked", () => {
    act(() => root.render(<ReviewExample item={item({ cause: "not_linked", preventable_p: null, unattributed: "written_by_hand" })} />));
    expect(container.textContent).toContain("Not linked to a session");
    expect(container.textContent).toContain("Written by hand");
  });

  it("shows no reason chip for a linked comment", () => {
    act(() => root.render(<ReviewExample item={item({ unattributed: null })} />));
    expect(container.textContent).not.toContain("Written by hand");
    expect(container.textContent).not.toContain("Not checked yet");
  });
});
