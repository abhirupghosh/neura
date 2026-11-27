/**
 * PageHeader is the shared title row for primary screens.
 * It must render one quiet heading and keep the action cluster out of the title.
 */

import React, { act } from "react";
import { afterEach, describe, expect, it } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import { PageHeader } from "./page-header";

let root: Root | null = null;
let host: HTMLDivElement | null = null;

function render(node: React.ReactElement) {
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  act(() => {
    root?.render(node);
  });
  return host;
}

afterEach(() => {
  act(() => root?.unmount());
  host?.remove();
  root = null;
  host = null;
});

describe("PageHeader", () => {
  it("renders one display title, a description, and a separate action", () => {
    const container = render(
      <PageHeader
        title="Reviews"
        description="Verdict first."
        actions={<button type="button">Copy fixes</button>}
      />,
    );

    const headings = container.querySelectorAll("h1");
    expect(headings).toHaveLength(1);
    expect(headings[0]?.textContent).toBe("Reviews");
    expect(headings[0]?.className).toContain("font-heading");
    expect(headings[0]?.className).toContain("text-h3");
    expect(headings[0]?.className).not.toContain("font-bold");
    expect(headings[0]?.className).not.toContain("font-semibold");
    expect(headings[0]?.className).not.toContain("font-serif");

    const description = container.querySelector("p");
    expect(description?.textContent).toBe("Verdict first.");
    expect(container.querySelector("h2")).toBeNull();

    const action = container.querySelector("button");
    expect(action?.textContent).toBe("Copy fixes");
    expect(headings[0]?.contains(action)).toBe(false);
    expect(headings[0]?.parentElement).toBe(action?.parentElement?.parentElement);
    const actionClasses = action?.parentElement?.className.split(/\s+/) ?? [];
    expect(actionClasses).not.toContain("w-full");
    expect(actionClasses).toContain("max-w-full");
  });

  it("puts a stacked action under the description and spans the content width", () => {
    const container = render(
      <PageHeader
        title="Sales"
        description="Organizations in your network."
        stackActions
        actions={<button type="button">Add LinkedIn export</button>}
      />,
    );

    const description = container.querySelector("p");
    const action = container.querySelector("button");
    const actionRow = action?.parentElement;
    expect(description?.textContent).toBe("Organizations in your network.");
    expect(description?.parentElement?.className.split(/\s+/)).toContain("order-2");
    expect(actionRow?.className.split(/\s+/)).toEqual(
      expect.arrayContaining(["order-3", "w-full", "flex-col"]),
    );
    expect(actionRow?.className.split(/\s+/)).not.toContain("justify-end");
    expect(description?.compareDocumentPosition(actionRow!)).toBe(
      Node.DOCUMENT_POSITION_FOLLOWING,
    );
  });
});
